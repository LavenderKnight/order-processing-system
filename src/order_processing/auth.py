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

hasher = PasswordHasher()
dummy = hasher.hash(os.urandom(32))


@dataclass(frozen=True)
class Actor:
    name: str
    admin: bool

    @property
    def scope(self) -> str:
        return f"{self.name}:{self.admin}"


async def login(db: AsyncEngine, name: str, password: str, secret: str) -> str:
    async with db.connect() as conn:
        stored = await conn.scalar(
            select(users.c.password_hash).where(users.c.username == name)
        )
    try:
        await asyncio.to_thread(hasher.verify, stored or dummy, password)
    except VerifyMismatchError:
        raise Problem(401, "INVALID_LOGIN", "Invalid credentials") from None
    if not stored:
        raise Problem(401, "INVALID_LOGIN", "Invalid credentials")
    return jwt.encode(
        {"sub": name, "aud": "orders", "exp": int(time.time()) + 1800},
        secret,
        algorithm="HS256",
    )


async def authenticate(db: AsyncEngine, token: str, secret: str) -> Actor:
    try:
        name = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience="orders",
            options={"require": ["exp", "sub"]},
        )["sub"]
    except jwt.InvalidTokenError:
        raise Problem(401, "INVALID_TOKEN", "Invalid or expired token") from None
    async with db.connect() as conn:
        admin = await conn.scalar(select(users.c.admin).where(users.c.username == name))
    if admin is None:
        raise Problem(401, "INVALID_TOKEN", "Unknown account")
    return Actor(name, admin)


def encode_cursor(secret: str, scope: str, created: datetime, order_id: UUID) -> str:
    return jwt.encode(
        {
            "aud": "page",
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
        if data["scope"] != scope:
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
