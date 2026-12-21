from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import base64
from types import SimpleNamespace
import json
import sys
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compute_api import ComputeApi, ComputeScheduler, StalePartialError
from raw_http_server import RawHttpServer


class FakeAsr:
    def __init__(self):
        self.model = object()
        self.error = None
        self.calls = []
        self.options = []
        self.block_event = threading.Event()
        self.started_event = threading.Event()

    def transcribe(self, pcm: bytes, body: dict):
        marker = pcm.decode("ascii", errors="ignore")
        self.calls.append(marker)
        self.options.append(dict(body))
        if marker == "block":
            self.started_event.set()
            self.block_event.wait(timeout=3)
        return {
            "text": marker or "ok",
            "source_language": "ja",
            "language_probability": 0.99,
            "candidates": [{"code": "ja", "probability": 0.99}],
            "language_mode": "single",
            "avg_logprob": -0.1,
            "no_speech_probability": 0.01,
            "compression_ratio": 1.0,
        }


class FakeTranslator:
    backend = "cli_persistent"
    model = object()
    load_error = None
    process = None

    def __init__(self):
        self.calls = []
        self.block_event = threading.Event()
        self.started_event = threading.Event()
        self.block = False

    def translate(self, request: dict):
        self.calls.append(dict(request))
        if self.block:
            self.started_event.set()
            self.block_event.wait(timeout=3)
        return {
            "text": "中:" + request["text"],
            "backend": "host_llama_cli_persistent_marker_framed",
            "route": [request.get("source_language", "ja"), "zh-Hans"],
            "latency_ms": 1,
        }


def metadata(cue: str, revision: int = 1, stability: str = "final", client: str = "c1"):
    return {
        "client_id": client,
        "session_id": "s1",
        "cue_id": cue,
        "revision": revision,
        "stability": stability,
    }


def settings(port=0):
    return SimpleNamespace(
        compute_bind_host="127.0.0.1",
        compute_port=port,
        compute_token="secret-token",
        allowed_clients=("127.0.0.1",),
        asr_model="large-v3-turbo",
        asr_device="cuda",
        asr_compute_type="float16",
        llama_model=r"D:\models\Qwen3-14B-Q4_K_M.gguf",
        llama_context=8192,
        llama_max_tokens=128,
        llama_persistent_cli=True,
    )


def test_asr_and_translation_call_existing_backend_methods_directly():
    asr = FakeAsr()
    translator = FakeTranslator()
    state = {"status": "ready", "jobs_completed": 0, "jobs_failed": 0}
    scheduler = ComputeScheduler(asr, translator, state)
    scheduler.start()
    try:
        asr_result = scheduler.submit_asr(
            metadata=metadata("cue-a"), pcm=b"audio", options={"duration_ms": 123},
            priority=0, timeout_seconds=2,
        )
        tr_result = scheduler.submit_translation(
            metadata=metadata("cue-a"),
            request={"text": "原文", "source_language": "ja"},
            priority=20, timeout_seconds=2,
        )
    finally:
        scheduler.stop()
    assert asr.calls == ["audio"]
    assert asr_result["cue_id"] == "cue-a"
    assert asr_result["duration_ms"] == 123
    assert tr_result["translation"]["backend"] == "host_llama_cli_persistent_marker_framed"
    assert translator.calls[0]["text"] == "原文"


def test_new_revision_cancels_queued_old_partial():
    asr = FakeAsr()
    scheduler = ComputeScheduler(asr, FakeTranslator(), {"jobs_completed": 0, "jobs_failed": 0})
    scheduler.start()
    with ThreadPoolExecutor(max_workers=3) as pool:
        blocker = pool.submit(
            scheduler.submit_asr, metadata=metadata("blocker"), pcm=b"block",
            options={"duration_ms": 1}, priority=0, timeout_seconds=4,
        )
        assert asr.started_event.wait(1)
        old = pool.submit(
            scheduler.submit_asr,
            metadata=metadata("same", 1, "partial"), pcm=b"old",
            options={"duration_ms": 1}, priority=10, timeout_seconds=4,
        )
        time.sleep(0.05)
        new = pool.submit(
            scheduler.submit_asr,
            metadata=metadata("same", 2, "partial"), pcm=b"new",
            options={"duration_ms": 1}, priority=10, timeout_seconds=4,
        )
        time.sleep(0.05)
        asr.block_event.set()
        blocker.result(timeout=2)
        try:
            old.result(timeout=2)
            raise AssertionError("old partial was not cancelled")
        except StalePartialError:
            pass
        assert new.result(timeout=2)["text"] == "new"
    scheduler.stop()


