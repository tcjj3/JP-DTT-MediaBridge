from __future__ import annotations

from dataclasses import dataclass, replace
from collections import Counter, deque
from difflib import SequenceMatcher
import argparse
import codecs
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import socket
import urllib.error
import urllib.request
import threading
import queue
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor, Future
from typing import Any, Callable

import numpy as np
from dotenv import load_dotenv

LEGACY_COMPUTE_TOKEN_PLACEHOLDERS = {"replace-with-a-long-random-token", "jp-dtt-local-raw-http-v1"}


def normalize_compute_token(value: str | None) -> str:
    token = str(value or "").strip()
    if not token or token in LEGACY_COMPUTE_TOKEN_PLACEHOLDERS:
        raise ValueError("JP_DTT_COMPUTE_TOKEN must be configured explicitly")
    if "\r" in token or "\n" in token:
        raise ValueError("JP-DTT compute token must not contain newlines")
    try:
        token.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("JP-DTT compute token must contain ASCII characters only") from exc
    return token


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_csv(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    bridge_root: Path = Path(os.getenv("JP_DTT_BRIDGE_ROOT", r"D:\JP-DTT-ComputeBridge"))
    poll_ms: int = int(os.getenv("JP_DTT_WORKER_POLL_MS", "50"))
    asr_model: str = os.getenv("JP_DTT_ASR_MODEL", "large-v3-turbo")
    asr_model_root: Path = Path(
        os.getenv("JP_DTT_ASR_MODEL_ROOT", r"D:\AI-Models\whisper")
    )
    asr_device: str = os.getenv("JP_DTT_ASR_DEVICE", "cuda")
    asr_compute_type: str = os.getenv("JP_DTT_ASR_COMPUTE_TYPE", "float16")
    language_detection_threshold: float = float(
        os.getenv("JP_DTT_ASR_LANGUAGE_DETECTION_THRESHOLD", "0.60")
    )
    language_detection_segments: int = int(
        os.getenv("JP_DTT_ASR_LANGUAGE_DETECTION_SEGMENTS", "3")
    )
    translator_backend: str = os.getenv("JP_DTT_TRANSLATOR_BACKEND", "auto").lower()
    llama_model: str | None = os.getenv("JP_DTT_LLAMA_MODEL") or None
    llama_cli: str | None = os.getenv("JP_DTT_LLAMA_CLI") or None
    llama_server: str | None = os.getenv("JP_DTT_LLAMA_SERVER") or None
    # Managed llama-server transport is deliberately split into bind vs connect
    # addresses.  Some Windows hosts cannot reliably access their own loopback or
    # interface address even though remote peers can.  In those environments the
    # server can listen on one local interface while the Worker reaches it through
    # a router/NAT/hairpin address.  JP_DTT_LLAMA_SERVER_BASE_URL overrides both
    # and targets an already-running server.
    llama_server_bind_host: str = os.getenv("JP_DTT_LLAMA_SERVER_BIND_HOST", "127.0.0.1").strip() or "127.0.0.1"
    llama_server_connect_host: str | None = (os.getenv("JP_DTT_LLAMA_SERVER_CONNECT_HOST") or "").strip() or None
    llama_server_base_url: str | None = (os.getenv("JP_DTT_LLAMA_SERVER_BASE_URL") or "").strip().rstrip("/") or None
    llama_server_api_key: str | None = (os.getenv("JP_DTT_LLAMA_SERVER_API_KEY") or "").strip() or None
    llama_server_port: int = int(os.getenv("JP_DTT_LLAMA_SERVER_PORT", "0"))
    llama_server_start_timeout: float = float(os.getenv("JP_DTT_LLAMA_SERVER_START_TIMEOUT", "180"))
    # "auto" lets current llama.cpp size GPU offload against *currently free* VRAM.
    # alpha24-r3 shipped -1 in .env.example; treat that legacy value as auto on
    # external llama.cpp transports so existing installs do not keep forcing a
    # full-GPU load beside Whisper. Use the explicit value "all" to force it.
    llama_gpu_layers: str = (os.getenv("JP_DTT_LLAMA_GPU_LAYERS", "auto").strip().lower() or "auto")
    llama_fit_target_mib: int = int(os.getenv("JP_DTT_LLAMA_FIT_TARGET_MIB", "2048"))
    llama_server_parallel: int = int(os.getenv("JP_DTT_LLAMA_SERVER_PARALLEL", "1"))
    llama_context: int = int(os.getenv("JP_DTT_LLAMA_CONTEXT", "8192"))
    llama_max_tokens: int = int(os.getenv("JP_DTT_LLAMA_MAX_TOKENS", "256"))
    preload_asr: bool = env_bool("JP_DTT_PRELOAD_ASR", True)
    preload_translator: bool = env_bool("JP_DTT_PRELOAD_TRANSLATOR", True)
    llama_persistent_cli: bool = env_bool("JP_DTT_LLAMA_PERSISTENT_CLI", True)
    llama_response_idle_seconds: float = float(os.getenv("JP_DTT_LLAMA_RESPONSE_IDLE_SECONDS", "0.35"))
    llama_clear_each_request: bool = env_bool("JP_DTT_LLAMA_CLEAR_EACH_REQUEST", True)
    llama_json_output: bool = env_bool("JP_DTT_LLAMA_JSON_OUTPUT", True)
    llama_restart_after_requests: int = int(os.getenv("JP_DTT_LLAMA_RESTART_AFTER_REQUESTS", "100"))
    log_translation_text: bool = env_bool("JP_DTT_LOG_TRANSLATION_TEXT", False)
    verbose: bool = env_bool("JP_DTT_WORKER_VERBOSE", True)

    # Raw HTTP transport. These are the only new host-side runtime settings.
    compute_bind_host: str = os.getenv(
        "JP_DTT_COMPUTE_BIND_HOST", "127.0.0.1"
    )
    compute_port: int = int(os.getenv("JP_DTT_COMPUTE_PORT", "5233"))
    compute_token: str = normalize_compute_token(
        os.getenv("JP_DTT_COMPUTE_TOKEN")
    )
    allowed_clients: tuple[str, ...] = env_csv(
        "JP_DTT_ALLOWED_CLIENTS", "127.0.0.1"
    )


SETTINGS = Settings()

HIRAGANA_KATAKANA = re.compile(r"[\u3040-\u30ff]")
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
LATIN = re.compile(r"[A-Za-z]")
THAI = re.compile(r"[\u0e00-\u0e7f]")
HANGUL = re.compile(r"[\uac00-\ud7af]")
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

SIMPLIFIED_CHINESE_CODES = {"zh", "zh-CN", "zh-Hans"}
TRADITIONAL_CHINESE_CODES = {"zh-TW", "zh-Hant"}
LANGUAGE_LABELS = {
    "ja": "Japanese", "en": "English", "zh": "Chinese",
    "zh-CN": "Simplified Chinese", "zh-Hans": "Simplified Chinese",
    "zh-TW": "Traditional Chinese", "zh-Hant": "Traditional Chinese",
    "yue": "Cantonese", "ko": "Korean", "th": "Thai",
    "fr": "French", "de": "German", "es": "Spanish",
    "ru": "Russian", "ar": "Arabic", "vi": "Vietnamese",
    "id": "Indonesian", "pt": "Portuguese", "it": "Italian",
}


def language_label(code: str) -> str:
    return LANGUAGE_LABELS.get(code, code or "unknown")


def languages_equivalent(source: str, target: str) -> bool:
    if source == target:
        return True
    if source in SIMPLIFIED_CHINESE_CODES and target in SIMPLIFIED_CHINESE_CODES:
        return True
    if source in TRADITIONAL_CHINESE_CODES and target in TRADITIONAL_CHINESE_CODES:
        return True
    return False


TRANSLATION_JSON_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "request_id": {"type": "string"},
            "translation": {"type": "string"},
        },
        "required": ["request_id", "translation"],
        "additionalProperties": False,
    },
    ensure_ascii=False,
    separators=(",", ":"),
)


def extract_json_objects(text: str) -> list[dict]:
    decoder = json.JSONDecoder()
    objects: list[dict] = []
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            payload, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            objects.append(payload)
    return objects


