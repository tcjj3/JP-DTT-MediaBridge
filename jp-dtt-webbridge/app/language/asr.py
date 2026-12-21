from __future__ import annotations

import asyncio
from dataclasses import replace
import re
from pathlib import Path

import numpy as np

from app.config import Settings
from app.language.models import AsrResult, LanguageCandidate
from app.language.vad import SpeechUtterance


HIRAGANA_KATAKANA = re.compile(r"[\u3040-\u30ff]")
LATIN = re.compile(r"[A-Za-z]")
THAI = re.compile(r"[\u0e00-\u0e7f]")
HANGUL = re.compile(r"[\uac00-\ud7af]")


class LanguageDependencyError(RuntimeError):
    pass


def _script_ratios(text: str) -> dict[str, float]:
    chars = [c for c in text if not c.isspace() and not c.isdigit()]
    total = max(1, len(chars))
    return {
        "ja": sum(bool(HIRAGANA_KATAKANA.match(c)) for c in chars) / total,
        "latin": sum(bool(LATIN.match(c)) for c in chars) / total,
        "th": sum(bool(THAI.match(c)) for c in chars) / total,
        "ko": sum(bool(HANGUL.match(c)) for c in chars) / total,
    }


def detect_language_mode(result: AsrResult) -> str:
    ratios = _script_ratios(result.text)
    active = sum(
        (
            ratios["ja"] > 0.08,
            ratios["latin"] > 0.18,
            ratios["th"] > 0.10,
            ratios["ko"] > 0.10,
        )
    )
    if active >= 2:
        return "mixed"
    if result.source_language == "ja" and ratios["ja"] > 0.04 and ratios["latin"] > 0.18:
        return "mixed"
    if result.language_probability < 0.58:
        return "uncertain"
    return "single"


def _script_conflict(result: AsrResult) -> bool:
    ratios = _script_ratios(result.text)
    lang = result.source_language
    if lang == "ja":
        return ratios["latin"] > 0.78 or ratios["th"] > 0.45 or ratios["ko"] > 0.45
    if lang == "en":
        return ratios["ja"] > 0.55 or ratios["th"] > 0.45 or ratios["ko"] > 0.45
    if lang == "th":
        return ratios["th"] < 0.15
    if lang == "ko":
        return ratios["ko"] < 0.15
    return False


def needs_second_pass(result: AsrResult) -> bool:
    if result.language_probability < 0.72:
        return True
    if len(result.candidates) >= 2:
        if result.candidates[0].probability - result.candidates[1].probability < 0.18:
            return True
    if _script_conflict(result):
        return True
    if result.compression_ratio is not None and result.compression_ratio > 2.5:
        return True
    return False


def candidate_score(result: AsrResult, rolling_language: str | None) -> float:
    score = result.language_probability * 2.0
    if result.avg_logprob is not None:
        score += result.avg_logprob
    if result.no_speech_probability is not None:
        score -= result.no_speech_probability
    if result.compression_ratio is not None and result.compression_ratio > 2.5:
        score -= 1.0
    if _script_conflict(result):
        score -= 1.5
    if result.source_language == rolling_language:
        score += 0.15
    return score


