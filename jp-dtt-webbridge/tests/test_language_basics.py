from __future__ import annotations

import numpy as np

from app.language.asr import detect_language_mode
from app.language.models import AsrResult, LanguageCandidate
from app.language.vad import AdaptiveEnergyVad, FRAME_SAMPLES


def pcm_frame(amplitude: float) -> bytes:
    samples = np.full(
        FRAME_SAMPLES,
        int(max(-1, min(1, amplitude)) * 32767),
        dtype="<i2",
    )
    return samples.tobytes()


def test_energy_vad_emits_utterance_after_silence():
    vad = AdaptiveEnergyVad(min_silence_ms=128)
    completed = []
    for _ in range(10):
        completed.extend(vad.feed(pcm_frame(0.20)))
    for _ in range(8):
        completed.extend(vad.feed(pcm_frame(0.0)))
    assert completed
    assert completed[0].duration_ms >= 320


def test_mixed_script_detection():
    result = AsrResult(
        text="今なら five percent off",
        source_language="ja",
        language_probability=0.91,
        candidates=(LanguageCandidate("ja", 0.91),),
        language_mode="single",
    )
    assert detect_language_mode(result) == "mixed"