def atomic_json(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def ensure_dirs() -> None:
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
        (SETTINGS.bridge_root / name).mkdir(parents=True, exist_ok=True)


def script_ratios(text: str) -> dict[str, float]:
    chars = [c for c in text if not c.isspace() and not c.isdigit()]
    total = max(1, len(chars))
    return {
        "ja": sum(bool(HIRAGANA_KATAKANA.match(c)) for c in chars) / total,
        "latin": sum(bool(LATIN.match(c)) for c in chars) / total,
        "th": sum(bool(THAI.match(c)) for c in chars) / total,
        "ko": sum(bool(HANGUL.match(c)) for c in chars) / total,
    }


def _compact_text_for_similarity(text: str) -> str:
    return "".join(
        c.lower()
        for c in str(text or "")
        if HIRAGANA_KATAKANA.match(c) or HAN.match(c) or LATIN.match(c)
    )


def translation_quality_metrics(text: str, source_text: str) -> dict[str, float | int]:
    value = str(text or "")
    source = str(source_text or "")
    script_chars = [
        c for c in value
        if HIRAGANA_KATAKANA.match(c) or HAN.match(c) or LATIN.match(c)
    ]
    kana = [c for c in script_chars if HIRAGANA_KATAKANA.match(c)]
    han = [c for c in script_chars if HAN.match(c)]
    latin = [c for c in script_chars if LATIN.match(c)]
    source_kana = [c for c in source if HIRAGANA_KATAKANA.match(c)]
    overlap = sum((Counter(kana) & Counter(source_kana)).values())
    compact_value = _compact_text_for_similarity(value)
    compact_source = _compact_text_for_similarity(source)
    similarity = (
        SequenceMatcher(None, compact_source, compact_value).ratio()
        if compact_source and compact_value
        else 0.0
    )
    script_total = max(1, len(kana) + len(han) + len(latin))
    return {
        "kana_count": len(kana),
        "han_count": len(han),
        "latin_count": len(latin),
        "kana_ratio": len(kana) / script_total,
        "kana_source_overlap": overlap / max(1, len(kana)),
        "source_similarity": similarity,
    }


class TranslationQualityError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        candidate: str,
        metrics: dict[str, float | int],
    ) -> None:
        super().__init__(message)
        self.candidate = candidate
        self.metrics = metrics


def language_mode(text: str, language: str, probability: float) -> str:
    ratios = script_ratios(text)
    active = sum(
        (
            ratios["ja"] > 0.08,
            ratios["latin"] > 0.18,
            ratios["th"] > 0.10,
            ratios["ko"] > 0.10,
        )
    )
    if active >= 2 or (language == "ja" and ratios["ja"] > 0.04 and ratios["latin"] > 0.18):
        return "mixed"
    if probability < 0.58:
        return "uncertain"
    return "single"


def script_conflict(text: str, language: str) -> bool:
    ratios = script_ratios(text)
    if language == "ja":
        return ratios["latin"] > 0.78 or ratios["th"] > 0.45 or ratios["ko"] > 0.45
    if language == "en":
        return ratios["ja"] > 0.55 or ratios["th"] > 0.45 or ratios["ko"] > 0.45
    if language == "th":
        return ratios["th"] < 0.15
    if language == "ko":
        return ratios["ko"] < 0.15
    return False


class AsrBackend:
    def __init__(self) -> None:
        self.model = None
        self.error: str | None = None
        self.lock = threading.Lock()
        self.inference_lock = threading.Lock()

    def ensure_loaded(self) -> None:
        if self.model is not None:
            return
        with self.lock:
            if self.model is not None:
                return
            from faster_whisper import WhisperModel

            SETTINGS.asr_model_root.mkdir(parents=True, exist_ok=True)
            print(
                f"[worker] loading Whisper {SETTINGS.asr_model} "
                f"device={SETTINGS.asr_device} compute={SETTINGS.asr_compute_type}"
            )
            try:
                self.model = WhisperModel(
                    SETTINGS.asr_model,
                    device=SETTINGS.asr_device,
                    compute_type=SETTINGS.asr_compute_type,
                    download_root=str(SETTINGS.asr_model_root),
                )
                self.error = None
                print("[worker] Whisper ready")
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                raise

    def transcribe_once(
        self,
        pcm: bytes,
        *,
        partial: bool,
        rolling_language: str | None,
        forced_language: str | None,
        initial_prompt: str | None,
        hotwords: str | None,
    ) -> dict | None:
        self.ensure_loaded()
        assert self.model is not None
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        language = forced_language
        if partial and language is None:
            language = rolling_language
        segments, info = self.model.transcribe(
            audio,
            language=language,
            task="transcribe",
            beam_size=1 if partial else 3,
            temperature=0,
            word_timestamps=False,
            vad_filter=False,
            condition_on_previous_text=False,
            multilingual=True,
            language_detection_threshold=SETTINGS.language_detection_threshold,
            language_detection_segments=SETTINGS.language_detection_segments,
            initial_prompt=initial_prompt or None,
            hotwords=hotwords or None,
        )
        items = list(segments)
        text = "".join(item.text for item in items).strip()
        if not text:
            return None
        candidates = [
            {"code": str(code), "probability": float(probability)}
            for code, probability in (info.all_language_probs or [])[:8]
        ]
        avg_logprob = None
        no_speech = None
        compression = None
        if items:
            avg_logprob = sum(float(item.avg_logprob) for item in items) / len(items)
            no_speech = max(float(item.no_speech_prob) for item in items)
            compression = max(float(item.compression_ratio) for item in items)
        return {
            "text": text,
            "source_language": str(info.language),
            "language_probability": float(info.language_probability),
            "candidates": candidates,
            "language_mode": language_mode(text, str(info.language), float(info.language_probability)),
            "avg_logprob": avg_logprob,
            "no_speech_probability": no_speech,
            "compression_ratio": compression,
        }

    @staticmethod
    def needs_review(result: dict) -> bool:
        if float(result.get("language_probability", 0.0)) < 0.72:
            return True
        candidates = result.get("candidates") or []
        if len(candidates) >= 2:
            if float(candidates[0]["probability"]) - float(candidates[1]["probability"]) < 0.18:
                return True
        if script_conflict(str(result.get("text", "")), str(result.get("source_language", ""))):
            return True
        compression = result.get("compression_ratio")
        return compression is not None and float(compression) > 2.5

    @staticmethod
    def score(result: dict, rolling_language: str | None) -> float:
        score = float(result.get("language_probability", 0.0)) * 2.0
        if result.get("avg_logprob") is not None:
            score += float(result["avg_logprob"])
        if result.get("no_speech_probability") is not None:
            score -= float(result["no_speech_probability"])
        if result.get("compression_ratio") is not None and float(result["compression_ratio"]) > 2.5:
            score -= 1.0
        if script_conflict(str(result.get("text", "")), str(result.get("source_language", ""))):
            score -= 1.5
        if rolling_language and result.get("source_language") == rolling_language:
            score += 0.15
        return score

    def transcribe(self, pcm: bytes, body: dict) -> dict | None:
        with self.inference_lock:
            partial = bool(body.get("partial"))
            rolling = body.get("rolling_language")
            automatic = self.transcribe_once(
                pcm,
                partial=partial,
                rolling_language=rolling,
                forced_language=body.get("forced_language"),
                initial_prompt=body.get("initial_prompt"),
                hotwords=body.get("hotwords"),
            )
            if automatic is None or partial or not body.get("second_pass"):
                return automatic
            if not self.needs_review(automatic):
                return automatic
            languages: list[str] = []
            for item in (automatic.get("candidates") or [])[:2]:
                code = str(item.get("code") or "")
                if code and code not in languages:
                    languages.append(code)
            if rolling and rolling not in languages:
                languages.append(str(rolling))
            alternatives = [automatic]
            for language in languages[:3]:
                if language == automatic.get("source_language"):
                    continue
                forced = self.transcribe_once(
                    pcm,
                    partial=False,
                    rolling_language=None,
                    forced_language=language,
                    initial_prompt=body.get("initial_prompt"),
                    hotwords=body.get("hotwords"),
                )
                if forced is not None:
                    alternatives.append(forced)
            return max(alternatives, key=lambda item: self.score(item, rolling))