class MultilingualWhisperEngine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = None
        self.model_error: str | None = None
        self.load_lock = asyncio.Lock()
        self.inference_lock = asyncio.Lock()
        self.loaded_device: str | None = None
        self.loaded_compute_type: str | None = None

    @staticmethod
    def dependency_status() -> tuple[bool, str | None]:
        try:
            import faster_whisper  # noqa: F401
            import numpy  # noqa: F401
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        return True, None

    async def ensure_loaded(self) -> None:
        if self.model is not None:
            return
        if self.model_error:
            raise LanguageDependencyError(self.model_error)

        async with self.load_lock:
            if self.model is not None:
                return
            from faster_whisper import WhisperModel

            root = Path(self.settings.asr_model_root)
            root.mkdir(parents=True, exist_ok=True)
            requested_device = self.settings.asr_device
            requested_compute = self.settings.asr_compute_type
            try:
                self.model = await asyncio.to_thread(
                    WhisperModel,
                    self.settings.asr_model,
                    device=requested_device,
                    compute_type=requested_compute,
                    download_root=str(root),
                )
                self.loaded_device = requested_device
                self.loaded_compute_type = requested_compute
            except Exception as first_exc:
                if requested_device not in {"auto", "cuda"}:
                    self.model_error = (
                        "ASR model could not be loaded. "
                        f"{type(first_exc).__name__}: {first_exc}"
                    )
                    raise LanguageDependencyError(self.model_error) from first_exc
                try:
                    print(
                        "[Language] CUDA ASR unavailable; falling back to CPU int8: "
                        f"{type(first_exc).__name__}: {first_exc}"
                    )
                    self.model = await asyncio.to_thread(
                        WhisperModel,
                        self.settings.asr_model,
                        device="cpu",
                        compute_type="int8",
                        download_root=str(root),
                    )
                    self.loaded_device = "cpu"
                    self.loaded_compute_type = "int8"
                except Exception as second_exc:
                    self.model_error = (
                        "ASR model could not be loaded on CUDA/auto or CPU. "
                        "Run install-language.bat and check CTranslate2 runtime. "
                        f"GPU={type(first_exc).__name__}: {first_exc}; "
                        f"CPU={type(second_exc).__name__}: {second_exc}"
                    )
                    raise LanguageDependencyError(self.model_error) from second_exc

    async def transcribe(
        self,
        utterance: SpeechUtterance,
        *,
        partial: bool,
        rolling_language: str | None,
        forced_language: str | None = None,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        client_id: str | None = None,
        session_id: str | None = None,
        cue_id: str | None = None,
        revision: int = 0,
    ) -> AsrResult | None:
        del client_id, session_id, cue_id, revision
        await self.ensure_loaded()
        async with self.inference_lock:
            return await asyncio.to_thread(
                self._transcribe_sync,
                utterance,
                partial,
                rolling_language,
                forced_language,
                initial_prompt,
                hotwords,
            )

    def _transcribe_sync(
        self,
        utterance: SpeechUtterance,
        partial: bool,
        rolling_language: str | None,
        forced_language: str | None,
        initial_prompt: str | None,
        hotwords: str | None,
    ) -> AsrResult | None:
        assert self.model is not None
        pcm = np.frombuffer(utterance.pcm_s16le, dtype="<i2")
        audio = pcm.astype(np.float32) / 32768.0
        language = forced_language
        if partial and language is None:
            language = rolling_language

        transcribe_kwargs = {
            "language": language,
            "task": "transcribe",
            "beam_size": 1 if partial else 3,
            "temperature": 0,
            "word_timestamps": False,
            "vad_filter": False,
            "condition_on_previous_text": False,
            "multilingual": True,
            "language_detection_threshold": self.settings.asr_language_detection_threshold,
            "language_detection_segments": self.settings.asr_language_detection_segments,
        }
        if initial_prompt:
            transcribe_kwargs["initial_prompt"] = initial_prompt
        if hotwords:
            transcribe_kwargs["hotwords"] = hotwords
        segments, info = self.model.transcribe(audio, **transcribe_kwargs)
        items = list(segments)
        text = "".join(item.text for item in items).strip()
        if not text:
            return None

        candidates = tuple(
            LanguageCandidate(code=str(code), probability=float(probability))
            for code, probability in (info.all_language_probs or [])[:8]
        )
        avg_logprob = None
        no_speech = None
        compression = None
        if items:
            avg_logprob = sum(float(item.avg_logprob) for item in items) / len(items)
            no_speech = max(float(item.no_speech_prob) for item in items)
            compression = max(float(item.compression_ratio) for item in items)

        result = AsrResult(
            text=text,
            source_language=str(info.language),
            language_probability=float(info.language_probability),
            candidates=candidates,
            language_mode="single",
            avg_logprob=avg_logprob,
            no_speech_probability=no_speech,
            compression_ratio=compression,
        )
        return replace(result, language_mode=detect_language_mode(result))

    async def transcribe_final_with_review(
        self,
        utterance: SpeechUtterance,
        *,
        rolling_language: str | None,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        client_id: str | None = None,
        session_id: str | None = None,
        cue_id: str | None = None,
        revision: int = 0,
    ) -> AsrResult | None:
        automatic = await self.transcribe(
            utterance,
            partial=False,
            rolling_language=None,
            initial_prompt=initial_prompt,
            hotwords=hotwords,
            client_id=client_id,
            session_id=session_id,
            cue_id=cue_id,
            revision=revision,
        )
        if automatic is None:
            return None
        if not self.settings.asr_second_pass or not needs_second_pass(automatic):
            return automatic

        languages: list[str] = []
        for candidate in automatic.candidates[:2]:
            if candidate.code not in languages:
                languages.append(candidate.code)
        if rolling_language and rolling_language not in languages:
            languages.append(rolling_language)

        alternatives = [automatic]
        for language in languages[:3]:
            if language == automatic.source_language:
                continue
            forced = await self.transcribe(
                utterance,
                partial=False,
                rolling_language=None,
                forced_language=language,
                initial_prompt=initial_prompt,
                hotwords=hotwords,
                client_id=client_id,
                session_id=session_id,
                cue_id=cue_id,
                revision=revision,
            )
            if forced is not None:
                alternatives.append(forced)

        return max(
            alternatives,
            key=lambda item: candidate_score(item, rolling_language),
        )
