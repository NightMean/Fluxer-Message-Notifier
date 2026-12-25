"""Timestamped log lines on stderr; the container runtime keeps and rotates them."""

import sys
from datetime import datetime, timezone


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"{stamp} {message}", file=sys.stderr, flush=True)
