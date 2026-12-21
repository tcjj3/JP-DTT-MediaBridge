from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.language.models import TranslationResult
from app.practice.models import PracticeItem, PracticeLanguageView, PracticeProgress, utc_now_iso
from app.practice.runner import PracticeRunner
from app.practice.store import PracticeStore
from app.routers.practice import router

class FakeTranslator:
    backend_id='fake-router'
    async def translate(self, request):
        return TranslationResult(text=f'{request.target_language}:{request.text}', backend=self.backend_id, route=(request.source_language, request.target_language))

class FakeLanguageManager:
    def __init__(self): self.translator=FakeTranslator()
    async def get(self, _): return None

def seed(store, pid='p1'):
    now=utc_now_iso()
    store.items[pid]=PracticeItem(
        practice_id=pid, created_at=now, updated_at=now, title='hello', source={'kind':'test'}, source_session_id=None,
        source_unit_ids=('u1',), association_id=None, preferred_unit_id='u1', evidence_units=({'unit_id':'u1','source_language':'en','text':'hello'},),
        context_before=(), context_after=(), language_views=(PracticeLanguageView('v1','en','hello','source',('u1',)),), media_locator={}, assets=(),
    )
    store.progress[pid]=PracticeProgress(pid)

def make_app(tmp_path: Path):
    app=FastAPI(); store=PracticeStore(tmp_path/'practice.json'); seed(store)
    lm=FakeLanguageManager()
    app.state.practice_store=store
    app.state.language_manager=lm
    app.state.practice_runner=PracticeRunner(store, translator=lm.translator)
    app.include_router(router)
    return app

def test_review_queue_and_recommendation_api(tmp_path):
    app=make_app(tmp_path)
    with TestClient(app) as client:
        q=client.get('/api/v1/practice/review/queue?limit=10')
        assert q.status_code==200
        assert q.json()['items'][0]['practice_id']=='p1'
        assert q.json()['items'][0]['new'] is True
        rec=client.get('/api/v1/practice/items/p1/recommendation')
        assert rec.status_code==200
        assert rec.json()['recommended']['recipe_id'] in {'reverse_reconstruction','translation_recall','multilingual_triangle'}

def test_explicit_enrichment_api_persists_view(tmp_path):
    app=make_app(tmp_path)
    with TestClient(app) as client:
        r=client.post('/api/v1/practice/items/p1/language-views', json={'language':'ja'})
        assert r.status_code==200
        assert r.json()['view']['language']=='ja'
        item=client.get('/api/v1/practice/items/p1').json()
        assert any(v['language']=='ja' for v in item['language_views'])

def test_run_creation_lazily_enriches_requested_language(tmp_path):
    app=make_app(tmp_path)
    with TestClient(app) as client:
        r=client.post('/api/v1/practice/items/p1/runs', json={
            'recipe_id':'reverse_reconstruction',
            'language_slots':{'prompt':'ja','answer':'en','calibration':'ja'}
        })
        assert r.status_code==200
        assert any(v['language']=='ja' for v in r.json()['item']['language_views'])
        prompt=next(b for b in r.json()['run']['resolved_bindings'] if b['channel']=='prompt')
        assert prompt['available'] is True
        assert prompt['language']=='ja'

def test_alpha23_ui_exposes_review_and_enrichment(tmp_path):
    root=Path(__file__).resolve().parents[1]
    html=(root/'app/static/index.html').read_text(encoding='utf-8')
    js=(root/'app/static/app.js').read_text(encoding='utf-8')
    assert 'id="practice-review-queue"' in html
    assert '/api/v1/practice/review/queue' in js
    assert '/language-views' in js
    assert '/recommendation' in js
