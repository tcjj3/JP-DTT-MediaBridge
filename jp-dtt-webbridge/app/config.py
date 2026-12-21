from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import socket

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


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_optional(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    app_name: str = "JP-DTT MediaBridge"
    version: str = "0.2.0-alpha24"
    host: str = os.getenv("JP_DTT_HOST", "127.0.0.1")
    port: int = int(os.getenv("JP_DTT_PORT", "5220"))
    request_timeout_seconds: float = float(
        os.getenv("JP_DTT_REQUEST_TIMEOUT", "20")
    )
    idle_session_seconds: int = int(
        os.getenv("JP_DTT_IDLE_SESSION_SECONDS", "1800")
    )
    verbose_access_log: bool = env_bool(
        "JP_DTT_VERBOSE_ACCESS_LOG",
        False,
    )
    user_agent: str = os.getenv(
        "JP_DTT_USER_AGENT",
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/150.0.0.0 Safari/537.36"
        ),
    )


    # Host compute transport. Raw HTTP is the default. The legacy VMware
    # Shared Folder queue remains available only as an explicit fallback.
    compute_transport: str = os.getenv("JP_DTT_COMPUTE_TRANSPORT", "http")
    compute_url: str = os.getenv(
        "JP_DTT_COMPUTE_URL",
        "http://127.0.0.1:5233",
    )
    compute_token: str = normalize_compute_token(
        os.getenv("JP_DTT_COMPUTE_TOKEN")
    )
    compute_client_id: str = os.getenv(
        "JP_DTT_COMPUTE_CLIENT_ID",
        f"webbridge-{socket.gethostname().lower()}",
    )
    compute_health_timeout: float = float(
        os.getenv("JP_DTT_COMPUTE_HEALTH_TIMEOUT", "1.5")
    )
    compute_status_cache_seconds: float = float(
        os.getenv("JP_DTT_COMPUTE_STATUS_CACHE_SECONDS", "2.0")
    )
    compute_http_fallback_shared_folder: bool = env_bool(
        "JP_DTT_COMPUTE_HTTP_FALLBACK_SHARED_FOLDER",
        False,
    )

    # Legacy Shared Folder settings, disabled unless selected or used as fallback.
    compute_bridge_enabled: bool = env_bool(
        "JP_DTT_COMPUTE_BRIDGE_ENABLED",
        False,
    )
    compute_bridge_root: str = os.getenv(
        "JP_DTT_COMPUTE_BRIDGE_ROOT",
        r"\\vmware-host\Shared Folders\JP-DTT-ComputeBridge",
    )
    compute_bridge_poll_ms: int = int(
        os.getenv("JP_DTT_COMPUTE_BRIDGE_POLL_MS", "40")
    )
    compute_bridge_heartbeat_timeout: float = float(
        os.getenv("JP_DTT_COMPUTE_BRIDGE_HEARTBEAT_TIMEOUT", "12.0")
    )
    compute_bridge_partial_timeout: float = float(
        os.getenv("JP_DTT_COMPUTE_BRIDGE_PARTIAL_TIMEOUT", "4.0")
    )
    compute_bridge_final_timeout: float = float(
        os.getenv("JP_DTT_COMPUTE_BRIDGE_FINAL_TIMEOUT", "45.0")
    )
    compute_bridge_translation_timeout: float = float(
        os.getenv("JP_DTT_COMPUTE_BRIDGE_TRANSLATION_TIMEOUT", "55.0")
    )

    # Language assistance is opt-in and imported lazily. Core playback works
    # even when no language dependencies or models are installed.
    language_enabled: bool = env_bool("JP_DTT_LANGUAGE_ENABLED", True)
    language_idle_seconds: int = int(
        os.getenv("JP_DTT_LANGUAGE_IDLE_SECONDS", "1800")
    )
    asr_model: str = os.getenv(
        "JP_DTT_ASR_MODEL",
        "large-v3-turbo",
    )
    asr_device: str = os.getenv("JP_DTT_ASR_DEVICE", "auto")
    asr_compute_type: str = os.getenv(
        "JP_DTT_ASR_COMPUTE_TYPE",
        "auto",
    )
    asr_model_root: str = os.getenv(
        "JP_DTT_ASR_MODEL_ROOT",
        str(PROJECT_ROOT / "models" / "whisper"),
    )
    asr_partial_enabled: bool = env_bool(
        "JP_DTT_ASR_PARTIAL_ENABLED",
        True,
    )
    asr_partial_interval_ms: int = int(
        os.getenv("JP_DTT_ASR_PARTIAL_INTERVAL_MS", "900")
    )
    asr_min_partial_ms: int = int(
        os.getenv("JP_DTT_ASR_MIN_PARTIAL_MS", "1000")
    )
    asr_max_utterance_seconds: float = float(
        os.getenv("JP_DTT_ASR_MAX_UTTERANCE_SECONDS", "18")
    )
    asr_vad_min_silence_ms: int = int(
        os.getenv("JP_DTT_ASR_VAD_MIN_SILENCE_MS", "300")
    )
    asr_language_detection_threshold: float = float(
        os.getenv("JP_DTT_ASR_LANGUAGE_DETECTION_THRESHOLD", "0.60")
    )
    asr_language_detection_segments: int = int(
        os.getenv("JP_DTT_ASR_LANGUAGE_DETECTION_SEGMENTS", "3")
    )
    asr_second_pass: bool = env_bool(
        "JP_DTT_ASR_AMBIGUOUS_SECOND_PASS",
        True,
    )
    asr_initial_prompt: str = os.getenv("JP_DTT_ASR_INITIAL_PROMPT", "")
    asr_hotwords: str = os.getenv("JP_DTT_ASR_HOTWORDS", "")
    asr_final_min_avg_logprob: float = float(
        os.getenv("JP_DTT_ASR_FINAL_MIN_AVG_LOGPROB", "-1.05")
    )
    asr_final_max_no_speech: float = float(
        os.getenv("JP_DTT_ASR_FINAL_MAX_NO_SPEECH", "0.78")
    )

    translation_target: str = os.getenv(
        "JP_DTT_TRANSLATION_TARGET",
        "zh-Hans",
    )
    translation_order: str = os.getenv(
        "JP_DTT_TRANSLATION_ORDER",
        "compute,remote,nllb",
    )
    translation_remote_base_url: str | None = env_optional(
        "JP_DTT_TRANSLATION_REMOTE_BASE_URL"
    )
    translation_remote_api_key: str | None = env_optional(
        "JP_DTT_TRANSLATION_REMOTE_API_KEY"
    )
    translation_remote_model: str | None = env_optional(
        "JP_DTT_TRANSLATION_REMOTE_MODEL"
    )
    translation_local_base_url: str | None = env_optional(
        "JP_DTT_TRANSLATION_LOCAL_BASE_URL"
    )
    translation_local_api_key: str | None = env_optional(
        "JP_DTT_TRANSLATION_LOCAL_API_KEY"
    )
    translation_local_model: str | None = env_optional(
        "JP_DTT_TRANSLATION_LOCAL_MODEL"
    )
    translation_timeout_seconds: float = float(
        os.getenv("JP_DTT_TRANSLATION_TIMEOUT", "4.0")
    )
    nllb_enabled: bool = env_bool("JP_DTT_NLLB_ENABLED", False)
    nllb_model: str = os.getenv(
        "JP_DTT_NLLB_MODEL",
        str(PROJECT_ROOT / "models" / "nllb-200-distilled-600M"),
    )
    nllb_device: str = os.getenv("JP_DTT_NLLB_DEVICE", "cpu")

    # Durable Practice Library. Media evidence is snapshotted into JSON; recent
    # ASR utterances can additionally be materialized as WAV assets when saved.
    practice_library_path: str = os.getenv(
        "JP_DTT_PRACTICE_LIBRARY_PATH",
        str(PROJECT_ROOT / "data" / "practice-library.json"),
    )
    practice_audio_cache_bytes: int = int(
        os.getenv("JP_DTT_PRACTICE_AUDIO_CACHE_BYTES", str(64 * 1024 * 1024))
    )
    # Alpha24 learner-answer recording. Browser capture is raw mono 16 kHz
    # PCM so the same ASR engine can assess it without adding an audio codec
    # dependency to the practice contract.
    practice_learner_audio_max_seconds: float = float(
        os.getenv("JP_DTT_PRACTICE_LEARNER_AUDIO_MAX_SECONDS", "45")
    )

    # Alpha16 SpeechRenderer / TTS. Speech is an output renderer over any
    # LanguageView; no global target language is implied. With no server-side
    # provider configured the Web UI can still use browser speechSynthesis.
    speech_provider: str = os.getenv("JP_DTT_SPEECH_PROVIDER", "auto")
    speech_remote_base_url: str | None = env_optional("JP_DTT_SPEECH_REMOTE_BASE_URL")
    speech_remote_api_key: str | None = env_optional("JP_DTT_SPEECH_REMOTE_API_KEY")
    speech_remote_model: str | None = env_optional("JP_DTT_SPEECH_REMOTE_MODEL")
    speech_default_voice: str = os.getenv("JP_DTT_SPEECH_DEFAULT_VOICE", "alloy")
    speech_timeout_seconds: float = float(os.getenv("JP_DTT_SPEECH_TIMEOUT_SECONDS", "60"))
    speech_cache_dir: str = os.getenv(
        "JP_DTT_SPEECH_CACHE_DIR",
        str(PROJECT_ROOT / "data" / "speech-cache"),
    )


    # Optional semantic corpus retrieval. Exact/morphology/reading search remains
    # fully functional when this layer is disabled. provider=auto prefers a
    # configured OpenAI-compatible embeddings endpoint, then a local Transformers
    # embedding model. No lexical fallback is mislabeled as semantic search.
    corpus_semantic_enabled: bool = env_bool("JP_DTT_CORPUS_SEMANTIC_ENABLED", True)
    corpus_semantic_provider: str = os.getenv("JP_DTT_CORPUS_SEMANTIC_PROVIDER", "auto")
    corpus_semantic_remote_base_url: str | None = env_optional("JP_DTT_CORPUS_SEMANTIC_REMOTE_BASE_URL")
    corpus_semantic_remote_api_key: str | None = env_optional("JP_DTT_CORPUS_SEMANTIC_REMOTE_API_KEY")
    corpus_semantic_remote_model: str | None = env_optional("JP_DTT_CORPUS_SEMANTIC_REMOTE_MODEL")
    corpus_semantic_local_model: str | None = env_optional("JP_DTT_CORPUS_SEMANTIC_LOCAL_MODEL")
    corpus_semantic_device: str = os.getenv("JP_DTT_CORPUS_SEMANTIC_DEVICE", "auto")
    corpus_semantic_batch_size: int = int(os.getenv("JP_DTT_CORPUS_SEMANTIC_BATCH_SIZE", "32"))
    corpus_semantic_min_score: float = float(os.getenv("JP_DTT_CORPUS_SEMANTIC_MIN_SCORE", "0.50"))
    corpus_graph_edge_min_score: float = float(os.getenv("JP_DTT_CORPUS_GRAPH_EDGE_MIN_SCORE", "0.68"))
    corpus_graph_cluster_min_score: float = float(os.getenv("JP_DTT_CORPUS_GRAPH_CLUSTER_MIN_SCORE", "0.82"))
    corpus_graph_max_neighbors: int = int(os.getenv("JP_DTT_CORPUS_GRAPH_MAX_NEIGHBORS", "8"))
    corpus_graph_max_expressions: int = int(os.getenv("JP_DTT_CORPUS_GRAPH_MAX_EXPRESSIONS", "2000"))
    # Alpha14 phrase/construction mining. This layer is evidence/navigation
    # metadata only; it never rewrites Corpus facts or claims parser truth.
    corpus_phrase_repeat_min_occurrences: int = int(os.getenv("JP_DTT_CORPUS_PHRASE_REPEAT_MIN_OCCURRENCES", "2"))
    corpus_phrase_repeat_min_chars: int = int(os.getenv("JP_DTT_CORPUS_PHRASE_REPEAT_MIN_CHARS", "3"))
    corpus_phrase_repeat_max_chars: int = int(os.getenv("JP_DTT_CORPUS_PHRASE_REPEAT_MAX_CHARS", "18"))
    corpus_phrase_max_phrases: int = int(os.getenv("JP_DTT_CORPUS_PHRASE_MAX_PHRASES", "2000"))
    corpus_phrase_max_source_views: int = int(os.getenv("JP_DTT_CORPUS_PHRASE_MAX_SOURCE_VIEWS", "1000"))
    # Alpha15 phrase-level semantic graph. Separate thresholds/cache from the
    # full-sentence Expression Graph so phrase semantics can evolve independently.
    corpus_phrase_graph_edge_min_score: float = float(os.getenv("JP_DTT_CORPUS_PHRASE_GRAPH_EDGE_MIN_SCORE", "0.68"))
    corpus_phrase_graph_cluster_min_score: float = float(os.getenv("JP_DTT_CORPUS_PHRASE_GRAPH_CLUSTER_MIN_SCORE", "0.82"))
    corpus_phrase_graph_max_neighbors: int = int(os.getenv("JP_DTT_CORPUS_PHRASE_GRAPH_MAX_NEIGHBORS", "8"))
    corpus_phrase_graph_max_phrases: int = int(os.getenv("JP_DTT_CORPUS_PHRASE_GRAPH_MAX_PHRASES", "2000"))

    # Durable per-media corpus. Unlike Practice Library this stores all indexed
    # media observations so they can be searched and reopened in context.
    corpus_library_path: str = os.getenv(
        "JP_DTT_CORPUS_LIBRARY_PATH",
        str(PROJECT_ROOT / "data" / "media-corpus.sqlite3"),
    )


settings = Settings()
