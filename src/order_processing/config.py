import os
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


@dataclass(frozen=True)
class Settings:
    url: str = field(repr=False)
    secret: str = field(repr=False)
    interval: int = 300
    batch: int = 500
    retention: int = 24

    def __post_init__(self) -> None:
        if len(self.secret) < 32 or min(self.interval, self.batch, self.retention) < 1:
            raise ValueError(
                "Require a 32+ character JWT_SECRET and positive scheduling limits"
            )

    @classmethod
    def load(cls) -> "Settings":
        return cls(
            os.environ["DATABASE_URL"],
            os.environ["JWT_SECRET"],
            int(os.getenv("ORDER_PROCESSING_INTERVAL_SECONDS", "300")),
            int(os.getenv("BATCH_SIZE", "500")),
            int(os.getenv("REPLAY_HOURS", "24")),
        )

    def database(self) -> AsyncEngine:
        return create_async_engine(
            self.url,
            pool_pre_ping=True,
            pool_size=8,
            max_overflow=2,
            pool_timeout=5,
            connect_args={
                "connect_timeout": 5,
                "options": "-c statement_timeout=15000 -c timezone=UTC",
            },
            hide_parameters=True,
        )
