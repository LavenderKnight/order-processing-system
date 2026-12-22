"""Exercise the local deployment without requiring third-party packages."""

import json
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

settings = dict(
    line.split("=", 1)
    for line in (Path(__file__).resolve().parents[1] / ".env").read_text().splitlines()
    if "=" in line and not line.startswith("#")
)
base = "http://127.0.0.1:8000/api/v1"


def call(
    path: str,
    token: str = "",
    body: dict[str, Any] | None = None,
    method: str = "GET",
    key: str = "",
    expected: int = 200,
) -> Any:
    headers = {}
    data = None
    if token:
        headers["Authorization"] = "Bearer " + token
    if method != "GET":
        headers["Idempotency-Key"] = key or uuid4().hex
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode() if body else b""
    if path == "/token":
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urlencode(body or {}).encode()
    try:
        with urlopen(
            Request(base + path, data=data, method=method, headers=headers), timeout=10
        ) as response:
            status = response.status
            result = json.load(response)
    except HTTPError as error:
        status = error.code
        result = json.load(error)
    if status != expected:
        raise RuntimeError(f"{path} returned {status}, expected {expected}")
    return result


def login(name: str) -> str:
    return str(
        call(
            "/token",
            body={"username": name, "password": settings[name.upper() + "_PASSWORD"]},
            method="POST",
        )["access_token"]
    )


def run() -> None:
    alice, admin = login("alice"), login("admin")
    body = {
        "items": [
            {"product_id": "PROD-001", "quantity": 2},
            {"product_id": "PROD-002", "quantity": 1},
        ]
    }
    for _ in range(3):
        placed = call("/orders", alice, body, "POST", expected=201)
        path = "/orders/" + placed["id"]
        try:
            cancelled = call(path + "/cancel", alice, method="POST")
        except RuntimeError:
            if call(path, alice)["status"] == "PROCESSING":
                continue
            raise
        assert cancelled["status"] == "CANCELLED"
        print("Cancelled pending order", placed["id"])
        break
    else:
        raise RuntimeError("Could not cancel before sweep")
    key = uuid4().hex
    order = call("/orders", alice, body, "POST", key, 201)
    replay = call("/orders", alice, body, "POST", key, 201)
    assert replay == order and order["total_amount"] == "2298.98"
    path = "/orders/" + order["id"]
    print("Created and replayed", order["id"], "INR", order["total_amount"])
    assert call("/orders?limit=5", admin)["items"]
    print("Waiting for scheduled processing...")
    deadline = (
        time.monotonic() + int(settings["ORDER_PROCESSING_INTERVAL_SECONDS"]) + 30
    )
    while call(path, alice)["status"] == "PENDING":
        if time.monotonic() > deadline:
            raise RuntimeError("No transition. Inspect worker logs.")
        time.sleep(1)
    call(path + "/cancel", alice, method="POST", expected=409)
    for status in ("SHIPPED", "DELIVERED"):
        call(path + "/status", admin, {"status": status}, "PATCH")
    audit = call(path + "/history", alice)
    states = [event["status"] for event in audit]
    assert states == ["PENDING", "PROCESSING", "SHIPPED", "DELIVERED"]
    assert audit[1]["source"] == "SCHEDULER"
    print(" -> ".join(states))
    print("Demo passed")


if __name__ == "__main__":
    run()
