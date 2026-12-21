from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

import numpy as np


SAMPLE_RATE = 16_000
FRAME_SAMPLES = 512


@dataclass(frozen=True)
class SpeechUtterance:
    pcm_s16le: bytes
    start_sample: int
    end_sample: int

    @property
    def start_ms(self) -> int:
        return round(self.start_sample * 1000 / SAMPLE_RATE)

    @property
    def end_ms(self) -> int:
        return round(self.end_sample * 1000 / SAMPLE_RATE)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


class AdaptiveEnergyVad:
    """Small dependency-free streaming VAD for the first test build.

    The thresholds adapt to the observed noise floor. It is intentionally
    conservative and can later be replaced by Silero without changing the
    language-session interface.
    """

    def __init__(
        self,
        *,
        min_silence_ms: int = 420,
        pre_roll_ms: int = 256,
        max_utterance_seconds: float = 18.0,
    ) -> None:
        self.min_silence_frames = max(
            3,
            math.ceil(min_silence_ms / (FRAME_SAMPLES * 1000 / SAMPLE_RATE)),
        )
        self.pre_roll: deque[bytes] = deque(
            maxlen=max(1, math.ceil(pre_roll_ms / 32))
        )
        self.max_frames = max(
            10,
            math.ceil(max_utterance_seconds * SAMPLE_RATE / FRAME_SAMPLES),
        )
        self.noise_floor = 0.004
        self.total_samples = 0
        self.speaking = False
        self.speech_run = 0
        self.silence_run = 0
        self.current_start_sample: int | None = None
        self.current_frames: list[bytes] = []

    @staticmethod
    def _rms(frame: bytes) -> float:
        samples = np.frombuffer(frame, dtype="<i2").astype(np.float32)
        if samples.size == 0:
            return 0.0
        samples /= 32768.0
        return float(np.sqrt(np.mean(samples * samples) + 1e-12))

    def reset(self) -> None:
        self.pre_roll.clear()
        self.speaking = False
        self.speech_run = 0
        self.silence_run = 0
        self.current_start_sample = None
        self.current_frames.clear()

    def snapshot(self) -> SpeechUtterance | None:
        if not self.speaking or self.current_start_sample is None:
            return None
        return SpeechUtterance(
            pcm_s16le=b"".join(self.current_frames),
            start_sample=self.current_start_sample,
            end_sample=self.total_samples,
        )

    def feed(self, frame: bytes) -> list[SpeechUtterance]:
        if len(frame) != FRAME_SAMPLES * 2:
            return []

        frame_start = self.total_samples
        self.total_samples += FRAME_SAMPLES
        rms = self._rms(frame)

        threshold = max(0.010, self.noise_floor * 3.2)
        is_voice = rms >= threshold

        if not self.speaking and not is_voice:
            self.noise_floor = self.noise_floor * 0.985 + rms * 0.015

        self.pre_roll.append(frame)
        completed: list[SpeechUtterance] = []

        if not self.speaking:
            self.speech_run = self.speech_run + 1 if is_voice else 0
            if self.speech_run >= 3:
                self.speaking = True
                self.silence_run = 0
                self.current_frames = list(self.pre_roll)
                self.current_start_sample = max(
                    0,
                    frame_start - (len(self.current_frames) - 1) * FRAME_SAMPLES,
                )
            return completed

        self.current_frames.append(frame)
        self.silence_run = 0 if is_voice else self.silence_run + 1

        if self.silence_run >= self.min_silence_frames:
            utterance = self._finish(self.total_samples)
            if utterance is not None:
                completed.append(utterance)
        elif len(self.current_frames) >= self.max_frames:
            utterance = self._finish(self.total_samples)
            if utterance is not None:
                completed.append(utterance)

        return completed

    def _finish(self, end_sample: int) -> SpeechUtterance | None:
        if self.current_start_sample is None or not self.current_frames:
            self.reset()
            return None

        utterance = SpeechUtterance(
            pcm_s16le=b"".join(self.current_frames),
            start_sample=self.current_start_sample,
            end_sample=end_sample,
        )
        self.reset()
        if utterance.duration_ms < 320:
            return None
        return utterance
