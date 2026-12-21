from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Protocol

from app.config import Settings
from app.language.models import (
    AsrResult,
    LanguageCandidate,
    TranslationRequest,
    TranslationResult,
)
from app.language.vad import SpeechUtterance


class ComputeBridgeError(RuntimeError):
    pass


class ComputeTransportUnavailable(ComputeBridgeError):
    pass


class ComputeJobError(ComputeBridgeError):
    pass


class ComputeAuthenticationError(ComputeJobError):
    """The HTTP server is reachable but rejected the configured token."""


class ComputeAccessDeniedError(ComputeJobError):
    """The HTTP server is reachable but rejected the source IP."""


class ComputeStaleResult(ComputeJobError):
    """The server rejected an obsolete partial ASR revision."""


class ComputeBridge(Protocol):
    def status(self) -> dict: ...

    async def submit(
        self,
        *,
        operation: str,
        body: dict,
        payload_bytes: bytes | None,
        priority: int,
        timeout_seconds: float,
    ) -> dict: ...


class HttpComputeBridgeClient:
    """In-memory HTTP client for the host JP-DTT Raw Compute Server."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.compute_url.rstrip("/")
        self._status_lock = threading.Lock()
        self._status_cache: dict | None = None
        self._status_cache_monotonic = 0.0
        self._last_error: str | None = None
        self._last_success_monotonic: float | None = None
        self.token_fingerprint = hashlib.sha256(
            str(settings.compute_token).encode("ascii")
        ).hexdigest()[:12]

    @staticmethod
    def _json_body(payload: dict) -> bytes:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )

    @staticmethod
    def _ascii_header_value(name: str, value: object) -> str:
        text = str(value)
        try:
            text.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ComputeJobError(
                f"{name} must contain ASCII characters; Unicode metadata must use "
                "the UTF-8 Base64 header path"
            ) from exc
        if "\r" in text or "\n" in text:
            raise ComputeJobError(f"{name} contains an invalid newline")
        return text

    @staticmethod
    def _put_utf8_header(
        headers: dict[str, str],
        name: str,
        value: object | None,
    ) -> None:
        if value is None:
            return
        text = str(value)
        if not text:
            return
        # Python's http.client encodes header values as latin-1. ASR prompts and
        # hotwords are normally Japanese, so carrying them directly in headers
        # raises UnicodeEncodeError before the request leaves the VM. Keep the
        # PCM body binary and carry only this metadata as UTF-8 Base64 ASCII.
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        headers[f"{name}-B64"] = encoded

    def _request_sync(
        self,
        *,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout_seconds: float,
    ) -> dict:
        request_headers = {
            "Connection": "close",
            "X-JP-DTT-Token": self._ascii_header_value(
                "X-JP-DTT-Token", self.settings.compute_token
            ),
            **(headers or {}),
        }
        request_headers = {
            name: self._ascii_header_value(name, value)
            for name, value in request_headers.items()
        }
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            headers=request_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw.decode("utf-8"))
                message = str(payload.get("error") or exc.reason)
                code = str(payload.get("code") or "")
            except Exception:
                message = str(exc.reason)
                code = ""
            if exc.code == 409 and code in {"stale_partial", "superseded_partial"}:
                raise ComputeStaleResult(message) from exc
            if exc.code == 401 and code == "invalid_token":
                raise ComputeAuthenticationError(
                    "宿主机 Raw Compute Server 已连通，但双端 JP-DTT Token 不一致。"
                    f"客户端 Token 指纹={self.token_fingerprint}；请让 Worker --token 与 "
                    "WebBridge --compute-token 使用完全相同的 ASCII 值后重启两端。"
                ) from exc
            if exc.code == 403 and code == "source_not_allowed":
                raise ComputeAccessDeniedError(
                    "宿主机 Raw Compute Server 已连通，但当前 VM 来源 IP 不在 "
                    "JP_DTT_ALLOWED_CLIENTS/--allowed-clients 白名单中。"
                ) from exc
            if exc.code == 503 and code == "queue_full":
                raise ComputeJobError(
                    f"Raw Compute Server queue full: {message}"
                ) from exc
            if exc.code in {408, 502, 503, 504}:
                raise ComputeTransportUnavailable(
                    f"Raw Compute Server HTTP {exc.code}: {message}"
                ) from exc
            raise ComputeJobError(
                f"Raw Compute Server HTTP {exc.code}: {message}"
                + (f" ({code})" if code else "")
            ) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            raise ComputeTransportUnavailable(
                f"Raw Compute Server unavailable: {type(exc).__name__}: {exc}"
            ) from exc

        if not 200 <= status < 300:
            raise ComputeTransportUnavailable(f"Raw Compute Server HTTP {status}")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ComputeJobError("Raw Compute Server returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise ComputeJobError("Raw Compute Server returned a non-object JSON body")
        self._last_error = None
        self._last_success_monotonic = time.monotonic()
        return payload

    def _status_sync(self, force: bool = False) -> dict:
        now = time.monotonic()
        with self._status_lock:
            if (
                not force
                and self._status_cache is not None
                and now - self._status_cache_monotonic
                < self.settings.compute_status_cache_seconds
            ):
                return dict(self._status_cache)

        try:
            payload = self._request_sync(
                method="GET",
                path="/v1/status",
                timeout_seconds=self.settings.compute_health_timeout,
            )
            status = {
                "enabled": True,
                "transport": "http",
                "url": self.base_url,
                "online": True,
                "reachable": True,
                "authenticated": True,
                "state": "online",
                "server": payload,
                "last_error": None,
            }
        except ComputeAuthenticationError as exc:
            self._last_error = str(exc)
            status = {
                "enabled": True,
                "transport": "http",
                "url": self.base_url,
                "online": False,
                "reachable": True,
                "authenticated": False,
                "state": "authentication_error",
                "server": None,
                "last_error": self._last_error,
                "token_fingerprint": self.token_fingerprint,
            }
        except ComputeAccessDeniedError as exc:
            self._last_error = str(exc)
            status = {
                "enabled": True,
                "transport": "http",
                "url": self.base_url,
                "online": False,
                "reachable": True,
                "authenticated": False,
                "state": "source_not_allowed",
                "server": None,
                "last_error": self._last_error,
            }
        except ComputeTransportUnavailable as exc:
            self._last_error = str(exc)
            status = {
                "enabled": True,
                "transport": "http",
                "url": self.base_url,
                "online": False,
                "reachable": False,
                "authenticated": None,
                "state": "offline",
                "server": None,
                "last_error": self._last_error,
            }
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            status = {
                "enabled": True,
                "transport": "http",
                "url": self.base_url,
                "online": False,
                "reachable": True,
                "authenticated": None,
                "state": "server_error",
                "server": None,
                "last_error": self._last_error,
            }

        with self._status_lock:
            self._status_cache = status
            self._status_cache_monotonic = now
        return dict(status)

    def status(self) -> dict:
        return self._status_sync()

    @staticmethod
    def _require_identity(body: dict) -> tuple[str, str, str, int]:
        client_id = str(body.get("client_id") or "").strip()
        session_id = str(body.get("session_id") or "").strip()
        cue_id = str(body.get("cue_id") or "").strip()
        revision = int(body.get("revision", 0))
        if not client_id or not session_id or not cue_id:
            raise ComputeJobError(
                "compute request is missing client_id/session_id/cue_id"
            )
        return client_id, session_id, cue_id, revision

    @staticmethod
    def _verify_identity(
        response: dict,
        identity: tuple[str, str, str, int],
    ) -> None:
        expected_client, expected_session, expected_cue, expected_revision = identity
        actual = (
            str(response.get("client_id") or ""),
            str(response.get("session_id") or ""),
            str(response.get("cue_id") or ""),
            int(response.get("revision", -1)),
        )
        expected = (
            expected_client,
            expected_session,
            expected_cue,
            expected_revision,
        )
        if actual != expected:
            raise ComputeJobError(
                f"compute response identity mismatch: expected={expected!r} actual={actual!r}"
            )

    def _submit_sync(
        self,
        *,
        operation: str,
        body: dict,
        payload_bytes: bytes | None,
        priority: int,
        timeout_seconds: float,
    ) -> dict:
        if operation == "ping":
            return self._request_sync(
                method="GET",
                path="/health",
                timeout_seconds=timeout_seconds,
            )

        identity = self._require_identity(body)
        client_id, session_id, cue_id, revision = identity

        if operation == "asr":
            stability = "partial" if body.get("partial") else "final"
            headers = {
                "Content-Type": "application/octet-stream",
                "X-Client-Id": self._ascii_header_value("X-Client-Id", client_id),
                "X-Session-Id": self._ascii_header_value(
                    "X-Session-Id", session_id
                ),
                "X-Cue-Id": self._ascii_header_value("X-Cue-Id", cue_id),
                "X-Revision": str(revision),
                "X-Stability": stability,
                "X-Audio-Format": "s16le",
                "X-Sample-Rate": str(body.get("sample_rate") or 16000),
                "X-Channels": str(body.get("channels") or 1),
                "X-Duration-Ms": str(body.get("duration_ms") or 0),
                "X-Second-Pass": "true" if body.get("second_pass") else "false",
            }
            for header_name, body_key in (
                ("X-Rolling-Language", "rolling_language"),
                ("X-Forced-Language", "forced_language"),
            ):
                value = body.get(body_key)
                if value:
                    headers[header_name] = self._ascii_header_value(
                        header_name, value
                    )
            self._put_utf8_header(
                headers, "X-Initial-Prompt", body.get("initial_prompt")
            )
            self._put_utf8_header(headers, "X-Hotwords", body.get("hotwords"))
            response = self._request_sync(
                method="POST",
                path="/v1/asr",
                headers=headers,
                body=payload_bytes or b"",
                timeout_seconds=timeout_seconds,
            )
        elif operation == "translate":
            request_payload = dict(body.get("request") or {})
            request_payload.update(
                {
                    "client_id": client_id,
                    "session_id": session_id,
                    "cue_id": cue_id,
                    "revision": revision,
                    "priority": priority,
                }
            )
            response = self._request_sync(
                method="POST",
                path="/v1/translate",
                headers={"Content-Type": "application/json"},
                body=self._json_body(request_payload),
                timeout_seconds=timeout_seconds,
            )
        else:
            raise ComputeJobError(f"unsupported compute operation: {operation}")

        self._verify_identity(response, identity)
        return response

    async def submit(
        self,
        *,
        operation: str,
        body: dict,
        payload_bytes: bytes | None,
        priority: int,
        timeout_seconds: float,
    ) -> dict:
        try:
            result = await asyncio.to_thread(
                self._submit_sync,
                operation=operation,
                body=body,
                payload_bytes=payload_bytes,
                priority=priority,
                timeout_seconds=timeout_seconds,
            )
            with self._status_lock:
                self._status_cache = None
            return result
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            with self._status_lock:
                self._status_cache = None
            raise


# Compatibility alias for the first v0.1.4 development build.
RawHttpComputeBridge = HttpComputeBridgeClient


class SharedFolderComputeBridge:
    """Legacy VMware Shared Folders queue retained as an optional fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = Path(settings.compute_bridge_root)
        self.poll_seconds = max(0.01, settings.compute_bridge_poll_ms / 1000.0)
        self.init_error: str | None = None
        self._heartbeat_lock = threading.Lock()
        self._heartbeat_marker: object | None = None
        self._heartbeat_observed_monotonic: float | None = None
        try:
            self._ensure_dirs()
        except Exception as exc:
            self.init_error = f"{type(exc).__name__}: {exc}"

    def _ensure_dirs(self) -> None:
        for name in (
            "inbox",
            "working",
            "outbox",
            "payloads",
            "cancelled",
            "failed",
            "heartbeat",
            "logs",
        ):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def status(self) -> dict:
        heartbeat_path = self.root / "heartbeat" / "host.json"
        payload: dict = {}
        error = None
        try:
            payload = json.loads(heartbeat_path.read_text(encoding="utf-8"))
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"

        now_monotonic = time.monotonic()
        updated_at = payload.get("updated_at_unix")
        marker: object | None = None
        if isinstance(updated_at, (int, float, str)):
            marker = updated_at
        elif payload:
            marker = json.dumps(payload, sort_keys=True, ensure_ascii=False)

        with self._heartbeat_lock:
            if marker is not None and marker != self._heartbeat_marker:
                self._heartbeat_marker = marker
                self._heartbeat_observed_monotonic = now_monotonic
            observed = self._heartbeat_observed_monotonic

        age = None if observed is None else max(0.0, now_monotonic - observed)
        online = (
            age is not None
            and age <= self.settings.compute_bridge_heartbeat_timeout
        )
        wall_clock_skew = None
        if isinstance(updated_at, (int, float)):
            wall_clock_skew = time.time() - float(updated_at)
        return {
            "enabled": self.settings.compute_bridge_enabled,
            "transport": "shared_folder",
            "root": str(self.root),
            "online": online,
            "init_error": self.init_error,
            "heartbeat_age_seconds": None if age is None else round(age, 2),
            "heartbeat_clock_skew_seconds": (
                None if wall_clock_skew is None else round(wall_clock_skew, 2)
            ),
            "heartbeat": payload,
            "heartbeat_error": error,
            "heartbeat_liveness_mode": "monotonic_change_detection",
        }

    def require_online(self) -> None:
        status = self.status()
        if not status["online"]:
            raise ComputeTransportUnavailable(
                "宿主机 Shared Folder GPU Worker 未在线，或共享目录不可访问。"
            )

    @staticmethod
    def _atomic_write_bytes(path: Path, data: bytes) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    @staticmethod
    def _atomic_write_json(path: Path, payload: dict) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp, path)

    async def submit(
        self,
        *,
        operation: str,
        body: dict,
        payload_bytes: bytes | None,
        priority: int,
        timeout_seconds: float,
    ) -> dict:
        self.require_online()
        job_id = uuid.uuid4().hex
        payload_name = None
        if payload_bytes is not None:
            payload_name = f"{job_id}.pcm"
            await asyncio.to_thread(
                self._atomic_write_bytes,
                self.root / "payloads" / payload_name,
                payload_bytes,
            )

        now = time.time()
        job = {
            "protocol": 1,
            "job_id": job_id,
            "operation": operation,
            "priority": priority,
            "created_at_unix": now,
            "deadline_at_unix": now + timeout_seconds,
            "payload": payload_name,
            "body": body,
        }
        await asyncio.to_thread(
            self._atomic_write_json,
            self.root / "inbox" / f"{job_id}.job",
            job,
        )

        result_path = self.root / "outbox" / f"{job_id}.result.json"
        deadline = time.monotonic() + timeout_seconds
        try:
            while time.monotonic() < deadline:
                if result_path.exists():
                    try:
                        result = await asyncio.to_thread(
                            lambda: json.loads(result_path.read_text(encoding="utf-8"))
                        )
                    finally:
                        result_path.unlink(missing_ok=True)
                    if not result.get("ok"):
                        raise ComputeJobError(
                            str(result.get("error") or "GPU Worker job failed")
                        )
                    return result
                await asyncio.sleep(self.poll_seconds)
        finally:
            if time.monotonic() >= deadline:
                cancel = self.root / "cancelled" / f"{job_id}.cancel"
                await asyncio.to_thread(
                    self._atomic_write_json,
                    cancel,
                    {"job_id": job_id, "cancelled_at_unix": time.time()},
                )

        raise ComputeTransportUnavailable(
            f"Shared Folder GPU Worker {operation} timed out after {timeout_seconds:.1f}s"
        )


