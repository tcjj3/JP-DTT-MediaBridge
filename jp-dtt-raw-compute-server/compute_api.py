from __future__ import annotations

import base64
import binascii
from concurrent.futures import Future, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import queue
import threading
import time
from typing import Any


SERVER_VERSION = "0.1.4-raw-http-worker-transport-r7"
ASR_QUEUE_LIMIT = 64
TRANSLATION_QUEUE_LIMIT = 64


class ComputeApiError(RuntimeError):
    def __init__(self, status: str, message: str, code: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class StalePartialError(ComputeApiError):
    def __init__(self, message: str = "partial ASR revision was superseded") -> None:
        super().__init__("409 Conflict", message, "stale_partial")


@dataclass(order=True)
class QueuedJob:
    priority: int
    sequence: int
    operation: str = field(compare=False)
    client_id: str = field(compare=False)
    session_id: str = field(compare=False)
    cue_id: str = field(compare=False)
    revision: int = field(compare=False)
    stability: str = field(compare=False)
    payload: bytes | dict = field(compare=False)
    options: dict = field(compare=False)
    future: Future = field(compare=False)
    created_monotonic: float = field(default_factory=time.monotonic, compare=False)

    @property
    def cue_key(self) -> tuple[str, str, str]:
        return self.client_id, self.session_id, self.cue_id

    def identity(self) -> dict[str, Any]:
        return {
            "client_id": self.client_id,
            "session_id": self.session_id,
            "cue_id": self.cue_id,
            "revision": self.revision,
        }


class ComputeScheduler:
    """Keeps the original Worker backends resident and only changes dispatch transport."""

    def __init__(self, asr_backend: Any, translator_backend: Any, state: dict) -> None:
        self.asr_backend = asr_backend
        self.translator_backend = translator_backend
        self.state = state
        self.asr_queue: queue.PriorityQueue[QueuedJob] = queue.PriorityQueue(
            maxsize=ASR_QUEUE_LIMIT
        )
        self.translation_queue: queue.PriorityQueue[QueuedJob] = queue.PriorityQueue(
            maxsize=TRANSLATION_QUEUE_LIMIT
        )
        self.stop_event = threading.Event()
        self._sequence = 0
        self._sequence_lock = threading.Lock()
        self._revision_lock = threading.Lock()
        self._latest_revision: dict[tuple[str, str, str], int] = {}
        self._finalized: set[tuple[str, str, str]] = set()
        self._revision_seen: dict[tuple[str, str, str], float] = {}
        self._stats_lock = threading.Lock()
        self._stats = {
            "asr_completed": 0,
            "translation_completed": 0,
            "jobs_failed": 0,
            "stale_partials": 0,
            "queue_rejections": 0,
            "partial_capacity_drops": 0,
            "history_capacity_rejections": 0,
        }
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self._threads:
            return
        self._threads = [
            threading.Thread(target=self._asr_loop, name="jp-dtt-asr", daemon=True),
            threading.Thread(
                target=self._translation_loop,
                name="jp-dtt-translate",
                daemon=True,
            ),
        ]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _next_sequence(self) -> int:
        with self._sequence_lock:
            self._sequence += 1
            return self._sequence

    def _increment(self, name: str) -> None:
        with self._stats_lock:
            self._stats[name] = self._stats.get(name, 0) + 1

    def snapshot(self) -> dict:
        with self._stats_lock:
            stats = dict(self._stats)
        with self._revision_lock:
            tracked = len(self._latest_revision)
        return {
            **stats,
            "asr_queue": self.asr_queue.qsize(),
            "translation_queue": self.translation_queue.qsize(),
            "tracked_cue_revisions": tracked,
            "limits": {
                "asr": ASR_QUEUE_LIMIT,
                "translation": TRANSLATION_QUEUE_LIMIT,
            },
        }

    def _record_revision(self, job: QueuedJob) -> None:
        now = time.monotonic()
        with self._revision_lock:
            current = self._latest_revision.get(job.cue_key, -1)
            if job.revision >= current:
                self._latest_revision[job.cue_key] = job.revision
            if job.stability == "final":
                self._finalized.add(job.cue_key)
            self._revision_seen[job.cue_key] = now
            if len(self._revision_seen) > 10000:
                cutoff = now - 600.0
                for key, seen in list(self._revision_seen.items()):
                    if seen < cutoff:
                        self._revision_seen.pop(key, None)
                        self._latest_revision.pop(key, None)
                        self._finalized.discard(key)

    def _is_stale_partial(self, job: QueuedJob) -> bool:
        if job.stability != "partial":
            return False
        with self._revision_lock:
            return (
                job.cue_key in self._finalized
                or job.revision < self._latest_revision.get(job.cue_key, job.revision)
            )

    def submit_asr(
        self,
        *,
        metadata: dict,
        pcm: bytes,
        options: dict,
        priority: int,
        timeout_seconds: float,
    ) -> dict:
        future: Future = Future()
        job = QueuedJob(
            priority=priority,
            sequence=self._next_sequence(),
            operation="asr",
            client_id=metadata["client_id"],
            session_id=metadata["session_id"],
            cue_id=metadata["cue_id"],
            revision=int(metadata["revision"]),
            stability=metadata["stability"],
            payload=pcm,
            options=options,
            future=future,
        )
        self._record_revision(job)

        # Preserve room for sentence-final ASR even during rapid partial bursts.
        partial_soft_limit = ASR_QUEUE_LIMIT - max(2, ASR_QUEUE_LIMIT // 4)
        if priority > 0 and self.asr_queue.qsize() >= partial_soft_limit:
            self._increment("partial_capacity_drops")
            raise StalePartialError("partial ASR dropped to preserve final capacity")
        try:
            self.asr_queue.put_nowait(job)
        except queue.Full as exc:
            self._increment("queue_rejections")
            if priority > 0:
                self._increment("partial_capacity_drops")
                raise StalePartialError("partial ASR queue is full") from exc
            raise ComputeApiError(
                "503 Service Unavailable", "ASR queue is full", "queue_full"
            ) from exc

        try:
            return future.result(timeout=timeout_seconds)
        except FutureTimeout as exc:
            raise ComputeApiError(
                "504 Gateway Timeout", "ASR processing timed out", "compute_timeout"
            ) from exc

    def submit_translation(
        self,
        *,
        metadata: dict,
        request: dict,
        priority: int,
        timeout_seconds: float,
    ) -> dict:
        future: Future = Future()
        job = QueuedJob(
            priority=priority,
            sequence=self._next_sequence(),
            operation="translate",
            client_id=metadata["client_id"],
            session_id=metadata["session_id"],
            cue_id=metadata["cue_id"],
            revision=int(metadata["revision"]),
            stability="final",
            payload=request,
            options={},
            future=future,
        )

        history_soft_limit = TRANSLATION_QUEUE_LIMIT - max(
            4, TRANSLATION_QUEUE_LIMIT // 4
        )
        if priority >= 50 and self.translation_queue.qsize() >= history_soft_limit:
            self._increment("history_capacity_rejections")
            raise ComputeApiError(
                "503 Service Unavailable",
                "history translation queue reserved for realtime work",
                "queue_full",
            )
        try:
            self.translation_queue.put_nowait(job)
        except queue.Full as exc:
            self._increment("queue_rejections")
            raise ComputeApiError(
                "503 Service Unavailable", "translation queue is full", "queue_full"
            ) from exc

        try:
            return future.result(timeout=timeout_seconds)
        except FutureTimeout as exc:
            raise ComputeApiError(
                "504 Gateway Timeout",
                "translation processing timed out",
                "compute_timeout",
            ) from exc

    def _asr_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                job = self.asr_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                if self._is_stale_partial(job):
                    self._increment("stale_partials")
                    raise StalePartialError()

                started = time.monotonic()
                # Direct call into the original worker.py AsrBackend.
                result = self.asr_backend.transcribe(bytes(job.payload), job.options)
                elapsed_ms = round((time.monotonic() - started) * 1000)

                if self._is_stale_partial(job):
                    self._increment("stale_partials")
                    raise StalePartialError("partial ASR result was superseded")

                result = result or {}
                candidates = result.get("candidates") or []
                response = {
                    **job.identity(),
                    "stability": job.stability,
                    "text": str(result.get("text") or ""),
                    "language": str(result.get("source_language") or "unknown"),
                    "source_language": str(
                        result.get("source_language") or "unknown"
                    ),
                    "language_probability": float(
                        result.get("language_probability") or 0.0
                    ),
                    "language_candidates": candidates,
                    "candidates": candidates,
                    "language_mode": str(result.get("language_mode") or "single"),
                    "duration_ms": int(job.options.get("duration_ms") or 0),
                    "asr_ms": elapsed_ms,
                    "avg_logprob": result.get("avg_logprob"),
                    "no_speech_probability": result.get("no_speech_probability"),
                    "compression_ratio": result.get("compression_ratio"),
                }
                self._increment("asr_completed")
                self.state["jobs_completed"] = int(
                    self.state.get("jobs_completed", 0)
                ) + 1
                self.state["last_job"] = {
                    **job.identity(),
                    "operation": "asr",
                    "stability": job.stability,
                    "elapsed_ms": elapsed_ms,
                    "completed_at_unix": time.time(),
                }
                if not job.future.done():
                    job.future.set_result(response)
            except Exception as exc:
                if not isinstance(exc, StalePartialError):
                    self._increment("jobs_failed")
                    self.state["jobs_failed"] = int(
                        self.state.get("jobs_failed", 0)
                    ) + 1
                if not job.future.done():
                    job.future.set_exception(exc)
            finally:
                self.asr_queue.task_done()

    def _translation_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                job = self.translation_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                started = time.monotonic()
                request = dict(job.payload)
                # Direct call into the original worker.py TranslatorBackend.
                translation = self.translator_backend.translate(request)
                elapsed_ms = round((time.monotonic() - started) * 1000)
                if isinstance(translation, dict) and translation.get("latency_ms") is None:
                    translation["latency_ms"] = elapsed_ms
                response = {
                    **job.identity(),
                    "translation": translation,
                    "completed_at_unix": time.time(),
                }
                self._increment("translation_completed")
                self.state["jobs_completed"] = int(
                    self.state.get("jobs_completed", 0)
                ) + 1
                self.state["last_job"] = {
                    **job.identity(),
                    "operation": "translate",
                    "elapsed_ms": elapsed_ms,
                    "completed_at_unix": time.time(),
                }
                if not job.future.done():
                    job.future.set_result(response)
            except Exception as exc:
                self._increment("jobs_failed")
                self.state["jobs_failed"] = int(
                    self.state.get("jobs_failed", 0)
                ) + 1
                if not job.future.done():
                    job.future.set_exception(exc)
            finally:
                self.translation_queue.task_done()


class ComputeApi:
    def __init__(
        self,
        *,
        settings: Any,
        asr_backend: Any,
        translator_backend: Any,
        state: dict,
    ) -> None:
        self.settings = settings
        self.asr_backend = asr_backend
        self.translator_backend = translator_backend
        self.state = state
        self.started_at = time.time()
        self.scheduler = ComputeScheduler(asr_backend, translator_backend, state)
        self.scheduler.start()
        self.last_request: dict | None = None

    def stop(self) -> None:
        self.scheduler.stop()

    @staticmethod
    def _require_header(headers: dict[str, str], name: str) -> str:
        value = str(headers.get(name.lower()) or "").strip()
        if not value:
            raise ComputeApiError(
                "400 Bad Request", f"missing request header: {name}", "bad_request"
            )
        return value

    @staticmethod
    def _decode_utf8_header(
        headers: dict[str, str],
        name: str,
        *,
        max_chars: int,
    ) -> str | None:
        encoded = str(headers.get(f"{name.lower()}-b64") or "").strip()
        if encoded:
            try:
                raw = base64.b64decode(encoded, validate=True)
                value = raw.decode("utf-8")
            except (binascii.Error, UnicodeDecodeError) as exc:
                raise ComputeApiError(
                    "400 Bad Request",
                    f"invalid UTF-8 Base64 request header: {name}-B64",
                    "bad_request",
                ) from exc
        else:
            # Backward compatibility for older ASCII-only clients. HTTP header
            # values themselves are never treated as a Unicode transport.
            value = str(headers.get(name.lower()) or "")
        if not value:
            return None
        if len(value) > max_chars:
            raise ComputeApiError(
                "431 Request Header Fields Too Large",
                f"decoded {name} exceeds {max_chars} characters",
                "headers_too_large",
            )
        return value

    @staticmethod
    def _parse_revision(value: Any) -> int:
        try:
            revision = int(value)
        except (TypeError, ValueError) as exc:
            raise ComputeApiError(
                "400 Bad Request", "revision must be an integer", "bad_request"
            ) from exc
        if revision < 0:
            raise ComputeApiError(
                "400 Bad Request", "revision must be non-negative", "bad_request"
            )
        return revision

    def _header_metadata(self, headers: dict[str, str]) -> dict:
        stability = self._require_header(headers, "X-Stability").lower()
        if stability not in {"partial", "final"}:
            raise ComputeApiError(
                "400 Bad Request",
                "X-Stability must be partial or final",
                "bad_request",
            )
        return {
            "client_id": self._require_header(headers, "X-Client-Id")[:128],
            "session_id": self._require_header(headers, "X-Session-Id")[:128],
            "cue_id": self._require_header(headers, "X-Cue-Id")[:128],
            "revision": self._parse_revision(
                self._require_header(headers, "X-Revision")
            ),
            "stability": stability,
        }

    def _json_metadata(self, payload: dict) -> dict:
        result: dict[str, Any] = {}
        for name in ("client_id", "session_id", "cue_id"):
            value = str(payload.get(name) or "").strip()
            if not value:
                raise ComputeApiError(
                    "400 Bad Request", f"missing JSON field: {name}", "bad_request"
                )
            result[name] = value[:128]
        result["revision"] = self._parse_revision(payload.get("revision"))
        result["stability"] = str(payload.get("stability") or "final")
        return result

    @staticmethod
    def _parse_json(body: bytes) -> dict:
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception as exc:
            raise ComputeApiError(
                "400 Bad Request", "invalid JSON body", "bad_request"
            ) from exc
        if not isinstance(payload, dict):
            raise ComputeApiError(
                "400 Bad Request", "JSON body must be an object", "bad_request"
            )
        return payload

    def handle(
        self,
        *,
        method: str,
        path: str,
        headers: dict[str, str],
        body: bytes,
        remote_ip: str,
    ) -> dict:
        if method == "GET" and path == "/health":
            return self.health_payload()
        if method == "GET" and path == "/v1/status":
            return self.status_payload()
        if method == "POST" and path == "/v1/asr":
            return self._handle_asr(headers, body, remote_ip)
        if method == "POST" and path == "/v1/translate":
            return self._handle_translate(headers, body, remote_ip)
        if method == "POST" and path == "/v1/asr-translate":
            return self._handle_asr_translate(headers, body, remote_ip)
        raise ComputeApiError("404 Not Found", "endpoint not found", "not_found")

    def _handle_asr(
        self, headers: dict[str, str], body: bytes, remote_ip: str
    ) -> dict:
        content_type = headers.get("content-type", "").split(";", 1)[0].lower()
        if content_type != "application/octet-stream":
            raise ComputeApiError(
                "415 Unsupported Media Type",
                "ASR body must be application/octet-stream",
                "unsupported_media_type",
            )
        metadata = self._header_metadata(headers)
        if self._require_header(headers, "X-Audio-Format").lower() != "s16le":
            raise ComputeApiError(
                "400 Bad Request", "only s16le audio is supported", "bad_request"
            )
        try:
            sample_rate = int(self._require_header(headers, "X-Sample-Rate"))
            channels = int(self._require_header(headers, "X-Channels"))
        except ValueError as exc:
            raise ComputeApiError(
                "400 Bad Request",
                "sample rate and channels must be integers",
                "bad_request",
            ) from exc
        if sample_rate != 16000 or channels != 1:
            raise ComputeApiError(
                "400 Bad Request",
                "audio must be 16000 Hz mono s16le",
                "bad_request",
            )
        if len(body) % 2:
            raise ComputeApiError(
                "400 Bad Request", "s16le PCM body length must be even", "bad_request"
            )
        try:
            duration_ms = int(
                headers.get("x-duration-ms")
                or round(len(body) / 2 / sample_rate * 1000)
            )
        except ValueError as exc:
            raise ComputeApiError(
                "400 Bad Request", "X-Duration-Ms must be an integer", "bad_request"
            ) from exc
        options = {
            "partial": metadata["stability"] == "partial",
            "rolling_language": headers.get("x-rolling-language") or None,
            "forced_language": headers.get("x-forced-language") or None,
            "second_pass": headers.get("x-second-pass", "false").lower()
            in {"1", "true", "yes", "on"},
            "duration_ms": max(0, duration_ms),
            "initial_prompt": self._decode_utf8_header(
                headers, "X-Initial-Prompt", max_chars=4096
            ),
            "hotwords": self._decode_utf8_header(
                headers, "X-Hotwords", max_chars=8192
            ),
        }
        priority = 0 if metadata["stability"] == "final" else 10
        timeout = 50.0 if metadata["stability"] == "final" else 8.0
        self.last_request = {
            **metadata,
            "operation": "asr",
            "remote_ip": remote_ip,
            "pcm_bytes": len(body),
            "at_unix": time.time(),
        }
        return self.scheduler.submit_asr(
            metadata=metadata,
            pcm=body,
            options=options,
            priority=priority,
            timeout_seconds=timeout,
        )

    def _handle_translate(
        self, headers: dict[str, str], body: bytes, remote_ip: str
    ) -> dict:
        content_type = headers.get("content-type", "").split(";", 1)[0].lower()
        if content_type != "application/json":
            raise ComputeApiError(
                "415 Unsupported Media Type",
                "translation body must be application/json",
                "unsupported_media_type",
            )
        payload = self._parse_json(body)
        metadata = self._json_metadata(payload)
        text = str(payload.get("text") or "").strip()
        if not text:
            raise ComputeApiError(
                "400 Bad Request", "text must not be empty", "bad_request"
            )
        if len(text) > 8000:
            raise ComputeApiError(
                "413 Payload Too Large", "translation text is too long", "body_too_large"
            )
        try:
            priority_value = int(payload.get("priority", 20))
        except (TypeError, ValueError) as exc:
            raise ComputeApiError(
                "400 Bad Request", "priority must be an integer", "bad_request"
            ) from exc
        priority = 50 if priority_value >= 50 else 20
        self.last_request = {
            **metadata,
            "operation": "translate",
            "remote_ip": remote_ip,
            "text_sha256_12": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
            "at_unix": time.time(),
        }
        return self.scheduler.submit_translation(
            metadata=metadata,
            request=payload,
            priority=priority,
            timeout_seconds=130.0,
        )

    def _handle_asr_translate(
        self, headers: dict[str, str], body: bytes, remote_ip: str
    ) -> dict:
        asr = self._handle_asr(headers, body, remote_ip)
        response = dict(asr)
        if asr.get("stability") != "final" or not str(asr.get("text") or "").strip():
            response["translation"] = None
            return response
        request = {
            "client_id": asr["client_id"],
            "session_id": asr["session_id"],
            "cue_id": asr["cue_id"],
            "revision": asr["revision"],
            "source_language": asr.get("language") or "unknown",
            "target_language": headers.get("x-target-language") or "zh-Hans",
            "language_mode": asr.get("language_mode") or "single",
            "text": asr["text"],
            "previous_text": self._decode_utf8_header(
                headers, "X-Previous-Text", max_chars=8000
            ),
            "previous_original_text": self._decode_utf8_header(
                headers, "X-Previous-Text", max_chars=8000
            ),
            "programme_title": self._decode_utf8_header(
                headers, "X-Programme-Title", max_chars=512
            ),
            "station_name": self._decode_utf8_header(
                headers, "X-Station-Name", max_chars=512
            ),
            "priority": 20,
        }
        translated = self.scheduler.submit_translation(
            metadata=self._json_metadata(request),
            request=request,
            priority=20,
            timeout_seconds=130.0,
        )
        response["translation"] = translated.get("translation")
        return response

    def health_payload(self) -> dict:
        return {
            "status": "ok",
            "service": "JP-DTT GPU Worker Raw HTTP",
            "version": SERVER_VERSION,
            "uptime_seconds": round(time.time() - self.started_at, 1),
        }

    def status_payload(self) -> dict:
        process = getattr(self.translator_backend, "process", None)
        translator_loaded = bool(
            getattr(self.translator_backend, "model", None) is not None
            or (
                getattr(self.translator_backend, "backend", "") == "cli_persistent"
                and process is not None
                and process.poll() is None
            )
        )
        model_path = getattr(self.settings, "llama_model", None)
        return {
            **self.health_payload(),
            "worker_status": self.state.get("status", "unknown"),
            "asr": {
                "model": getattr(self.settings, "asr_model", None),
                "device": getattr(self.settings, "asr_device", None),
                "compute_type": getattr(self.settings, "asr_compute_type", None),
                "loaded": getattr(self.asr_backend, "model", None) is not None,
                "error": getattr(self.asr_backend, "error", None),
            },
            "translation": {
                "backend": getattr(self.translator_backend, "backend", "none"),
                "loaded": translator_loaded,
                "error": getattr(self.translator_backend, "load_error", None),
                "model_file": (
                    str(model_path).replace("\\", "/").rsplit("/", 1)[-1]
                    if model_path else None
                ),
                "context": getattr(self.settings, "llama_context", None),
                "max_tokens": getattr(self.settings, "llama_max_tokens", None),
                "persistent_cli": getattr(
                    self.settings, "llama_persistent_cli", None
                ),
            },
            "queues": self.scheduler.snapshot(),
            "last_request": self.last_request,
            "jobs_completed": self.state.get("jobs_completed", 0),
            "jobs_failed": self.state.get("jobs_failed", 0),
            "storage": {
                "pcm_written_to_disk": False,
                "jobs_written_to_disk": False,
                "results_written_to_disk": False,
                "heartbeat_written_to_disk": False,
            },
        }