def test_final_asr_priority_and_translation_independence():
    asr = FakeAsr()
    translator = FakeTranslator()
    translator.block = True
    scheduler = ComputeScheduler(asr, translator, {"jobs_completed": 0, "jobs_failed": 0})
    scheduler.start()
    with ThreadPoolExecutor(max_workers=4) as pool:
        slow_translation = pool.submit(
            scheduler.submit_translation,
            metadata=metadata("tr"), request={"text": "slow", "source_language": "ja"},
            priority=20, timeout_seconds=4,
        )
        assert translator.started_event.wait(1)
        started = time.monotonic()
        final = scheduler.submit_asr(
            metadata=metadata("final"), pcm=b"final", options={"duration_ms": 1},
            priority=0, timeout_seconds=2,
        )
        assert time.monotonic() - started < 1.0
        assert final["text"] == "final"
        translator.block_event.set()
        slow_translation.result(timeout=2)
    scheduler.stop()


def _request(url: str, token: str, *, method="GET", body=None, headers=None):
    req = urllib.request.Request(
        url, data=body, method=method,
        headers={"X-JP-DTT-Token": token, "Connection": "close", **(headers or {})},
    )
    with urllib.request.urlopen(req, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


def test_raw_socket_http_binary_request_and_security():
    asr = FakeAsr()
    translator = FakeTranslator()
    api = ComputeApi(settings=settings(), asr_backend=asr, translator_backend=translator,
                     state={"status": "ready", "jobs_completed": 0, "jobs_failed": 0})
    server = RawHttpServer(settings=settings(), api=api)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    deadline = time.time() + 2
    while server.bound_port == 0 and time.time() < deadline:
        time.sleep(0.01)
    base = f"http://127.0.0.1:{server.bound_port}"
    try:
        health = _request(base + "/health", "secret-token")
        assert health["status"] == "ok"
        try:
            _request(base + "/health", "wrong")
            raise AssertionError("invalid token was accepted")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
        pcm = b"pcm0"
        result = _request(
            base + "/v1/asr", "secret-token", method="POST", body=pcm,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Client-Id": "client-a", "X-Session-Id": "session-a",
                "X-Cue-Id": "cue-a", "X-Revision": "4", "X-Stability": "final",
                "X-Audio-Format": "s16le", "X-Sample-Rate": "16000", "X-Channels": "1",
            },
        )
        assert result["client_id"] == "client-a"
        assert result["cue_id"] == "cue-a"
        assert result["revision"] == 4
        assert asr.calls[-1] == "pcm0"
    finally:
        server.stop()
        api.stop()
        thread.join(timeout=2)


def test_unicode_asr_prompt_and_hotwords_use_utf8_base64_headers():
    asr = FakeAsr()
    translator = FakeTranslator()
    api = ComputeApi(
        settings=settings(),
        asr_backend=asr,
        translator_backend=translator,
        state={"status": "ready", "jobs_completed": 0, "jobs_failed": 0},
    )
    server = RawHttpServer(settings=settings(), api=api)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    deadline = time.time() + 2
    while server.bound_port == 0 and time.time() < deadline:
        time.sleep(0.01)
    base = f"http://127.0.0.1:{server.bound_port}"
    initial_prompt = "日本のテレビニュースの音声。人名と地名を正確に。"
    hotwords = "東京、気象庁、厚生労働省"
    try:
        result = _request(
            base + "/v1/asr",
            "secret-token",
            method="POST",
            body=b"pcm0",
            headers={
                "Content-Type": "application/octet-stream",
                "X-Client-Id": "client-a",
                "X-Session-Id": "session-a",
                "X-Cue-Id": "cue-unicode",
                "X-Revision": "1",
                "X-Stability": "final",
                "X-Audio-Format": "s16le",
                "X-Sample-Rate": "16000",
                "X-Channels": "1",
                "X-Initial-Prompt-B64": base64.b64encode(
                    initial_prompt.encode("utf-8")
                ).decode("ascii"),
                "X-Hotwords-B64": base64.b64encode(
                    hotwords.encode("utf-8")
                ).decode("ascii"),
            },
        )
        assert result["cue_id"] == "cue-unicode"
        assert asr.options[-1]["initial_prompt"] == initial_prompt
        assert asr.options[-1]["hotwords"] == hotwords
    finally:
        server.stop()
        api.stop()
        thread.join(timeout=2)