class FallbackComputeBridge:
    def __init__(self, primary: ComputeBridge, fallback: ComputeBridge) -> None:
        self.primary = primary
        self.fallback = fallback
        self.last_route: str | None = None

    def status(self) -> dict:
        primary = self.primary.status()
        fallback = self.fallback.status()
        primary_state = str(primary.get("state") or "")
        primary_config_block = primary_state in {
            "authentication_error",
            "source_not_allowed",
        }
        fallback_usable = bool(fallback.get("online")) and not primary_config_block
        return {
            "enabled": True,
            "transport": "http_with_shared_folder_fallback",
            "online": bool(primary.get("online") or fallback_usable),
            "state": primary_state if primary_config_block else (
                "online" if primary.get("online") or fallback_usable else "offline"
            ),
            "primary": primary,
            "fallback": fallback,
            "last_route": self.last_route,
            "blocked_by_primary_config": primary_config_block,
        }

    async def submit(self, **kwargs) -> dict:
        try:
            result = await self.primary.submit(**kwargs)
            self.last_route = "http"
            return result
        except ComputeTransportUnavailable:
            result = await self.fallback.submit(**kwargs)
            self.last_route = "shared_folder"
            return result


def build_compute_bridge(settings: Settings) -> ComputeBridge | None:
    transport = settings.compute_transport.strip().lower()
    if transport in {"none", "disabled", "off"}:
        return None
    if transport == "shared_folder":
        return SharedFolderComputeBridge(settings)
    if transport != "http":
        raise ValueError(f"unsupported JP_DTT_COMPUTE_TRANSPORT={transport!r}")
    primary: ComputeBridge = HttpComputeBridgeClient(settings)
    if (
        settings.compute_http_fallback_shared_folder
        and settings.compute_bridge_enabled
    ):
        return FallbackComputeBridge(primary, SharedFolderComputeBridge(settings))
    return primary


