from __future__ import annotations

from collections import Counter
from typing import Any

from app.config import settings


def _cap(
    capability_id: str,
    category: str,
    name: str,
    *,
    implementation: str,
    validation: str,
    since: str | None = None,
    notes: str = "",
    runtime: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "capability_id": capability_id,
        "category": category,
        "name": name,
        "implementation": implementation,
        "validation": validation,
        "since": since,
        "notes": notes,
        "runtime": dict(runtime or {}),
    }


def current_capabilities(app) -> dict[str, Any]:
    """Single current-version capability ledger.

    Historical version READMEs are intentionally not authoritative for the
    current product state. This registry keeps implementation state and
    validation state orthogonal so "code exists" is not confused with "the
    real device/browser/model path has been exercised".
    """

    speech = app.state.speech_service.capabilities() if hasattr(app.state, "speech_service") else {}
    interpretation = (
        app.state.interpretation_service.capabilities()
        if hasattr(app.state, "interpretation_service")
        else {}
    )
    corpus = getattr(app.state, "corpus_store", None)
    semantic_available = bool(getattr(corpus, "semantic_provider", None))

    items = [
        _cap("source.local_media", "source", "Local media source", implementation="implemented", validation="automated", since="alpha2"),
        _cap("source.browser_tab", "source", "Chromium tab capture", implementation="implemented", validation="needs_real_environment", since="alpha2", notes="Code path and static tests pass; real Chromium audio/TTS/display behavior must be exercised on the user's browser."),
        _cap("source.mpv", "source", "mpv external-player adapter", implementation="implemented", validation="partial_real_environment", since="alpha7", notes="Fake JSON IPC + real FFmpeg tested; Windows named-pipe and real mpv reopen/visual paths remain future completion work."),
        _cap("source.system_audio", "source", "System audio / loopback adapter", implementation="reserved", validation="not_started", notes="WASAPI/CoreAudio/PipeWire adapter remains to be implemented."),
        _cap("input.asr", "input", "Audio ASR", implementation="implemented", validation="automated", since="alpha1"),
        _cap("input.subtitle_track", "input", "Native/external subtitle text", implementation="implemented", validation="automated", since="alpha3"),
        _cap("input.dom_subtitle", "input", "DOM subtitle adapters", implementation="experimental", validation="needs_real_environment", since="alpha4", notes="Adapter contract exists; site-specific DOM behavior requires browser-site testing."),
        _cap("input.visual_contract", "input", "Visual/OCR/VLM MediaTextUnit ingest contract", implementation="implemented", validation="automated", since="alpha4"),
        _cap("input.visual_extractor", "input", "Frame capture + OCR/VLM extraction pipeline", implementation="reserved", validation="not_started", notes="The ingest contract exists, but the camera/frames -> OCR/VLM extractor is not implemented yet."),
        _cap("input.bitmap_subtitle", "input", "PGS/DVD bitmap subtitle OCR", implementation="reserved", validation="not_started"),
        _cap("timeline.calibration", "core", "Cross-clock timeline calibration", implementation="implemented", validation="automated", since="alpha6"),
        _cap("fusion.association", "core", "Evidence association/fusion", implementation="implemented", validation="automated", since="alpha5"),
        _cap("corpus.library", "corpus", "SQLite Media Corpus + search", implementation="implemented", validation="automated", since="alpha10"),
        _cap("corpus.selected", "corpus", "Selected-mode manual promotion", implementation="implemented", validation="automated", since="alpha22", notes="selected mode no longer means only 'do not auto-index'; chosen live evidence can be promoted to durable library storage."),
        _cap("corpus.semantic", "corpus", "Semantic search / expression graph", implementation="implemented", validation="provider_dependent", since="alpha12", runtime={"semantic_provider_configured": semantic_available}),
        _cap("corpus.phrase", "corpus", "Phrase mining + phrase semantic graph", implementation="implemented", validation="automated", since="alpha14"),
        _cap("practice.library", "practice", "Practice Library + Runner", implementation="implemented", validation="automated", since="alpha8"),
        _cap("practice.speech", "practice", "Speech renderer / TTS", implementation="implemented", validation="mixed", since="alpha16", runtime={"server_speech_available": bool(speech.get("server_speech_available")), "client_fallback": "browser-speech-synthesis"}),
        _cap("practice.export", "practice", "Export renderer", implementation="implemented", validation="automated", since="alpha22", notes="Exports selected LanguageView as UTF-8 text or structured JSON."),
        _cap("practice.language_enrichment", "practice", "Lazy missing-LanguageView enrichment", implementation="implemented", validation="automated", since="alpha23", notes="Missing requested Practice LanguageViews are generated on demand through the existing Translator and persisted in Practice Library."),
        _cap("practice.srs", "practice", "Spaced repetition / adaptive scheduling", implementation="implemented", validation="automated", since="alpha23", notes="Durable SM-2-like schedule state, adaptive Recipe recommendation, and review queue."),
        _cap("practice.learner_audio", "practice", "Learner microphone capture", implementation="implemented", validation="needs_real_environment", since="alpha24", notes="Raw browser microphone capture and upload path are implemented; real permission/device/browser capture must be exercised on the user machine."),
        _cap("practice.answer_asr", "practice", "Learner-answer ASR", implementation="implemented", validation="provider_dependent", since="alpha24", notes="Reuses the configured multilingual ASR engine on durable learner-audio attempts."),
        _cap("practice.answer_scoring", "practice", "Automatic transcript-agreement scoring", implementation="implemented", validation="automated", since="alpha24", notes="Default scorer measures ASR transcript agreement only; it does not claim pronunciation, phoneme, accent or prosody quality."),
        _cap("practice.pronunciation_scoring", "practice", "Pronunciation / prosody scoring provider", implementation="reserved", validation="not_started", notes="Provider contract is ready, but no pronunciation model is bundled or claimed."),
        _cap("practice.visual_asset", "practice", "Visual crop / persistent video clip assets", implementation="reserved", validation="not_started"),
        _cap("interpretation.final", "interpretation", "Final sentence speech commit", implementation="implemented", validation="automated", since="alpha17"),
        _cap("interpretation.stable_phrase", "interpretation", "Stable phrase speech commit", implementation="implemented", validation="automated", since="alpha18"),
        _cap("interpretation.semantic_phrase", "interpretation", "Semantic phrase speech commit", implementation="experimental", validation="automated_plus_smoke", since="alpha19"),
        _cap("interpretation.advisor", "interpretation", "Pluggable semantic commit advisors", implementation="implemented", validation="automated_plus_smoke", since="alpha20", runtime={"advisor_ids": [a.get("advisor_id") for a in interpretation.get("semantic_advisors", [])]}),
        _cap("interpretation.shadow", "interpretation", "Shadow advisor evaluation", implementation="implemented", validation="automated_plus_smoke", since="alpha21"),
        _cap("interpretation.shadow_persistence", "interpretation", "Persistent replay/benchmark corpus", implementation="reserved", validation="not_started"),
        _cap("scale.ann", "scale", "ANN/HNSW vector retrieval", implementation="reserved", validation="not_started"),
        _cap("language.dictionary_analyzer", "scale", "Dictionary-grade Japanese analyzer/readings", implementation="reserved", validation="not_started"),
    ]

    implementation_counts = Counter(item["implementation"] for item in items)
    validation_counts = Counter(item["validation"] for item in items)
    needs_real = [
        item["capability_id"]
        for item in items
        if item["validation"] in {"needs_real_environment", "partial_real_environment"}
    ]
    return {
        "version": settings.version,
        "ledger_version": 1,
        "contract": "implementation state and validation state are tracked independently",
        "implementation_states": ["implemented", "experimental", "reserved"],
        "validation_states": [
            "automated",
            "automated_plus_smoke",
            "provider_dependent",
            "mixed",
            "needs_real_environment",
            "partial_real_environment",
            "not_started",
        ],
        "summary": {
            "total": len(items),
            "by_implementation": dict(implementation_counts),
            "by_validation": dict(validation_counts),
            "needs_real_environment": needs_real,
        },
        "capabilities": items,
    }
