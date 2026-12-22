"""Run the API with a selector loop compatible with Psycopg on Windows."""

import asyncio
import os

import uvicorn

from .main import create_app

if __name__ == "__main__":
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(),
            host=os.getenv("API_HOST", "127.0.0.1"),
            port=8000,
            access_log=False,
        )
    )
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(server.serve())
