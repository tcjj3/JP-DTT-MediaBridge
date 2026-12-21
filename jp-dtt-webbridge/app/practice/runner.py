from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
import uuid

from app.practice.models import OutputBinding


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class PracticeRecipe:
    recipe_id: str
    name: str
    description: str
    bindings: tuple[OutputBinding, ...]
    response_mode: str = "text"
    requirements: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["bindings"] = [binding.to_dict() for binding in self.bindings]
        payload["requirements"] = list(self.requirements)
        return payload


@dataclass
class PracticeRun:
    run_id: str
    practice_id: str
    recipe_id: str
    created_at: str
    updated_at: str
    state: str
    language_slots: dict[str, str]
    resolved_bindings: list[dict[str, Any]]
    revealed_channels: set[str] = field(default_factory=set)
    response_mode: str = "text"
    metadata: dict[str, Any] = field(default_factory=dict)

    def touch(self) -> None:
        self.updated_at = _utc_now_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "practice_id": self.practice_id,
            "recipe_id": self.recipe_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "state": self.state,
            "language_slots": dict(self.language_slots),
            "resolved_bindings": [dict(binding) for binding in self.resolved_bindings],
            "revealed_channels": sorted(self.revealed_channels),
            "response_mode": self.response_mode,
            "metadata": dict(self.metadata),
        }


BUILTIN_RECIPES: tuple[PracticeRecipe, ...] = (
    PracticeRecipe(
        recipe_id="listening_comprehension",
        name="听力理解",
        description="先听原始音频，需要时再揭示原文和校准语言。",
        requirements=("original_audio",),
        bindings=(
            OutputBinding("original_audio", "$source", "always", "prompt_audio"),
            OutputBinding("text", "$source", "peek", "source_answer"),
            OutputBinding("text", "$slot:calibration", "peek", "calibration"),
        ),
        metadata={"family": "comprehension"},
    ),
    PracticeRecipe(
        recipe_id="dictation",
        name="听写",
        description="只听真实原声，输入自己听到的内容，再揭示原文校对。",
        requirements=("original_audio",),
        bindings=(
            OutputBinding("original_audio", "$source", "always", "prompt_audio"),
            OutputBinding("text", "$source", "peek", "source_answer"),
            OutputBinding("text", "$slot:calibration", "off", "calibration"),
        ),
        metadata={"family": "production"},
    ),
    PracticeRecipe(
        recipe_id="reverse_reconstruction",
        name="逆向还原",
        description="从任意语言视图反推源语言表达；prompt renderer 将来可直接切换为 speech。",
        bindings=(
            OutputBinding("text", "$slot:prompt", "always", "prompt"),
            OutputBinding("text", "$source", "peek", "source_answer"),
            OutputBinding("text", "$slot:calibration", "peek", "calibration"),
            OutputBinding("original_audio", "$source", "off", "source_audio"),
        ),
        metadata={"family": "production", "speech_ready_channel": "prompt"},
    ),
    PracticeRecipe(
        recipe_id="translation_recall",
        name="翻译练习",
        description="显示源语言表达，自己生成指定语言，再揭示已有语言视图校准。",
        bindings=(
            OutputBinding("text", "$source", "always", "prompt"),
            OutputBinding("text", "$slot:answer", "peek", "answer"),
            OutputBinding("text", "$slot:calibration", "off", "calibration"),
        ),
        metadata={"family": "translation"},
    ),
    PracticeRecipe(
        recipe_id="multilingual_triangle",
        name="跨语言三角校验",
        description="prompt、answer、calibration 三个语言槽完全独立，可用于任意多语言交叉训练。",
        bindings=(
            OutputBinding("text", "$slot:prompt", "always", "prompt"),
            OutputBinding("text", "$slot:answer", "peek", "answer"),
            OutputBinding("text", "$slot:calibration", "peek", "calibration"),
            OutputBinding("original_audio", "$source", "off", "source_audio"),
        ),
        metadata={"family": "multilingual", "speech_ready_channel": "prompt"},
    ),
)


