from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
import time
from typing import Protocol, TYPE_CHECKING

import httpx

from app.config import Settings
from app.language.models import TranslationRequest, TranslationResult

if TYPE_CHECKING:
    from app.language.compute_bridge import ComputeBridge


SIMPLIFIED_CHINESE_CODES = {"zh", "zh-CN", "zh-Hans"}
TRADITIONAL_CHINESE_CODES = {"zh-TW", "zh-Hant"}
CHINESE_SCRIPT_CODES = SIMPLIFIED_CHINESE_CODES | TRADITIONAL_CHINESE_CODES

LANGUAGE_LABELS = {
    "auto": "Auto",
    "ja": "Japanese",
    "en": "English",
    "zh": "Chinese",
    "zh-CN": "Simplified Chinese",
    "zh-Hans": "Simplified Chinese",
    "zh-TW": "Traditional Chinese",
    "zh-Hant": "Traditional Chinese",
    "yue": "Cantonese",
    "ko": "Korean",
    "th": "Thai",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "ru": "Russian",
    "ar": "Arabic",
    "vi": "Vietnamese",
    "id": "Indonesian",
    "pt": "Portuguese",
    "it": "Italian",
}


def language_label(code: str) -> str:
    return LANGUAGE_LABELS.get(code, code or "unknown")


def languages_equivalent(source: str, target: str) -> bool:
    if source == target:
        return True
    if source in SIMPLIFIED_CHINESE_CODES and target in SIMPLIFIED_CHINESE_CODES:
        return True
    if source in TRADITIONAL_CHINESE_CODES and target in TRADITIONAL_CHINESE_CODES:
        return True
    return False

NLLB_LANGUAGE_MAP = {
    "ja": "jpn_Jpan",
    "en": "eng_Latn",
    "zh": "zho_Hans",
    "zh-CN": "zho_Hans",
    "zh-Hans": "zho_Hans",
    "zh-TW": "zho_Hant",
    "zh-Hant": "zho_Hant",
    "yue": "yue_Hant",
    "th": "tha_Thai",
    "ko": "kor_Hang",
    "fr": "fra_Latn",
    "de": "deu_Latn",
    "es": "spa_Latn",
    "ru": "rus_Cyrl",
    "ar": "arb_Arab",
    "vi": "vie_Latn",
    "id": "ind_Latn",
    "pt": "por_Latn",
    "it": "ita_Latn",
}


class Translator(Protocol):
    backend_id: str

    async def translate(
        self,
        request: TranslationRequest,
    ) -> TranslationResult | None: ...


class TranslationProviderError(RuntimeError):
    pass


class ChineseNormalizer:
    backend_id = "chinese_normalizer"

    def __init__(self) -> None:
        self.converter = None

    def _convert(self, text: str) -> str:
        if self.converter is None:
            try:
                from opencc import OpenCC

                self.converter = OpenCC("t2s")
            except Exception:
                return text
        return str(self.converter.convert(text)).strip()

    async def translate(
        self,
        request: TranslationRequest,
    ) -> TranslationResult:
        text = await asyncio.to_thread(self._convert, request.text)
        return TranslationResult(
            text=text,
            backend=self.backend_id,
            route=(request.source_language, request.target_language),
        )


class OpenAICompatibleTranslator:
    def __init__(
        self,
        *,
        backend_id: str,
        base_url: str,
        model: str,
        api_key: str | None,
        timeout_seconds: float,
    ) -> None:
        self.backend_id = backend_id
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _prompt(request: TranslationRequest) -> str:
        context = []
        if request.source_label or request.station_name:
            context.append(f"Media source: {request.source_label or request.station_name}")
        if request.previous_original_text:
            context.append(f"上一句原文：{request.previous_original_text}")

        return (
            "Translate the following media text accurately and naturally.\n"
            f"Source language: {language_label(request.source_language)} ({request.source_language})\n"
            f"Target language: {language_label(request.target_language)} ({request.target_language})\n"
            f"Language mode: {request.language_mode}\n\n"
            "Requirements:\n"
            "1. Follow the actual source language; do not assume Japanese or any other language.\n"
            "2. Translate only the current text and do not add facts that are not present.\n"
            "3. Preserve names, places, organizations, brands, numbers and technical terms when appropriate.\n"
            "4. Preserve uncertainty, negation and modality from the source.\n"
            "5. Output only the translated text in the requested target language.\n\n"
            + ("\n".join(context) + "\n\n" if context else "")
            + f"Current source text:\n{request.text}"
        )

    async def translate(
        self,
        request: TranslationRequest,
    ) -> TranslationResult | None:
        started = time.monotonic()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a multilingual media translator. Preserve facts and output only the requested translation."
                    ),
                },
                {"role": "user", "content": self._prompt(request)},
            ],
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
            response.raise_for_status()
            data = response.json()
            text = str(data["choices"][0]["message"]["content"]).strip()
        except Exception as exc:
            raise TranslationProviderError(
                f"{self.backend_id} failed: {type(exc).__name__}: {exc}"
            ) from exc

        if not text:
            raise TranslationProviderError(f"{self.backend_id} returned empty text")

        return TranslationResult(
            text=text,
            backend=self.backend_id,
            route=(request.source_language, request.target_language),
            latency_ms=round((time.monotonic() - started) * 1000),
        )


