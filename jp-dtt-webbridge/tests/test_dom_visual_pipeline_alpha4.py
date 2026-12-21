from __future__ import annotations

import asyncio
import json
from pathlib import Path

from app.config import Settings
from app.language.models import MediaTextUnit, SpatialAnchor
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


def test_visual_only_session_accepts_external_visual_text_without_asr():
    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="browser_tab",
                source_label="visual-test",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=False,
                visual_text_enabled=True,
            )
            assert session.audio_speech_enabled is False
            assert session.subtitle_text_enabled is False
            assert session.visual_text_enabled is True
            assert len(session.tasks) == 1  # translation worker only

            unit = MediaTextUnit(
                unit_id="visual-1",
                revision=1,
                stability="final",
                text="東京駅",
                source_language="ja",
                language_probability=1.0,
                modality="visual",
                origin_kind="ocr",
                spatial=SpatialAnchor(
                    coordinate_space="viewport_normalized",
                    x=0.7,
                    y=0.1,
                    width=0.2,
                    height=0.08,
                ),
            )
            assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            stored = session.media_unit_store["visual-1"]
            assert stored.spatial is not None
            assert stored.spatial.x == 0.7
            assert session.stats.visual_text_units == 1
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_media_router_visual_text_is_real_ingest_boundary_not_501_placeholder():
    router = (ROOT / "app" / "routers" / "media.py").read_text(encoding="utf-8")
    assert "status_code=501" not in router
    assert "visual_text_enabled=payload.pipelines.visual_text" in router
    assert '("visual", session.visual_text_enabled)' in router
    assert '"dom_subtitle"' in router


def test_dom_subtitle_adapter_framework_is_transport_agnostic_and_not_site_locked():
    adapters = (EXTENSION / "dom-subtitle-adapters.js").read_text(encoding="utf-8")
    capture = (EXTENSION / "dom-subtitle-capture.js").read_text(encoding="utf-8")
    worker = (EXTENSION / "service-worker.js").read_text(encoding="utf-8")

    assert "MediaBridgeDomSubtitleAdapters" in adapters
    assert 'id: "generic_dom_caption"' in adapters
    assert "MutationObserver" in capture
    assert 'origin_kind: "dom_subtitle"' in capture
    assert 'coordinate_space: "viewport_normalized"' in capture
    assert "mediabridge.extractor.text.upsert" in capture
    assert "/api/v1/media/" not in capture
    assert "youtube.com" not in adapters.lower()
    assert "netflix.com" not in adapters.lower()
    assert '"dom-subtitle-adapters.js"' in worker
    assert '"dom-subtitle-capture.js"' in worker


def test_extension_dom_subtitles_are_independent_and_opt_in():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    popup_html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    popup_js = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    offscreen = (EXTENSION / "offscreen.js").read_text(encoding="utf-8")
    worker = (EXTENSION / "service-worker.js").read_text(encoding="utf-8")

    assert manifest["version"] == "0.2.0.22"
    assert 'id="dom-subtitles-enabled"' in popup_html
    assert "domSubtitlesEnabled: false" in popup_js
    assert "subtitlePipelineEnabled(cfg)" in offscreen
    assert "domSubtitlesEnabled === true" in worker
    assert "configureDomSubtitleCapture" in worker
    overlay = (EXTENSION / "content-overlay.js").read_text(encoding="utf-8")
    assert 'coordinate_space === "viewport_normalized"' in overlay
    assert 'className = "visual-item"' in overlay


def test_media_origin_model_recognizes_dom_subtitle_without_collapsing_to_ocr():
    models = (ROOT / "app" / "language" / "models.py").read_text(encoding="utf-8")
    assert '"dom_subtitle"' in models
    assert '"ocr"' in models
    assert 'MediaModality = Literal["audio", "subtitle", "visual", "text"]' in models
