from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.config import Settings
from app.interpretation.advisors import SemanticCommitContext, SemanticCommitDecision
from app.interpretation.service import InterpretationConfig, InterpretationService
from app.language.models import TranslationResult
from app.language.session import LanguageSessionManager
from app.speech.service import SpeechService

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


class FakeTranslator:
    backend_id = "fake-alpha20"

    def __init__(self, mapping: dict[str, str]):
        self.mapping = mapping

    async def translate(self, request):
        value = self.mapping.get(request.text)
        if value is None:
            return None
        return TranslationResult(text=value, backend=self.backend_id, route=(request.source_language, request.target_language))


class AlwaysAllowAdvisor:
    advisor_id = "test-always-allow"
    display_name = "Test always allow"

    def __init__(self, score: float = 0.95, *, include_prefixes: bool = True):
        self.score = score
        self.include_prefixes = include_prefixes
        self.contexts: list[SemanticCommitContext] = []

    def capabilities(self):
        return {
            "advisor_id": self.advisor_id,
            "display_name": self.display_name,
            "kind": "test",
            "requires_network": False,
            "requires_model": False,
        }

    async def evaluate(self, context: SemanticCommitContext) -> SemanticCommitDecision:
        self.contexts.append(context)
        latest = context.observations[-1]
        return SemanticCommitDecision(
            allow=True,
            score=self.score,
            advisor_id=self.advisor_id,
            stable_source=latest.source_text if self.include_prefixes else "",
            stable_target=latest.translation if self.include_prefixes else "",
            reason="test_override",
            evidence=("custom_advisor_selected",),
            metadata={"source_boundary": "advisor_test", "experimental": True},
        )




class InventedTargetAdvisor(AlwaysAllowAdvisor):
    advisor_id = "test-invented-target"
    display_name = "Test invented target"

    async def evaluate(self, context: SemanticCommitContext) -> SemanticCommitDecision:
        self.contexts.append(context)
        latest = context.observations[-1]
        return SemanticCommitDecision(
            allow=True,
            score=0.99,
            advisor_id=self.advisor_id,
            stable_source=latest.source_text,
            stable_target="これは観測されていない翻訳",
            reason="invented_text",
        )


async def _next_type(queue: asyncio.Queue, event_type: str, timeout: float = 1.0):
    while True:
        event = await asyncio.wait_for(queue.get(), timeout=timeout)
        queue.task_done()
        if event.get("type") == event_type:
            return event


def test_capabilities_expose_advisor_registry_and_builtin_contract(tmp_path):
    speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
    service = InterpretationService(speech_service=speech)
    caps = service.capabilities()
    ids = {item["advisor_id"] for item in caps["semantic_advisors"]}
    assert "builtin-heuristic-v1" in ids
    assert caps["default_semantic_advisor_id"] == "builtin-heuristic-v1"
    assert "scheduler owns" in caps["semantic_commit_advisor_contract"]
    asyncio.run(speech.aclose())


def test_unknown_advisor_id_is_rejected_at_configuration(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        service = InterpretationService(speech_service=speech)
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            with pytest.raises(ValueError, match="unknown semantic_advisor_id"):
                await service.configure(session, InterpretationConfig(
                    enabled=True, target_language="ja", commit_policy="semantic_phrase",
                    semantic_advisor_id="missing-advisor",
                ))
        finally:
            await manager.close_all()
            await speech.aclose()
    asyncio.run(run())


def test_custom_advisor_can_replace_builtin_semantic_gate(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        advisor = AlwaysAllowAdvisor()
        service = InterpretationService(speech_service=speech, semantic_advisors=[advisor])
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            # "I want to" is deliberately a risky dangling tail for the built-in advisor.
            session.translator = FakeTranslator({"I want to": "私はしたい"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="semantic_phrase", commit_delay_ms=0,
                semantic_min_source_chars=4, semantic_agreement_rounds=3,
                semantic_advisor_id=advisor.advisor_id, semantic_advisor_min_score=0.8,
            ))
            queue = session.events.subscribe()
            for rev in range(1, 4):
                assert await service.consider_partial(
                    session, cue_id="cue", revision=rev, text="I want to", source_language="en"
                )
                await asyncio.sleep(0.02)
            event = await _next_type(queue, "media.speech.commit")
            commit = event["commit"]
            assert commit["text"] == "私はしたい"
            assert commit["phrase"]["advisor"]["advisor_id"] == advisor.advisor_id
            assert commit["phrase"]["advisor"]["score"] == 0.95
            assert commit["phrase"]["advisor"]["evidence"] == ["custom_advisor_selected"]
            assert len(advisor.contexts) >= 1
            status = service.state(session.session_id).status()
            assert status["stats"]["advisor_accepts"] >= 1
            assert status["last_advisor_decision"]["advisor_id"] == advisor.advisor_id
        finally:
            await manager.close_all()
            await speech.aclose()
    asyncio.run(run())


def test_scheduler_rejects_allow_decision_below_common_score_threshold(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        advisor = AlwaysAllowAdvisor(score=0.51)
        service = InterpretationService(speech_service=speech, semantic_advisors=[advisor])
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home": "家に帰った"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="semantic_phrase", commit_delay_ms=0,
                semantic_min_source_chars=4, semantic_advisor_id=advisor.advisor_id,
                semantic_advisor_min_score=0.8,
            ))
            queue = session.events.subscribe()
            for rev in range(1, 4):
                await service.consider_partial(session, cue_id="cue", revision=rev, text="I went home", source_language="en")
                await asyncio.sleep(0.02)
            assert not any(item.get("type") == "media.speech.commit" for item in list(queue._queue))
            status = service.state(session.session_id).status()
            assert status["stats"]["advisor_rejections"] >= 1
            assert status["last_advisor_decision"]["scheduler_rejection"] == "advisor_score_below_threshold"
        finally:
            await manager.close_all()
            await speech.aclose()
    asyncio.run(run())


def test_scheduler_rejects_advisor_that_omits_stable_prefixes(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        advisor = AlwaysAllowAdvisor(score=0.99, include_prefixes=False)
        service = InterpretationService(speech_service=speech, semantic_advisors=[advisor])
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home": "家に帰った"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="semantic_phrase", commit_delay_ms=0,
                semantic_min_source_chars=4, semantic_advisor_id=advisor.advisor_id,
            ))
            for rev in range(1, 4):
                await service.consider_partial(session, cue_id="cue", revision=rev, text="I went home", source_language="en")
                await asyncio.sleep(0.02)
            status = service.state(session.session_id).status()
            assert status["stats"]["semantic_commits"] == 0
            assert status["last_advisor_decision"]["scheduler_rejection"] == "advisor_missing_stable_prefix"
        finally:
            await manager.close_all()
            await speech.aclose()
    asyncio.run(run())


