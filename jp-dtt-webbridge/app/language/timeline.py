from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from statistics import median
from typing import Callable

from app.language.models import TemporalAnchor


@dataclass(frozen=True)
class TimelineSample:
    source_domain: str
    source_ms: float
    target_domain: str
    target_ms: float
    observed_wall_ms: float | None = None
    playback_rate: float | None = None
    discontinuity_hint: bool = False
    metadata: dict = field(default_factory=dict)


@dataclass
class TimelineCalibrationState:
    source_domain: str
    target_domain: str
    generation: int = 0
    scale: float = 1.0
    offset_ms: float = 0.0
    sample_count: int = 0
    source_span_ms: float = 0.0
    median_error_ms: float | None = None
    stable: bool = False
    updated_wall_ms: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class ClockDomainCalibrator:
    """Robust affine mapper between two monotonic media clock domains.

    A calibration is deliberately segmented. A seek, source switch, or a large
    unexplained residual starts a new generation instead of bending an old map
    until it becomes meaningless.
    """

    def __init__(self, source_domain: str, target_domain: str, *, max_samples: int = 16) -> None:
        self.source_domain = source_domain
        self.target_domain = target_domain
        self.samples: deque[TimelineSample] = deque(maxlen=max_samples)
        self.state = TimelineCalibrationState(source_domain, target_domain)
        self.discontinuities = 0

    def reset(self) -> None:
        self.samples.clear()
        self.state = TimelineCalibrationState(
            self.source_domain,
            self.target_domain,
            generation=self.state.generation + 1,
        )
        self.discontinuities += 1

    def _predict(self, source_ms: float) -> float:
        return self.state.scale * source_ms + self.state.offset_ms

    def add(self, sample: TimelineSample) -> tuple[TimelineCalibrationState, bool]:
        discontinuity = bool(sample.discontinuity_hint)
        if self.samples and not discontinuity:
            last = self.samples[-1]
            # Clocks moving materially backwards are a hard segment boundary.
            if sample.source_ms < last.source_ms - 250 or sample.target_ms < last.target_ms - 750:
                discontinuity = True
            elif self.state.sample_count >= 2:
                residual = abs(sample.target_ms - self._predict(sample.source_ms))
                # Large seek/source switch. Keep the threshold generous so normal
                # browser/message scheduling jitter never creates false segments.
                if residual > 1800:
                    discontinuity = True
        if discontinuity:
            self.reset()

        self.samples.append(sample)
        self._recompute()
        return self.state, discontinuity

    def _recompute(self) -> None:
        items = list(self.samples)
        if not items:
            return
        if len(items) == 1:
            sample = items[0]
            rate = float(sample.playback_rate or 1.0)
            if not 0.05 <= abs(rate) <= 8.0:
                rate = 1.0
            self.state.scale = rate
            self.state.offset_ms = sample.target_ms - rate * sample.source_ms
            self.state.sample_count = 1
            self.state.source_span_ms = 0.0
            self.state.median_error_ms = None
            self.state.stable = False
            self.state.updated_wall_ms = sample.observed_wall_ms
            return

        slopes: list[float] = []
        for left_index, left in enumerate(items[:-1]):
            for right in items[left_index + 1 :]:
                dx = right.source_ms - left.source_ms
                if abs(dx) < 120:
                    continue
                slope = (right.target_ms - left.target_ms) / dx
                if 0.05 <= slope <= 8.0:
                    slopes.append(float(slope))

        if slopes:
            scale = float(median(slopes))
        else:
            rates = [float(item.playback_rate) for item in items if item.playback_rate and 0.05 <= abs(float(item.playback_rate)) <= 8.0]
            scale = float(median(rates)) if rates else self.state.scale

        offsets = [item.target_ms - scale * item.source_ms for item in items]
        offset = float(median(offsets))
        errors = [abs(item.target_ms - (scale * item.source_ms + offset)) for item in items]
        span = max(item.source_ms for item in items) - min(item.source_ms for item in items)
        med_error = float(median(errors)) if errors else None

        self.state.scale = scale
        self.state.offset_ms = offset
        self.state.sample_count = len(items)
        self.state.source_span_ms = float(span)
        self.state.median_error_ms = med_error
        self.state.stable = bool(len(items) >= 3 and span >= 700 and med_error is not None and med_error <= 180)
        self.state.updated_wall_ms = items[-1].observed_wall_ms

    def map_value(self, value_ms: float) -> float | None:
        if not self.state.stable:
            return None
        return self.state.scale * float(value_ms) + self.state.offset_ms

    def map_anchor(self, anchor: TemporalAnchor) -> TemporalAnchor | None:
        if anchor.domain != self.source_domain or not self.state.stable:
            return None
        start = None if anchor.start_ms is None else round(self.map_value(anchor.start_ms))
        end = None if anchor.end_ms is None else round(self.map_value(anchor.end_ms))
        return TemporalAnchor(domain=self.target_domain, start_ms=start, end_ms=end)


class TimelineCalibrationStore:
    def __init__(self) -> None:
        self._calibrators: dict[tuple[str, str], ClockDomainCalibrator] = {}

    def clear(self) -> None:
        self._calibrators.clear()

    def add(self, sample: TimelineSample) -> tuple[TimelineCalibrationState, bool]:
        key = (sample.source_domain, sample.target_domain)
        calibrator = self._calibrators.get(key)
        if calibrator is None:
            calibrator = ClockDomainCalibrator(*key)
            self._calibrators[key] = calibrator
        return calibrator.add(sample)

    def map_anchor(self, anchor: TemporalAnchor, target_domain: str) -> TemporalAnchor | None:
        if anchor.domain == target_domain:
            return anchor
        direct = self._calibrators.get((anchor.domain, target_domain))
        if direct is not None:
            mapped = direct.map_anchor(anchor)
            if mapped is not None:
                return mapped

        reverse = self._calibrators.get((target_domain, anchor.domain))
        if reverse is None or not reverse.state.stable or abs(reverse.state.scale) < 1e-9:
            return None
        scale = reverse.state.scale
        offset = reverse.state.offset_ms

        def invert(value: int | None) -> int | None:
            if value is None:
                return None
            return round((float(value) - offset) / scale)

        return TemporalAnchor(
            domain=target_domain,
            start_ms=invert(anchor.start_ms),
            end_ms=invert(anchor.end_ms),
        )

    def snapshot(self) -> list[dict]:
        return [
            calibrator.state.to_dict()
            for calibrator in self._calibrators.values()
        ]

    def stable_pairs(self) -> list[tuple[str, str]]:
        return [
            key for key, calibrator in self._calibrators.items()
            if calibrator.state.stable
        ]
