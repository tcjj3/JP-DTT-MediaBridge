from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.language.association import normalize_text, score_association
from app.language.models import (
    MediaTextUnit,
    TemporalAnchor,
    TranslationVariant,
)
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT.parent / "browser-extension"


def _unit(
    unit_id: str,
    text: str,
    *,
    origin: str,
    modality: str = "subtitle",
    domain: str = "media",
    start_ms: int = 1000,
    end_ms: int = 2500,
):
    return MediaTextUnit(
        unit_id=unit_id,
        revision=1,
        stability="final",
        text=text,
        source_language="ja",
        language_probability=0.99,
        modality=modality,
        origin_kind=origin,
        temporal=TemporalAnchor(domain=domain, start_ms=start_ms, end_ms=end_ms),
    )


def test_text_normalization_is_presentation_agnostic():
    assert normalize_text(" 私は、東京へ 行きます。 ") == normalize_text("私は東京へ行きます")


def test_exact_cross_clock_dialogue_association_prefers_subtitle_track():
    asr = _unit("asr-1", "私は東京へ行きます", origin="asr", modality="audio", domain="capture")
    subtitle = _unit("sub-1", "私は東京へ行きます", origin="subtitle_track", domain="media")
    candidate = score_association(asr, subtitle)
    assert candidate is not None
    assert candidate.relation == "equivalent"

    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            # Manager rejects audio units when audio pipeline is disabled, so store
            # the ASR observation as if it came from the already-running audio path.
            session.remember_media_unit(asr, active=True)
            assert await manager.ingest_media_text(session.session_id, subtitle, translate=False)
            assert len(session.association_groups) == 1
            group = next(iter(session.association_groups.values()))
            assert set(group.member_unit_ids) == {"asr-1", "sub-1"}
            assert group.preferred_unit_id == "sub-1"
            assert len(session.media_unit_store) == 2  # fusion never destroys evidence
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_near_equivalent_text_requires_timing_support():
    left = _unit("a", "私は東京に行きます", origin="asr", modality="audio", domain="media")
    right = _unit("b", "私は東京へ行きます", origin="subtitle_track", domain="media")
    candidate = score_association(left, right)
    assert candidate is not None
    assert candidate.relation == "near_equivalent"

    far = _unit(
        "c", "私は東京へ行きます", origin="subtitle_track", domain="media", start_ms=20000, end_ms=22000
    )
    assert score_association(left, far) is None


def test_visual_text_is_not_auto_fused_with_dialogue_even_when_text_matches():
    asr = _unit("asr", "東京駅", origin="asr", modality="audio", domain="capture")
    ocr = _unit("ocr", "東京駅", origin="ocr", modality="visual", domain="capture")
    assert score_association(asr, ocr) is None


def test_exact_association_reuses_existing_translation_but_near_equivalent_does_not():
    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="local_media",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            first = _unit("sub", "明日は雨です", origin="subtitle_track")
            first.translations["zh-Hans"] = TranslationVariant(
                target_language="zh-Hans",
                text="明天会下雨",
                backend="test",
                route=("ja", "zh-Hans"),
            )
            session.remember_media_unit(first, active=True)

            exact = _unit("dom", "明日は雨です", origin="dom_subtitle")
            assert await manager.ingest_media_text(session.session_id, exact, translate=False)
            assert session.media_unit_store["dom"].translations["zh-Hans"].text == "明天会下雨"
            assert session.stats.exact_translation_reuses >= 1

            near = _unit("asr-near", "明日は雨でしょう", origin="asr", modality="audio")
            session.remember_media_unit(near, active=True)
            session.associate_media_unit("asr-near")
            assert "zh-Hans" not in session.media_unit_store["asr-near"].translations
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_media_snapshot_exposes_association_groups_without_collapsing_units():
    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="browser_tab",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            one = _unit("native", "おはようございます", origin="subtitle_track")
            two = _unit("dom", "おはようございます", origin="dom_subtitle")
            assert await manager.ingest_media_text(session.session_id, one, translate=False)
            assert await manager.ingest_media_text(session.session_id, two, translate=False)
            snapshot = session.media_snapshot()
            assert len(snapshot["associations"]) == 1
            assert len(snapshot["active_units"]) == 2
            assert snapshot["associations"][0]["preferred_unit_id"] == "native"
        finally:
            await manager.close_all()

    asyncio.run(run())



def test_established_group_rejects_transitive_drift():
    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="browser_tab",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            a = _unit("a", "私は東京に行きます", origin="subtitle_track")
            b = _unit("b", "私は東京へ行きます", origin="dom_subtitle")
            assert await manager.ingest_media_text(session.session_id, a, translate=False)
            assert await manager.ingest_media_text(session.session_id, b, translate=False)
            assert len(session.association_groups) == 1

            # C is close enough to B to be tempting, but not accepted unless it
            # also clears the gate against every member already in the group.
            c = _unit("c", "東京へ行きますか", origin="asr", modality="audio")
            session.remember_media_unit(c, active=True)
            session.associate_media_unit("c")
            assert "c" not in session.association_by_unit
            assert len(next(iter(session.association_groups.values())).member_unit_ids) == 2
        finally:
            await manager.close_all()

    asyncio.run(run())

def test_presenters_consume_association_hints_instead_of_deleting_raw_evidence():
    overlay = (EXTENSION / "content-overlay.js").read_text(encoding="utf-8")
    web = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    session = (ROOT / "app" / "language" / "session.py").read_text(encoding="utf-8")

    assert 'event.type === "media.association.upsert"' in overlay
    assert "fusionSuppressed" in overlay
    assert 'message.type === "media.association.upsert"' in web
    assert "_fusionSuppressed" in web
    assert '"type": "media.association.upsert"' in session
    assert "preserve_evidence_prefer_best" in session
