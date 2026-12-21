from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
import uuid
import wave
from typing import Any

from app.language.models import MediaTextUnit, TranslationRequest
from app.practice.models import (
    PracticeItem,
    PracticeLanguageView,
    PracticeProgress,
    utc_now_iso,
)


LIBRARY_FORMAT_VERSION = 3


class PracticeStore:
    """Small durable JSON-backed Practice Library.

    Media evidence is snapshotted at save time. The store intentionally remains
    independent from MediaSession lifetime so saved practice survives session
    cleanup and application restarts.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.asset_dir = self.path.parent / "practice-assets"
        self.lock = asyncio.Lock()
        self.items: dict[str, PracticeItem] = {}
        self.progress: dict[str, PracticeProgress] = {}
        self.assessments: dict[str, dict[str, Any]] = {}
        self.learner_asset_dir = self.path.parent / "practice-learner-assets"
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        for payload in raw.get("items", []):
            try:
                views = tuple(
                    PracticeLanguageView(
                        view_id=str(view["view_id"]),
                        language=str(view["language"]),
                        text=str(view["text"]),
                        provenance=str(view["provenance"]),
                        evidence_unit_ids=tuple(view.get("evidence_unit_ids") or ()),
                        backend=view.get("backend"),
                        route=tuple(view.get("route") or ()),
                        degraded=bool(view.get("degraded", False)),
                        metadata=dict(view.get("metadata") or {}),
                    )
                    for view in payload.get("language_views", [])
                )
                item = PracticeItem(
                    practice_id=str(payload["practice_id"]),
                    created_at=str(payload["created_at"]),
                    updated_at=str(payload.get("updated_at") or payload["created_at"]),
                    title=payload.get("title"),
                    source=dict(payload.get("source") or {}),
                    source_session_id=payload.get("source_session_id"),
                    source_unit_ids=tuple(payload.get("source_unit_ids") or ()),
                    association_id=payload.get("association_id"),
                    preferred_unit_id=payload.get("preferred_unit_id"),
                    evidence_units=tuple(payload.get("evidence_units") or ()),
                    context_before=tuple(payload.get("context_before") or ()),
                    context_after=tuple(payload.get("context_after") or ()),
                    language_views=views,
                    media_locator=dict(payload.get("media_locator") or {}),
                    assets=tuple(payload.get("assets") or ()),
                    tags=tuple(payload.get("tags") or ()),
                    note=payload.get("note"),
                    metadata=dict(payload.get("metadata") or {}),
                )
                self.items[item.practice_id] = item
            except Exception:
                continue
        for practice_id, payload in (raw.get("progress") or {}).items():
            try:
                self.progress[practice_id] = PracticeProgress(
                    practice_id=practice_id,
                    attempts=int(payload.get("attempts", 0)),
                    last_attempt_at=payload.get("last_attempt_at"),
                    by_mode=dict(payload.get("by_mode") or {}),
                    history=list(payload.get("history") or []),
                    schedule=dict(payload.get("schedule") or {}),
                )
            except Exception:
                continue

        for assessment_id, payload in (raw.get("assessments") or {}).items():
            try:
                item = dict(payload or {})
                item["assessment_id"] = str(item.get("assessment_id") or assessment_id)
                self.assessments[item["assessment_id"]] = item
            except Exception:
                continue

    def _serialize(self) -> dict:
        return {
            "format_version": LIBRARY_FORMAT_VERSION,
            "items": [item.to_dict() for item in self.items.values()],
            "progress": {key: value.to_dict() for key, value in self.progress.items()},
            "assessments": dict(self.assessments),
        }

    def _save_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._serialize(), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(
            prefix=self.path.name + ".",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass

    async def save(self) -> None:
        async with self.lock:
            await asyncio.to_thread(self._save_sync)

    @staticmethod
    def _language_views(units: list[MediaTextUnit]) -> tuple[PracticeLanguageView, ...]:
        grouped: dict[tuple[str, str, str, str | None, tuple[str, ...]], set[str]] = {}
        metadata_by_key: dict[tuple, dict[str, Any]] = {}
        degraded_by_key: dict[tuple, bool] = {}
        for unit in units:
            if unit.text:
                source_language = unit.source_language or "und"
                key = (source_language, unit.text, "source", None, ())
                grouped.setdefault(key, set()).add(unit.unit_id)
                metadata_by_key[key] = {
                    "modality": unit.modality,
                    "origin_kind": unit.origin_kind,
                    "track_id": unit.track_id,
                }
            for target, variant in unit.translations.items():
                if not variant.text:
                    continue
                key = (target, variant.text, "translation", variant.backend, tuple(variant.route))
                grouped.setdefault(key, set()).add(unit.unit_id)
                metadata_by_key[key] = {
                    "modality": unit.modality,
                    "origin_kind": unit.origin_kind,
                    "track_id": unit.track_id,
                }
                degraded_by_key[key] = bool(variant.degraded)

        views: list[PracticeLanguageView] = []
        for index, (key, evidence_ids) in enumerate(grouped.items(), start=1):
            language, text, provenance, backend, route = key
            views.append(
                PracticeLanguageView(
                    view_id=f"view-{index}-{uuid.uuid4().hex[:8]}",
                    language=language,
                    text=text,
                    provenance=provenance,
                    evidence_unit_ids=tuple(sorted(evidence_ids)),
                    backend=backend,
                    route=route,
                    degraded=degraded_by_key.get(key, False),
                    metadata=metadata_by_key.get(key, {}),
                )
            )
        return tuple(views)

    @staticmethod
    def _media_locator(source: dict, preferred: MediaTextUnit | None, mapped_media_temporal=None) -> dict:
        locator: dict[str, Any] = {"source": dict(source)}
        if preferred is not None and preferred.temporal is not None:
            locator["temporal"] = {
                "domain": preferred.temporal.domain,
                "start_ms": preferred.temporal.start_ms,
                "end_ms": preferred.temporal.end_ms,
            }
        if mapped_media_temporal is not None:
            locator["media_temporal"] = {
                "domain": mapped_media_temporal.domain,
                "start_ms": mapped_media_temporal.start_ms,
                "end_ms": mapped_media_temporal.end_ms,
            }
        if preferred is not None and preferred.spatial is not None:
            locator["spatial"] = {
                "coordinate_space": preferred.spatial.coordinate_space,
                "x": preferred.spatial.x,
                "y": preferred.spatial.y,
                "width": preferred.spatial.width,
                "height": preferred.spatial.height,
            }
        locator["retention"] = "reference_only"
        return locator

    def _materialize_pcm_asset_sync(self, practice_id: str, unit_id: str, pcm: bytes) -> dict | None:
        if not pcm:
            return None
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{practice_id}-{unit_id[:16]}.wav"
        path = self.asset_dir / filename
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(pcm)
        return {
            "asset_id": f"audio:{unit_id}",
            "kind": "audio_clip",
            "format": "wav",
            "sample_rate": 16000,
            "channels": 1,
            "relative_path": str(Path("practice-assets") / filename),
            "source_unit_id": unit_id,
        }

    async def create_from_session(
        self,
        session,
        *,
        unit_id: str | None = None,
        association_id: str | None = None,
        context_before: int = 1,
        context_after: int = 1,
        title: str | None = None,
        tags: tuple[str, ...] = (),
        note: str | None = None,
    ) -> PracticeItem:
        if bool(unit_id) == bool(association_id):
            raise ValueError("provide exactly one of unit_id or association_id")

        association = None
        if association_id:
            association = session.association_groups.get(association_id)
            if association is None:
                raise KeyError("association not found")
            ids = [uid for uid in association.member_unit_ids if uid in session.media_unit_store]
            preferred_id = association.preferred_unit_id or (ids[0] if ids else None)
        else:
            if unit_id not in session.media_unit_store:
                raise KeyError("media unit not found")
            assoc_id = session.association_by_unit.get(unit_id)
            association = session.association_groups.get(assoc_id) if assoc_id else None
            if association is not None:
                ids = [uid for uid in association.member_unit_ids if uid in session.media_unit_store]
                preferred_id = association.preferred_unit_id or unit_id
                association_id = association.association_id
            else:
                ids = [unit_id]
                preferred_id = unit_id

        units = [session.media_unit_store[uid] for uid in ids]
        if not units:
            raise KeyError("no media evidence available")
        preferred = session.media_unit_store.get(preferred_id or "") or units[0]

        order = [uid for uid in session.media_final_order if uid in session.media_unit_store]
        center_index = order.index(preferred.unit_id) if preferred.unit_id in order else -1
        before_units: list[MediaTextUnit] = []
        after_units: list[MediaTextUnit] = []
        if center_index >= 0:
            before_ids = order[max(0, center_index - max(0, context_before)):center_index]
            after_ids = order[center_index + 1:center_index + 1 + max(0, context_after)]
            member_ids = set(ids)
            before_units = [session.media_unit_store[uid] for uid in before_ids if uid not in member_ids]
            after_units = [session.media_unit_store[uid] for uid in after_ids if uid not in member_ids]

        practice_id = uuid.uuid4().hex
        now = utc_now_iso()
        assets: list[dict] = []
        for candidate in units:
            pcm = session.audio_clip_store.get(candidate.unit_id)
            if pcm:
                asset = await asyncio.to_thread(
                    self._materialize_pcm_asset_sync,
                    practice_id,
                    candidate.unit_id,
                    pcm,
                )
                if asset:
                    assets.append(asset)

        source_dict = session.source.to_dict()
        mapped_media_temporal = None
        if preferred.temporal is not None:
            mapped_media_temporal = session.timeline_calibration.map_anchor(preferred.temporal, "media")
        item = PracticeItem(
            practice_id=practice_id,
            created_at=now,
            updated_at=now,
            title=(title or preferred.text[:80] or None),
            source=source_dict,
            source_session_id=session.session_id,
            source_unit_ids=tuple(ids),
            association_id=(association.association_id if association else None),
            preferred_unit_id=preferred.unit_id,
            evidence_units=tuple(unit.to_dict() for unit in units),
            context_before=tuple(unit.to_dict() for unit in before_units),
            context_after=tuple(unit.to_dict() for unit in after_units),
            language_views=self._language_views(units),
            media_locator=self._media_locator(source_dict, preferred, mapped_media_temporal),
            assets=tuple(assets),
            tags=tuple(dict.fromkeys(tag.strip() for tag in tags if tag.strip())),
            note=note,
            metadata={
                "association": association.to_dict() if association else None,
                "evidence_modalities": sorted({unit.modality for unit in units}),
                "evidence_origins": sorted({unit.origin_kind for unit in units}),
            },
        )
        async with self.lock:
            self.items[item.practice_id] = item
            self.progress[item.practice_id] = PracticeProgress(practice_id=item.practice_id)
            await asyncio.to_thread(self._save_sync)
        return item

    async def create_from_corpus_record(
        self,
        record: dict[str, Any],
        *,
        media_asset: dict[str, Any] | None = None,
        title: str | None = None,
        tags: tuple[str, ...] = (),
        note: str | None = None,
        context_before: tuple[dict[str, Any], ...] = (),
        context_after: tuple[dict[str, Any], ...] = (),
    ) -> PracticeItem:
        evidence = tuple(record.get("evidence_units") or ())
        if not evidence:
            raise ValueError("corpus record contains no evidence")
        views = tuple(
            PracticeLanguageView(
                view_id=str(view.get("view_id") or uuid.uuid4().hex),
                language=str(view.get("language") or "und"),
                text=str(view.get("text") or ""),
                provenance=str(view.get("provenance") or "source"),
                evidence_unit_ids=tuple(view.get("evidence_unit_ids") or ()),
                backend=view.get("backend"),
                route=tuple(view.get("route") or ()),
                degraded=bool(view.get("degraded", False)),
                metadata=dict(view.get("metadata") or {}),
            )
            for view in (record.get("language_views") or [])
            if str(view.get("text") or "").strip()
        )
        preferred_id = record.get("preferred_unit_id")
        preferred = next((unit for unit in evidence if unit.get("unit_id") == preferred_id), evidence[0])
        source = dict((media_asset or {}).get("source") or (record.get("media_locator") or {}).get("source") or {})
        now = utc_now_iso()
        practice_id = uuid.uuid4().hex
        item = PracticeItem(
            practice_id=practice_id,
            created_at=now,
            updated_at=now,
            title=title or str(preferred.get("text") or "")[:80] or None,
            source=source,
            source_session_id=record.get("source_session_id"),
            source_unit_ids=tuple(record.get("source_unit_ids") or ()),
            association_id=record.get("association_id"),
            preferred_unit_id=preferred_id,
            evidence_units=evidence,
            context_before=context_before,
            context_after=context_after,
            language_views=views,
            media_locator=dict(record.get("media_locator") or {}),
            assets=(),
            tags=tuple(dict.fromkeys(tag.strip() for tag in tags if tag.strip())),
            note=note,
            metadata={
                "corpus_record_id": record.get("record_id"),
                "media_id": record.get("media_id"),
                "evidence_modalities": list((record.get("metadata") or {}).get("evidence_modalities") or []),
                "evidence_origins": list((record.get("metadata") or {}).get("evidence_origins") or []),
            },
        )
        async with self.lock:
            self.items[item.practice_id] = item
            self.progress[item.practice_id] = PracticeProgress(practice_id=item.practice_id)
            await asyncio.to_thread(self._save_sync)
        return item

    async def list_items(self) -> list[dict]:
        async with self.lock:
            ordered = sorted(self.items.values(), key=lambda item: item.created_at, reverse=True)
            return [
                {
                    **item.to_dict(),
                    "progress": self.progress.get(item.practice_id, PracticeProgress(item.practice_id)).to_dict(),
                }
                for item in ordered
            ]

    async def get_item(self, practice_id: str) -> dict | None:
        async with self.lock:
            item = self.items.get(practice_id)
            if item is None:
                return None
            return {
                **item.to_dict(),
                "progress": self.progress.get(practice_id, PracticeProgress(practice_id)).to_dict(),
            }

    async def update_item(
        self,
        practice_id: str,
        *,
        title: str | None = None,
        note: str | None = None,
        tags: tuple[str, ...] | None = None,
    ) -> PracticeItem | None:
        async with self.lock:
            item = self.items.get(practice_id)
            if item is None:
                return None
            if title is not None:
                item.title = title
            if note is not None:
                item.note = note
            if tags is not None:
                item.tags = tuple(dict.fromkeys(tag.strip() for tag in tags if tag.strip()))
            item.touch()
            await asyncio.to_thread(self._save_sync)
            return item

    async def delete_item(self, practice_id: str) -> bool:
        async with self.lock:
            item = self.items.pop(practice_id, None)
            self.progress.pop(practice_id, None)
            if item is None:
                return False
            for asset in item.assets:
                relative = asset.get("relative_path")
                if relative:
                    try:
                        (self.path.parent / relative).unlink()
                    except FileNotFoundError:
                        pass
            for assessment_id, assessment in list(self.assessments.items()):
                if str(assessment.get("practice_id")) != practice_id:
                    continue
                relative = ((assessment.get("audio") or {}).get("relative_path"))
                if relative:
                    try:
                        (self.path.parent / relative).unlink()
                    except FileNotFoundError:
                        pass
                self.assessments.pop(assessment_id, None)
            await asyncio.to_thread(self._save_sync)
            return True

    async def record_attempt(
        self,
        practice_id: str,
        *,
        mode: str,
        score: float | None = None,
        outcome: str | None = None,
        response_text: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PracticeProgress | None:
        async with self.lock:
            if practice_id not in self.items:
                return None
            progress = self.progress.setdefault(practice_id, PracticeProgress(practice_id))
            progress.record(
                mode=mode,
                score=score,
                outcome=outcome,
                response_text=response_text,
                metadata=metadata,
            )
            await asyncio.to_thread(self._save_sync)
            return progress


    def _materialize_learner_pcm_sync(
        self,
        *,
        practice_id: str,
        assessment_id: str,
        pcm_s16le: bytes,
        sample_rate: int,
        channels: int,
    ) -> dict[str, Any]:
        self.learner_asset_dir.mkdir(parents=True, exist_ok=True)
        safe_practice = "".join(ch for ch in practice_id if ch.isalnum() or ch in "-_")[:48] or "practice"
        filename = f"{safe_practice}-{assessment_id[:16]}.wav"
        path = self.learner_asset_dir / filename
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(pcm_s16le)
        return {
            "asset_id": f"learner-audio:{assessment_id}",
            "kind": "learner_audio",
            "format": "wav",
            "sample_rate": sample_rate,
            "channels": channels,
            "duration_ms": round((len(pcm_s16le) / 2 / max(1, channels)) * 1000 / sample_rate),
            "relative_path": str(Path("practice-learner-assets") / filename),
        }

    async def save_learner_audio(
        self,
        *,
        practice_id: str,
        assessment_id: str,
        pcm_s16le: bytes,
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> dict[str, Any]:
        async with self.lock:
            if practice_id not in self.items:
                raise KeyError("Practice item not found")
        return await asyncio.to_thread(
            self._materialize_learner_pcm_sync,
            practice_id=practice_id,
            assessment_id=assessment_id,
            pcm_s16le=pcm_s16le,
            sample_rate=sample_rate,
            channels=channels,
        )

    async def save_assessment(self, assessment: dict[str, Any]) -> dict[str, Any]:
        assessment_id = str(assessment.get("assessment_id") or "").strip()
        practice_id = str(assessment.get("practice_id") or "").strip()
        if not assessment_id or not practice_id:
            raise ValueError("assessment_id and practice_id are required")
        async with self.lock:
            if practice_id not in self.items:
                raise KeyError("Practice item not found")
            self.assessments[assessment_id] = dict(assessment)
            # Keep the durable assessment journal bounded per PracticeItem.
            related = sorted(
                (a for a in self.assessments.values() if str(a.get("practice_id")) == practice_id),
                key=lambda a: str(a.get("created_at") or ""),
            )
            for old in related[:-100]:
                old_id = str(old.get("assessment_id") or "")
                relative = ((old.get("audio") or {}).get("relative_path"))
                if relative:
                    try:
                        (self.path.parent / relative).unlink()
                    except FileNotFoundError:
                        pass
                self.assessments.pop(old_id, None)
            await asyncio.to_thread(self._save_sync)
            return dict(self.assessments[assessment_id])

    async def get_assessment(self, assessment_id: str) -> dict[str, Any] | None:
        async with self.lock:
            value = self.assessments.get(assessment_id)
            return None if value is None else dict(value)

    async def list_assessments(self, practice_id: str) -> list[dict[str, Any]]:
        async with self.lock:
            values = [dict(a) for a in self.assessments.values() if str(a.get("practice_id")) == practice_id]
        values.sort(key=lambda a: str(a.get("created_at") or ""), reverse=True)
        return values


    async def ensure_language_view(self, practice_id: str, target_language: str, translator) -> dict | None:
        """Lazily enrich an old PracticeItem with a missing translation LanguageView."""
        target = str(target_language or "").strip()
        if not target:
            return None
        async with self.lock:
            item = self.items.get(practice_id)
            if item is None:
                return None
            for view in item.language_views:
                if view.language == target and view.text.strip():
                    return view.to_dict()
            source_view = next((v for v in item.language_views if v.provenance == "source" and v.text.strip()), None)
            if source_view is None:
                return None
            if source_view.language == target:
                return source_view.to_dict()
            source_text = source_view.text
            source_language = source_view.language or "und"
            evidence_ids = source_view.evidence_unit_ids
            source_label = str(item.source.get("label") or item.source.get("source_id") or "practice")
        result = await translator.translate(TranslationRequest(
            text=source_text, source_language=source_language, target_language=target,
            source_label=source_label, client_id="practice-enrichment", session_id=f"practice:{practice_id}",
            cue_id=practice_id, revision=0, priority=30,
        ))
        if result is None or not str(result.text or "").strip():
            return None
        new_view = PracticeLanguageView(
            view_id=f"view-{uuid.uuid4().hex[:12]}", language=target, text=str(result.text).strip(),
            provenance="translation", evidence_unit_ids=tuple(evidence_ids), backend=result.backend,
            route=tuple(result.route), degraded=bool(result.degraded),
            metadata={"generated_for": "practice", "lazy_enrichment": True},
        )
        async with self.lock:
            item = self.items.get(practice_id)
            if item is None:
                return None
            existing = next((v for v in item.language_views if v.language == target and v.text.strip()), None)
            if existing is not None:
                return existing.to_dict()
            item.language_views = tuple(item.language_views) + (new_view,)
            item.touch()
            await asyncio.to_thread(self._save_sync)
            return new_view.to_dict()