class NllbTranslator:
    backend_id = "nllb_local"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = None
        self.tokenizer = None
        self.device = settings.nllb_device
        self.load_lock = asyncio.Lock()
        self.inference_lock = asyncio.Lock()
        self.load_error: str | None = None

    @staticmethod
    def dependency_status() -> tuple[bool, str | None]:
        try:
            import torch  # noqa: F401
            import transformers  # noqa: F401
            import sentencepiece  # noqa: F401
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        return True, None

    async def ensure_loaded(self) -> None:
        if self.model is not None and self.tokenizer is not None:
            return
        if self.load_error:
            raise TranslationProviderError(self.load_error)

        async with self.load_lock:
            if self.model is not None and self.tokenizer is not None:
                return
            try:
                import torch
                from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

                model_name = self.settings.nllb_model
                local_only = Path(model_name).exists()
                self.tokenizer = await asyncio.to_thread(
                    AutoTokenizer.from_pretrained,
                    model_name,
                    local_files_only=local_only,
                )
                dtype = torch.float16 if self.device.startswith("cuda") else torch.float32
                self.model = await asyncio.to_thread(
                    AutoModelForSeq2SeqLM.from_pretrained,
                    model_name,
                    local_files_only=local_only,
                    torch_dtype=dtype,
                    low_cpu_mem_usage=True,
                )
                self.model = self.model.to(self.device)
                self.model.eval()
            except Exception as exc:
                self.load_error = (
                    "NLLB could not be loaded. Run install-language-full.bat and "
                    "prepare-language-models.bat. "
                    f"{type(exc).__name__}: {exc}"
                )
                raise TranslationProviderError(self.load_error) from exc

    def _translate_sync(
        self,
        request: TranslationRequest,
        source_code: str,
    ) -> str:
        import torch

        assert self.model is not None
        assert self.tokenizer is not None
        self.tokenizer.src_lang = source_code
        encoded = self.tokenizer(
            request.text,
            return_tensors="pt",
            truncation=True,
            max_length=512,
        )
        encoded = {key: value.to(self.device) for key, value in encoded.items()}
        target_code = NLLB_LANGUAGE_MAP.get(request.target_language)
        if target_code is None:
            raise TranslationProviderError(
                f"NLLB target language is unsupported: {request.target_language}"
            )
        target_id = self.tokenizer.convert_tokens_to_ids(target_code)
        with torch.inference_mode():
            generated = self.model.generate(
                **encoded,
                forced_bos_token_id=target_id,
                max_new_tokens=256,
                num_beams=2,
            )
        return str(
            self.tokenizer.batch_decode(generated, skip_special_tokens=True)[0]
        ).strip()

    async def translate(
        self,
        request: TranslationRequest,
    ) -> TranslationResult | None:
        if request.language_mode != "single":
            return None
        source_code = NLLB_LANGUAGE_MAP.get(request.source_language)
        target_code = NLLB_LANGUAGE_MAP.get(request.target_language)
        if source_code is None or target_code is None:
            return None
        if languages_equivalent(request.source_language, request.target_language):
            return None

        await self.ensure_loaded()
        started = time.monotonic()
        async with self.inference_lock:
            text = await asyncio.to_thread(
                self._translate_sync,
                request,
                source_code,
            )
        if not text:
            return None
        return TranslationResult(
            text=text,
            backend=self.backend_id,
            route=(request.source_language, request.target_language),
            latency_ms=round((time.monotonic() - started) * 1000),
        )


@dataclass
class ProviderState:
    failures: int = 0
    disabled_until: float = 0.0
    last_error: str | None = None


