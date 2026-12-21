from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.language.models import AsrResult, LanguageCandidate, TranslationResult
from app.practice.assessment import PracticeAssessmentService, TranscriptSimilarityScorer, AnswerScoringContext
from app.practice.models import PracticeItem, PracticeLanguageView, PracticeProgress, utc_now_iso
from app.practice.runner import PracticeRunner
from app.practice.store import PracticeStore
from app.routers.practice import router


class FakeASR:
    def __init__(self, text="hello"):
        self.text = text
        self.calls = []

    @staticmethod
    def dependency_status():
        return True, None

    async def transcribe(self, utterance, **kwargs):
        self.calls.append((utterance, kwargs))
        return AsrResult(
            text=self.text,
            source_language=kwargs.get("forced_language") or "en",
            language_probability=0.99,
            candidates=(LanguageCandidate(code="en", probability=0.99),),
            language_mode="single",
            avg_logprob=-0.05,
            no_speech_probability=0.01,
            compression_ratio=1.1,
        )


class FakeTranslator:
    backend_id = "fake"

    async def translate(self, request):
        return TranslationResult(
            text=f"{request.target_language}:{request.text}",
            backend=self.backend_id,
            route=(request.source_language, request.target_language),
        )


class FakeLanguageManager:
    def __init__(self, asr):
        self.asr = asr
        self.translator = FakeTranslator()

    async def get(self, _):
        return None


def seed(store: PracticeStore, pid="p1"):
    now = utc_now_iso()
    store.items[pid] = PracticeItem(
        practice_id=pid,
        created_at=now,
        updated_at=now,
        title="hello",
        source={"kind": "test"},
        source_session_id=None,
        source_unit_ids=("u1",),
        association_id=None,
        preferred_unit_id="u1",
        evidence_units=({"unit_id": "u1", "source_language": "en", "text": "hello"},),
        context_before=(),
        context_after=(),
        language_views=(PracticeLanguageView("v1", "en", "hello", "source", ("u1",)),),
        media_locator={},
        assets=(),
    )
    store.progress[pid] = PracticeProgress(pid)


def make_app(tmp_path: Path, transcript="hello"):
    app = FastAPI()
    store = PracticeStore(tmp_path / "practice.json")
    seed(store)
    asr = FakeASR(transcript)
    lm = FakeLanguageManager(asr)
    runner = PracticeRunner(store, translator=lm.translator)
    assessment = PracticeAssessmentService(store=store, runner=runner, asr=asr, max_audio_seconds=3)
    app.state.practice_store = store
    app.state.language_manager = lm
    app.state.practice_runner = runner
    app.state.practice_assessment_service = assessment
    app.include_router(router)
    return app, store, asr


def start_run(client: TestClient):
    response = client.post("/api/v1/practice/items/p1/runs", json={
        "recipe_id": "reverse_reconstruction",
        "language_slots": {"prompt": "en", "answer": "en", "calibration": "en"},
    })
    assert response.status_code == 200
    return response.json()["run"]


def test_transcript_similarity_scorer_does_not_claim_pronunciation():
    async def run():
        scorer = TranscriptSimilarityScorer()
        result = await scorer.score(AnswerScoringContext(
            practice_id="p", run_id="r", recipe_id="x", language="en",
            reference_text="Hello, world!", transcript="hello world",
        ))
        assert result.score == 1.0
        assert result.outcome == "correct"
        assert result.dimensions["pronunciation"] is None
        assert any("not a pronunciation score" in item for item in result.limitations)
    asyncio.run(run())


def test_assessment_service_persists_audio_transcript_and_score(tmp_path):
    async def run():
        store = PracticeStore(tmp_path / "practice.json")
        seed(store)
        runner = PracticeRunner(store, translator=FakeTranslator())
        practice_run = await runner.create_run("p1", recipe_id="reverse_reconstruction", language_slots={"prompt":"en","answer":"en","calibration":"en"})
        asr = FakeASR("hello")
        service = PracticeAssessmentService(store=store, runner=runner, asr=asr, max_audio_seconds=3)
        assessment = await service.assess_pcm(practice_run.run_id, b"\x00\x00" * 16000)
        assert assessment["transcript"] == "hello"
        assert assessment["score"]["score"] == 1.0
        assert assessment["score"]["dimensions"]["pronunciation"] is None
        path = store.path.parent / assessment["audio"]["relative_path"]
        assert path.read_bytes()[:4] == b"RIFF"
        reloaded = PracticeStore(store.path)
        stored = await reloaded.get_assessment(assessment["assessment_id"])
        assert stored["transcript"] == "hello"
    asyncio.run(run())


