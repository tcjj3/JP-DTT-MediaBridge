from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.interpretation.service import InterpretationConfig, InterpretationService
from app.language.models import MediaTextUnit, TranslationResult, TranslationVariant
from app.language.session import LanguageSessionManager
from app.speech.service import SpeechService

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


class FakeTranslator:
    backend_id = "fake-semantic-partial"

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


def test_capabilities_expose_semantic_commit_as_experimental(tmp_path):
    speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
    service = InterpretationService(speech_service=speech)
    caps = service.capabilities()
    assert "semantic_phrase" in caps["commit_policies"]
    assert caps["semantic_commit"] is True
    assert caps["semantic_commit_is_experimental"] is True
    assert "source_lookahead" in caps["semantic_commit_strategy"]
    asyncio.run(speech.aclose())


def test_semantic_commit_without_punctuation_requires_lookahead_and_three_target_observations(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({
                "I went home": "家に帰った",
                "I went home and": "家に帰ったそして",
                "I went home and then": "家に帰ったそれから",
            })
            await service.configure(session, InterpretationConfig(
                enabled=True,
                target_language="ja",
                commit_policy="semantic_phrase",
                commit_delay_ms=0,
                semantic_agreement_rounds=3,
                semantic_source_lookahead_chars=6,
                semantic_min_source_chars=8,
            ))
            queue = session.events.subscribe()
            for rev, text in enumerate(("I went home", "I went home and", "I went home and then"), 1):
                assert await service.consider_partial(
                    session, cue_id="cue", revision=rev, text=text, source_language="en"
                )
                await asyncio.sleep(0.02)
            event = await _next_type(queue, "media.speech.commit")
            commit = event["commit"]
            assert commit["commit_policy"] == "semantic_phrase"
            assert commit["commit_kind"] == "semantic_phrase"
            assert commit["text"] == "家に帰った"
            assert commit["phrase"]["source_boundary"] == "semantic_lookahead"
            assert commit["phrase"]["agreement_rounds"] == 3
            assert commit["phrase"]["source_lookahead_chars"] >= 6
            assert commit["phrase"]["experimental"] is True
            stats = service.state(session.session_id).status()["stats"]
            assert stats["semantic_commits"] == 1
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_semantic_commit_does_not_fire_without_source_lookahead(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home": "家に帰った"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="semantic_phrase",
                commit_delay_ms=0, semantic_agreement_rounds=3, semantic_source_lookahead_chars=4,
            ))
            queue = session.events.subscribe()
            for rev in range(1, 4):
                await service.consider_partial(
                    session, cue_id="cue", revision=rev, text="I went home", source_language="en"
                )
                await asyncio.sleep(0.02)
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_semantic_guard_blocks_dangling_source_tail(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({
                "I want to": "私はしたい",
                "I want to go": "私はしたい、行く",
                "I want to go home": "私はしたい、家に帰る",
            })
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="semantic_phrase",
                commit_delay_ms=0, semantic_agreement_rounds=3, semantic_source_lookahead_chars=4,
                semantic_min_source_chars=4,
            ))
            queue = session.events.subscribe()
            for rev, text in enumerate(("I want to", "I want to go", "I want to go home"), 1):
                await service.consider_partial(session, cue_id="cue", revision=rev, text=text, source_language="en")
                await asyncio.sleep(0.02)
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
            assert service.state(session.session_id).semantic_guard_rejections >= 1
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_japanese_late_negation_breaks_target_prefix_and_prevents_early_commit(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({
                "明日は東京に行く": "明天去东京",
                "明日は東京に行くわけ": "明天去东京这件事",
                "明日は東京に行くわけではない": "并不是明天要去东京",
            })
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="zh-Hans", commit_policy="semantic_phrase",
                commit_delay_ms=0, semantic_agreement_rounds=3, semantic_source_lookahead_chars=5,
            ))
            queue = session.events.subscribe()
            for rev, text in enumerate(("明日は東京に行く", "明日は東京に行くわけ", "明日は東京に行くわけではない"), 1):
                await service.consider_partial(session, cue_id="cue", revision=rev, text=text, source_language="ja")
                await asyncio.sleep(0.02)
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())


def test_final_only_speaks_remainder_after_semantic_commit(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({
                "I went home": "家に帰った",
                "I went home and": "家に帰ったそして",
                "I went home and then": "家に帰ったそれから",
            })
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="semantic_phrase",
                commit_delay_ms=0, semantic_agreement_rounds=3, semantic_source_lookahead_chars=6,
                semantic_min_source_chars=8,
            ))
            queue = session.events.subscribe()
            for rev, text in enumerate(("I went home", "I went home and", "I went home and then"), 1):
                await service.consider_partial(session, cue_id="cue", revision=rev, text=text, source_language="en")
                await asyncio.sleep(0.02)
            first = await _next_type(queue, "media.speech.commit")
            assert first["commit"]["text"] == "家に帰った"

            final = MediaTextUnit(
                unit_id="cue", revision=4, stability="final", text="I went home and then slept.",
                source_language="en", language_probability=0.99, modality="audio", origin_kind="asr",
                translations={"ja": TranslationVariant(
                    target_language="ja", text="家に帰ったそれから寝た。", backend="test", route=("en", "ja")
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


def test_semantic_policy_is_exposed_in_web_and_extension_ui():
    html = (ROOT / "app" / "static" / "index.html").read_text("utf-8")
    popup = (EXTENSION / "popup.html").read_text("utf-8")
    offscreen = (EXTENSION / "offscreen.js").read_text("utf-8")
    assert 'value="semantic_phrase"' in html
    assert 'value="semantic_phrase"' in popup
    assert 'commit_policy: cfg.interpretationPolicy || "stable_phrase"' in offscreen
