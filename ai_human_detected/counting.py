import math
from dataclasses import dataclass


@dataclass(frozen=True)
class CountingLine:
    x1: float
    y1: float
    x2: float
    y2: float
    inside_sign: int

    def __post_init__(self) -> None:
        coordinates = (self.x1, self.y1, self.x2, self.y2)
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0 <= value <= 1
            for value in coordinates
        ):
            raise ValueError("Counting line coordinates must be finite values from 0 to 1.")
        if math.hypot(self.x2 - self.x1, self.y2 - self.y1) < 0.05:
            raise ValueError("Counting line endpoints must be at least 5% of the frame apart.")
        if type(self.inside_sign) is not int or self.inside_sign not in (-1, 1):
            raise ValueError("The inside side must be either -1 or 1.")


@dataclass
class _TrackSide:
    stable_side: int | None = None
    candidate_side: int | None = None
    candidate_frames: int = 0
    last_seen: float = 0.0


class LineCrossingCounter:
    def __init__(
        self,
        line: CountingLine | None = None,
        confirmation_frames: int = 2,
        track_timeout_seconds: float = 5.0,
    ) -> None:
        if type(confirmation_frames) is not int or confirmation_frames < 1:
            raise ValueError("Confirmation frames must be a positive integer.")
        if (
            isinstance(track_timeout_seconds, bool)
            or not isinstance(track_timeout_seconds, (int, float))
            or not math.isfinite(track_timeout_seconds)
            or track_timeout_seconds <= 0
        ):
            raise ValueError("Track timeout must be a positive finite number.")
        self.line = line
        self.confirmation_frames = confirmation_frames
        self.track_timeout_seconds = track_timeout_seconds
        self._tracks: dict[int, _TrackSide] = {}

    def set_line(self, line: CountingLine | None) -> None:
        self.line = line
        self.reset_tracks()

    def reset_tracks(self) -> None:
        self._tracks.clear()

    def update(
        self,
        positions: dict[int, tuple[float, float]],
        frame_width: int,
        frame_height: int,
        current_time: float,
    ) -> list[str]:
        if frame_width <= 0 or frame_height <= 0:
            raise ValueError("Frame dimensions must be positive.")
        if not math.isfinite(current_time):
            raise ValueError("Current time must be finite.")
        if self.line is None:
            return []

        x1 = self.line.x1 * frame_width
        y1 = self.line.y1 * frame_height
        x2 = self.line.x2 * frame_width
        y2 = self.line.y2 * frame_height
        line_dx = x2 - x1
        line_dy = y2 - y1
        line_length_squared = line_dx * line_dx + line_dy * line_dy
        line_width = math.sqrt(line_length_squared)
        margin = max(2.0, min(frame_width, frame_height) * 0.02)
        events: list[str] = []

        for track_id, (x, y) in positions.items():
            if type(track_id) is not int or track_id < 0:
                raise ValueError("Track IDs must be non-negative integers.")
            if not math.isfinite(x) or not math.isfinite(y):
                raise ValueError("Track positions must be finite.")

            signed_distance = ((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)) / line_width
            projection = ((x - x1) * line_dx + (y - y1) * line_dy) / line_length_squared
            within_segment = -0.02 <= projection <= 1.02
            observed_side = (
                1 if signed_distance > margin else -1 if signed_distance < -margin else 0
            )
            state = self._tracks.setdefault(track_id, _TrackSide())
            state.last_seen = current_time
            if observed_side == 0:
                state.candidate_side = None
                state.candidate_frames = 0
                continue
            if observed_side == state.stable_side:
                state.candidate_side = None
                state.candidate_frames = 0
                continue
            if observed_side == state.candidate_side:
                state.candidate_frames += 1
            else:
                state.candidate_side = observed_side
                state.candidate_frames = 1
            if state.candidate_frames < self.confirmation_frames:
                continue

            previous_side = state.stable_side
            state.stable_side = observed_side
            state.candidate_side = None
            state.candidate_frames = 0
            if previous_side is not None and within_segment:
                events.append(
                    "entry" if observed_side == self.line.inside_sign else "exit"
                )

        stale_ids = [
            track_id
            for track_id, state in self._tracks.items()
            if current_time - state.last_seen > self.track_timeout_seconds
        ]
        for track_id in stale_ids:
            del self._tracks[track_id]
        return events