def test_router_assesses_raw_pcm_and_auto_completion_updates_srs(tmp_path):
    app, store, _ = make_app(tmp_path, transcript="hello")
    with TestClient(app) as client:
        run = start_run(client)
        response = client.post(
            f"/api/v1/practice/runs/{run['run_id']}/learner-audio?sample_rate=16000&channels=1&format=pcm_s16le",
            content=b"\x00\x00" * 16000,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 200
        assessment = response.json()["assessment"]
        assert assessment["score"]["outcome"] == "correct"
        audio = client.get(f"/api/v1/practice/assessments/{assessment['assessment_id']}/audio")
        assert audio.status_code == 200 and audio.content[:4] == b"RIFF"

        done = client.post(f"/api/v1/practice/runs/{run['run_id']}/complete", json={"assessment_id": assessment["assessment_id"]})
        assert done.status_code == 200
        payload = done.json()
        assert payload["progress"]["history"][-1]["score"] == 1.0
        assert payload["progress"]["history"][-1]["response_text"] == "hello"
        assert payload["progress"]["schedule"]["repetitions"] == 1
        assert payload["assessment"]["status"] == "completed"


def test_manual_score_can_override_automatic_assessment(tmp_path):
    app, _, _ = make_app(tmp_path, transcript="hello")
    with TestClient(app) as client:
        run = start_run(client)
        assessed = client.post(
            f"/api/v1/practice/runs/{run['run_id']}/learner-audio",
            content=b"\x00\x00" * 8000,
        ).json()["assessment"]
        done = client.post(f"/api/v1/practice/runs/{run['run_id']}/complete", json={
            "assessment_id": assessed["assessment_id"],
            "score": 0.5,
            "outcome": "partial",
        })
        assert done.status_code == 200
        assert done.json()["progress"]["history"][-1]["score"] == 0.5
        assert done.json()["assessment"]["completion"]["manual_override"] is True


def test_assessment_cannot_complete_different_run(tmp_path):
    app, _, _ = make_app(tmp_path)
    with TestClient(app) as client:
        run1 = start_run(client)
        run2 = start_run(client)
        assessed = client.post(
            f"/api/v1/practice/runs/{run1['run_id']}/learner-audio",
            content=b"\x00\x00" * 8000,
        ).json()["assessment"]
        wrong = client.post(f"/api/v1/practice/runs/{run2['run_id']}/complete", json={"assessment_id": assessed["assessment_id"]})
        assert wrong.status_code == 422
        assert "different Practice run" in wrong.json()["detail"]


def test_audio_contract_rejects_wrong_format_and_excess_duration(tmp_path):
    app, _, _ = make_app(tmp_path)
    with TestClient(app) as client:
        run = start_run(client)
        wrong = client.post(f"/api/v1/practice/runs/{run['run_id']}/learner-audio?format=webm", content=b"x")
        assert wrong.status_code == 422
        long_audio = client.post(f"/api/v1/practice/runs/{run['run_id']}/learner-audio", content=b"\x00\x00" * (16000 * 4))
        assert long_audio.status_code == 422
        assert "exceeds max duration" in long_audio.json()["detail"]


def test_alpha24_ui_has_microphone_capture_but_labels_score_limits():
    root = Path(__file__).resolve().parents[1]
    html = (root / "app/static/index.html").read_text(encoding="utf-8")
    js = (root / "app/static/app.js").read_text(encoding="utf-8")
    assert 'id="practice-record-start"' in html
    assert 'id="practice-auto-complete"' in html
    assert "navigator.mediaDevices.getUserMedia" in js
    assert "/learner-audio" in js
    assert "pcm_s16le" in js
    assert "不是 pronunciation / accent / prosody" in js


def test_assessment_capabilities_expose_real_environment_boundary(tmp_path):
    app, _, _ = make_app(tmp_path)
    with TestClient(app) as client:
        caps = client.get("/api/v1/practice/assessment/capabilities")
        assert caps.status_code == 200
        body = caps.json()
        assert body["learner_audio"]["browser_microphone_validation"] == "needs_real_environment"
        assert body["scorers"][0]["pronunciation"] is False

def test_custom_scoring_provider_can_replace_builtin_without_changing_asr_contract(tmp_path):
    class CustomScorer:
        provider_id = "custom-score-v1"
        def capability(self):
            return {"provider_id": self.provider_id, "assessment_kind": "custom", "pronunciation": True}
        async def score(self, context):
            from app.practice.assessment import AnswerScoreResult
            return AnswerScoreResult(
                provider_id=self.provider_id,
                score=0.77,
                outcome="partial",
                dimensions={"transcript_accuracy": None, "pronunciation": 0.77},
                evidence=("fake-pronunciation-model",),
            )

    async def run():
        store = PracticeStore(tmp_path / "practice.json")
        seed(store)
        runner = PracticeRunner(store, translator=FakeTranslator())
        practice_run = await runner.create_run("p1", recipe_id="reverse_reconstruction", language_slots={"prompt":"en","answer":"en","calibration":"en"})
        asr = FakeASR("hello")
        service = PracticeAssessmentService(store=store, runner=runner, asr=asr, max_audio_seconds=3, scorers=[CustomScorer()])
        assessment = await service.assess_pcm(practice_run.run_id, b"\x00\x00" * 8000, scorer_id="custom-score-v1")
        assert assessment["score"]["provider_id"] == "custom-score-v1"
        assert assessment["score"]["dimensions"]["pronunciation"] == 0.77
        assert assessment["transcript"] == "hello"
    asyncio.run(run())
