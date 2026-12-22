import asyncio
import os
import time
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from .config import Settings
from .infrastructure.tables import users
from .schemas import Problem

IDENTITY_VERSION = 2
hasher = PasswordHasher()
dummy = hasher.hash(os.urandom(32))


@dataclass(frozen=True)
class Actor:
    id: UUID
    name: str
    admin: bool

    @property
    def scope(self) -> str:
        return f"{self.id}:{self.admin}"


async def login(db: AsyncEngine, name: str, password: str, secret: str) -> str:
    async with db.connect() as conn:
        account = (
            await conn.execute(
                select(users.c.id, users.c.password_hash).where(
                    users.c.username == name
                )
            )
        ).one_or_none()
    stored = account.password_hash if account else dummy
    try:
        await asyncio.to_thread(hasher.verify, stored, password)
    except VerifyMismatchError:
        raise Problem(401, "INVALID_LOGIN", "Invalid credentials") from None
    if account is None:
        raise Problem(401, "INVALID_LOGIN", "Invalid credentials")
    return jwt.encode(
        {
            "sub": str(account.id),
            "identity_version": IDENTITY_VERSION,
            "aud": "orders",
            "exp": int(time.time()) + 1800,
        },
        secret,
        algorithm="HS256",
    )


async def authenticate(db: AsyncEngine, token: str, secret: str) -> Actor:
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience="orders",
            options={"require": ["exp", "sub"]},
        )
        if claims.get("identity_version") != IDENTITY_VERSION:
            raise ValueError
        account_id = UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise Problem(401, "INVALID_TOKEN", "Invalid or expired token") from None
    async with db.connect() as conn:
        row = (
            await conn.execute(
                select(users.c.username, users.c.admin).where(users.c.id == account_id)
            )
        ).one_or_none()
    if row is None:
        raise Problem(401, "INVALID_TOKEN", "Unknown account")
    return Actor(account_id, row.username, row.admin)


def encode_cursor(secret: str, scope: str, created: datetime, order_id: UUID) -> str:
    return jwt.encode(
        {
            "aud": "page",
            "identity_version": IDENTITY_VERSION,
            "scope": scope,
            "time": created.isoformat(),
            "id": str(order_id),
            "exp": int(time.time()) + 3600,
        },
        secret,
        algorithm="HS256",
    )


def decode_cursor(secret: str, scope: str, cursor: str) -> tuple[datetime, UUID]:
    try:
        data = jwt.decode(cursor, secret, algorithms=["HS256"], audience="page")
        if data.get("identity_version") != IDENTITY_VERSION or data["scope"] != scope:
            raise ValueError
        return datetime.fromisoformat(data["time"]), UUID(data["id"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise Problem(
            400, "INVALID_CURSOR", "Invalid, expired or out-of-scope cursor"
        ) from None


async def seed() -> None:
    db = Settings.load().database()
    try:
        async with db.begin() as conn:
            for name in ("alice", "bob", "admin"):
                password = os.environ[name.upper() + "_PASSWORD"]
                if len(password) < 12:
                    raise ValueError("Demo passwords must have 12 or more characters")
                await conn.execute(
                    insert(users)
                    .values(
                        username=name,
                        admin=name == "admin",
                        password_hash=hasher.hash(password),
                    )
                    .on_conflict_do_nothing()
                )
    finally:
        await db.dispose()


if __name__ == "__main__":
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(seed())
