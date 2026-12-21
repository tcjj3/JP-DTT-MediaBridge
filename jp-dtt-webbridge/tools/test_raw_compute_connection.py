from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from app.config import settings


def get(url: str, token: str | None, timeout: float) -> dict:
    headers = {"Connection": "close"}
    if token:
        headers["X-JP-DTT-Token"] = token
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}"
        ) from exc


def main() -> None:
    parser = argparse.ArgumentParser(description="VM -> host Raw Compute connectivity test")
    parser.add_argument("--url", default=settings.compute_url)
    parser.add_argument("--token", default=settings.compute_token)
    parser.add_argument("--timeout", type=float, default=3.0)
    args = parser.parse_args()
    base = args.url.rstrip("/")
    health = get(f"{base}/health", args.token, args.timeout)
    status = get(f"{base}/v1/status", args.token, args.timeout)
    print("[OK] health:", health)
    print("[OK] status service:", status.get("service"))
    print("[OK] ASR:", status.get("asr"))
    print("[OK] queues:", status.get("queues"))


if __name__ == "__main__":
    main()