class ComputeWhisperEngine:
    def __init__(self, settings: Settings, bridge: ComputeBridge) -> None:
        self.settings = settings
        self.bridge = bridge
        self.model = None
        self.model_error: str | None = None
        self.loaded_device = "host-cuda"
        self.loaded_compute_type = settings.asr_compute_type

    def dependency_status(self) -> tuple[bool, str | None]:
        status = self.bridge.status()
        primary = status.get("primary") if isinstance(status.get("primary"), dict) else status
        primary_state = str(primary.get("state") or status.get("state") or "")
        if primary_state == "authentication_error":
            return False, str(
                primary.get("last_error")
                or "宿主机已连通，但双端 JP-DTT Token 不一致。"
            )
        if primary_state == "source_not_allowed":
            return False, str(
                primary.get("last_error")
                or "宿主机已连通，但 VM 来源 IP 不在 Worker 白名单中。"
            )
        if not status.get("online"):
            return False, "宿主机语言算力离线；视频继续播放，恢复后自动处理后续字幕。"

        server = primary.get("server") if isinstance(primary, dict) else None
        if isinstance(server, dict):
            asr = server.get("asr") or {}
            if asr.get("error"):
                return False, f"宿主机 Whisper 加载失败：{asr['error']}"
            if not asr.get("loaded"):
                return False, "宿主机正在预热 Whisper；后台会话已保持，完成后自动继续。"
            return True, None

        fallback = status.get("fallback") if isinstance(status.get("fallback"), dict) else status
        heartbeat = fallback.get("heartbeat") if isinstance(fallback, dict) else None
        if isinstance(heartbeat, dict):
            if heartbeat.get("asr_error"):
                return False, f"Shared Folder Whisper 加载失败：{heartbeat['asr_error']}"
            if not heartbeat.get("asr_loaded"):
                return False, "Shared Folder Worker 正在预热 Whisper。"
        return True, None

    @staticmethod
    def _parse_result(payload: dict) -> AsrResult | None:
        # Raw HTTP returns ASR fields at the top level. Legacy Shared Folder
        # returns them under "asr".
        asr = payload.get("asr") if isinstance(payload.get("asr"), dict) else payload
        if not isinstance(asr, dict) or not asr.get("text"):
            return None
        candidates_raw = asr.get("language_candidates") or asr.get("candidates") or []
        candidates = tuple(
            LanguageCandidate(
                code=str(item.get("code")),
                probability=float(item.get("probability", 0.0)),
            )
            for item in candidates_raw
            if isinstance(item, dict) and item.get("code")
        )
        return AsrResult(
            text=str(asr["text"]),
            source_language=str(
                asr.get("language") or asr.get("source_language") or "unknown"
            ),
            language_probability=float(asr.get("language_probability", 0.0)),
            candidates=candidates,
            language_mode=str(asr.get("language_mode") or "single"),
            avg_logprob=asr.get("avg_logprob"),
            no_speech_probability=asr.get("no_speech_probability"),
            compression_ratio=asr.get("compression_ratio"),
        )

    async def transcribe(
        self,
        utterance: SpeechUtterance,
        *,
        partial: bool,
        rolling_language: str | None,
        forced_language: str | None = None,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        client_id: str,
        session_id: str,
        cue_id: str,
        revision: int,
    ) -> AsrResult | None:
        timeout = (
            self.settings.compute_bridge_partial_timeout
            if partial
            else self.settings.compute_bridge_final_timeout
        )
        result = await self.bridge.submit(
            operation="asr",
            body={
                "client_id": client_id,
                "session_id": session_id,
                "cue_id": cue_id,
                "revision": revision,
                "partial": partial,
                "rolling_language": rolling_language,
                "forced_language": forced_language,
                "sample_rate": 16000,
                "channels": 1,
                "format": "s16le",
                "second_pass": False,
                "duration_ms": utterance.duration_ms,
                "initial_prompt": initial_prompt or "",
                "hotwords": hotwords or "",
            },
            payload_bytes=utterance.pcm_s16le,
            priority=10 if partial else 0,
            timeout_seconds=timeout,
        )
        return self._parse_result(result)

    async def transcribe_final_with_review(
        self,
        utterance: SpeechUtterance,
        *,
        rolling_language: str | None,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        client_id: str,
        session_id: str,
        cue_id: str,
        revision: int,
    ) -> AsrResult | None:
        result = await self.bridge.submit(
            operation="asr",
            body={
                "client_id": client_id,
                "session_id": session_id,
                "cue_id": cue_id,
                "revision": revision,
                "partial": False,
                "rolling_language": rolling_language,
                "forced_language": None,
                "sample_rate": 16000,
                "channels": 1,
                "format": "s16le",
                "second_pass": self.settings.asr_second_pass,
                "duration_ms": utterance.duration_ms,
                "initial_prompt": initial_prompt or "",
                "hotwords": hotwords or "",
            },
            payload_bytes=utterance.pcm_s16le,
            priority=0,
            timeout_seconds=self.settings.compute_bridge_final_timeout,
        )
        return self._parse_result(result)


