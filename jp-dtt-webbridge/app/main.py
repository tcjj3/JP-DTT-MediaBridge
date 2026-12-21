from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.language.session import LanguageSessionManager
from app.routers.system import router as system_router
from app.routers.language import router as language_router
from app.routers.media import router as media_router
from app.routers.practice import router as practice_router
from app.practice.store import PracticeStore
from app.practice.runner import PracticeRunner
from app.practice.assessment import PracticeAssessmentService
from app.corpus.store import CorpusStore
from app.corpus.semantic import build_semantic_provider
from app.routers.corpus import router as corpus_router
from app.routers.speech import router as speech_router
from app.routers.interpretation import router as interpretation_router
from app.speech.service import build_speech_service
from app.interpretation.service import InterpretationService


STATIC_DIR = Path(__file__).resolve().parent / "static"


async def cleanup_loop(language_manager: LanguageSessionManager) -> None:
    while True:
        await asyncio.sleep(60)
        language_removed = await language_manager.cleanup_idle_sessions()
        if language_removed:
            print(f"[cleanup] removed idle language sessions: {language_removed}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    semantic_provider = build_semantic_provider(settings)
    corpus_store = CorpusStore(
        settings.corpus_library_path,
        semantic_provider=semantic_provider,
        semantic_min_score=settings.corpus_semantic_min_score,
        graph_edge_min_score=settings.corpus_graph_edge_min_score,
        graph_cluster_min_score=settings.corpus_graph_cluster_min_score,
        graph_max_neighbors=settings.corpus_graph_max_neighbors,
        graph_max_expressions=settings.corpus_graph_max_expressions,
        phrase_repeat_min_occurrences=settings.corpus_phrase_repeat_min_occurrences,
        phrase_repeat_min_chars=settings.corpus_phrase_repeat_min_chars,
        phrase_repeat_max_chars=settings.corpus_phrase_repeat_max_chars,
        phrase_max_phrases=settings.corpus_phrase_max_phrases,
        phrase_max_source_views=settings.corpus_phrase_max_source_views,
        phrase_graph_edge_min_score=settings.corpus_phrase_graph_edge_min_score,
        phrase_graph_cluster_min_score=settings.corpus_phrase_graph_cluster_min_score,
        phrase_graph_max_neighbors=settings.corpus_phrase_graph_max_neighbors,
        phrase_graph_max_phrases=settings.corpus_phrase_graph_max_phrases,
    )
    app.state.corpus_store = corpus_store
    app.state.speech_service = build_speech_service(settings)
    app.state.interpretation_service = InterpretationService(speech_service=app.state.speech_service)
    language_manager = LanguageSessionManager(settings, corpus_store=corpus_store, interpretation_service=app.state.interpretation_service)
    app.state.language_manager = language_manager
    app.state.practice_store = PracticeStore(settings.practice_library_path)
    app.state.practice_runner = PracticeRunner(app.state.practice_store, translator=language_manager.translator)
    app.state.practice_assessment_service = PracticeAssessmentService(
        store=app.state.practice_store,
        runner=app.state.practice_runner,
        asr=language_manager.asr,
        max_audio_seconds=settings.practice_learner_audio_max_seconds,
    )

    task = asyncio.create_task(cleanup_loop(language_manager))
    print(
        f"{settings.app_name} {settings.version} listening on "
        f"http://{settings.host}:{settings.port}/"
    )
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await language_manager.close_all()
        await manager.close_all()
        await app.state.speech_service.aclose()
        corpus_store.close()


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    lifespan=lifespan,
)
app.include_router(system_router)
app.include_router(language_router)
app.include_router(media_router)
app.include_router(practice_router)
app.include_router(speech_router)
app.include_router(interpretation_router)
app.include_router(corpus_router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(
        STATIC_DIR / "favicon.svg",
        media_type="image/svg+xml",
    )