class AdaptiveTranslator:
    def __init__(
        self,
        settings: Settings,
        compute_bridge: "ComputeBridge | None" = None,
    ) -> None:
        self.settings = settings
        self.chinese = ChineseNormalizer()
        self.providers: dict[str, Translator] = {}
        self.order = [
            item.strip().lower()
            for item in settings.translation_order.split(",")
            if item.strip()
        ]

        if compute_bridge is not None:
            from app.language.compute_bridge import ComputeTranslator

            self.providers["compute"] = ComputeTranslator(
                settings,
                compute_bridge,
            )
        if settings.translation_remote_base_url and settings.translation_remote_model:
            self.providers["remote"] = OpenAICompatibleTranslator(
                backend_id="remote_openai_compatible",
                base_url=settings.translation_remote_base_url,
                model=settings.translation_remote_model,
                api_key=settings.translation_remote_api_key,
                timeout_seconds=settings.translation_timeout_seconds,
            )
        if settings.translation_local_base_url and settings.translation_local_model:
            self.providers["local"] = OpenAICompatibleTranslator(
                backend_id="local_openai_compatible",
                base_url=settings.translation_local_base_url,
                model=settings.translation_local_model,
                api_key=settings.translation_local_api_key,
                timeout_seconds=settings.translation_timeout_seconds,
            )
        if settings.nllb_enabled:
            self.providers["nllb"] = NllbTranslator(settings)

        self.states = {name: ProviderState() for name in self.providers}
        self.cache: OrderedDict[str, TranslationResult] = OrderedDict()
        self.cache_limit = 5000
        self.cache_lock = asyncio.Lock()

    def status(self) -> dict:
        return {
            "order": self.order,
            "configured": list(self.providers),
            "providers": {
                name: {
                    "backend_id": provider.backend_id,
                    "failures": self.states[name].failures,
                    "cooldown_remaining_seconds": max(
                        0,
                        round(self.states[name].disabled_until - time.monotonic()),
                    ),
                    "last_error": self.states[name].last_error,
                }
                for name, provider in self.providers.items()
            },
        }

    @staticmethod
    def _cache_key(request: TranslationRequest) -> str:
        return "\u241f".join(
            (
                request.client_id or "",
                request.session_id or "",
                request.source_label or "",
                request.station_name or "",
                request.programme_title or "",
                request.source_language,
                request.target_language,
                request.language_mode,
                " ".join(request.text.strip().split()),
            )
        )

    async def translate(
        self,
        request: TranslationRequest,
    ) -> TranslationResult | None:
        if languages_equivalent(request.source_language, request.target_language):
            return TranslationResult(
                text=request.text,
                backend="identity_same_language",
                route=(request.source_language, request.target_language),
                latency_ms=0,
            )
        if (
            request.source_language in CHINESE_SCRIPT_CODES
            and request.target_language in SIMPLIFIED_CHINESE_CODES
        ):
            return await self.chinese.translate(request)

        key = self._cache_key(request)
        async with self.cache_lock:
            cached = self.cache.get(key)
            if cached is not None:
                self.cache.move_to_end(key)
                return TranslationResult(
                    text=cached.text,
                    backend=f"cache:{cached.backend}",
                    route=cached.route,
                    fallback_used=cached.fallback_used,
                    degraded=cached.degraded,
                    latency_ms=0,
                )

        attempted = 0
        for name in self.order:
            provider = self.providers.get(name)
            if provider is None:
                continue
            if request.language_mode != "single" and name == "nllb":
                continue

            state = self.states[name]
            if state.disabled_until > time.monotonic():
                continue

            attempted += 1
            try:
                if name == "compute":
                    provider_timeout = max(
                        5.0,
                        self.settings.compute_bridge_translation_timeout + 2.0,
                    )
                elif name == "nllb":
                    provider_timeout = max(
                        10.0,
                        self.settings.translation_timeout_seconds + 6.0,
                    )
                else:
                    provider_timeout = max(
                        1.0,
                        self.settings.translation_timeout_seconds + 1.0,
                    )

                result = await asyncio.wait_for(
                    provider.translate(request),
                    timeout=provider_timeout,
                )
                if result is None:
                    continue
                state.failures = 0
                state.disabled_until = 0.0
                state.last_error = None
                result = TranslationResult(
                    text=result.text,
                    backend=result.backend,
                    route=result.route,
                    fallback_used=attempted > 1,
                    degraded=result.degraded,
                    latency_ms=result.latency_ms,
                )
                async with self.cache_lock:
                    self.cache[key] = result
                    self.cache.move_to_end(key)
                    while len(self.cache) > self.cache_limit:
                        self.cache.popitem(last=False)
                return result
            except Exception as exc:
                state.failures += 1
                state.last_error = f"{type(exc).__name__}: {exc}"
                if state.failures >= 2:
                    state.disabled_until = time.monotonic() + 45.0

        return None
