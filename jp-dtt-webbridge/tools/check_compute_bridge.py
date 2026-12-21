from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings
from app.language.compute_bridge import build_compute_bridge


async def main() -> None:
    bridge = build_compute_bridge(settings)
    if bridge is None:
        raise SystemExit("Compute transport is disabled")
    print(json.dumps(bridge.status(), ensure_ascii=False, indent=2))
    result = await bridge.submit(
        operation="ping",
        body={},
        payload_bytes=None,
        priority=-100,
        timeout_seconds=5.0,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
