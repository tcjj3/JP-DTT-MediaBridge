from __future__ import annotations

import asyncio
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.config import Settings
from app.interpretation.service import InterpretationService
from app.language.models import MediaTextUnit, TranslationResult, TranslationVariant
from app.language.session import LanguageSessionManager
from app.routers.interpretation import router as interpretation_router
from app.routers.media import router as media_router
from app.speech.service import SpeechService


class FakeTranslator:
    backend_id = "fake-alpha21-router"

    def __init__(self):
        self.mapping = {
            "I went home": "家に帰った",
            "I went home and then": "家に帰ったそれから",
            "I went home and then slept": "家に帰ったそれから寝た",
        }

    async def translate(self, request):
        value = self.mapping.get(request.text)
        if value is None:
            return None
        return TranslationResult(text=value, backend=self.backend_id, route=(request.source_language, request.target_language))


def make_app(tmp_path):
    app = FastAPI()
    speech = SpeechService(providers=[], cache_dir=tmp_path / "speech")
    interpretation = InterpretationService(speech_service=speech)
    manager = LanguageSessionManager(Settings(), interpretation_service=interpretation)
    app.state.speech_service = speech
    app.state.interpretation_service = interpretation
    app.state.language_manager = manager
    app.include_router(media_router)
    app.include_router(interpretation_router)

    @app.post("/smoke/{session_id}/partial")
    async def partial(session_id: str, request: Request):
        payload = await request.json()
        session = await manager.get(session_id)
        session.translator = FakeTranslator()
        accepted = await interpretation.consider_partial(
            session,
            cue_id="cue",
            revision=int(payload["revision"]),
            text=str(payload["text"]),
            source_language="en",
        )
        return {"accepted": accepted}

    @app.post("/smoke/{session_id}/final")
    async def final(session_id: str):
        unit = MediaTextUnit(
            unit_id="cue", revision=9, stability="final", text="I went home and then slept peacefully",
            source_language="en", language_probability=0.99, modality="speech", origin_kind="asr",
        )
        unit.translations["ja"] = TranslationVariant(
            target_language="ja", text="家に帰ったそれから寝た、静かに。", backend="smoke", route=("en", "ja")
        )
        ok = await manager.ingest_media_text(session_id, unit, translate=False, active=True)
        return {"accepted": ok}

    return app, manager, speech


def test_real_router_and_websocket_shadow_flow(tmp_path):
    async def run():
        app, manager, speech = make_app(tmp_path)
        try:
            with TestClient(app) as client:
                created = client.post("/api/v1/media/sessions", json={
                    "source": {"kind": "local_media", "id": "shadow-smoke", "label": "Shadow smoke"},
                    "languages": {"source_mode": "fixed", "source_language": "en", "targets": ["ja"]},
                    "pipelines": {"audio_speech": False, "subtitle_tracks": True, "visual_text": False},
                })
                assert created.status_code == 200, created.text
                session_id = created.json()["session_id"]
                configured = client.put(f"/api/v1/interpretation/sessions/{session_id}", json={
                    "enabled": True,
                    "target_language": "ja",
                    "commit_policy": "semantic_phrase",
                    "commit_delay_ms": 0,
                    "semantic_min_source_chars": 4,
                    "semantic_agreement_rounds": 3,
                    "semantic_source_lookahead_chars": 6,
                    "semantic_advisor_id": "builtin-heuristic-v1",
                    "semantic_shadow_advisor_ids": ["builtin-trajectory-v1"],
                })
                assert configured.status_code == 200, configured.text
        
                with client.websocket_connect(f"/api/v1/media/sessions/{session_id}/events") as ws:
                    # initial ready/snapshot frames
                    ws.receive_json()
                    ws.receive_json()
                    assert client.post(f"/smoke/{session_id}/partial", json={"revision": 1, "text": "I went home"}).json()["accepted"]
                    assert client.post(f"/smoke/{session_id}/partial", json={"revision": 2, "text": "I went home and then"}).json()["accepted"]
                    # Shadow may allow here, but active heuristic needs a third round: no speech event is emitted by shadow.
                    report = client.get(f"/api/v1/interpretation/sessions/{session_id}/shadow?limit=50")
                    assert report.status_code == 200
                    summary = report.json()["summary"]["builtin-trajectory-v1"]
                    assert summary["accepted"] >= 1
                    assert summary["validated"] == 0
        
                    assert client.post(f"/smoke/{session_id}/partial", json={"revision": 3, "text": "I went home and then slept"}).json()["accepted"]
                    # Active advisor now publishes a real commit through the WebSocket.
                    commit = None
                    for _ in range(8):
                        frame = ws.receive_json()
                        if frame.get("type") == "media.speech.commit":
                            commit = frame["commit"]
                            break
                    assert commit is not None
                    assert commit["phrase"]["advisor"]["advisor_id"] == "builtin-heuristic-v1"
        
                    assert client.post(f"/smoke/{session_id}/final").json()["accepted"]
                    report = client.get(f"/api/v1/interpretation/sessions/{session_id}/shadow?limit=100").json()
                    summary = report["summary"]["builtin-trajectory-v1"]
                    assert summary["validated"] == 1
                    assert summary["would_diverge"] == 0
                    assert summary["avg_lead_ms_vs_active"] is not None
                    assert summary["avg_lead_ms_vs_active"] >= 0
        
        finally:
            await manager.close_all()
            await speech.aclose()

    asyncio.run(run())
