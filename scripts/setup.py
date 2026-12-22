"""Generate local-only credentials without replacing existing secrets."""

import argparse
from pathlib import Path
from secrets import token_urlsafe

parser = argparse.ArgumentParser()
parser.add_argument("--demo", action="store_true", help="Run sweeps every 15 seconds")
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
values = (root / ".env.example").read_text().splitlines()
path = root / ".env"
if path.exists():
    raise SystemExit("Keeping existing .env. Edit its interval to change demo speed.")
with path.open("x", encoding="ascii") as out:
    for line in values:
        if line.endswith(("_PASSWORD=", "JWT_SECRET=")):
            line += token_urlsafe(32)
        if args.demo and line.startswith("ORDER_PROCESSING_INTERVAL_SECONDS="):
            line = "ORDER_PROCESSING_INTERVAL_SECONDS=15"
        print(line, file=out)
path.chmod(0o600)
print("Created .env. Keep it private. Demo users: alice, bob and admin.")
