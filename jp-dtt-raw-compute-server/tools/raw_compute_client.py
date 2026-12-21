from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import struct
import urllib.error
import urllib.request
import uuid


def request_json(
    url: str,
    *,
    token: str,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 60.0,
) -> dict:
    data = body
    request_headers = {"Connection": "close", "X-JP-DTT-Token": token, **(headers or {})}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        raise RuntimeError(f"HTTP {exc.code}: {raw.decode('utf-8', errors='replace')}") from exc
    return json.loads(raw.decode("utf-8"))


def pcm_silence(seconds: float = 1.0) -> bytes:
    sample_count = max(1, round(seconds * 16000))
    return struct.pack("<" + "h" * sample_count, *([0] * sample_count))


def pcm_from_file(path: Path | None) -> bytes:
    return path.read_bytes() if path else pcm_silence(1.0)


def identity(client_id: str, session_id: str | None, cue_id: str | None) -> tuple[str, str, str]:
    return client_id, session_id or uuid.uuid4().hex, cue_id or uuid.uuid4().hex


def base_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--url", default=os.getenv("JP_DTT_COMPUTE_URL", "http://127.0.0.1:5233"))
    parser.add_argument("--token", default=os.getenv("JP_DTT_COMPUTE_TOKEN"))
    parser.add_argument("--client-id", default="manual-test-client")
    parser.add_argument("--session-id")
    parser.add_argument("--cue-id")
    return parser