class PracticeRunner:
    """Ephemeral exercise runner over durable PracticeItems.

    PracticeItem remains evidence storage. PracticeRun only controls how one
    attempt exposes language views and assets. This keeps recipe, renderer and
    language selection independent from the media evidence itself.
    """

    def __init__(self, store, translator=None) -> None:
        self.store = store
        self.translator = translator
        self.lock = asyncio.Lock()
        self.runs: dict[str, PracticeRun] = {}
        self.recipes = {recipe.recipe_id: recipe for recipe in BUILTIN_RECIPES}

    def list_recipes(self) -> list[dict[str, Any]]:
        return [recipe.to_dict() for recipe in BUILTIN_RECIPES]

    @staticmethod
    def _source_language(item: dict[str, Any]) -> str:
        preferred_id = item.get("preferred_unit_id")
        evidence = item.get("evidence_units") or []
        if preferred_id:
            for unit in evidence:
                if unit.get("unit_id") == preferred_id and unit.get("source_language"):
                    return str(unit["source_language"])
        for view in item.get("language_views") or []:
            if view.get("provenance") == "source" and view.get("language"):
                return str(view["language"])
        return "und"

    @staticmethod
    def _translation_languages(item: dict[str, Any]) -> list[str]:
        result: list[str] = []
        for view in item.get("language_views") or []:
            if view.get("provenance") != "translation":
                continue
            language = str(view.get("language") or "").strip()
            if language and language not in result:
                result.append(language)
        return result

    @classmethod
    def available_languages(cls, item: dict[str, Any]) -> dict[str, Any]:
        source = cls._source_language(item)
        all_languages: list[str] = []
        for view in item.get("language_views") or []:
            language = str(view.get("language") or "").strip()
            if language and language not in all_languages:
                all_languages.append(language)
        return {
            "source": source,
            "translations": cls._translation_languages(item),
            "all": all_languages,
        }

    @classmethod
    def _default_slots(cls, item: dict[str, Any]) -> dict[str, str]:
        available = cls.available_languages(item)
        source = available["source"]
        translations = available["translations"]
        first_translation = translations[0] if translations else source
        second_translation = translations[1] if len(translations) > 1 else first_translation
        return {
            "prompt": first_translation,
            "answer": first_translation,
            "calibration": second_translation,
        }

    @staticmethod
    def _resolve_language(selector: str, source_language: str, slots: dict[str, str]) -> str:
        if selector == "$source":
            return source_language
        if selector.startswith("$slot:"):
            name = selector.split(":", 1)[1]
            return str(slots.get(name) or "")
        return selector

    @staticmethod
    def _select_view(item: dict[str, Any], language: str, selector: str) -> dict[str, Any] | None:
        candidates = [
            view for view in (item.get("language_views") or [])
            if str(view.get("language") or "") == language
        ]
        if not candidates:
            return None
        if selector == "$source":
            for view in candidates:
                if view.get("provenance") == "source":
                    return view
        else:
            for view in candidates:
                if view.get("provenance") == "translation" and not view.get("degraded"):
                    return view
            for view in candidates:
                if view.get("provenance") == "translation":
                    return view
        return candidates[0]

    @staticmethod
    def _audio_asset(item: dict[str, Any]) -> dict[str, Any] | None:
        for asset in item.get("assets") or []:
            if asset.get("kind") == "audio_clip":
                return asset
        return None

    @classmethod
    def _requirements_status(cls, item: dict[str, Any], requirements: tuple[str, ...]) -> tuple[bool, list[str]]:
        missing: list[str] = []
        for requirement in requirements:
            if requirement == "original_audio" and cls._audio_asset(item) is None:
                missing.append(requirement)
        return (not missing, missing)

    @classmethod
    def _resolve_binding(
        cls,
        *,
        item: dict[str, Any],
        binding: OutputBinding,
        source_language: str,
        slots: dict[str, str],
        renderer_overrides: dict[str, str],
    ) -> dict[str, Any]:
        renderer = str(renderer_overrides.get(binding.channel) or binding.renderer)
        language = cls._resolve_language(binding.language, source_language, slots)
        result = {
            "renderer": renderer,
            "language_selector": binding.language,
            "language": language,
            "visibility": binding.visibility,
            "channel": binding.channel,
            "metadata": dict(binding.metadata),
            "available": False,
            "reason": None,
            "view": None,
            "asset": None,
        }

        if renderer == "text":
            if not language:
                result["reason"] = "language_slot_unresolved"
                return result
            view = cls._select_view(item, language, binding.language)
            if view is None:
                result["reason"] = "language_view_unavailable"
                return result
            result["available"] = True
            result["view"] = dict(view)
            return result

        if renderer == "original_audio":
            asset = cls._audio_asset(item)
            if asset is None:
                result["reason"] = "original_audio_unavailable"
                return result
            result["available"] = True
            result["asset"] = dict(asset)
            return result

        if renderer == "export":
            # Alpha22: export is a real renderer over an arbitrary LanguageView.
            # The renderer exposes a stable backend endpoint; clients choose the
            # concrete serialization (currently text or JSON) without changing
            # recipe semantics.
            if not language:
                result["reason"] = "language_slot_unresolved"
                return result
            view = cls._select_view(item, language, binding.language)
            if view is None:
                result["reason"] = "language_view_unavailable"
                return result
            practice_id = str(item.get("practice_id") or "")
            if not practice_id:
                result["reason"] = "practice_id_unavailable"
                return result
            result["available"] = True
            result["view"] = dict(view)
            result["export"] = {
                "endpoint": f"/api/v1/practice/items/{practice_id}/export",
                "formats": ["txt", "json"],
                "default_format": "txt",
            }
            return result

        if renderer == "speech":
            # Alpha16: speech is a real renderer over the selected LanguageView.
            # Delivery is intentionally provider-neutral: a client may use the
            # server TTS endpoint or a client-side provider such as browser
            # speechSynthesis without changing recipe semantics.
            if not language:
                result["reason"] = "language_slot_unresolved"
                return result
            view = cls._select_view(item, language, binding.language)
            if view is None:
                result["reason"] = "language_view_unavailable"
                return result
            result["available"] = True
            result["view"] = dict(view)
            result["speech"] = {
                "endpoint": "/api/v1/speech/synthesize",
                "client_fallback": "browser-speech-synthesis",
            }
            return result

        result["reason"] = f"renderer_not_implemented:{renderer}"
        return result

    async def create_run(
        self,
        practice_id: str,
        *,
        recipe_id: str,
        language_slots: dict[str, str] | None = None,
        renderer_overrides: dict[str, str] | None = None,
        custom_bindings: tuple[OutputBinding, ...] | None = None,
    ) -> PracticeRun | None:
        item = await self.store.get_item(practice_id)
        if item is None:
            return None
        recipe = self.recipes.get(recipe_id)
        if recipe is None and custom_bindings is None:
            raise KeyError("recipe not found")

        if custom_bindings is not None:
            bindings = custom_bindings
            requirements: tuple[str, ...] = ()
            response_mode = "text"
            effective_recipe_id = recipe_id or "custom"
        else:
            assert recipe is not None
            bindings = recipe.bindings
            requirements = recipe.requirements
            response_mode = recipe.response_mode
            effective_recipe_id = recipe.recipe_id

        source_language = self._source_language(item)
        slots = self._default_slots(item)
        for key, value in (language_slots or {}).items():
            value = str(value or "").strip()
            if value:
                slots[str(key)] = value
        overrides = {str(k): str(v) for k, v in (renderer_overrides or {}).items() if str(v).strip()}

        # Alpha23: lazily enrich missing translation LanguageViews required by this run.
        if self.translator is not None:
            requested_languages = []
            for binding in bindings:
                language = self._resolve_language(binding.language, source_language, slots)
                if language and language != source_language and language not in requested_languages:
                    requested_languages.append(language)
            for language in requested_languages:
                if self._select_view(item, language, language) is None:
                    try:
                        await self.store.ensure_language_view(practice_id, language, self.translator)
                    except Exception:
                        pass
            item = await self.store.get_item(practice_id) or item

        requirements_ok, missing_requirements = self._requirements_status(item, requirements)
        resolved = [
            self._resolve_binding(
                item=item,
                binding=binding,
                source_language=source_language,
                slots=slots,
                renderer_overrides=overrides,
            )
            for binding in bindings
        ]
        now = _utc_now_iso()
        run = PracticeRun(
            run_id=uuid.uuid4().hex,
            practice_id=practice_id,
            recipe_id=effective_recipe_id,
            created_at=now,
            updated_at=now,
            state="active",
            language_slots=slots,
            resolved_bindings=resolved,
            response_mode=response_mode,
            metadata={
                "source_language": source_language,
                "available_languages": self.available_languages(item),
                "requirements_ok": requirements_ok,
                "missing_requirements": missing_requirements,
                "renderer_overrides": overrides,
                "custom": custom_bindings is not None,
            },
        )
        async with self.lock:
            self.runs[run.run_id] = run
        return run

    async def get_run(self, run_id: str) -> PracticeRun | None:
        async with self.lock:
            return self.runs.get(run_id)

    async def reveal(self, run_id: str, channel: str) -> PracticeRun | None:
        async with self.lock:
            run = self.runs.get(run_id)
            if run is None:
                return None
            known_channels = {str(binding.get("channel")) for binding in run.resolved_bindings}
            if channel not in known_channels:
                raise KeyError("channel not found")
            run.revealed_channels.add(channel)
            run.touch()
            return run

    async def complete(
        self,
        run_id: str,
        *,
        score: float | None,
        outcome: str | None,
        response_text: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[PracticeRun, Any] | None:
        async with self.lock:
            run = self.runs.get(run_id)
            if run is None:
                return None
            run.state = "completed"
            run.touch()
            snapshot = run
        progress = await self.store.record_attempt(
            snapshot.practice_id,
            mode=snapshot.recipe_id,
            score=score,
            outcome=outcome,
            response_text=response_text,
            metadata={
                "run_id": snapshot.run_id,
                "language_slots": dict(snapshot.language_slots),
                "revealed_channels": sorted(snapshot.revealed_channels),
                "resolved_bindings": [
                    {
                        "channel": binding.get("channel"),
                        "renderer": binding.get("renderer"),
                        "language": binding.get("language"),
                        "available": binding.get("available"),
                    }
                    for binding in snapshot.resolved_bindings
                ],
                **dict(metadata or {}),
            },
        )
        return snapshot, progress

    async def abandon(self, run_id: str) -> bool:
        async with self.lock:
            return self.runs.pop(run_id, None) is not None
