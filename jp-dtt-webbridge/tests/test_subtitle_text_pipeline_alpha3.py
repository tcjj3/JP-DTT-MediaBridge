from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.language.models import MediaTextUnit, TemporalAnchor, TranslationResult
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


class FakeTranslator:
    def status(self) -> dict:
        return {"order": ["fake"], "configured": ["fake"], "providers": {}}

    async def translate(self, request):
        return TranslationResult(
            text=f"{request.target_language}:{request.text}",
            backend="fake",
            route=(request.source_language, request.target_language),
            latency_ms=1,
        )


def test_subtitle_only_session_does_not_require_audio_asr_pipeline():
    async def run():
        manager = LanguageSessionManager(Settings())
        manager.translator = FakeTranslator()
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="movie.mp4",
                source_language_mode="auto",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            assert session.audio_speech_enabled is False
            assert session.subtitle_text_enabled is True
            # Only the generic translation worker is needed for subtitle-only mode.
            assert len(session.tasks) == 1
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_subtitle_text_unit_uses_generic_translation_queue_and_reuses_translation():
    async def run():
        manager = LanguageSessionManager(Settings())
        manager.translator = FakeTranslator()
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="movie.mp4",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans", "en"),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            unit = MediaTextUnit(
                unit_id="sub-1",
                revision=1,
                stability="final",
                text="明日は雨です。",
                source_language=None,
                language_probability=None,
                modality="subtitle",
                origin_kind="subtitle_track",
                temporal=TemporalAnchor(domain="media", start_ms=1000, end_ms=2500),
                track_id="sidecar-ja",
            )
            assert await manager.ingest_media_text(session.session_id, unit)
            await asyncio.wait_for(session.translation_queue.join(), timeout=2)

            stored = session.media_unit_store["sub-1"]
            assert stored.source_language == "ja"
            assert stored.translations["zh-Hans"].text == "zh-Hans:明日は雨です。"
            assert stored.translations["en"].text == "en:明日は雨です。"
            assert stored.metadata["active"] is True

            # Re-entering the same cue after seek preserves cached variants and
            # therefore does not enqueue the same translation again.
            assert await manager.remove_media_text(session.session_id, "sub-1")
            assert stored.metadata["active"] is False
            assert await manager.ingest_media_text(session.session_id, unit)
            assert session.translation_queue.qsize() == 0
            assert session.media_unit_store["sub-1"].translations["en"].text.startswith("en:")
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_media_router_exposes_generic_text_ingest_and_subtitle_only_pipeline():
    router = (ROOT / "app" / "routers" / "media.py").read_text(encoding="utf-8")
    assert '@router.post("/sessions/{session_id}/ingest/text")' in router
    assert '@router.websocket("/sessions/{session_id}/ingest/text/ws")' in router
    assert '@router.delete("/sessions/{session_id}/ingest/text/{unit_id}")' in router
    assert 'payload.pipelines.audio_speech' in router
    assert 'payload.pipelines.subtitle_tracks' in router
    assert 'payload.pipelines.visual_text' in router
    assert 'audio_speech_enabled=payload.pipelines.audio_speech' in router
    assert 'subtitle_text_enabled=payload.pipelines.subtitle_tracks' in router


def test_web_player_has_sidecar_subtitle_extractor_and_independent_pipeline_switches():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    app = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    parser = (ROOT / "app" / "static" / "subtitle-parser.js").read_text(encoding="utf-8")
    assert 'id="subtitle-file"' in html
    assert 'id="audio-pipeline-enabled"' in html
    assert 'id="subtitle-pipeline-enabled"' in html
    assert 'subtitle-parser.js' in html
    assert 'origin_kind: "subtitle_track"' in app
    assert 'modality: "subtitle"' in app
    assert 'MediaBridgeSubtitles' in parser
    assert 'parseAss' in parser
    assert 'parseSrtOrVtt' in parser


def test_browser_extension_captures_native_text_tracks_without_site_specific_css():
    import json

    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    worker = (EXTENSION / "service-worker.js").read_text(encoding="utf-8")
    offscreen = (EXTENSION / "offscreen.js").read_text(encoding="utf-8")
    capture = (EXTENSION / "subtitle-capture.js").read_text(encoding="utf-8")
    overlay = (EXTENSION / "content-overlay.js").read_text(encoding="utf-8")
    popup = (EXTENSION / "popup.html").read_text(encoding="utf-8")

    assert manifest["manifest_version"] == 3
    assert 'dom-subtitle-adapters.js' in worker
    assert 'subtitle-capture.js' in worker
    assert 'mediabridge.extractor.text.upsert' in capture
    assert 'mediabridge.extractor.text.remove' in capture
    assert '/api/v1/media/' not in capture  # extractor stays transport-agnostic
    assert 'track.activeCues' in capture
    assert 'track.mode === "disabled"' in capture
    assert 'querySelectorAll("video, audio")' in capture
    assert 'subtitle_tracks: subtitlePipelineEnabled(cfg)' in offscreen
    assert 'mediabridge.text.upsert' in offscreen
    assert 'media.text.remove' in offscreen
    assert 'event.type === "media.text.remove"' in overlay
    assert 'audio-speech-enabled' in popup
    assert 'subtitle-tracks-enabled' in popup
