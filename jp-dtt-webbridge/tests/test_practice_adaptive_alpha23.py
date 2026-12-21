import asyncio
from pathlib import Path

import pytest

from app.language.models import TranslationResult
from app.practice.models import PracticeItem, PracticeLanguageView, PracticeProgress, utc_now_iso
from app.practice.runner import PracticeRunner
from app.practice.scheduler import build_queue, recommend_recipe
from app.practice.store import PracticeStore


class FakeTranslator:
    backend_id = "fake-practice"
    def __init__(self): self.calls=[]
    async def translate(self, request):
        self.calls.append(request)
        return TranslationResult(text=f"[{request.target_language}] {request.text}", backend=self.backend_id, route=(request.source_language, request.target_language))


def make_item(pid="p1"):
    now=utc_now_iso()
    return PracticeItem(
        practice_id=pid, created_at=now, updated_at=now, title="x", source={"kind":"test"}, source_session_id=None,
        source_unit_ids=("u1",), association_id=None, preferred_unit_id="u1", evidence_units=({"unit_id":"u1","source_language":"en","text":"hello"},),
        context_before=(), context_after=(), language_views=(PracticeLanguageView("v1","en","hello","source",("u1",)),), media_locator={}, assets=(),
    )

@pytest.mark.asyncio
async def test_lazy_language_view_enrichment_is_persistent(tmp_path: Path):
    store=PracticeStore(tmp_path/'practice.json')
    store.items['p1']=make_item()
    store.progress['p1']=PracticeProgress('p1')
    await store.save()
    tr=FakeTranslator()
    runner=PracticeRunner(store, translator=tr)
    run=await runner.create_run('p1', recipe_id='reverse_reconstruction', language_slots={'prompt':'ja','answer':'en','calibration':'ja'})
    assert run is not None
    assert len(tr.calls)==1
    item=await store.get_item('p1')
    assert any(v['language']=='ja' and v['metadata'].get('lazy_enrichment') for v in item['language_views'])
    # second run reuses the persisted view
    await runner.create_run('p1', recipe_id='reverse_reconstruction', language_slots={'prompt':'ja','answer':'en','calibration':'ja'})
    assert len(tr.calls)==1


def test_srs_failure_then_success_changes_due_interval():
    p=PracticeProgress('p')
    p.record(mode='translation_recall', score=0.1, outcome='wrong')
    assert p.schedule['lapses']==1
    assert p.schedule['interval_days']==0.25
    p.record(mode='translation_recall', score=1.0, outcome='correct')
    assert p.schedule['repetitions']==1
    assert p.schedule['interval_days']==1.0
    p.record(mode='translation_recall', score=1.0, outcome='correct')
    assert p.schedule['repetitions']==2
    assert p.schedule['interval_days']==3.0


def test_recommendation_targets_weakest_compatible_recipe():
    progress={"by_mode":{
        "reverse_reconstruction":{"attempts":3,"average_score":0.95},
        "translation_recall":{"attempts":3,"average_score":0.3},
        "multilingual_triangle":{"attempts":2,"average_score":0.8},
    }}
    recipes=['reverse_reconstruction','translation_recall','multilingual_triangle']
    rec=recommend_recipe(progress, recipes, has_audio=False)
    assert rec['recipe_id']=='translation_recall'


def test_no_audio_excludes_listening_recipes():
    progress={"by_mode":{}}
    recipes=['listening_comprehension','dictation','reverse_reconstruction']
    rec=recommend_recipe(progress, recipes, has_audio=False)
    assert rec['recipe_id']=='reverse_reconstruction'


def test_review_queue_prioritizes_due_then_new():
    items=[
        {"practice_id":"due","created_at":"2026-01-01","assets":[],"progress":{"attempts":2,"schedule":{"due_at":"2020-01-01T00:00:00+00:00"},"by_mode":{}}},
        {"practice_id":"new","created_at":"2026-01-02","assets":[],"progress":{"attempts":0,"schedule":{},"by_mode":{}}},
        {"practice_id":"later","created_at":"2026-01-03","assets":[],"progress":{"attempts":2,"schedule":{"due_at":"2099-01-01T00:00:00+00:00"},"by_mode":{}}},
    ]
    q=build_queue(items,['reverse_reconstruction'],limit=3)
    assert [x['practice_id'] for x in q]==['due','new','later']


def test_known_weak_mode_outranks_unseen_exploration():
    progress={"by_mode":{"translation_recall":{"attempts":4,"average_score":0.2}}}
    rec=recommend_recipe(progress,['translation_recall','reverse_reconstruction'],has_audio=False)
    assert rec['recipe_id']=='translation_recall'


def test_current_capability_ledger_marks_alpha23_practice_features_implemented():
    from types import SimpleNamespace
    from app.capabilities import current_capabilities
    body=current_capabilities(SimpleNamespace(state=SimpleNamespace()))
    by_id={item['capability_id']:item for item in body['capabilities']}
    assert by_id['practice.language_enrichment']['implementation']=='implemented'
    assert by_id['practice.srs']['implementation']=='implemented'
    assert by_id['practice.srs']['since']=='alpha23'
