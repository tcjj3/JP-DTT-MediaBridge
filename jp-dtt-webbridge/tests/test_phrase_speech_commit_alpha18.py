from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.interpretation.service import InterpretationConfig, InterpretationService
from app.language.models import MediaTextUnit, TemporalAnchor, TranslationResult, TranslationVariant
from app.language.session import LanguageSessionManager
from app.speech.service import SpeechService

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


class FakeTranslator:
    backend_id = "fake-partial"

    def __init__(self, mapping: dict[str, str]):
        self.mapping = mapping
        self.calls: list[str] = []

    async def translate(self, request):
        self.calls.append(request.text)
        text = self.mapping.get(request.text)
        if text is None:
            return None
        return TranslationResult(
            text=text,
            backend=self.backend_id,
            route=(request.source_language, request.target_language),
        )


async def _next_type(queue: asyncio.Queue, event_type: str, timeout: float = 1.0):
    while True:
        event = await asyncio.wait_for(queue.get(), timeout=timeout)
        queue.task_done()
        if event.get("type") == event_type:
            return event


def test_capabilities_expose_conservative_phrase_commit_contract(tmp_path):
    speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
    service = InterpretationService(speech_service=speech)
    caps = service.capabilities()
    assert "stable_phrase" in caps["commit_policies"]
    assert caps["phrase_level_commit"] is True
    assert "target_translation_agreement" in caps["phrase_commit_strategy"]
    assert "media.speech.divergence" in caps["event_types"]
    asyncio.run(speech.aclose())


def test_phrase_commit_requires_source_boundary_and_two_target_observations(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("ja",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home,": "家に帰った、"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="stable_phrase", commit_delay_ms=0
            ))
            queue = session.events.subscribe()
            assert await service.consider_partial(
                session, cue_id="cue", revision=1,
                text="I went home, and", source_language="en"
            )
            await asyncio.sleep(0.03)
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
            assert await service.consider_partial(
                session, cue_id="cue", revision=2,
                text="I went home, and then", source_language="en"
            )
            event = await _next_type(queue, "media.speech.commit")
            commit = event["commit"]
            assert commit["commit_kind"] == "phrase"
            assert commit["commit_policy"] == "stable_phrase"
            assert commit["text"] == "家に帰った、"
            assert commit["phrase"]["source_boundary"] == "explicit_clause_delimiter"
            assert session.translator.calls == ["I went home,", "I went home,"]
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_partial_without_explicit_clause_boundary_is_never_spoken(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            translator = FakeTranslator({"明日は東京に行く": "明天去东京"})
            session.translator = translator
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="zh-Hans", commit_policy="stable_phrase", commit_delay_ms=0
            ))
            queue = session.events.subscribe()
            assert not await service.consider_partial(
                session, cue_id="cue", revision=1, text="明日は東京に行く", source_language="ja"
            )
            await asyncio.sleep(0.03)
            assert translator.calls == []
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_final_translation_only_speaks_uncommitted_remainder(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home,": "家に帰った、"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="stable_phrase", commit_delay_ms=0
            ))
            queue = session.events.subscribe()
            await service.consider_partial(session, cue_id="cue", revision=1, text="I went home, and", source_language="en")
            await service.consider_partial(session, cue_id="cue", revision=2, text="I went home, and then", source_language="en")
            phrase = await _next_type(queue, "media.speech.commit")
            assert phrase["commit"]["text"] == "家に帰った、"

            final = MediaTextUnit(
                unit_id="cue", revision=3, stability="final", text="I went home, and then slept.",
                source_language="en", language_probability=0.99, modality="audio", origin_kind="asr",
                temporal=TemporalAnchor(domain="capture", start_ms=0, end_ms=3000),
                translations={"ja": TranslationVariant(
                    target_language="ja", text="家に帰った、それから寝た。", backend="test", route=("en", "ja")
                )},
            )
            session.remember_media_unit(final, active=True)
            assert await service.consider_unit(session, "cue")
            tail = await _next_type(queue, "media.speech.commit")
            assert tail["commit"]["commit_kind"] == "final_remainder"
            assert tail["commit"]["text"] == "それから寝た。"
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_final_divergence_emits_event_and_restates_final_by_default(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home,": "家に帰った、"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="stable_phrase", commit_delay_ms=0,
                divergence_policy="restate_final",
            ))
            queue = session.events.subscribe()
            await service.consider_partial(session, cue_id="cue", revision=1, text="I went home, and", source_language="en")
            await service.consider_partial(session, cue_id="cue", revision=2, text="I went home, but", source_language="en")
            await _next_type(queue, "media.speech.commit")
            final = MediaTextUnit(
                unit_id="cue", revision=3, stability="final", text="I did not go home after all.",
                source_language="en", language_probability=0.99, modality="audio", origin_kind="asr",
                translations={"ja": TranslationVariant(
                    target_language="ja", text="結局、家には帰らなかった。", backend="test", route=("en", "ja")
                )},
            )
            session.remember_media_unit(final, active=True)
            assert await service.consider_unit(session, "cue")
            divergence = await _next_type(queue, "media.speech.divergence")
            assert divergence["reason"] == "final_translation_diverged_from_spoken_prefix"
            correction = await _next_type(queue, "media.speech.commit")
            assert correction["commit"]["commit_kind"] == "final_restate"
            assert correction["commit"]["correction"] is True
            assert correction["commit"]["text"] == "結局、家には帰らなかった。"
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_timeline_reset_clears_phrase_tracker(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home,": "家に帰った、"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="stable_phrase", commit_delay_ms=0
            ))
            await service.consider_partial(session, cue_id="cue", revision=1, text="I went home, and", source_language="en")
            await asyncio.sleep(0.03)
            assert service.state(session.session_id).partial_trackers
            await manager.reset_timeline(session.session_id, "seek")
            assert service.state(session.session_id).partial_trackers == {}
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_asr_partial_path_and_clients_expose_phrase_policy():
    session_py = (ROOT / "app" / "language" / "session.py").read_text("utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text("utf-8")
    app_js = (ROOT / "app" / "static" / "app.js").read_text("utf-8")
    popup = (EXTENSION / "popup.html").read_text("utf-8")
    popup_js = (EXTENSION / "popup.js").read_text("utf-8")
    offscreen = (EXTENSION / "offscreen.js").read_text("utf-8")
    assert "interpretation_service.consider_partial" in session_py
    assert 'id="interpretation-policy"' in html
    assert 'value="stable_phrase"' in html
    assert 'localStorage.getItem("jp-dtt-interpretation-policy")' in app_js
    assert 'id="interpretation-policy"' in popup
    assert 'interpretationPolicy: "stable_phrase"' in popup_js
    assert 'commit_policy: cfg.interpretationPolicy || "stable_phrase"' in offscreen
    assert 'payload.type === "media.speech.divergence"' in offscreen
