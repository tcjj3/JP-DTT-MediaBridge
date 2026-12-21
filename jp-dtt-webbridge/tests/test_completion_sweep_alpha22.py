from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.corpus.store import CorpusStore
from app.interpretation.service import InterpretationService
from app.language.models import MediaTextUnit, TemporalAnchor, TranslationResult
from app.language.session import LanguageSessionManager
from app.practice.models import OutputBinding
from app.practice.runner import PracticeRunner
from app.practice.store import PracticeStore
from app.routers.corpus import router as corpus_router
from app.routers.practice import router as practice_router
from app.routers.system import router as system_router
from app.speech.service import SpeechService


ROOT = Path(__file__).resolve().parents[1]


def _unit(unit_id: str = "selected-1") -> MediaTextUnit:
    unit = MediaTextUnit(
        unit_id=unit_id,
        revision=1,
        stability="final",
        text="思ったより簡単でした",
        source_language="ja",
        language_probability=1.0,
        modality="subtitle",
        origin_kind="dom_subtitle",
        temporal=TemporalAnchor("media", 1200, 2600),
    )
    unit.remember_translation(
        TranslationResult("比想象中简单", "test", ("ja", "zh-Hans")), "zh-Hans"
    )
    return unit


def test_selected_mode_manual_promotion_becomes_durable_library_record(tmp_path):
    async def run():
        db_path = tmp_path / "corpus.sqlite3"
        corpus = CorpusStore(db_path)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="browser_tab",
                source_id="https://example.test/selected",
                source_label="Selected browser source",
                source_metadata={"url": "https://example.test/selected"},
                corpus_index_mode="selected",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            unit = _unit()
            assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            assert await corpus.list_media() == []

            record = await corpus.promote_from_session(session, unit.unit_id)
            assert record is not None
            assert record.metadata["retention"] == "library"
            media = await corpus.list_media()
            assert len(media) == 1
            assert media[0]["index_mode"] == "library"
            assert media[0]["record_count"] == 1
            assert session.corpus_index_mode == "selected"  # promotion must not change session policy

            await manager.close(session.session_id)
            persisted = await corpus.list_media()
            assert len(persisted) == 1
            corpus.close()

            reopened = CorpusStore(db_path)
            try:
                assert len(await reopened.list_media()) == 1
                assert (await reopened.search("比想象中简单"))["total_records"] == 1
            finally:
                reopened.close()
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_corpus_promote_router_uses_current_association_and_keeps_selected_policy(tmp_path):
    corpus = CorpusStore(tmp_path / "corpus.sqlite3")
    manager = LanguageSessionManager(Settings(), corpus_store=corpus)
    app = FastAPI()
    app.state.corpus_store = corpus
    app.state.language_manager = manager
    app.include_router(corpus_router)

    async def prepare():
        session = await manager.create(
            source_kind="browser_tab", source_id="https://example.test/router", source_label="Router",
            corpus_index_mode="selected", source_language_mode="fixed", source_language="ja",
            target_languages=("zh-Hans",), audio_speech_enabled=False, subtitle_text_enabled=True,
            visual_text_enabled=False,
        )
        unit = _unit("router-selected")
        await manager.ingest_media_text(session.session_id, unit, translate=False)
        return session

    async def run():
        session = await prepare()
        try:
            with TestClient(app) as client:
                response = client.post("/api/v1/corpus/promote", json={"session_id": session.session_id, "unit_id": "router-selected"})
                assert response.status_code == 200, response.text
                body = response.json()
                assert body["retention"] == "library"
                assert body["session_index_mode"] == "selected"
                assert body["record"]["metadata"]["retention"] == "library"
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_practice_export_renderer_and_download_endpoint(tmp_path):
    async def prepare(store, manager):
        session = await manager.create(
            source_kind="local_media", source_id="alpha22-export", source_label="export.mp4",
            corpus_index_mode="off", source_language_mode="fixed", source_language="ja",
            target_languages=("zh-Hans",), audio_speech_enabled=False, subtitle_text_enabled=True,
            visual_text_enabled=False,
        )
        unit = _unit("export-unit")
        await manager.ingest_media_text(session.session_id, unit, translate=False)
        return await store.create_from_session(session, unit_id=unit.unit_id)

    async def run():
        practice = PracticeStore(tmp_path / "practice.json")
        manager = LanguageSessionManager(Settings())
        item = await prepare(practice, manager)
        runner = PracticeRunner(practice)

        app = FastAPI()
        app.state.practice_store = practice
        app.state.practice_runner = runner
        app.state.language_manager = manager
        app.include_router(practice_router)

        try:
            with TestClient(app) as client:
                started = client.post(
                    f"/api/v1/practice/items/{item.practice_id}/runs",
                    json={
                        "recipe_id": "custom-export",
                        "custom_bindings": [
                            {"renderer": "export", "language": "zh-Hans", "visibility": "always", "channel": "answer"}
                        ],
                    },
                )
                assert started.status_code == 200, started.text
                binding = started.json()["run"]["resolved_bindings"][0]
                assert binding["available"] is True
                assert binding["renderer"] == "export"
                assert binding["view"]["text"] == "比想象中简单"
                assert binding["export"]["formats"] == ["txt", "json"]

                txt = client.get(binding["export"]["endpoint"], params={"language": "zh-Hans", "format": "txt"})
                assert txt.status_code == 200
                assert txt.text == "比想象中简单\n"
                assert "attachment" in txt.headers["content-disposition"]

                js = client.get(binding["export"]["endpoint"], params={"language": "zh-Hans", "format": "json"})
                assert js.status_code == 200
                payload = js.json()
                assert payload["selected_view"]["text"] == "比想象中简单"
                assert payload["media_locator"]["temporal"]["start_ms"] == 1200

                contract = client.get("/api/v1/practice/render-contract").json()
                assert "export" in contract["supported_renderers"]
                assert "export" not in contract["reserved_renderers"]
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_current_capability_ledger_separates_implementation_from_validation(tmp_path):
    app = FastAPI()
    app.state.speech_service = SpeechService(providers=[], cache_dir=tmp_path / "speech")
    app.state.interpretation_service = InterpretationService(speech_service=app.state.speech_service)
    app.state.corpus_store = CorpusStore(tmp_path / "corpus.sqlite3")
    app.include_router(system_router)
    with TestClient(app) as client:
        response = client.get("/api/v1/system/capabilities")
        assert response.status_code == 200
        body = response.json()
        assert body["version"] == "0.2.0-alpha24"
        by_id = {item["capability_id"]: item for item in body["capabilities"]}
        assert by_id["corpus.selected"]["implementation"] == "implemented"
        assert by_id["practice.export"]["implementation"] == "implemented"
        assert by_id["source.browser_tab"]["validation"] == "needs_real_environment"
        assert by_id["source.system_audio"]["implementation"] == "reserved"
        assert "source.browser_tab" in body["summary"]["needs_real_environment"]
    app.state.corpus_store.close()
    asyncio.run(app.state.speech_service.aclose())


def test_alpha22_frontend_and_extension_expose_completion_sweep_features():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    ext = ROOT.parent / "browser-extension"
    popup = (ext / "popup.html").read_text(encoding="utf-8")
    popup_js = (ext / "popup.js").read_text(encoding="utf-8")
    offscreen = (ext / "offscreen.js").read_text(encoding="utf-8")
    manifest = (ext / "manifest.json").read_text(encoding="utf-8")

    assert 'id="corpus-index-mode"' in html
    assert 'value="selected"' in html
    assert 'id="promote-current-corpus"' in html
    assert "/api/v1/corpus/promote" in app_js
    assert 'value="export"' in html
    assert "/api/v1/system/capabilities" in app_js
    assert "当前仍是 final-translation 句级 commit" not in html

    assert 'value="selected"' in popup
    assert 'id="promote-corpus"' in popup
    assert "mediabridge.ui.promote-corpus" in popup_js
    assert "/api/v1/corpus/promote" in offscreen
    assert "interpretationShadowAdvisor, interpretationAudioMode" in popup_js
    assert '"version": "0.2.0.22"' in manifest
