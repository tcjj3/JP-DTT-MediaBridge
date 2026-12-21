from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import socket
import threading
from types import SimpleNamespace

import app.config as config
from app.language.compute_bridge import (
    ComputeAuthenticationError,
    ComputeWhisperEngine,
    HttpComputeBridgeClient,
)
import run


def _read_request(conn: socket.socket) -> tuple[bytes, bytes]:
    data = bytearray()
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            break
        data.extend(chunk)
    header, _, rest = bytes(data).partition(b"\r\n\r\n")
    content_length = 0
    for line in header.decode("iso-8859-1").split("\r\n")[1:]:
        if line.lower().startswith("content-length:"):
            content_length = int(line.split(":", 1)[1].strip())
            break
    body = bytearray(rest)
    while len(body) < content_length:
        body.extend(conn.recv(content_length - len(body)))
    return header, bytes(body[:content_length])


def test_japanese_asr_metadata_no_longer_enters_latin1_http_headers():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    captured: dict[str, bytes] = {}

    def serve_once() -> None:
        conn, _ = listener.accept()
        try:
            header, body = _read_request(conn)
            captured["header"] = header
            captured["body"] = body
            payload = {
                "client_id": "client-a",
                "session_id": "session-a",
                "cue_id": "cue-a",
                "revision": 1,
                "stability": "final",
                "text": "テスト",
            }
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            response = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/json; charset=utf-8\r\n"
                f"Content-Length: {len(raw)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii") + raw
            conn.sendall(response)
        finally:
            conn.close()
            listener.close()

    thread = threading.Thread(target=serve_once, daemon=True)
    thread.start()
    settings = SimpleNamespace(
        compute_url=f"http://127.0.0.1:{port}",
        compute_token="ascii-test-token",
        compute_status_cache_seconds=0.1,
        compute_health_timeout=1.0,
    )
    client = HttpComputeBridgeClient(settings)
    initial_prompt = "日本のテレビニュースの音声。人名、地名を正確に。"
    hotwords = "東京、気象庁、厚生労働省"
    result = asyncio.run(
        client.submit(
            operation="asr",
            body={
                "client_id": "client-a",
                "session_id": "session-a",
                "cue_id": "cue-a",
                "revision": 1,
                "partial": False,
                "sample_rate": 16000,
                "channels": 1,
                "duration_ms": 100,
                "initial_prompt": initial_prompt,
                "hotwords": hotwords,
            },
            payload_bytes=b"\x00\x00" * 1600,
            priority=0,
            timeout_seconds=2.0,
        )
    )
    thread.join(timeout=2)

    assert result["text"] == "テスト"
    header_text = captured["header"].decode("ascii")
    assert "X-Initial-Prompt-B64:" in header_text
    assert "X-Hotwords-B64:" in header_text
    assert "X-Initial-Prompt:" not in header_text
    assert "X-Hotwords:" not in header_text
    headers = {}
    for line in header_text.split("\r\n")[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.lower()] = value.strip()
    assert base64.b64decode(headers["x-initial-prompt-b64"]).decode("utf-8") == initial_prompt
    assert base64.b64decode(headers["x-hotwords-b64"]).decode("utf-8") == hotwords


def test_webbridge_command_line_controls_listener_and_compute_destination():
    original = config.settings
    try:
        args = run.parse_args(
            [
                "--host",
                "0.0.0.0",
                "--port",
                "5320",
                "--compute-host",
                "192.168.50.1",
                "--compute-port",
                "6333",
            ]
        )
        updated = run.apply_runtime_overrides(args)
        assert updated.host == "0.0.0.0"
        assert updated.port == 5320
        assert updated.compute_url == "http://192.168.50.1:6333"
    finally:
        config.settings = original


def test_start_scripts_forward_command_line_arguments():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert "python run.py %*" in (root / "start.bat").read_text(encoding="utf-8")
    assert "python run.py @args" in (root / "start.ps1").read_text(encoding="utf-8")


def test_compute_token_must_be_configured_explicitly():
    import pytest
    for value in ("replace-with-a-long-random-token", "jp-dtt-local-raw-http-v1", "  "):
        with pytest.raises(ValueError, match="must be configured explicitly"):
            config.normalize_compute_token(value)
    assert config.normalize_compute_token(" custom-token ") == "custom-token"


def test_http_401_is_reported_as_reachable_auth_error_not_offline():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(2)
    port = listener.getsockname()[1]

    def serve() -> None:
        for _ in range(2):
            conn, _ = listener.accept()
            try:
                _read_request(conn)
                raw = json.dumps(
                    {"error": "invalid JP-DTT token", "code": "invalid_token"}
                ).encode("utf-8")
                response = (
                    "HTTP/1.1 401 Unauthorized\r\n"
                    "Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(raw)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii") + raw
                conn.sendall(response)
            finally:
                conn.close()
        listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    settings = SimpleNamespace(
        compute_url=f"http://127.0.0.1:{port}",
        compute_token="wrong-token",
        compute_status_cache_seconds=0.1,
        compute_health_timeout=1.0,
    )
    client = HttpComputeBridgeClient(settings)
    status = client.status()
    assert status["online"] is False
    assert status["reachable"] is True
    assert status["authenticated"] is False
    assert status["state"] == "authentication_error"
    assert "Token 不一致" in status["last_error"]

    try:
        asyncio.run(
            client.submit(
                operation="ping",
                body={},
                payload_bytes=None,
                priority=-100,
                timeout_seconds=1.0,
            )
        )
        raise AssertionError("authentication error was not raised")
    except ComputeAuthenticationError as exc:
        assert "Token 不一致" in str(exc)
    thread.join(timeout=2)


def test_frontend_has_stable_authentication_error_event():
    from pathlib import Path

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8"
    )
    assert 'message.type === "language.compute_auth_error"' in app_js
    assert "双端 JP-DTT Token 不一致" in app_js



def test_worker_and_webbridge_reject_the_legacy_public_token():
    package_root = Path(__file__).resolve().parents[2]
    worker_text = (package_root / "jp-dtt-raw-compute-server" / "worker.py").read_text(encoding="utf-8")
    assert "jp-dtt-local-raw-http-v1" in worker_text
    assert "LEGACY_COMPUTE_TOKEN_PLACEHOLDERS" in worker_text


def test_dependency_status_does_not_call_auth_failure_offline():
    class AuthFailureBridge:
        def status(self):
            return {
                "online": False,
                "reachable": True,
                "authenticated": False,
                "state": "authentication_error",
                "last_error": "宿主机已连通，但双端 JP-DTT Token 不一致。",
            }

    engine = ComputeWhisperEngine(
        SimpleNamespace(asr_compute_type="float16"), AuthFailureBridge()
    )
    available, reason = engine.dependency_status()
    assert available is False
    assert "Token 不一致" in reason
    assert "算力离线" not in reason
