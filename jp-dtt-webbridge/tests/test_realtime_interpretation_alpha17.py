from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.interpretation.service import InterpretationConfig, InterpretationService
from app.language.models import MediaTextUnit, TemporalAnchor, TranslationVariant
from app.language.session import LanguageSessionManager
from app.speech.service import SpeechService


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


def _unit(unit_id: str, text: str = "Good morning.", *, active_translation: str = "おはようございます。"):
    unit = MediaTextUnit(
        unit_id=unit_id,
        revision=1,
        stability="final",
        text=text,
        source_language="en",
        language_probability=0.99,
        modality="subtitle",
        origin_kind="subtitle_track",
        temporal=TemporalAnchor(domain="media", start_ms=1000, end_ms=2200),
    )
    unit.translations["ja"] = TranslationVariant(
        target_language="ja",
        text=active_translation,
        backend="test",
        route=("en", "ja"),
    )
    return unit


async def _next_type(queue: asyncio.Queue, event_type: str, timeout: float = 1.0):
    while True:
        event = await asyncio.wait_for(queue.get(), timeout=timeout)
        queue.task_done()
        if event.get("type") == event_type:
            return event


def test_final_translation_becomes_irreversible_speech_commit_without_global_target_binding(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        interpretation = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("zh-Hans", "ja"),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            queue = session.events.subscribe()
            assert await manager.ingest_media_text(session.session_id, _unit("u1"), translate=False, active=True)
            await interpretation.configure(session, InterpretationConfig(
                enabled=True,
                target_language="ja",
                commit_delay_ms=0,
                original_audio_mode="duck",
            ))
            event = await _next_type(queue, "media.speech.commit")
            commit = event["commit"]
            assert commit["unit_id"] == "u1"
            assert commit["language"] == "ja"
            assert commit["text"] == "おはようございます。"
            assert commit["irreversible"] is True
            assert commit["audio_routing"]["original_audio_mode"] == "duck"
            assert commit["speech"]["client_fallback"] == "browser-speech-synthesis"
            # Subtitle target may be Chinese while speech independently consumes Japanese.
            assert session.target_languages == ("zh-Hans", "ja")
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_inactive_prefetched_subtitle_is_not_spoken_until_it_becomes_active(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        interpretation = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("ja",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            await interpretation.configure(session, InterpretationConfig(enabled=True, target_language="ja", commit_delay_ms=0))
            queue = session.events.subscribe()
            unit = _unit("future")
            assert await manager.ingest_media_text(session.session_id, unit, translate=False, active=False)
            await asyncio.sleep(0.03)
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
            assert await manager.ingest_media_text(session.session_id, unit, translate=False, active=True)
            event = await _next_type(queue, "media.speech.commit")
            assert event["commit"]["unit_id"] == "future"
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_commit_delay_rechecks_fusion_preferred_unit_before_speaking(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        interpretation = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
        try:
            session = await manager.create(
                source_kind="browser_tab",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("ja",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            # ASR-like evidence arrives first and is queued for speech.
            asr = MediaTextUnit(
                unit_id="asr",
                revision=1,
                stability="final",
                text="Good morning.",
                source_language="en",
                language_probability=0.95,
                modality="audio",
                origin_kind="asr",
                temporal=TemporalAnchor(domain="media", start_ms=1000, end_ms=2200),
                translations={"ja": _unit("x").translations["ja"]},
            )
            session.remember_media_unit(asr, active=True)
            await interpretation.configure(session, InterpretationConfig(enabled=True, target_language="ja", commit_delay_ms=80))
            queue = session.events.subscribe()
            # Before the irreversible commit, an official subtitle becomes the preferred evidence.
            subtitle = _unit("official")
            assert await manager.ingest_media_text(session.session_id, subtitle, translate=False, active=True)
            await asyncio.sleep(0.22)
            commits = [item for item in list(queue._queue) if item.get("type") == "media.speech.commit"]
            assert commits
            assert all(item["commit"]["unit_id"] != "asr" for item in commits)
            assert commits[-1]["commit"]["unit_id"] == "official"
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_timeline_reset_invalidates_pending_speech_and_publishes_reset(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        interpretation = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("ja",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            assert await manager.ingest_media_text(session.session_id, _unit("u"), translate=False, active=True)
            await interpretation.configure(session, InterpretationConfig(enabled=True, target_language="ja", commit_delay_ms=150))
            queue = session.events.subscribe()
            await manager.reset_timeline(session.session_id, "seek")
            reset = await _next_type(queue, "media.speech.reset")
            assert reset["reason"] == "seek"
            await asyncio.sleep(0.2)
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_interpretation_rejects_speech_language_not_requested_by_media_session(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        interpretation = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            try:
                await interpretation.configure(session, InterpretationConfig(enabled=True, target_language="ja"))
            except ValueError as exc:
                assert "not in MediaSession targets" in str(exc)
            else:
                raise AssertionError("expected target validation error")
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_web_and_extension_expose_realtime_interpretation_controls_and_ducking_path():
    html = (ROOT / "app" / "static" / "index.html").read_text("utf-8")
    web = (ROOT / "app" / "static" / "app.js").read_text("utf-8")
    popup = (EXTENSION / "popup.html").read_text("utf-8")
    popup_js = (EXTENSION / "popup.js").read_text("utf-8")
    offscreen = (EXTENSION / "offscreen.js").read_text("utf-8")

    assert 'id="interpretation-enabled"' in html
    assert 'id="interpretation-language"' in html
    assert 'id="interpretation-audio-mode"' in html
    assert 'message.type === "media.speech.commit"' in web
    assert "playbackGain.gain.setTargetAtTime" in web
    assert 'id="interpretation-enabled"' in popup
    assert "interpretationLanguage" in popup_js
    assert 'payload.type === "media.speech.commit"' in offscreen
    assert "source.connect(originalGain)" in offscreen
    assert "originalGain.gain.setTargetAtTime" in offscreen


def test_interpretation_router_contract_is_registered():
    main = (ROOT / "app" / "main.py").read_text("utf-8")
    router = (ROOT / "app" / "routers" / "interpretation.py").read_text("utf-8")
    assert "interpretation_router" in main
    assert 'prefix="/api/v1/interpretation"' in router
    assert '@router.put("/sessions/{session_id}")' in router
    assert '@router.post("/sessions/{session_id}/ack")' in router


def test_scheduler_drops_oldest_waiting_commit_when_queue_is_backlogged(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        interpretation = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("ja",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            await interpretation.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_delay_ms=100, queue_max=1, overflow_policy="drop_oldest"
            ))
            queue = session.events.subscribe()
            for idx in range(3):
                unit = _unit(f"u{idx}", text=f"Sentence {idx}.", active_translation=f"訳{idx}")
                unit.temporal = TemporalAnchor(domain="media", start_ms=idx * 5000, end_ms=idx * 5000 + 1200)
                assert await manager.ingest_media_text(session.session_id, unit, translate=False, active=True)
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.35)
            events = list(queue._queue)
            drops = [item for item in events if item.get("type") == "media.speech.dropped"]
            commits = [item["commit"]["unit_id"] for item in events if item.get("type") == "media.speech.commit"]
            assert any(item.get("reason") == "queue_full_drop_oldest" for item in drops)
            assert "u0" in commits
            assert "u2" in commits
            assert "u1" not in commits
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_playback_ack_is_reflected_in_scheduler_status(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        interpretation = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("ja",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            await manager.ingest_media_text(session.session_id, _unit("u"), translate=False, active=True)
            await interpretation.configure(session, InterpretationConfig(enabled=True, target_language="ja", commit_delay_ms=0))
            await asyncio.sleep(0.03)
            state = interpretation.state(session.session_id)
            assert state and state.last_commit_id
            await interpretation.acknowledge(session.session_id, state.last_commit_id, "started")
            await interpretation.acknowledge(session.session_id, state.last_commit_id, "ended")
            status = state.status()
            assert status["stats"]["acknowledged_started"] == 1
            assert status["stats"]["acknowledged_ended"] == 1
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())
