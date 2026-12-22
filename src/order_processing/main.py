import asyncio
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from prometheus_client import start_http_server
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import RequestResponseEndpoint

from . import telemetry as metrics
from .auth import Actor, authenticate, login
from .config import Settings
from .domain.orders import InvalidTransition, OrderStatus
from .infrastructure.models import Product
from .schemas import Change, CreateOrder, Event, Order, Page, Problem, ProductView
from .service import OrderService


def error(http: int, code: str, detail: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if http == 401 else {}
    return JSONResponse(
        {"code": code, "detail": detail}, status_code=http, headers=headers
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings.load()
    db = config.database()
    service = OrderService(db, config)
    metrics.instrument(db, "orders-api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        port = os.getenv("METRICS_PORT")
        server = start_http_server(int(port))[0] if port else None
        try:
            yield
        finally:
            if server:
                server.shutdown()
            await db.dispose()

    app = FastAPI(title="Order Processing", version="1.0.0", lifespan=lifespan)
    app.state.db = db

    @app.middleware("http")
    async def observe(request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = time.monotonic()
        cid = uuid4()
        request.state.cid = cid
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - sanitize unexpected failures at HTTP boundary
            metrics.log("request_failed", error=type(exc).__name__, correlation_id=cid)
            response = error(500, "INTERNAL", "Unexpected error")
        response.headers["X-Correlation-ID"] = str(cid)
        response.headers["Cache-Control"] = "no-store"
        route = getattr(request.scope.get("route"), "path", "unknown")
        elapsed = time.monotonic() - start
        metrics.requests.labels(
            route,
            request.method if request.method in {"POST", "GET", "PATCH"} else "other",
            str(response.status_code),
        ).observe(elapsed)
        metrics.log(
            "http",
            route=route,
            method=request.method,
            status=response.status_code,
            seconds=elapsed,
            correlation_id=cid,
        )
        return response

    @app.exception_handler(Problem)
    async def problem(request: Request, exc: Problem) -> JSONResponse:
        return error(exc.status, exc.code, str(exc))

    @app.exception_handler(InvalidTransition)
    async def conflict(request: Request, exc: InvalidTransition) -> JSONResponse:
        return error(409, "INVALID_TRANSITION", str(exc))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        issue = exc.errors()[0]
        if (
            issue["loc"][0] == "header"
            and issue["loc"][-1].lower() == "idempotency-key"
        ):
            return error(400, "INVALID_KEY", "Idempotency-Key is required")
        return error(
            422, "VALIDATION", ".".join(map(str, issue["loc"])) + " " + issue["msg"]
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        metrics.log(
            "database_error", error=type(exc).__name__, correlation_id=request.state.cid
        )
        return error(503, "DATABASE_ERROR", "Database operation failed")

    @app.get("/health/live")
    async def live() -> dict[str, bool]:
        return {"live": True}

    @app.get("/health/ready")
    async def ready() -> dict[str, bool]:
        async with db.connect() as conn:
            await conn.execute(text("SELECT id FROM orders LIMIT 1"))
        return {"ready": True}

    prefix = "/api/v1"
    path = prefix + "/orders"
    bearer = OAuth2PasswordBearer(tokenUrl=prefix + "/token")

    password_slots = asyncio.Semaphore(4)

    @app.post(prefix + "/token")
    async def token(
        form: Annotated[OAuth2PasswordRequestForm, Depends()],
    ) -> dict[str, str]:
        async with password_slots:
            access_token = await login(db, form.username, form.password, config.secret)
        return {"access_token": access_token, "token_type": "bearer"}

    async def caller(token: Annotated[str, Depends(bearer)]) -> Actor:
        return await authenticate(db, token, config.secret)

    def required_key(
        request: Request,
        key: Annotated[str, Header(alias="Idempotency-Key")],
    ) -> str:
        if (
            not key
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key)
            or len(request.headers.getlist("Idempotency-Key")) != 1
        ):
            raise Problem(
                400,
                "INVALID_KEY",
                "Supply one Idempotency-Key of 1-128 letters, digits or ._:-",
            )
        return key

    User = Annotated[Actor, Depends(caller)]
    Key = Annotated[str, Depends(required_key)]

    @app.get(prefix + "/products")
    async def products(actor: User) -> list[ProductView]:
        async with db.connect() as conn:
            rows = await conn.execute(
                select(Product.id, Product.name, Product.unit_price)
                .where(Product.active)
                .order_by(Product.id)
            )
            return [ProductView.model_validate(r) for r in rows.mappings()]

    async def mutate(
        request: Request,
        response: Response,
        actor: Actor,
        key: str,
        command: CreateOrder | Change | None,
        oid: UUID | None = None,
    ) -> Order:
        result, replay, changed = await service.mutate(
            actor, key, request.state.cid, command, oid
        )
        if replay:
            metrics.replayed.inc()
            response.headers["Idempotency-Replayed"] = "true"
        if changed:
            metrics.changes.labels(result.status).inc()
            metrics.log(
                "transition",
                order_id=result.id,
                status=result.status,
                correlation_id=request.state.cid,
            )
        return result

    @app.post(path, status_code=201)
    async def create(
        body: CreateOrder, actor: User, key: Key, request: Request, response: Response
    ) -> Order:
        result = await mutate(request, response, actor, key, body)
        response.headers["Location"] = f"{path}/{result.id}"
        return result

    @app.get(path)
    async def listing(
        actor: User,
        status: OrderStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=1024)] = None,
    ) -> Page:
        return await service.page(actor, status, limit, cursor)

    @app.get(path + "/{oid}")
    async def get(oid: UUID, actor: User) -> Order:
        return await service.get(actor, oid)

    @app.get(path + "/{oid}/history")
    async def history(oid: UUID, actor: User) -> list[Event]:
        return await service.events(actor, oid)

    @app.patch(path + "/{oid}/status")
    async def update(
        oid: UUID,
        body: Change,
        actor: User,
        key: Key,
        request: Request,
        response: Response,
    ) -> Order:
        return await mutate(request, response, actor, key, body, oid)

    @app.post(path + "/{oid}/cancel")
    async def cancel(
        oid: UUID, actor: User, key: Key, request: Request, response: Response
    ) -> Order:
        return await mutate(request, response, actor, key, None, oid)

    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app)
    return app
