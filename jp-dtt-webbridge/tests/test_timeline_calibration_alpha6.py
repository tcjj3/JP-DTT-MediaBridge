from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.language.association import score_association
from app.language.models import MediaTextUnit, TemporalAnchor
from app.language.session import LanguageSessionManager
from app.language.timeline import TimelineCalibrationStore, TimelineSample


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


def _unit(unit_id: str, text: str, *, origin: str, domain: str, start_ms: int, end_ms: int):
    return MediaTextUnit(
        unit_id=unit_id,
        revision=1,
        stability="final",
        text=text,
        source_language="ja",
        language_probability=0.99,
        modality="audio" if origin == "asr" else "subtitle",
        origin_kind=origin,
        temporal=TemporalAnchor(domain=domain, start_ms=start_ms, end_ms=end_ms),
    )


def test_clock_domain_calibration_maps_capture_to_media_and_inverse():
    store = TimelineCalibrationStore()
    for capture_ms, media_ms in [(1000, 11000), (2000, 12000), (3000, 13000), (4000, 14000)]:
        state, discontinuity = store.add(TimelineSample(
            source_domain="capture",
            source_ms=capture_ms,
            target_domain="media",
            target_ms=media_ms,
            playback_rate=1.0,
        ))
        assert discontinuity is False
    assert state.stable is True
    mapped = store.map_anchor(TemporalAnchor("capture", 2500, 3200), "media")
    assert mapped is not None
    assert abs(mapped.start_ms - 12500) <= 2
    assert abs(mapped.end_ms - 13200) <= 2
    inverse = store.map_anchor(TemporalAnchor("media", 12500, 13200), "capture")
    assert inverse is not None
    assert abs(inverse.start_ms - 2500) <= 2


def test_seek_starts_new_calibration_generation_instead_of_warping_old_map():
    store = TimelineCalibrationStore()
    for capture_ms, media_ms in [(0, 5000), (1000, 6000), (2000, 7000)]:
        state, _ = store.add(TimelineSample("capture", capture_ms, "media", media_ms))
    assert state.stable
    old_generation = state.generation
    state, discontinuity = store.add(TimelineSample(
        "capture", 2500, "media", 42000, discontinuity_hint=True
    ))
    assert discontinuity is True
    assert state.generation == old_generation + 1
    assert state.sample_count == 1
    assert state.stable is False


def test_calibrated_time_enables_cross_clock_near_equivalent_association():
    asr = _unit(
        "asr-1",
        "私は東京に行きます",
        origin="asr",
        domain="capture",
        start_ms=2000,
        end_ms=3500,
    )
    subtitle = _unit(
        "sub-1",
        "私は東京へ行きます",
        origin="subtitle_track",
        domain="media",
        start_ms=12000,
        end_ms=13500,
    )
    assert score_association(asr, subtitle) is None

    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="browser_tab",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            session.remember_media_unit(asr, active=True)
            assert await manager.ingest_media_text(session.session_id, subtitle, translate=False)
            assert len(session.association_groups) == 0

            for capture_ms, media_ms in [(1000, 11000), (2000, 12000), (3000, 13000), (4000, 14000)]:
                result = await manager.ingest_timeline_sample(
                    session.session_id,
                    TimelineSample("capture", capture_ms, "media", media_ms, playback_rate=1.0),
                )
                assert result is not None
            assert len(session.association_groups) == 1
            group = next(iter(session.association_groups.values()))
            assert set(group.member_unit_ids) == {"asr-1", "sub-1"}
            assert group.relation == "near_equivalent"
            assert session.stats.timeline_reassociations >= 1
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_timeline_reset_clears_old_clock_mapping():
    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="local_media",
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            for capture_ms, media_ms in [(0, 10000), (1000, 11000), (2000, 12000)]:
                await manager.ingest_timeline_sample(
                    session.session_id,
                    TimelineSample("capture", capture_ms, "media", media_ms),
                )
            assert session.timeline_calibration.snapshot()
            assert await manager.reset_timeline(session.session_id, "seek")
            assert session.timeline_calibration.snapshot() == []
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_router_exposes_generic_timeline_ingest_and_open_clock_domains():
    router = (ROOT / "app" / "routers" / "media.py").read_text(encoding="utf-8")
    models = (ROOT / "app" / "language" / "models.py").read_text(encoding="utf-8")
    assert '@router.post("/sessions/{session_id}/timeline/samples")' in router
    assert '"timeline_ingest_url"' in router
    assert "TimelineCalibrationSampleRequest" in router
    assert "TemporalDomain = str" in models


def test_browser_extension_probes_media_clock_and_counts_backend_pcm_samples():
    worker = (EXTENSION / "service-worker.js").read_text(encoding="utf-8")
    offscreen = (EXTENSION / "offscreen.js").read_text(encoding="utf-8")
    probe = (EXTENSION / "timeline-probe.js").read_text(encoding="utf-8")
    assert '"timeline-probe.js"' in worker
    assert 'type: "mediabridge.timeline.sample"' in worker
    assert 'type: "mediabridge.extractor.timeline.sample"' in probe
    assert "media.currentTime" in probe
    assert "backendCaptureSamples" in offscreen
    assert 'source_domain: "capture"' in offscreen
    assert 'target_domain: "media"' in offscreen
    assert 'payload.type === "media.association.upsert"' in offscreen


def test_web_player_reports_capture_to_media_clock_samples_and_backpressure_bytes():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    router = (ROOT / "app" / "routers" / "media.py").read_text(encoding="utf-8")
    assert "languageAudioSentSamples" in js
    assert "sampleTimelineCalibration" in js
    assert "languageTimelineIngestUrl" in js
    assert 'source_domain: "capture"' in js
    assert 'target_domain: "media"' in js
    assert '"dropped_bytes": len(data)' in router