class TranslatorBackend:
    def __init__(self) -> None:
        self.backend = "none"
        self.model = None
        self.load_error: str | None = None
        self.lock = threading.Lock()
        self.process: subprocess.Popen | None = None
        self.stdout_queue: queue.Queue[str] = queue.Queue()
        self.stdout_thread: threading.Thread | None = None
        self.stderr_thread: threading.Thread | None = None
        self.cli_help = ""
        self.server_help: dict[str, str] = {}
        self.server_process: subprocess.Popen | None = None
        self.server_url: str | None = None
        self.server_port: int | None = None
        self.server_external = False
        self.server_api_key: str | None = None
        self.server_stderr_tail = deque(maxlen=80)
        self.server_stderr_thread: threading.Thread | None = None
        self.request_count = 0

    def _resolve_llama_server(self) -> str | None:
        if SETTINGS.llama_server and Path(SETTINGS.llama_server).exists():
            return str(Path(SETTINGS.llama_server))
        if SETTINGS.llama_cli:
            cli = Path(SETTINGS.llama_cli)
            sibling = cli.with_name("llama-server.exe" if cli.suffix.lower() == ".exe" else "llama-server")
            if sibling.exists():
                return str(sibling)
        return None

    def _select_backend(self) -> str:
        requested = SETTINGS.translator_backend
        if requested not in {"auto", "python", "server", "cli", "none"}:
            requested = "auto"
        if requested == "none":
            return "none"
        if not SETTINGS.llama_model and not SETTINGS.llama_server_base_url:
            return "none"
        if requested in {"auto", "python"}:
            try:
                import llama_cpp  # noqa: F401
                return "python"
            except Exception as exc:
                if requested == "python":
                    self.load_error = f"llama-cpp-python unavailable: {exc}"
                    return "none"
        if requested in {"auto", "server"}:
            if SETTINGS.llama_server_base_url or self._resolve_llama_server():
                return "server"
            if requested == "server":
                self.load_error = "llama-server executable/base URL not found"
                return "none"
        if SETTINGS.llama_cli and Path(SETTINGS.llama_cli).exists():
            return "cli_persistent" if SETTINGS.llama_persistent_cli else "cli"
        return "none"

    def _load_cli_help(self) -> str:
        if self.cli_help or not SETTINGS.llama_cli:
            return self.cli_help
        try:
            completed = subprocess.run(
                [SETTINGS.llama_cli, "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.cli_help = (completed.stdout or "") + "\n" + (completed.stderr or "")
        except Exception:
            self.cli_help = ""
        return self.cli_help

    def _cli_supports(self, flag: str) -> bool:
        return flag in self._load_cli_help()

    @staticmethod
    def _normalized_gpu_layers() -> str | None:
        """Return an explicit llama.cpp -ngl value, or None for auto-fit.

        alpha24-r3 wrote -1 into .env by default.  In current llama.cpp, leaving
        n-gpu-layers unset allows --fit to choose an offload level from live VRAM
        availability.  Therefore legacy -1 is migrated to auto here.  Users who
        intentionally want full GPU offload can set JP_DTT_LLAMA_GPU_LAYERS=all.
        """
        raw = str(SETTINGS.llama_gpu_layers).strip().lower()
        if raw in {"", "auto", "-1"}:
            return None
        if raw == "all":
            return "all"
        try:
            value = int(raw)
        except ValueError as exc:
            raise RuntimeError(
                "JP_DTT_LLAMA_GPU_LAYERS must be auto, all, -1 (legacy auto), or a non-negative integer"
            ) from exc
        if value < 0:
            raise RuntimeError(
                "JP_DTT_LLAMA_GPU_LAYERS must be auto, all, -1 (legacy auto), or a non-negative integer"
            )
        return str(value)

    @staticmethod
    def _python_gpu_layers() -> int:
        # llama-cpp-python does not expose llama.cpp's --fit policy. Preserve its
        # historical all-GPU behavior for auto/all; numeric overrides still work.
        value = TranslatorBackend._normalized_gpu_layers()
        if value is None or value == "all":
            return -1
        return int(value)

    def _load_server_help(self, server_exe: str) -> str:
        cached = self.server_help.get(server_exe)
        if cached is not None:
            return cached
        try:
            completed = subprocess.run(
                [server_exe, "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            help_text = (completed.stdout or "") + "\n" + (completed.stderr or "")
        except Exception:
            help_text = ""
        self.server_help[server_exe] = help_text
        return help_text

    def _server_supports(self, server_exe: str, flag: str) -> bool:
        return flag in self._load_server_help(server_exe)

    def _append_external_memory_policy(
        self,
        command: list[str],
        *,
        supports: Callable[[str], bool],
        server: bool = False,
    ) -> None:
        explicit_layers = self._normalized_gpu_layers()
        if explicit_layers is not None:
            command.extend(["-ngl", explicit_layers])

        # Current llama.cpp defaults --fit to on, but spell it out when the
        # executable supports it so logs/configuration are deterministic.
        if supports("--fit"):
            command.extend(["--fit", "on"])
            if SETTINGS.llama_fit_target_mib > 0 and supports("--fit-target"):
                command.extend(["--fit-target", str(SETTINGS.llama_fit_target_mib)])

        # Translation requests are serialized by TranslatorBackend.lock; extra
        # server slots only multiply KV-cache pressure without adding throughput.
        if server and SETTINGS.llama_server_parallel > 0 and supports("--parallel"):
            command.extend(["--parallel", str(SETTINGS.llama_server_parallel)])

    def ensure_loaded(self) -> None:
        if self.backend != "none" or self.load_error:
            return
        with self.lock:
            if self.backend != "none" or self.load_error:
                return
            self.backend = self._select_backend()
            if self.backend == "python":
                try:
                    from llama_cpp import Llama
                    print(f"[worker] loading GGUF translator: {SETTINGS.llama_model}")
                    self.model = Llama(
                        model_path=str(SETTINGS.llama_model),
                        n_gpu_layers=self._python_gpu_layers(),
                        n_ctx=SETTINGS.llama_context,
                        verbose=False,
                    )
                    print("[worker] llama.cpp translator ready (in-process)")
                except Exception as exc:
                    self.load_error = f"llama-cpp-python load failed: {exc}"
                    self.backend = "none"
            elif self.backend == "server":
                try:
                    server_exe = self._resolve_llama_server()
                    print(f"[worker] starting persistent llama-server: {server_exe}")
                    self._start_llama_server()
                    warm_request = {
                        "text": "テスト",
                        "source_language": "ja",
                        "target_language": "zh-Hans",
                        "language_mode": "single",
                        "station_name": "JP-DTT",
                    }
                    warm_id = "warmup"
                    self._active_target_language = "zh-Hans"
                    warm = self._server_translate(
                        self.prompt(warm_request, warm_id),
                        request_id=warm_id,
                        source_text="テスト",
                        source_language="ja",
                    )
                    if not warm:
                        raise RuntimeError("llama-server warmup returned empty output")
                    print(f"[worker] llama-server translator ready (persistent HTTP at {self.server_url})")
                except Exception as exc:
                    print(f"[worker] llama-server unavailable: {exc}")
                    if SETTINGS.verbose:
                        traceback.print_exc()
                    self._stop_llama_server()
                    if SETTINGS.llama_cli and Path(SETTINGS.llama_cli).exists():
                        self.backend = "cli_persistent" if SETTINGS.llama_persistent_cli else "cli"
                        if self.backend == "cli_persistent":
                            print("[worker] falling back to persistent llama-cli")
                            try:
                                self._start_persistent_cli()
                            except Exception as cli_exc:
                                print(f"[worker] persistent llama-cli unavailable: {cli_exc}")
                                self._stop_persistent_cli()
                                self.backend = "cli"
                        if self.backend == "cli":
                            print("[worker] using llama-cli single-turn fallback (slower)")
                    else:
                        self.backend = "none"
                        self.load_error = str(exc)
            elif self.backend == "cli_persistent":
                try:
                    print("[worker] starting persistent llama-cli (binary pipes)")
                    self._start_persistent_cli()
                    warm_request = {
                        "text": "テスト",
                        "source_language": "ja",
                        "target_language": "zh-Hans",
                        "language_mode": "single",
                        "station_name": "JP-DTT",
                    }
                    warm_id = "warmup"
                    warm = self._persistent_translate(
                        self.prompt(warm_request, warm_id),
                        request_id=warm_id,
                        source_text="テスト",
                        source_language="ja",
                    )
                    if not warm:
                        raise RuntimeError("persistent llama-cli warmup returned empty output")
                    print("[worker] llama-cli translator ready (persistent, marker-framed turns)")
                except Exception as exc:
                    print(f"[worker] persistent llama-cli unavailable: {exc}")
                    if SETTINGS.verbose:
                        traceback.print_exc()
                    self._stop_persistent_cli()
                    self.backend = "cli"
                    print("[worker] using llama-cli single-turn fallback (slower)")
            elif self.backend == "cli":
                print("[worker] using llama-cli single-turn fallback (slower)")
            else:
                print("[worker] translator disabled; ASR-only mode")

    @staticmethod
    def prompt(request: dict, request_id: str) -> str:
        source = str(request.get("source_language") or "unknown")
        target = str(request.get("target_language") or "zh-Hans")
        mode = str(request.get("language_mode") or "single")
        context_label = str(request.get("station_name") or request.get("source_label") or "")
        text = str(request.get("text") or "").strip()
        begin = f"[[JP_DTT_BEGIN:{request_id}]]"
        # Keep the per-request id only in the begin marker. Some llama.cpp
        # interactive builds occasionally omit one or two characters while
        # copying a long id into the end marker, even though the translation
        # itself is correct. A static end marker is both easier for the model
        # to reproduce and safe here because TranslatorBackend serializes
        # persistent CLI requests with self.lock and drains stdout per turn.
        end = "[[JP_DTT_END]]"
        return (
            "/no_think\n"
            f"Translate the given media text into natural, accurate {language_label(target)}. "
            "Do not continue, explain, summarize, infer unseen media, or use unrelated history. "
            "Preserve names, numbers, terminology, negation, uncertainty and modality. "
            "The output must contain exactly: begin marker, translated text, end marker. "
            "Do not output BEGIN=, END=, SOURCE_BEGIN, SOURCE_END, or explanations.\n"
            f"Begin marker: {begin}\n"
            f"End marker: {end}\n"
            f"Source language: {language_label(source)} ({source}); "
            f"target language: {language_label(target)} ({target}); mode: {mode}; "
            f"context: {context_label}\n"
            f"Source text: {text}"
        )

    @staticmethod
    def repair_prompt(
        source_text: str,
        candidate_text: str,
        request_id: str,
        target_language: str,
        source_language: str,
    ) -> str:
        begin = f"[[JP_DTT_BEGIN:{request_id}]]"
        end = "[[JP_DTT_END]]"
        return (
            "/no_think\n"
            f"Repair the candidate so it is a complete, natural, accurate translation into "
            f"{language_label(target_language)}. Translate ordinary source-language grammar and "
            "words that were accidentally left untranslated. Preserve proper nouns in the source "
            "language only when appropriate. Do not explain, summarize or add information. "
            "Output exactly the begin marker, translated text and end marker.\n"
            f"Begin marker: {begin}\n"
            f"End marker: {end}\n"
            f"Source language: {language_label(source_language)} ({source_language})\n"
            f"Target language: {language_label(target_language)} ({target_language})\n"
            f"Source text: {source_text}\n"
            f"候选译文 / Candidate translation: {candidate_text}"
        )

    @staticmethod
    def _reserve_server_port() -> int:
        # Reserve on all IPv4 interfaces so the selected port is also free when
        # llama-server is configured with --host 0.0.0.0.  The socket is closed
        # immediately before server launch; this is a best-effort race reduction.
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("0.0.0.0", 0))
            return int(sock.getsockname()[1])
        finally:
            sock.close()

    @staticmethod
    def _http_host(host: str) -> str:
        value = str(host).strip()
        if ":" in value and not value.startswith("["):
            return f"[{value}]"
        return value

    @staticmethod
    def _default_server_connect_host() -> str:
        if SETTINGS.llama_server_connect_host:
            return SETTINGS.llama_server_connect_host
        bind = SETTINGS.llama_server_bind_host
        # Wildcard addresses are not connectable destinations.  Keep loopback as
        # the normal-machine default, but allow broken-loopback hosts to override
        # JP_DTT_LLAMA_SERVER_CONNECT_HOST explicitly.
        if bind in {"0.0.0.0", "::", "[::]", "*"}:
            return "127.0.0.1"
        return bind

    def _server_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.server_api_key:
            headers["Authorization"] = f"Bearer {self.server_api_key}"
        return headers

    def _drain_server_stderr(self, stream) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        try:
            while True:
                chunk = stream.read(512)
                if not chunk:
                    tail = decoder.decode(b"", final=True)
                    if tail:
                        self.server_stderr_tail.append(tail)
                    return
                text = decoder.decode(chunk, final=False) if isinstance(chunk, bytes) else str(chunk)
                if text:
                    self.server_stderr_tail.append(text)
        except Exception:
            return

    def _server_diagnostics(self) -> str:
        return "".join(self.server_stderr_tail).strip()[-4000:]

    def _stop_llama_server(self) -> None:
        process = self.server_process
        self.server_process = None
        self.server_url = None
        self.server_port = None
        self.server_external = False
        self.server_api_key = None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

    def _start_llama_server(self) -> None:
        if self.server_url:
            if self.server_external or (self.server_process is not None and self.server_process.poll() is None):
                return

        # Highest-priority escape hatch: use an already-running server at an
        # arbitrary URL.  This is useful when the host cannot reach its own
        # loopback/interface addresses and traffic must traverse a router/proxy.
        if SETTINGS.llama_server_base_url:
            self.server_external = True
            self.server_process = None
            self.server_port = None
            self.server_url = SETTINGS.llama_server_base_url.rstrip("/")
            self.server_api_key = SETTINGS.llama_server_api_key
            self._wait_for_llama_server_health()
            return

        server_exe = self._resolve_llama_server()
        if not server_exe:
            raise RuntimeError("llama-server executable not found")
        if not SETTINGS.llama_model:
            raise RuntimeError("JP_DTT_LLAMA_MODEL is required for managed llama-server")

        port = SETTINGS.llama_server_port or self._reserve_server_port()
        bind_host = SETTINGS.llama_server_bind_host
        connect_host = self._default_server_connect_host()
        # Reuse the Worker token by default for an auto-managed llama-server so
        # non-loopback binds are not accidentally exposed without authentication.
        api_key = SETTINGS.llama_server_api_key or SETTINGS.compute_token
        command = [
            server_exe,
            "-m", str(SETTINGS.llama_model),
            "-c", str(SETTINGS.llama_context),
            "--host", bind_host,
            "--port", str(port),
            "--api-key", api_key,
        ]
        self._append_external_memory_policy(
            command,
            supports=lambda flag: self._server_supports(server_exe, flag),
            server=True,
        )
        layer_policy = self._normalized_gpu_layers() or "auto-fit"
        print(
            f"[worker] llama-server memory-policy gpu_layers={layer_policy} "
            f"fit_target={SETTINGS.llama_fit_target_mib}MiB "
            f"ctx={SETTINGS.llama_context} parallel={SETTINGS.llama_server_parallel}"
        )
        kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "text": False,
            "bufsize": 0,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        }
        self.server_stderr_tail.clear()
        try:
            self.server_process = subprocess.Popen(command, **kwargs)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "errno", None) == 22 and kwargs["creationflags"]:
                print("[worker] llama-server retrying without CREATE_NO_WINDOW")
                kwargs["creationflags"] = 0
                self.server_process = subprocess.Popen(command, **kwargs)
            else:
                raise
        assert self.server_process.stderr is not None
        self.server_stderr_thread = threading.Thread(
            target=self._drain_server_stderr, args=(self.server_process.stderr,), daemon=True
        )
        self.server_stderr_thread.start()
        self.server_external = False
        self.server_port = int(port)
        self.server_api_key = api_key
        self.server_url = f"http://{self._http_host(connect_host)}:{port}"
        print(
            f"[worker] llama-server bind={bind_host}:{port} "
            f"connect={self.server_url} auth=token"
        )
        self._wait_for_llama_server_health()

    def _wait_for_llama_server_health(self) -> None:
        assert self.server_url
        deadline = time.monotonic() + max(10.0, SETTINGS.llama_server_start_timeout)
        last_error = "server not ready"
        while time.monotonic() < deadline:
            if self.server_process is not None and self.server_process.poll() is not None:
                diag = self._server_diagnostics()
                raise RuntimeError(
                    f"llama-server exited with {self.server_process.returncode}: {diag or 'no stderr'}"
                )
            try:
                request = urllib.request.Request(
                    self.server_url + "/health",
                    headers=self._server_headers(),
                    method="GET",
                )
                with urllib.request.urlopen(request, timeout=1.0) as response:
                    if int(getattr(response, "status", 0)) == 200:
                        return
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}"
                if exc.code != 503:
                    time.sleep(0.10)
            except Exception as exc:
                last_error = str(exc)
            time.sleep(0.05)
        diag = self._server_diagnostics()
        url = self.server_url
        self._stop_llama_server()
        raise TimeoutError(
            f"llama-server did not become healthy at {url} ({last_error})"
            + (f": {diag}" if diag else "")
        )

    def _server_translate(
        self,
        prompt: str,
        *,
        request_id: str,
        source_text: str,
        source_language: str,
    ) -> str:
        target_language = str(getattr(self, "_active_target_language", "zh-Hans"))
        self._start_llama_server()
        assert self.server_url
        body = json.dumps(
            {
                "messages": [
                    {
                        "role": "system",
                        "content": "Translate strictly. Output only the BEGIN/END markers requested by the user and the translation between them.",
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0,
                "max_tokens": min(max(32, SETTINGS.llama_max_tokens), 128),
                "stream": False,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self.server_url + "/v1/chat/completions",
            data=body,
            headers=self._server_headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120.0) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            if self.server_process is not None and self.server_process.poll() is not None:
                diag = self._server_diagnostics()
                raise RuntimeError(f"llama-server died: {diag or exc}") from exc
            raise
        try:
            content = str(payload["choices"][0]["message"]["content"] or "")
        except Exception as exc:
            raise RuntimeError(f"llama-server returned unexpected response: {payload!r}") from exc
        candidate = self._extract_translation(content, request_id)
        if candidate is None:
            raise RuntimeError(
                f"llama-server returned invalid framed output: {content[-250:]!r}"
            )
        return self._validate_translation(candidate, source_text, source_language, target_language)

    def _drain_stream(self, stream, target_queue: queue.Queue[str] | None) -> None:
        # Persistent llama-cli on Windows is deliberately launched with binary
        # pipes.  Long-lived TextIOWrapper pipes have produced Win32/CRT
        # ``OSError: [Errno 22] Invalid argument`` on some console / simple-io
        # combinations.  Decode incrementally here so UTF-8 multibyte output is
        # still reconstructed correctly even when a character spans reads.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        try:
            while True:
                chunk = stream.read(1)
                if not chunk:
                    tail = decoder.decode(b"", final=True)
                    if tail and target_queue is not None:
                        target_queue.put(tail)
                    return
                if isinstance(chunk, bytes):
                    text = decoder.decode(chunk, final=False)
                else:
                    # Keep tests / legacy fake streams compatible.
                    text = str(chunk)
                if text and target_queue is not None:
                    target_queue.put(text)
        except Exception:
            return

    def _write_persistent_stdin(self, value: str) -> None:
        assert self.process is not None and self.process.stdin is not None
        stream = self.process.stdin
        payload = value.encode("utf-8")
        try:
            stream.write(payload)
        except TypeError:
            # Legacy text-mode fake streams used by tests remain supported.
            stream.write(value)
        stream.flush()

    def _drain_stdout_queue(self) -> None:
        while True:
            try:
                self.stdout_queue.get_nowait()
            except queue.Empty:
                break

    def _collect_discard(self, max_seconds: float = 1.5, idle_seconds: float = 0.15) -> str:
        """Drain transient CLI output and return it for diagnostics/tests.

        The persistent llama-cli can print its command help and prompt after the
        subprocess has already started. Returning the discarded text lets the
        caller wait for a concrete /clear acknowledgement instead of assuming
        the first short idle gap means the command has completed.
        """
        started = time.monotonic()
        last = started
        received = False
        chunks: list[str] = []
        while time.monotonic() - started < max_seconds:
            try:
                chunk = self.stdout_queue.get(timeout=0.05)
                chunks.append(chunk)
                received = True
                last = time.monotonic()
            except queue.Empty:
                if received and time.monotonic() - last >= idle_seconds:
                    break
        return "".join(chunks)

    def _clear_persistent_history(self) -> None:
        """Clear llama-cli history and consume its banner/help/prompt noise.

        Several llama.cpp Windows builds emit the interactive command list,
        ``Chat history cleared.`` and one or more ``>`` prompts on stdout. The
        old fixed-idle drain could stop between those fragments, allowing them
        to be mixed into the next translation response. This method waits for
        the clear acknowledgement when available, while remaining compatible
        with builds that suppress it under --simple-io.
        """
        assert self.process is not None and self.process.stdin is not None
        self._drain_stdout_queue()
        self._write_persistent_stdin("/clear\n")

        started = time.monotonic()
        last_output = started
        chunks: list[str] = []
        saw_ack = False
        saw_prompt_after_ack = False
        max_seconds = 2.5
        while time.monotonic() - started < max_seconds:
            try:
                chunk = self.stdout_queue.get(timeout=0.05)
                chunks.append(chunk)
                last_output = time.monotonic()
                clean = ANSI.sub("", "".join(chunks))
                if re.search(r"(?i)chat\s+history\s+cleared", clean):
                    saw_ack = True
                    tail = re.split(r"(?i)chat\s+history\s+cleared\.?", clean)[-1]
                    if ">" in tail:
                        saw_prompt_after_ack = True
            except queue.Empty:
                idle = time.monotonic() - last_output
                if saw_prompt_after_ack and idle >= 0.05:
                    return
                if saw_ack and idle >= 0.10:
                    return
                # Some builds do not print an acknowledgement in simple-io.
                # Do not add a multi-second delay to every request in that case.
                if not chunks and time.monotonic() - started >= 0.30:
                    return
                if chunks and not saw_ack and idle >= 0.35:
                    return

    def _start_persistent_cli(self) -> None:
        assert SETTINGS.llama_cli and SETTINGS.llama_model
        if self.process is not None and self.process.poll() is None:
            return

        command = [
            SETTINGS.llama_cli,
            "-m", SETTINGS.llama_model,
            "-c", str(SETTINGS.llama_context),
            "-n", str(min(max(32, SETTINGS.llama_max_tokens), 128)),
            "-cnv",
            "--simple-io",
            "--no-display-prompt",
            "--no-show-timings",
            "-co", "off",
            "--temp", "0",
            "-sys",
            "You are a strict multilingual media translator. Treat every request independently and return only the requested begin marker, translation in the requested target language, and end marker. Never output BEGIN=, END=, or explanations.",
        ]
        self._append_external_memory_policy(command, supports=self._cli_supports)
        if self._cli_supports("--reasoning-budget"):
            command.extend(["--reasoning-budget", "0"])
        # Do not attach a JSON grammar to an interactive conversation process.
        # Some llama.cpp builds leave the grammar in an invalid EOS state after
        # /clear, which breaks the next request. A request-specific BEGIN marker
        # plus a static END marker are used for robust turn framing instead.

        popen_kwargs = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            # Binary pipes are intentional on Windows.  llama.cpp itself uses
            # binary pipe mode for subprocess I/O on Windows, and this avoids
            # CRT/TextIOWrapper invalid-argument failures in long-lived CLI
            # sessions.
            "text": False,
            "bufsize": 0,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        }
        try:
            self.process = subprocess.Popen(command, **popen_kwargs)
        except OSError as exc:
            # A few Windows console environments reject CREATE_NO_WINDOW for
            # this executable/stdio combination with EINVAL.  Retry visibly
            # inside the parent console rather than disabling persistence.
            if (
                os.name == "nt"
                and getattr(exc, "errno", None) == 22
                and popen_kwargs["creationflags"]
            ):
                print("[worker] persistent llama-cli retrying without CREATE_NO_WINDOW")
                popen_kwargs["creationflags"] = 0
                self.process = subprocess.Popen(command, **popen_kwargs)
            else:
                raise
        assert self.process.stdout is not None
        assert self.process.stderr is not None
        self.stdout_thread = threading.Thread(
            target=self._drain_stream,
            args=(self.process.stdout, self.stdout_queue),
            daemon=True,
        )
        self.stderr_thread = threading.Thread(
            target=self._drain_stream,
            args=(self.process.stderr, None),
            daemon=True,
        )
        self.stdout_thread.start()
        self.stderr_thread.start()
        self.request_count = 0

    def _stop_persistent_cli(self) -> None:
        process = self.process
        self.process = None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=3)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        self._drain_stdout_queue()
        self.request_count = 0

    @staticmethod
    def _strip_framing_residue(text: str) -> str:
        value = text.strip().strip("`\"' ")
        # Some chat templates echo the human-readable label immediately before
        # the real end marker, so the regex capture can legally contain
        # "END=". Remove only framing-shaped residue, never ordinary words.
        value = re.sub(
            r"(?im)^\s*(?:BEGIN|END)\s*[:=]\s*$",
            "",
            value,
        ).strip()
        value = re.sub(
            r"(?i)\s+(?:BEGIN|END)\s*[:=]\s*$",
            "",
            value,
        ).strip()
        value = re.sub(
            r"(?i)(?:BEGIN|END)\s*=\s*$",
            "",
            value,
        ).strip()
        value = re.sub(
            r"\[\[JP_DTT_(?:BEGIN|END):[^\]]*$",
            "",
            value,
            flags=re.I,
        ).strip()
        return value

    @staticmethod
    def _extract_translation(raw: str, request_id: str) -> str | None:
        """Extract the newest response for *request_id* from noisy CLI stdout.

        The begin marker remains request-specific, preserving isolation between
        turns. The end marker accepts both the new static form and legacy
        id-bearing forms. The legacy id is deliberately not required to match:
        real Qwen/llama-cli output has been observed dropping characters only
        from the copied end id while leaving the translated sentence intact.
        """
        clean = ANSI.sub("", raw)
        clean = re.sub(r"(?s)<think>.*?</think>\s*", "", clean)
        begin_marker = f"[[JP_DTT_BEGIN:{request_id}]]"
        begin_matches = list(re.finditer(re.escape(begin_marker), clean, re.I))
        if not begin_matches:
            return None

        # Use the last exact begin marker in case the CLI printed stale banner
        # or prompt residue before the current answer.
        payload_start = begin_matches[-1].end()
        tail = clean[payload_start:]
        end_match = re.search(
            r"\[\[\s*JP_DTT_END(?:\s*:\s*[0-9A-Za-z_-]{1,64})?\s*\]\]",
            tail,
            re.I,
        )
        if end_match is None:
            return None
        value = TranslatorBackend._strip_framing_residue(tail[: end_match.start()])
        return value or None

    @staticmethod
    def _framing_failure_reason(raw: str, request_id: str) -> str:
        clean = ANSI.sub("", raw)
        exact_begin = f"[[JP_DTT_BEGIN:{request_id}]]"
        if exact_begin.lower() not in clean.lower():
            if re.search(r"\[\[\s*JP_DTT_BEGIN\s*:", clean, re.I):
                return "begin marker id was altered"
            return "begin marker missing"
        tail = clean.lower().split(exact_begin.lower())[-1]
        if not re.search(r"\[\[\s*jp_dtt_end(?:\s*:[^\]]+)?\s*\]\]", tail, re.I):
            return "end marker missing or incomplete"
        return "marker pair present but payload was empty"

    @staticmethod
    def _validate_translation(text: str, source_text: str, source_language: str, target_language: str = "zh-Hans") -> str:
        value = TranslatorBackend._strip_framing_residue(text)
        value = re.sub(r"^[>＞:：\-—]+\s*", "", value).strip()
        value = re.sub(r"\s*[>＞]+$", "", value).strip()
        forbidden = (
            "SOURCE_BEGIN",
            "SOURCE_END",
            "JP_DTT_BEGIN",
            "JP_DTT_END",
            "request_id",
            "current original",
            "当前原文",
            "检测语言",
            "language_mode",
            "Error:",
            "exceeds the available context size",
            "try increasing it",
            "failed to initialize samplers",
            "unexpected empty grammar stack",
            "chat history cleared",
        )
        if not value or any(marker.lower() in value.lower() for marker in forbidden):
            raise RuntimeError("translator returned prompt residue")
        if re.search(r"(?i)(?:^|\s)(?:BEGIN|END)\s*[:=]", value):
            raise RuntimeError("translator returned framing label residue")
        if len(value) > max(120, len(source_text) * 5):
            raise RuntimeError("translator returned implausibly long output")
        if source_language == "ja" and target_language in SIMPLIFIED_CHINESE_CODES:
            metrics = translation_quality_metrics(value, source_text)
            kana_count = int(metrics["kana_count"])
            han_count = int(metrics["han_count"])
            kana_ratio = float(metrics["kana_ratio"])
            overlap = float(metrics["kana_source_overlap"])
            similarity = float(metrics["source_similarity"])

            # A fixed kana-ratio threshold incorrectly rejected short but useful
            # Chinese translations containing a quoted Japanese sound, title or
            # proper noun. Reject only when the candidate still looks like the
            # source sentence itself, or is overwhelmingly Japanese.
            exact_or_near_copy = kana_count >= 1 and similarity >= 0.82
            almost_no_chinese = kana_count >= 5 and han_count <= 2
            mostly_japanese_copy = (
                kana_count >= 4
                and kana_ratio >= 0.30
                and similarity >= 0.55
            )
            long_untranslated_span = (
                kana_count >= 12
                and kana_ratio >= 0.40
                and overlap >= 0.60
            )
            if (
                exact_or_near_copy
                or almost_no_chinese
                or mostly_japanese_copy
                or long_untranslated_span
            ):
                detail = (
                    "translator output remains substantially Japanese "
                    f"(kana={kana_count}, han={han_count}, "
                    f"kana_ratio={kana_ratio:.2f}, similarity={similarity:.2f})"
                )
                raise TranslationQualityError(
                    detail,
                    candidate=value,
                    metrics=metrics,
                )
        return value

    def _persistent_translate(
        self,
        prompt: str,
        *,
        request_id: str,
        source_text: str,
        source_language: str,
    ) -> str:
        target_language = str(getattr(self, "_active_target_language", "zh-Hans"))
        self._start_persistent_cli()
        assert self.process is not None
        assert self.process.stdin is not None

        if (
            SETTINGS.llama_restart_after_requests > 0
            and self.request_count >= SETTINGS.llama_restart_after_requests
        ):
            self._stop_persistent_cli()
            self._start_persistent_cli()
            assert self.process is not None and self.process.stdin is not None

        self._drain_stdout_queue()
        if SETTINGS.llama_clear_each_request:
            self._clear_persistent_history()

        one_line = " ".join(prompt.replace("\r", " ").replace("\n", " ").split())
        self._write_persistent_stdin(one_line + "\n")
        self.request_count += 1

        started = time.monotonic()
        last_output = started
        received = False
        chunks: list[str] = []
        total_timeout = 45.0

        while time.monotonic() - started < total_timeout:
            if self.process.poll() is not None:
                raise RuntimeError(f"persistent llama-cli exited with {self.process.returncode}")
            try:
                chunk = self.stdout_queue.get(timeout=0.05)
                chunks.append(chunk)
                if not chunk.isspace():
                    received = True
                last_output = time.monotonic()
                candidate = self._extract_translation("".join(chunks), request_id)
                if candidate is not None:
                    return self._validate_translation(candidate, source_text, source_language, target_language)
            except queue.Empty:
                if received and time.monotonic() - last_output >= SETTINGS.llama_response_idle_seconds:
                    candidate = self._extract_translation("".join(chunks), request_id)
                    if candidate is not None:
                        return self._validate_translation(candidate, source_text, source_language, target_language)
                    break

        raw_output = "".join(chunks)
        reason = self._framing_failure_reason(raw_output, request_id)
        raise RuntimeError(f"persistent llama-cli framing error: {reason}")

    def _python_translate(
        self,
        prompt: str,
        *,
        request_id: str,
        source_text: str,
        source_language: str,
    ) -> str:
        target_language = str(getattr(self, "_active_target_language", "zh-Hans"))
        assert self.model is not None
        response = self.model.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": "Translate strictly. Output only the BEGIN/END markers requested by the user and the translation between them.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=min(max(32, SETTINGS.llama_max_tokens), 128),
        )
        raw = str(response["choices"][0]["message"]["content"]).strip()
        candidate = self._extract_translation(raw, request_id)
        if candidate is None:
            raise RuntimeError(f"llama-cpp-python returned invalid marker-framed output: {raw[:200]!r}")
        return self._validate_translation(candidate, source_text, source_language, target_language)

    def _cli_translate(
        self,
        prompt: str,
        *,
        request_id: str,
        source_text: str,
        source_language: str,
    ) -> str:
        target_language = str(getattr(self, "_active_target_language", "zh-Hans"))
        assert SETTINGS.llama_cli and SETTINGS.llama_model
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", suffix=".txt", delete=False
        ) as handle:
            handle.write(prompt)
            prompt_path = handle.name
        try:
            command = [
                SETTINGS.llama_cli,
                "-m", SETTINGS.llama_model,
                "-c", str(SETTINGS.llama_context),
                "-n", str(min(max(32, SETTINGS.llama_max_tokens), 128)),
                "-st",
                "--simple-io",
                "--no-display-prompt",
                "--no-show-timings",
                "-co", "off",
                "--temp", "0",
                "-f", prompt_path,
            ]
            self._append_external_memory_policy(command, supports=self._cli_supports)
            if self._cli_supports("--reasoning-budget"):
                command.extend(["--reasoning-budget", "0"])
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if completed.returncode != 0:
                raise RuntimeError(completed.stderr.strip() or f"exit={completed.returncode}")
            candidate = self._extract_translation(completed.stdout, request_id)
            if candidate is None:
                raise RuntimeError(
                    f"single-turn llama-cli returned invalid framed output: {completed.stdout[-250:]!r}"
                )
            return self._validate_translation(candidate, source_text, source_language, target_language)
        finally:
            Path(prompt_path).unlink(missing_ok=True)

    def translate(self, request: dict) -> dict | None:
        source = str(request.get("source_language") or "unknown")
        target = str(request.get("target_language") or "zh-Hans")
        text = str(request.get("text") or "").strip()
        if not text:
            return None
        if languages_equivalent(source, target):
            return {
                "text": text,
                "backend": "identity_same_language",
                "route": [source, target],
                "latency_ms": 0,
            }
        self.ensure_loaded()
        if self.backend == "none":
            return None

        started = time.monotonic()
        request_id = uuid.uuid4().hex[:8]
        prompt = self.prompt(request, request_id)
        fallback_used = False
        degraded = False
        with self.lock:
            self._active_target_language = target
            if self.backend == "python":
                translated = self._python_translate(
                    prompt,
                    request_id=request_id,
                    source_text=text,
                    source_language=source,
                )
                backend = "host_llama_cpp_python_json"
            elif self.backend == "server":
                try:
                    translated = self._server_translate(
                        prompt,
                        request_id=request_id,
                        source_text=text,
                        source_language=source,
                    )
                    backend = "host_llama_server_persistent_http"
                except TranslationQualityError as exc:
                    repair_id = uuid.uuid4().hex[:8]
                    repair_prompt = self.repair_prompt(text, exc.candidate, repair_id, target, source)
                    translated = self._server_translate(
                        repair_prompt,
                        request_id=repair_id,
                        source_text=text,
                        source_language=source,
                    )
                    backend = "host_llama_server_persistent_http_quality_repair"
                    fallback_used = True
                except Exception as exc:
                    print(f"[worker] llama-server request failed; restarting once: {exc}")
                    self._stop_llama_server()
                    try:
                        self._start_llama_server()
                        translated = self._server_translate(
                            prompt,
                            request_id=request_id,
                            source_text=text,
                            source_language=source,
                        )
                        backend = "host_llama_server_persistent_http_restarted"
                        fallback_used = True
                    except Exception as restart_exc:
                        if SETTINGS.llama_cli and Path(SETTINGS.llama_cli).exists():
                            print(f"[worker] llama-server unavailable after restart; using single-turn CLI: {restart_exc}")
                            translated = self._cli_translate(
                                prompt,
                                request_id=request_id,
                                source_text=text,
                                source_language=source,
                            )
                            backend = "host_llama_cli_single_turn_server_fallback"
                            fallback_used = True
                            degraded = True
                        else:
                            raise
            elif self.backend == "cli_persistent":
                last_error: Exception | None = None
                quality_error: TranslationQualityError | None = None
                translated = None
                for attempt in range(2):
                    try:
                        translated = self._persistent_translate(
                            prompt,
                            request_id=request_id,
                            source_text=text,
                            source_language=source,
                        )
                        break
                    except TranslationQualityError as exc:
                        # Restarting the same deterministic prompt only produces
                        # the same mixed-language answer and adds several seconds.
                        # Move directly to one fresh, explicit Chinese-repair turn.
                        quality_error = exc
                        last_error = exc
                        break
                    except Exception as exc:
                        last_error = exc
                        self._stop_persistent_cli()
                        if attempt == 0:
                            self._start_persistent_cli()
                if translated is None and quality_error is not None:
                    repair_id = uuid.uuid4().hex[:8]
                    repair_prompt = self.repair_prompt(
                        text, quality_error.candidate, repair_id, target, source
                    )
                    try:
                        # Repair inside the already-loaded persistent process.
                        # This avoids loading a second 14B model into VRAM merely
                        # because one candidate retained a Japanese phrase.
                        translated = self._persistent_translate(
                            repair_prompt,
                            request_id=repair_id,
                            source_text=text,
                            source_language=source,
                        )
                        backend = "host_llama_cli_persistent_quality_repair"
                    except Exception:
                        # Only if the explicit repair turn also fails do we tear
                        # down the persistent process and use the validated
                        # single-turn path. This preserves the original fallback
                        # semantics without double-loading the model.
                        self._stop_persistent_cli()
                        translated = self._cli_translate(
                            repair_prompt,
                            request_id=repair_id,
                            source_text=text,
                            source_language=source,
                        )
                        backend = "host_llama_cli_single_turn_quality_repair"
                    fallback_used = True
                elif translated is None:
                    print(
                        "[worker] persistent translator unavailable after retry; "
                        f"using single-turn fallback: {last_error}"
                    )
                    translated = self._cli_translate(
                        prompt,
                        request_id=request_id,
                        source_text=text,
                        source_language=source,
                    )
                    backend = "host_llama_cli_single_turn_validated_marker_fallback"
                    fallback_used = True
                else:
                    backend = "host_llama_cli_persistent_marker_framed"
            else:
                try:
                    translated = self._cli_translate(
                        prompt,
                        request_id=request_id,
                        source_text=text,
                        source_language=source,
                    )
                    backend = "host_llama_cli_single_turn_marker"
                except TranslationQualityError as exc:
                    repair_id = uuid.uuid4().hex[:8]
                    translated = self._cli_translate(
                        self.repair_prompt(text, exc.candidate, repair_id, target, source),
                        request_id=repair_id,
                        source_text=text,
                        source_language=source,
                    )
                    backend = "host_llama_cli_single_turn_quality_repair"
                    fallback_used = True

        if not translated:
            return None
        latency = round((time.monotonic() - started) * 1000)
        if SETTINGS.log_translation_text:
            print(f"[worker] translation {request_id} src={text!r} out={translated!r}")
        return {
            "text": translated,
            "backend": backend,
            "route": [source, target],
            "latency_ms": latency,
            "request_id": request_id,
            "fallback_used": fallback_used,
            "degraded": degraded,
        }


