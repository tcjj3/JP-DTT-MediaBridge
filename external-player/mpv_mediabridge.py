from __future__ import annotations

import argparse
import asyncio
import contextlib
import ctypes
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urljoin

import httpx
import websockets


PCM_SAMPLE_RATE = 16000
PCM_BYTES_PER_SAMPLE = 2
AUDIO_CHUNK_BYTES = 4096
DEFAULT_OVERLAY_ID = 42


LANGUAGE_ALIASES = {
    "jpn": "ja",
    "ja-jp": "ja",
    "japanese": "ja",
    "eng": "en",
    "en-us": "en",
    "en-gb": "en",
    "english": "en",
    "zho": "zh",
    "chi": "zh",
    "cmn": "zh",
    "zh-cn": "zh-Hans",
    "zh-sg": "zh-Hans",
    "zh-tw": "zh-Hant",
    "zh-hk": "zh-Hant",
    "kor": "ko",
    "korean": "ko",
    "fra": "fr",
    "fre": "fr",
    "deu": "de",
    "ger": "de",
    "spa": "es",
    "ita": "it",
    "por": "pt",
    "rus": "ru",
}


def normalize_language_tag(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw or raw.lower() in {"und", "unknown", "auto"}:
        return None
    lowered = raw.lower().replace("_", "-")
    if lowered in LANGUAGE_ALIASES:
        return LANGUAGE_ALIASES[lowered]
    if len(lowered) == 2:
        return lowered
    return raw


def is_local_media_path(value: str | None) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https", "rtsp", "rtmp", "ftp"}:
        return False
    if parsed.scheme == "file":
        return True
    return Path(raw).exists()


def local_media_path(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme == "file":
        path = parsed.path
        if os.name == "nt" and path.startswith("/") and len(path) >= 3 and path[2] == ":":
            path = path[1:]
        return path
    return value


def build_ffmpeg_command(
    ffmpeg: str,
    source: str,
    *,
    start_seconds: float,
    speed: float = 1.0,
    audio_ff_index: int | None = None,
    allow_network: bool = False,
) -> list[str]:
    if not allow_network and not is_local_media_path(source):
        raise ValueError("FFmpeg companion audio is limited to local media unless --ffmpeg-network is enabled")
    resolved_source = local_media_path(source)
    rate = min(8.0, max(0.05, float(speed or 1.0)))
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-ss",
        f"{max(0.0, float(start_seconds)):.6f}",
        "-readrate",
        f"{rate:.6f}",
        "-i",
        resolved_source,
    ]
    if audio_ff_index is not None:
        command += ["-map", f"0:{int(audio_ff_index)}"]
    else:
        command += ["-map", "0:a:0"]
    command += [
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(PCM_SAMPLE_RATE),
        "-sample_fmt",
        "s16",
        "-f",
        "s16le",
        "pipe:1",
    ]
    return command


def subtitle_unit_payload(
    *,
    source_id: str,
    text: str,
    start_seconds: float | None,
    end_seconds: float | None,
    track_id: str | int | None,
    language: str | None,
) -> dict[str, Any]:
    cleaned = str(text or "").strip()
    if not cleaned:
        raise ValueError("subtitle text is empty")
    start_ms = None if start_seconds is None else round(float(start_seconds) * 1000)
    end_ms = None if end_seconds is None else round(float(end_seconds) * 1000)
    identity = "|".join(
        (
            str(source_id),
            str(track_id or "default"),
            str(start_ms),
            str(end_ms),
            cleaned,
        )
    )
    unit_id = "mpv-sub-" + hashlib.sha1(identity.encode("utf-8")).hexdigest()[:20]
    temporal = None
    if start_ms is not None or end_ms is not None:
        temporal = {"domain": "media", "start_ms": start_ms, "end_ms": end_ms}
    return {
        "unit_id": unit_id,
        "revision": 1,
        "stability": "final",
        "text": cleaned,
        "source_language": normalize_language_tag(language),
        "language_probability": None,
        "language_mode": "single",
        "modality": "subtitle",
        "origin_kind": "subtitle_track",
        "temporal": temporal,
        "spatial": None,
        "track_id": None if track_id is None else f"mpv-sub-{track_id}",
        "metadata": {"extractor": "mpv_sub_text"},
        "translate": True,
        "active": True,
    }


def _websocket_url(base_url: str, path: str) -> str:
    base = base_url.rstrip("/") + "/"
    absolute = urljoin(base, path.lstrip("/"))
    parsed = urlparse(absolute)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return parsed._replace(scheme=scheme).geturl()


class MpvTransport:
    async def connect(self) -> None:
        raise NotImplementedError

    async def readline(self) -> bytes:
        raise NotImplementedError

    async def write(self, data: bytes) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError


class UnixSocketTransport(MpvTransport):
    def __init__(self, path: str) -> None:
        self.path = path
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    async def connect(self) -> None:
        self.reader, self.writer = await asyncio.open_unix_connection(self.path)

    async def readline(self) -> bytes:
        if self.reader is None:
            raise RuntimeError("IPC transport is not connected")
        return await self.reader.readline()

    async def write(self, data: bytes) -> None:
        if self.writer is None:
            raise RuntimeError("IPC transport is not connected")
        self.writer.write(data)
        await self.writer.drain()

    async def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
            with contextlib.suppress(Exception):
                await self.writer.wait_closed()
        self.reader = None
        self.writer = None


class WindowsNamedPipeTransport(MpvTransport):
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    def __init__(self, path: str) -> None:
        self.path = path if path.startswith("\\\\.\\pipe\\") else "\\\\.\\pipe\\" + path
        self.handle: int | None = None
        self.buffer = bytearray()
        self._write_lock = asyncio.Lock()
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None

    def _connect_blocking(self) -> int:
        assert self.kernel32 is not None
        self.kernel32.WaitNamedPipeW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
        self.kernel32.WaitNamedPipeW.restype = ctypes.c_int
        if not self.kernel32.WaitNamedPipeW(self.path, 10000):
            raise OSError(ctypes.get_last_error(), f"Timed out waiting for mpv named pipe {self.path}")
        self.kernel32.CreateFileW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
        ]
        self.kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = self.kernel32.CreateFileW(
            self.path,
            self.GENERIC_READ | self.GENERIC_WRITE,
            0,
            None,
            self.OPEN_EXISTING,
            0,
            None,
        )
        if handle == self.INVALID_HANDLE_VALUE:
            raise OSError(ctypes.get_last_error(), f"Unable to open mpv named pipe {self.path}")
        return int(handle)

    async def connect(self) -> None:
        if os.name != "nt":
            raise RuntimeError("Windows named pipes are only available on Windows")
        self.handle = await asyncio.to_thread(self._connect_blocking)

    def _read_blocking(self) -> bytes:
        assert self.kernel32 is not None and self.handle is not None
        chunk = ctypes.create_string_buffer(4096)
        count = ctypes.c_uint32(0)
        ok = self.kernel32.ReadFile(
            ctypes.c_void_p(self.handle), chunk, len(chunk), ctypes.byref(count), None
        )
        if not ok:
            error = ctypes.get_last_error()
            if error in {109, 232}:  # broken/no pipe
                return b""
            raise OSError(error, "ReadFile failed for mpv named pipe")
        return chunk.raw[: count.value]

    async def readline(self) -> bytes:
        while b"\n" not in self.buffer:
            chunk = await asyncio.to_thread(self._read_blocking)
            if not chunk:
                if not self.buffer:
                    return b""
                break
            self.buffer.extend(chunk)
        if b"\n" in self.buffer:
            line, _, rest = self.buffer.partition(b"\n")
            self.buffer[:] = rest
            return bytes(line) + b"\n"
        line = bytes(self.buffer)
        self.buffer.clear()
        return line

    def _write_blocking(self, data: bytes) -> None:
        assert self.kernel32 is not None and self.handle is not None
        count = ctypes.c_uint32(0)
        buffer = ctypes.create_string_buffer(data)
        ok = self.kernel32.WriteFile(
            ctypes.c_void_p(self.handle), buffer, len(data), ctypes.byref(count), None
        )
        if not ok or count.value != len(data):
            raise OSError(ctypes.get_last_error(), "WriteFile failed for mpv named pipe")

    async def write(self, data: bytes) -> None:
        async with self._write_lock:
            await asyncio.to_thread(self._write_blocking, data)

    async def close(self) -> None:
        if self.handle is not None and self.kernel32 is not None:
            self.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
        self.handle = None
        self.buffer.clear()