def test_worker_command_line_overrides_bind_host_and_port():
    import worker

    original = worker.SETTINGS
    try:
        args = worker.parse_args(
            [
                "--bind-host",
                "10.20.30.40",
                "--port",
                "6123",
                "--token",
                "test-token",
                "--allowed-clients",
                "127.0.0.1,10.20.30.50",
            ]
        )
        updated = worker.apply_runtime_overrides(args)
        assert updated.compute_bind_host == "10.20.30.40"
        assert updated.compute_port == 6123
        assert updated.compute_token == "test-token"
        assert updated.allowed_clients == ("127.0.0.1", "10.20.30.50")
    finally:
        worker.SETTINGS = original



def test_worker_compute_token_must_be_configured_explicitly():
    import worker
    import pytest

    for value in ("replace-with-a-long-random-token", "jp-dtt-local-raw-http-v1", ""):
        with pytest.raises(ValueError, match="must be configured explicitly"):
            worker.normalize_compute_token(value)
    assert worker.normalize_compute_token(" custom-token ") == "custom-token"


def test_worker_allow_any_client_runtime_override():
    import worker

    original = worker.SETTINGS
    try:
        args = worker.parse_args(["--bind-host", "0.0.0.0", "--allow-any-client"])
        updated = worker.apply_runtime_overrides(args)
        assert updated.compute_bind_host == "0.0.0.0"
        assert updated.allowed_clients == ("*",)
    finally:
        worker.SETTINGS = original


def test_raw_http_allow_any_still_requires_token():
    from types import SimpleNamespace
    from raw_http_server import RawHttpServer

    settings = SimpleNamespace(
        compute_bind_host="0.0.0.0",
        compute_port=5233,
        compute_token="secret-token",
        allowed_clients=("*",),
    )
    server = RawHttpServer(settings=settings, api=object())
    assert server._source_allowed("203.0.113.77") is True
    try:
        server._authorize("203.0.113.77", {"x-jp-dtt-token": "wrong"})
        raise AssertionError("wrong token was accepted")
    except Exception as exc:
        assert getattr(exc, "code", None) == "invalid_token"
    server._authorize("203.0.113.77", {"x-jp-dtt-token": "secret-token"})


def test_raw_http_allowed_clients_accepts_cidr():
    from types import SimpleNamespace
    from raw_http_server import RawHttpServer

    settings = SimpleNamespace(
        compute_bind_host="0.0.0.0",
        compute_port=5233,
        compute_token="secret-token",
        allowed_clients=("10.0.0.0/8", "192.168.0.0/16"),
    )
    server = RawHttpServer(settings=settings, api=object())
    assert server._source_allowed("10.72.75.1") is True
    assert server._source_allowed("192.168.19.128") is True
    assert server._source_allowed("172.16.0.1") is False


def test_worker_llama_server_route_runtime_overrides():
    import worker

    original = worker.SETTINGS
    try:
        args = worker.parse_args([
            "--llama-server-bind-host", "0.0.0.0",
            "--llama-server-connect-host", "198.51.100.44",
        ])
        updated = worker.apply_runtime_overrides(args)
        assert updated.llama_server_bind_host == "0.0.0.0"
        assert updated.llama_server_connect_host == "198.51.100.44"
    finally:
        worker.SETTINGS = original


def test_worker_llama_server_base_url_runtime_override():
    import worker

    original = worker.SETTINGS
    try:
        args = worker.parse_args([
            "--llama-server-base-url", "http://gateway.example:9931/",
        ])
        updated = worker.apply_runtime_overrides(args)
        assert updated.llama_server_base_url == "http://gateway.example:9931"
    finally:
        worker.SETTINGS = original