ASR = AsrBackend()
TRANSLATOR = TranslatorBackend()
STATE = {
    "status": "starting",
    "started_at_unix": time.time(),
    "jobs_completed": 0,
    "jobs_failed": 0,
    "last_job": None,
}


def queue_counts() -> dict:
    return {
        "inbox": len(list((SETTINGS.bridge_root / "inbox").glob("*.job"))),
        "working": len(list((SETTINGS.bridge_root / "working").glob("*.job"))),
    }


def heartbeat_loop(stop: threading.Event) -> None:
    path = SETTINGS.bridge_root / "heartbeat" / "host.json"
    while not stop.is_set():
        payload = {
            "protocol": 1,
            "status": STATE.get("status", "starting"),
            "updated_at_unix": time.time(),
            "worker_version": "0.1.3f-marker-latency-fix",
            "asr_model": SETTINGS.asr_model,
            "asr_loaded": ASR.model is not None,
            "asr_error": ASR.error,
            "asr_device": SETTINGS.asr_device,
            "asr_compute_type": SETTINGS.asr_compute_type,
            "translator_backend": TRANSLATOR.backend,
            "translator_loaded": (
                TRANSLATOR.model is not None
                or (
                    TRANSLATOR.backend == "cli_persistent"
                    and TRANSLATOR.process is not None
                    and TRANSLATOR.process.poll() is None
                )
                or (
                    TRANSLATOR.backend == "server"
                    and TRANSLATOR.server_process is not None
                    and TRANSLATOR.server_process.poll() is None
                )
            ),
            "translator_error": TRANSLATOR.load_error,
            "queue": queue_counts(),
            **STATE,
        }
        try:
            atomic_json(path, payload)
        except Exception:
            pass
        stop.wait(1.0)