def make_transport(ipc_path: str) -> MpvTransport:
    if os.name == "nt" or ipc_path.startswith("\\\\.\\pipe\\"):
        return WindowsNamedPipeTransport(ipc_path)
    return UnixSocketTransport(ipc_path)


class MpvIpcClient:
    def __init__(self, ipc_path: str) -> None:
        self.ipc_path = ipc_path
        self.transport = make_transport(ipc_path)
        self.pending: dict[int, asyncio.Future] = {}
        self.events: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._request_id = 0
        self._reader_task: asyncio.Task | None = None
        self.closed = False

    async def connect(self) -> None:
        await self.transport.connect()
        self._reader_task = asyncio.create_task(self._reader_loop(), name="mpv-ipc-reader")

    async def _reader_loop(self) -> None:
        try:
            while not self.closed:
                line = await self.transport.readline()
                if not line:
                    break
                try:
                    message = json.loads(line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                request_id = message.get("request_id")
                if request_id is not None and int(request_id) in self.pending:
                    future = self.pending.pop(int(request_id))
                    if not future.done():
                        future.set_result(message)
                    continue
                try:
                    self.events.put_nowait(message)
                except asyncio.QueueFull:
                    with contextlib.suppress(asyncio.QueueEmpty):
                        self.events.get_nowait()
                        self.events.task_done()
                    with contextlib.suppress(asyncio.QueueFull):
                        self.events.put_nowait(message)
        finally:
            error = ConnectionError("mpv IPC connection closed")
            for future in list(self.pending.values()):
                if not future.done():
                    future.set_exception(error)
            self.pending.clear()

    async def request(self, command: list[Any] | dict[str, Any], timeout: float = 5.0) -> Any:
        self._request_id += 1
        request_id = self._request_id
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self.pending[request_id] = future
        payload = json.dumps({"command": command, "request_id": request_id}, ensure_ascii=False).encode("utf-8") + b"\n"
        await self.transport.write(payload)
        try:
            message = await asyncio.wait_for(future, timeout=timeout)
        except Exception:
            self.pending.pop(request_id, None)
            raise
        if message.get("error") != "success":
            raise RuntimeError(f"mpv command failed: {message.get('error')}: {command!r}")
        return message.get("data")

    async def get_property(self, name: str, default: Any = None) -> Any:
        try:
            return await self.request(["get_property", name])
        except Exception:
            return default

    async def set_overlay(self, data: str, *, overlay_id: int = DEFAULT_OVERLAY_ID) -> None:
        await self.request(
            {
                "_name": "osd-overlay",
                "id": int(overlay_id),
                "format": "ass-events",
                "data": data,
                "res_x": 1280,
                "res_y": 720,
                "z": 10,
            }
        )

    async def clear_overlay(self, *, overlay_id: int = DEFAULT_OVERLAY_ID) -> None:
        with contextlib.suppress(Exception):
            await self.request(
                {"_name": "osd-overlay", "id": int(overlay_id), "format": "none"}
            )

    async def escape_ass(self, text: str) -> str:
        result = await self.request(["escape-ass", str(text or "")])
        return str(result or "")

    async def close(self) -> None:
        if self.closed:
            return
        # Keep the reader alive until the overlay removal reply has arrived.
        await self.clear_overlay()
        self.closed = True
        await self.transport.close()
        if self._reader_task:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader_task


@dataclass
class UnitState:
    unit: dict[str, Any]
    order: int


@dataclass
class MpvOverlayState:
    target_language: str
    units: dict[str, UnitState] = field(default_factory=dict)
    associations: dict[str, dict[str, Any]] = field(default_factory=dict)
    order_counter: int = 0

    def reset(self) -> None:
        self.units.clear()
        self.associations.clear()
        self.order_counter = 0

    def apply_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "media.snapshot":
            self.reset()
            for unit in event.get("final_units") or []:
                self._remember(unit)
            for unit in event.get("active_units") or []:
                self._remember(unit)
            for association in event.get("associations") or []:
                self.associations[str(association.get("association_id"))] = association
            return
        if kind == "media.text.upsert":
            self._remember(event.get("unit") or {})
            return
        if kind == "media.text.remove":
            unit_id = str(event.get("unit_id") or "")
            if unit_id in self.units:
                self.units[unit_id].unit.setdefault("metadata", {})["active"] = False
            return
        if kind == "media.translation":
            unit_id = str(event.get("unit_id") or "")
            state = self.units.get(unit_id)
            if state:
                target = str(event.get("target_language") or self.target_language)
                state.unit.setdefault("translations", {})[target] = {
                    **(event.get("translation") or {}),
                    "target_language": target,
                }
                self.order_counter += 1
                state.order = self.order_counter
            return
        if kind == "media.association.upsert":
            association = event.get("association") or {}
            association_id = str(association.get("association_id") or "")
            if association_id:
                self.associations[association_id] = association
            return
        if kind == "language.timeline_reset":
            self.reset()

    def _remember(self, unit: dict[str, Any]) -> None:
        unit_id = str(unit.get("unit_id") or "")
        if not unit_id:
            return
        existing = self.units.get(unit_id)
        translations = {}
        if existing:
            translations.update(existing.unit.get("translations") or {})
        translations.update(unit.get("translations") or {})
        copy = dict(unit)
        copy["translations"] = translations
        self.order_counter += 1
        self.units[unit_id] = UnitState(copy, self.order_counter)

    def _suppressed(self, unit_id: str) -> bool:
        for association in self.associations.values():
            members = set(str(x) for x in association.get("member_unit_ids") or [])
            if unit_id not in members:
                continue
            preferred = str(association.get("preferred_unit_id") or "")
            return bool(preferred and preferred != unit_id)
        return False

    def best_dialogue_unit(self) -> dict[str, Any] | None:
        candidates: list[tuple[int, int, dict[str, Any]]] = []
        priority = {"subtitle_track": 40, "dom_subtitle": 30, "asr": 20, "manual": 10}
        for unit_id, state in self.units.items():
            unit = state.unit
            if not (unit.get("metadata") or {}).get("active", False):
                continue
            if unit.get("modality") not in {"audio", "subtitle", "text"}:
                continue
            if self._suppressed(unit_id):
                continue
            origin = str(unit.get("origin_kind") or "unknown")
            candidates.append((priority.get(origin, 0), state.order, unit))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return candidates[0][2]

    def texts(self, *, show_original: bool, show_translation: bool) -> tuple[str | None, str | None]:
        unit = self.best_dialogue_unit()
        if unit is None:
            return None, None
        original = str(unit.get("text") or "").strip() if show_original else None
        translation = None
        if show_translation:
            variant = (unit.get("translations") or {}).get(self.target_language)
            if variant:
                translation = str(variant.get("text") or "").strip() or None
        return original or None, translation


class FfmpegAudioTap:
    def __init__(self, ffmpeg: str, *, allow_network: bool = False) -> None:
        self.ffmpeg = ffmpeg
        self.allow_network = allow_network
        self.process: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task | None = None
        self.stderr_task: asyncio.Task | None = None

    async def start(
        self,
        source: str,
        *,
        start_seconds: float,
        speed: float,
        audio_ff_index: int | None,
        on_pcm,
    ) -> None:
        await self.stop()
        command = build_ffmpeg_command(
            self.ffmpeg,
            source,
            start_seconds=start_seconds,
            speed=speed,
            audio_ff_index=audio_ff_index,
            allow_network=self.allow_network,
        )
        self.process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.task = asyncio.create_task(self._pump(on_pcm), name="ffmpeg-audio-tap")
        self.stderr_task = asyncio.create_task(self._drain_stderr(), name="ffmpeg-audio-stderr")

    async def _pump(self, on_pcm) -> None:
        assert self.process is not None and self.process.stdout is not None
        while True:
            chunk = await self.process.stdout.read(AUDIO_CHUNK_BYTES)
            if not chunk:
                break
            await on_pcm(chunk)

    async def _drain_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        while True:
            line = await self.process.stderr.readline()
            if not line:
                break
            message = line.decode("utf-8", errors="replace").strip()
            if message:
                print(f"[ffmpeg] {message}", file=sys.stderr)

    async def stop(self) -> None:
        process = self.process
        self.process = None
        if process is not None and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        for task in (self.task, self.stderr_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self.task = None
        self.stderr_task = None


class MpvMediaBridgeAdapter:
    def __init__(self, args: argparse.Namespace, mpv: MpvIpcClient) -> None:
        self.args = args
        self.mpv = mpv
        self.http = httpx.AsyncClient(base_url=args.webbridge.rstrip("/"), timeout=10.0)
        self.session_id: str | None = None
        self.audio_ws = None
        self.events_ws = None
        self.audio_feedback_task: asyncio.Task | None = None
        self.events_task: asyncio.Task | None = None
        self.ffmpeg = FfmpegAudioTap(args.ffmpeg, allow_network=args.ffmpeg_network)
        self.overlay = MpvOverlayState(args.target)
        self.current_path: str | None = None
        self.current_title: str | None = None
        self.current_sub_unit_id: str | None = None
        self.accepted_samples = 0
        self.sent_samples = 0
        self.dropped_samples = 0
        self.last_timeline_post = 0.0
        self.last_pause: bool | None = None
        self.last_speed: float = 1.0
        self.last_audio_ff_index: int | None = None
        self.last_media_seconds: float | None = None
        self.last_poll_monotonic: float | None = None
        self._session_lock = asyncio.Lock()
        self._closed = False

    async def _property(self, name: str, default: Any = None) -> Any:
        return await self.mpv.get_property(name, default)

    async def _media_identity(self) -> tuple[str | None, str | None]:
        path = await self._property("path")
        title = await self._property("media-title")
        return (str(path) if path else None, str(title) if title else None)

    async def create_session(self, path: str, title: str | None) -> None:
        async with self._session_lock:
            await self.close_session()
            self.current_path = path
            self.current_title = title or Path(local_media_path(path)).name or path
            source_id = hashlib.sha1(path.encode("utf-8", errors="replace")).hexdigest()[:24]
            audio_enabled = self.args.audio_mode == "ffmpeg"
            subtitle_enabled = self.args.subtitle_mode == "mpv"
            payload = {
                "source": {
                    "kind": "mpv",
                    "id": source_id,
                    "label": self.current_title,
                    "metadata": {"path": path, "player": "mpv"},
                    "index_mode": "library",
                },
                "languages": {
                    "source_mode": self.args.source_mode,
                    "source_language": None if self.args.source_mode != "fixed" else self.args.source_language,
                    "targets": [self.args.target],
                },
                "pipelines": {
                    "audio_speech": audio_enabled,
                    "subtitle_tracks": subtitle_enabled,
                    "visual_text": False,
                },
            }
            response = await self.http.post("/api/v1/media/sessions", json=payload)
            response.raise_for_status()
            created = response.json()
            self.session_id = str(created["session_id"])
            self.accepted_samples = self.sent_samples = self.dropped_samples = 0
            self.overlay.reset()
            self.current_sub_unit_id = None
            self.events_ws = await websockets.connect(_websocket_url(self.args.webbridge, created["events_websocket_url"]))
            self.events_task = asyncio.create_task(self._event_loop(), name="mediabridge-events")
            if audio_enabled:
                self.audio_ws = await websockets.connect(_websocket_url(self.args.webbridge, created["audio_websocket_url"]))
                ready = json.loads(await self.audio_ws.recv())
                if ready.get("type") != "media.audio.ready":
                    raise RuntimeError(f"Unexpected MediaBridge audio handshake: {ready}")
                self.audio_feedback_task = asyncio.create_task(self._audio_feedback_loop(), name="audio-feedback")
            print(f"[MediaBridge] session {self.session_id} source={self.current_title!r}")

    async def close_session(self) -> None:
        await self.ffmpeg.stop()
        for task_name in ("events_task", "audio_feedback_task"):
            task = getattr(self, task_name)
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                setattr(self, task_name, None)
        for name in ("events_ws", "audio_ws"):
            ws = getattr(self, name)
            if ws:
                with contextlib.suppress(Exception):
                    await ws.close()
                setattr(self, name, None)
        if self.session_id:
            with contextlib.suppress(Exception):
                await self.http.delete(f"/api/v1/media/sessions/{self.session_id}")
        self.session_id = None
        await self.mpv.clear_overlay()

    async def _audio_feedback_loop(self) -> None:
        assert self.audio_ws is not None
        try:
            async for raw in self.audio_ws:
                if isinstance(raw, bytes):
                    continue
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "media.audio.backpressure":
                    dropped_bytes = int(event.get("dropped_bytes") or 0)
                    self.dropped_samples += dropped_bytes // PCM_BYTES_PER_SAMPLE
                    self.accepted_samples = max(0, self.sent_samples - self.dropped_samples)
        except Exception as exc:
            if not self._closed:
                print(f"[MediaBridge] audio feedback stopped: {exc}", file=sys.stderr)

    async def _send_pcm(self, chunk: bytes) -> None:
        if self.audio_ws is None:
            return
        await self.audio_ws.send(chunk)
        self.sent_samples += len(chunk) // PCM_BYTES_PER_SAMPLE
        self.accepted_samples = max(0, self.sent_samples - self.dropped_samples)

    async def _event_loop(self) -> None:
        assert self.events_ws is not None
        try:
            async for raw in self.events_ws:
                if isinstance(raw, bytes):
                    continue
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                self.overlay.apply_event(event)
                await self._render_overlay()
        except Exception as exc:
            if not self._closed:
                print(f"[MediaBridge] event stream stopped: {exc}", file=sys.stderr)

    async def _render_overlay(self) -> None:
        original, translation = self.overlay.texts(
            show_original=self.args.overlay_original == "always",
            show_translation=self.args.overlay_translation == "always",
        )
        lines = [line for line in (original, translation) if line]
        if not lines:
            await self.mpv.clear_overlay()
            return
        escaped = [await self.mpv.escape_ass(line) for line in lines]
        if len(escaped) == 1:
            body = rf"{{\an2\pos(640,680)\fs36\bord3\shad1}}{escaped[0]}"
        else:
            body = (
                rf"{{\an2\pos(640,650)\fs31\bord3\shad1}}{escaped[0]}"
                rf"\N{{\fs38\b1}}{escaped[1]}"
            )
        await self.mpv.set_overlay(body)

    async def _post_timeline(self, media_seconds: float, speed: float) -> None:
        if not self.session_id or self.audio_ws is None:
            return
        now = time.monotonic()
        if now - self.last_timeline_post < 0.45:
            return
        self.last_timeline_post = now
        source_ms = self.accepted_samples * 1000.0 / PCM_SAMPLE_RATE
        payload = {
            "source_domain": "capture",
            "source_ms": source_ms,
            "target_domain": "media",
            "target_ms": float(media_seconds) * 1000.0,
            "observed_wall_ms": time.time() * 1000.0,
            "playback_rate": 1.0,
            "metadata": {"adapter": "mpv", "audio_mode": "ffmpeg", "player_speed": float(speed or 1.0)},
        }
        with contextlib.suppress(Exception):
            await self.http.post(f"/api/v1/media/sessions/{self.session_id}/timeline/samples", json=payload)

    async def _reset_session_timeline(self, reason: str) -> None:
        if not self.session_id:
            return
        self.accepted_samples = self.sent_samples = self.dropped_samples = 0
        self.last_timeline_post = 0.0
        with contextlib.suppress(Exception):
            await self.http.post(f"/api/v1/media/sessions/{self.session_id}/reset", params={"reason": reason})

    async def _sync_subtitle(self) -> None:
        if self.args.subtitle_mode != "mpv" or not self.session_id:
            return
        text = str(await self._property("sub-text", "") or "").strip()
        if not text:
            if self.current_sub_unit_id:
                with contextlib.suppress(Exception):
                    await self.http.delete(
                        f"/api/v1/media/sessions/{self.session_id}/ingest/text/{self.current_sub_unit_id}"
                    )
                self.current_sub_unit_id = None
            return
        start = await self._property("sub-start/full")
        end = await self._property("sub-end/full")
        track_id = await self._property("current-tracks/sub/id")
        lang = await self._property("current-tracks/sub/lang")
        payload = subtitle_unit_payload(
            source_id=self.session_id,
            text=text,
            start_seconds=start,
            end_seconds=end,
            track_id=track_id,
            language=lang or self.args.source_language,
        )
        unit_id = payload["unit_id"]
        if unit_id == self.current_sub_unit_id:
            return
        if self.current_sub_unit_id:
            with contextlib.suppress(Exception):
                await self.http.delete(
                    f"/api/v1/media/sessions/{self.session_id}/ingest/text/{self.current_sub_unit_id}"
                )
        response = await self.http.post(
            f"/api/v1/media/sessions/{self.session_id}/ingest/text", json=payload
        )
        response.raise_for_status()
        self.current_sub_unit_id = unit_id

    async def _sync_audio_tap(
        self,
        *,
        path: str,
        media_seconds: float,
        paused: bool,
        speed: float,
        audio_ff_index: int | None,
        force_restart: bool = False,
    ) -> None:
        if self.args.audio_mode != "ffmpeg" or self.audio_ws is None:
            return
        if paused:
            await self.ffmpeg.stop()
            return
        needs_start = self.ffmpeg.process is None or self.ffmpeg.process.returncode is not None
        if force_restart or needs_start:
            await self.ffmpeg.start(
                path,
                start_seconds=media_seconds,
                speed=speed,
                audio_ff_index=audio_ff_index,
                on_pcm=self._send_pcm,
            )

    async def run(self) -> None:
        while not self._closed:
            path, title = await self._media_identity()
            if not path:
                await asyncio.sleep(0.25)
                continue
            if path != self.current_path or self.session_id is None:
                await self.create_session(path, title)
                self.last_pause = None
                self.last_speed = 1.0
                self.last_audio_ff_index = None
                self.last_media_seconds = None
                self.last_poll_monotonic = None

            poll_now = time.monotonic()
            media_seconds = float(await self._property("playback-time/full", 0.0) or 0.0)
            paused = bool(await self._property("pause", False))
            speed = float(await self._property("speed", 1.0) or 1.0)
            audio_ff_index_raw = await self._property("current-tracks/audio/ff-index")
            audio_ff_index = int(audio_ff_index_raw) if isinstance(audio_ff_index_raw, (int, float)) else None

            seeked = False
            if (
                self.last_media_seconds is not None
                and self.last_poll_monotonic is not None
                and self.last_pause is False
                and not paused
            ):
                elapsed = max(0.0, poll_now - self.last_poll_monotonic)
                expected = self.last_media_seconds + elapsed * self.last_speed
                if abs(media_seconds - expected) > 0.9:
                    await self._reset_session_timeline("mpv_seek")
                    seeked = True
            if self.last_speed != speed and self.last_pause is not None:
                await self._reset_session_timeline("mpv_speed_change")
                seeked = True
            if self.last_audio_ff_index != audio_ff_index and self.last_audio_ff_index is not None:
                await self._reset_session_timeline("mpv_audio_track_change")
                seeked = True

            await self._sync_audio_tap(
                path=path,
                media_seconds=media_seconds,
                paused=paused,
                speed=speed,
                audio_ff_index=audio_ff_index,
                force_restart=seeked or (self.last_pause is True and not paused),
            )
            if not paused:
                await self._post_timeline(media_seconds, speed)
            await self._sync_subtitle()

            self.last_pause = paused
            self.last_speed = speed
            self.last_audio_ff_index = audio_ff_index
            self.last_media_seconds = media_seconds
            self.last_poll_monotonic = poll_now
            await asyncio.sleep(0.16)

    async def close(self) -> None:
        self._closed = True
        await self.close_session()
        await self.http.aclose()


async def launch_mpv(args: argparse.Namespace, ipc_path: str) -> asyncio.subprocess.Process:
    command = [args.mpv, f"--input-ipc-server={ipc_path}"]
    if args.mpv_arg:
        command.extend(args.mpv_arg)
    command.append(args.launch)
    print("[mpv] launching:", " ".join(command))
    return await asyncio.create_subprocess_exec(*command)


def default_ipc_path() -> str:
    token = f"mediabridge-mpv-{os.getpid()}"
    if os.name == "nt":
        return rf"\\.\pipe\{token}"
    return str(Path(tempfile.gettempdir()) / f"{token}.sock")


async def wait_for_ipc(ipc_path: str, timeout: float = 12.0) -> MpvIpcClient:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        client = MpvIpcClient(ipc_path)
        try:
            await client.connect()
            await client.request(["get_property", "mpv-version"])
            return client
        except Exception as exc:
            last_error = exc
            with contextlib.suppress(Exception):
                await client.close()
            await asyncio.sleep(0.15)
    raise RuntimeError(f"Unable to connect to mpv IPC {ipc_path!r}: {last_error}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bridge mpv playback, subtitles, timeline, and optional FFmpeg audio into JP-DTT MediaBridge."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--launch", metavar="MEDIA", help="Launch mpv with this media file/URL")
    mode.add_argument("--ipc", help=r"Attach to an existing mpv --input-ipc-server socket/named pipe")
    parser.add_argument("--webbridge", default="http://127.0.0.1:5220")
    parser.add_argument("--mpv", default="mpv")
    parser.add_argument("--mpv-arg", action="append", default=[], help="Extra mpv argument; may be repeated")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffmpeg-network", action="store_true", help="Allow companion FFmpeg to reopen network URLs")
    parser.add_argument("--audio-mode", choices=["ffmpeg", "none"], default="ffmpeg")
    parser.add_argument("--subtitle-mode", choices=["mpv", "none"], default="mpv")
    parser.add_argument("--source-mode", choices=["auto", "auto_lock", "fixed"], default="auto")
    parser.add_argument("--source-language", default=None)
    parser.add_argument("--target", default="zh-Hans")
    parser.add_argument("--overlay-original", choices=["always", "off"], default="off")
    parser.add_argument("--overlay-translation", choices=["always", "off"], default="always")
    return parser


async def async_main(args: argparse.Namespace) -> int:
    if args.source_mode == "fixed" and not args.source_language:
        raise SystemExit("--source-language is required when --source-mode=fixed")
    launched: asyncio.subprocess.Process | None = None
    ipc_path = args.ipc or default_ipc_path()
    if args.launch:
        launched = await launch_mpv(args, ipc_path)
    mpv = await wait_for_ipc(ipc_path)
    adapter = MpvMediaBridgeAdapter(args, mpv)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def request_stop() -> None:
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, request_stop)

    runner = asyncio.create_task(adapter.run(), name="mpv-mediabridge-adapter")
    if launched is not None:
        launched_waiter = asyncio.create_task(launched.wait(), name="mpv-process-wait")
    else:
        launched_waiter = None
    stop_waiter = asyncio.create_task(stop.wait(), name="stop-wait")
    wait_set = {runner, stop_waiter}
    if launched_waiter:
        wait_set.add(launched_waiter)
    done, pending = await asyncio.wait(wait_set, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await adapter.close()
    await mpv.close()
    if launched is not None and launched.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            launched.terminate()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(launched.wait(), timeout=2.0)
    for task in done:
        if task is runner:
            exc = task.exception()
            if exc:
                raise exc
    return 0


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