class ComputeTranslator:
    backend_id = "host_raw_compute"

    def __init__(self, settings: Settings, bridge: ComputeBridge) -> None:
        self.settings = settings
        self.bridge = bridge

    async def translate(
        self,
        request: TranslationRequest,
    ) -> TranslationResult | None:
        body = {
            "client_id": request.client_id or self.settings.compute_client_id,
            "session_id": request.session_id or "unknown-session",
            "cue_id": request.cue_id or uuid.uuid4().hex,
            "revision": int(request.revision or 0),
            "request": {
                "source_language": request.source_language,
                "target_language": request.target_language,
                "language_mode": request.language_mode,
                "text": request.text,
                "previous_text": request.previous_original_text,
                # Legacy Shared Folder worker used this older key. Keeping both
                # makes the optional fallback compatible without changing the
                # Raw HTTP contract.
                "previous_original_text": request.previous_original_text,
                "programme_title": request.programme_title,
                "source_label": request.source_label,
                "station_name": request.station_name,
            },
        }
        result = await self.bridge.submit(
            operation="translate",
            body=body,
            payload_bytes=None,
            priority=int(request.priority or 20),
            timeout_seconds=self.settings.compute_bridge_translation_timeout,
        )
        translation = result.get("translation")
        if not isinstance(translation, dict) or not translation.get("text"):
            return None
        return TranslationResult(
            text=str(translation["text"]),
            backend=str(translation.get("backend") or self.backend_id),
            route=tuple(
                translation.get("route")
                or (request.source_language, request.target_language)
            ),
            fallback_used=bool(translation.get("fallback_used", False)),
            degraded=bool(translation.get("degraded", False)),
            latency_ms=translation.get("latency_ms"),
        )


# Compatibility names retained for older imports and fallback tests.
SharedFolderWhisperEngine = ComputeWhisperEngine
SharedFolderTranslator = ComputeTranslator