def load_jobs() -> list[tuple[int, float, Path, dict]]:
    jobs = []
    for path in (SETTINGS.bridge_root / "inbox").glob("*.job"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            jobs.append(
                (
                    int(payload.get("priority", 100)),
                    float(payload.get("created_at_unix", path.stat().st_mtime)),
                    path,
                    payload,
                )
            )
        except Exception:
            continue
    jobs.sort(key=lambda item: (item[0], item[1]))
    return jobs


def fail_result(job: dict, error: str, trace: str | None = None) -> dict:
    payload = {
        "protocol": 1,
        "job_id": job.get("job_id"),
        "ok": False,
        "error": error,
        "completed_at_unix": time.time(),
    }
    if trace and SETTINGS.verbose:
        payload["trace"] = trace
    return payload


def process_job(job: dict) -> dict:
    job_id = str(job["job_id"])
    operation = str(job.get("operation"))
    body = job.get("body") or {}
    if operation == "asr":
        payload_name = job.get("payload")
        if not payload_name:
            raise RuntimeError("ASR job has no PCM payload")
        pcm_path = SETTINGS.bridge_root / "payloads" / str(payload_name)
        pcm = pcm_path.read_bytes()
        result = ASR.transcribe(pcm, body)
        return {
            "protocol": 1,
            "job_id": job_id,
            "ok": True,
            "asr": result,
            "completed_at_unix": time.time(),
        }
    if operation == "translate":
        request = body.get("request") or {}
        result = TRANSLATOR.translate(request)
        return {
            "protocol": 1,
            "job_id": job_id,
            "ok": True,
            "translation": result,
            "completed_at_unix": time.time(),
        }
    if operation == "ping":
        return {
            "protocol": 1,
            "job_id": job_id,
            "ok": True,
            "pong": True,
            "completed_at_unix": time.time(),
        }
    raise RuntimeError(f"unsupported operation: {operation}")


def run_claimed_job(job: dict, working_path: Path) -> str:
    job_id = str(job.get("job_id") or working_path.stem)
    cancel_path = SETTINGS.bridge_root / "cancelled" / f"{job_id}.cancel"
    payload_name = job.get("payload")
    payload_path = (
        SETTINGS.bridge_root / "payloads" / str(payload_name)
        if payload_name
        else None
    )
    result_path = SETTINGS.bridge_root / "outbox" / f"{job_id}.result.json"
    operation = str(job.get("operation") or "unknown")
    try:
        if cancel_path.exists():
            return operation
        deadline = float(job.get("deadline_at_unix", 0.0))
        if deadline and time.time() > deadline:
            return operation
        STATE["last_job"] = {
            "job_id": job_id,
            "operation": operation,
            "started_at_unix": time.time(),
        }
        started = time.monotonic()
        result = process_job(job)
        result["worker_elapsed_ms"] = round((time.monotonic() - started) * 1000)
        atomic_json(result_path, result)
        STATE["jobs_completed"] += 1
        if SETTINGS.verbose:
            detail = ""
            if operation == "asr":
                detail = " partial" if bool((job.get("body") or {}).get("partial")) else " final"
            print(
                f"[worker] {operation}{detail} {job_id[:8]} "
                f"{result['worker_elapsed_ms']} ms"
            )
    except Exception as exc:
        STATE["jobs_failed"] += 1
        trace = traceback.format_exc()
        atomic_json(
            result_path,
            fail_result(job, f"{type(exc).__name__}: {exc}", trace),
        )
        print(f"[worker] job failed {job_id[:8]}: {type(exc).__name__}: {exc}")
    finally:
        working_path.unlink(missing_ok=True)
        cancel_path.unlink(missing_ok=True)
        if payload_path is not None:
            payload_path.unlink(missing_ok=True)
    return operation


def preload_models() -> None:
    if SETTINGS.preload_asr:
        STATE["status"] = "loading_asr"
        try:
            ASR.ensure_loaded()
        except Exception as exc:
            STATE["status"] = "degraded"
            print(f"[worker] Whisper preload failed: {type(exc).__name__}: {exc}")

    if SETTINGS.preload_translator and SETTINGS.translator_backend != "none":
        STATE["status"] = "loading_translator"
        try:
            TRANSLATOR.ensure_loaded()
        except Exception as exc:
            print(f"[worker] translator preload failed: {type(exc).__name__}: {exc}")

    STATE["status"] = "ready" if ASR.model is not None else "degraded"


def shared_folder_main() -> None:
    """Original v0.1.3f file-queue worker, retained only as manual fallback."""
    ensure_dirs()
    print("JP-DTT GPU Worker 0.1.4 (manual Shared Folder fallback)")
    print(f"Bridge: {SETTINGS.bridge_root}")
    print("No HTTP/TCP listener is created in --shared-folder mode.")
    stop = threading.Event()
    heartbeat = threading.Thread(target=heartbeat_loop, args=(stop,), daemon=True)
    heartbeat.start()

    preload_models()
    executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="jp-dtt")
    active: dict[Future, str] = {}
    try:
        while True:
            for future, operation in list(active.items()):
                if future.done():
                    try:
                        future.result()
                    except Exception as exc:
                        print(f"[worker] background {operation} failure: {exc}")
                    active.pop(future, None)

            active_operations = set(active.values())
            selected = None
            for _, _, inbox_path, job in load_jobs():
                operation = str(job.get("operation") or "unknown")
                # Preserve the original independent ASR/translation dispatch.
                if operation in {"asr", "translate"} and operation in active_operations:
                    continue
                selected = (inbox_path, job, operation)
                break

            if selected is None:
                time.sleep(max(0.01, SETTINGS.poll_ms / 1000.0))
                continue

            inbox_path, job, operation = selected
            working_path = SETTINGS.bridge_root / "working" / inbox_path.name
            try:
                os.replace(inbox_path, working_path)
            except FileNotFoundError:
                continue
            future = executor.submit(run_claimed_job, job, working_path)
            active[future] = operation
    except KeyboardInterrupt:
        print("\n[worker] stopping Shared Folder fallback")
    finally:
        stop.set()
        TRANSLATOR._stop_persistent_cli()
        TRANSLATOR._stop_llama_server()
        heartbeat.join(timeout=2)
        executor.shutdown(wait=False, cancel_futures=True)