def test_builtin_advisor_decision_metadata_is_auditable(tmp_path):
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
                enabled=True, target_language="ja", commit_policy="semantic_phrase", commit_delay_ms=0,
                semantic_agreement_rounds=3, semantic_source_lookahead_chars=6,
                semantic_min_source_chars=8,
            ))
            queue = session.events.subscribe()
            for rev, text in enumerate(("I went home", "I went home and", "I went home and then"), 1):
                await service.consider_partial(session, cue_id="cue", revision=rev, text=text, source_language="en")
                await asyncio.sleep(0.02)
            event = await _next_type(queue, "media.speech.commit")
            advisor = event["commit"]["phrase"]["advisor"]
            assert advisor["advisor_id"] == "builtin-heuristic-v1"
            assert advisor["score"] >= 0.72
            assert any("source_lookahead_chars" in item for item in advisor["evidence"])
            assert advisor["risk_flags"] == []
        finally:
            await manager.close_all()
            await speech.aclose()
    asyncio.run(run())


def test_advisor_setting_is_exposed_in_api_web_and_extension():
    router = (ROOT / "app" / "routers" / "interpretation.py").read_text("utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text("utf-8")
    app_js = (ROOT / "app" / "static" / "app.js").read_text("utf-8")
    popup = (EXTENSION / "popup.html").read_text("utf-8")
    popup_js = (EXTENSION / "popup.js").read_text("utf-8")
    offscreen = (EXTENSION / "offscreen.js").read_text("utf-8")
    assert "semantic_advisor_id" in router
    assert 'id="interpretation-advisor"' in html
    assert "semantic_advisor_id: interpretationAdvisor" in app_js
    assert 'id="interpretation-advisor"' in popup
    assert "interpretationAdvisor" in popup_js
    assert "semantic_advisor_id: cfg.interpretationAdvisor" in offscreen


def test_scheduler_rejects_advisor_that_invents_unobserved_target_text(tmp_path):
    async def run():
        speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
        advisor = InventedTargetAdvisor()
        service = InterpretationService(speech_service=speech, semantic_advisors=[advisor])
        manager = LanguageSessionManager(Settings(), interpretation_service=service)
        try:
            session = await manager.create(
                source_kind="local_media", source_language_mode="fixed", source_language="en",
                target_languages=("ja",), audio_speech_enabled=False, subtitle_text_enabled=True,
            )
            session.translator = FakeTranslator({"I went home": "家に帰った"})
            await service.configure(session, InterpretationConfig(
                enabled=True, target_language="ja", commit_policy="semantic_phrase", commit_delay_ms=0,
                semantic_min_source_chars=4, semantic_advisor_id=advisor.advisor_id,
            ))
            for rev in range(1, 4):
                await service.consider_partial(session, cue_id="cue", revision=rev, text="I went home", source_language="en")
                await asyncio.sleep(0.02)
            status = service.state(session.session_id).status()
            assert status["stats"]["semantic_commits"] == 0
            assert status["last_advisor_decision"]["scheduler_rejection"] == "advisor_target_not_observed_prefix"
        finally:
            await manager.close_all()
            await speech.aclose()
    asyncio.run(run())