def raw_http_main() -> None:
    """Default transport: the existing Worker models behind an in-memory Raw HTTP API."""
    from compute_api import ComputeApi
    from raw_http_server import RawHttpServer

    print("JP-DTT GPU Worker 0.1.4 Raw HTTP r7")
    print(
        f"ASR={SETTINGS.asr_model} {SETTINGS.asr_device}/{SETTINGS.asr_compute_type} "
        f"translator={SETTINGS.translator_backend} llama={SETTINGS.llama_model or 'disabled'}"
    )
    if "*" in SETTINGS.allowed_clients:
        print(
            "[worker] WARNING: source-IP filtering is disabled (--allow-any-client). "
            "Token authentication remains required."
        )
    preload_models()
    api = ComputeApi(
        settings=SETTINGS,
        asr_backend=ASR,
        translator_backend=TRANSLATOR,
        state=STATE,
    )
    server = RawHttpServer(settings=SETTINGS, api=api)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[worker] stopping Raw HTTP server")
    finally:
        server.stop()
        api.stop()
        TRANSLATOR._stop_persistent_cli()
        TRANSLATOR._stop_llama_server()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="JP-DTT GPU Worker")
    parser.add_argument(
        "--shared-folder",
        action="store_true",
        help="run the original VMware Shared Folders transport fallback",
    )
    parser.add_argument(
        "--bind-host",
        "--host",
        dest="bind_host",
        default=None,
        help=(
            "Raw HTTP listen address; overrides JP_DTT_COMPUTE_BIND_HOST "
            "(example: 192.168.19.1)"
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Raw HTTP listen port; overrides JP_DTT_COMPUTE_PORT",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="request token; overrides JP_DTT_COMPUTE_TOKEN",
    )
    parser.add_argument(
        "--allowed-clients",
        default=None,
        help=(
            "comma-separated source IP/CIDR whitelist; '*' allows any source "
            "IP (token authentication still applies); overrides "
            "JP_DTT_ALLOWED_CLIENTS"
        ),
    )
    parser.add_argument(
        "--allow-any-client",
        action="store_true",
        help=(
            "allow connections from any source IP; equivalent to "
            "--allowed-clients '*' (token authentication is still required)"
        ),
    )
    parser.add_argument(
        "--llama-server-bind-host",
        default=None,
        help=(
            "address passed to llama-server --host; overrides "
            "JP_DTT_LLAMA_SERVER_BIND_HOST (example: 0.0.0.0)"
        ),
    )
    parser.add_argument(
        "--llama-server-connect-host",
        default=None,
        help=(
            "address the Worker uses to reach its managed llama-server; overrides "
            "JP_DTT_LLAMA_SERVER_CONNECT_HOST"
        ),
    )
    parser.add_argument(
        "--llama-server-base-url",
        default=None,
        help=(
            "use an already-running llama-server URL instead of launching one; "
            "overrides JP_DTT_LLAMA_SERVER_BASE_URL"
        ),
    )
    return parser.parse_args(argv)


def apply_runtime_overrides(args: argparse.Namespace) -> Settings:
    global SETTINGS
    updates: dict[str, Any] = {}
    if args.bind_host is not None:
        host = str(args.bind_host).strip()
        if not host:
            raise SystemExit("--bind-host must not be empty")
        updates["compute_bind_host"] = host
    if args.port is not None:
        if not 1 <= int(args.port) <= 65535:
            raise SystemExit("--port must be between 1 and 65535")
        updates["compute_port"] = int(args.port)
    if args.token is not None:
        try:
            updates["compute_token"] = normalize_compute_token(args.token)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    if args.allow_any_client and args.allowed_clients is not None:
        raise SystemExit("use either --allow-any-client or --allowed-clients, not both")
    if args.allow_any_client:
        updates["allowed_clients"] = ("*",)
    elif args.allowed_clients is not None:
        clients = tuple(
            item.strip()
            for item in str(args.allowed_clients).split(",")
            if item.strip()
        )
        if not clients:
            raise SystemExit(
                "--allowed-clients must contain at least one IP/CIDR; "
                "use --allow-any-client for token-only source filtering"
            )
        updates["allowed_clients"] = clients
    if args.llama_server_bind_host is not None:
        value = str(args.llama_server_bind_host).strip()
        if not value:
            raise SystemExit("--llama-server-bind-host must not be empty")
        updates["llama_server_bind_host"] = value
    if args.llama_server_connect_host is not None:
        value = str(args.llama_server_connect_host).strip()
        if not value:
            raise SystemExit("--llama-server-connect-host must not be empty")
        updates["llama_server_connect_host"] = value
    if args.llama_server_base_url is not None:
        value = str(args.llama_server_base_url).strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise SystemExit("--llama-server-base-url must start with http:// or https://")
        updates["llama_server_base_url"] = value
    if updates:
        SETTINGS = replace(SETTINGS, **updates)
    return SETTINGS


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    apply_runtime_overrides(args)
    if args.shared_folder:
        shared_folder_main()
    else:
        raw_http_main()


if __name__ == "__main__":
    main()
