import sqlite3
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2

from ai_human_detected.capacity import CapacityMonitor
from ai_human_detected.counting import CountingLine, LineCrossingCounter
from ai_human_detected.detector import PersonDetector
from ai_human_detected.settings import load_settings, save_settings
from ai_human_detected.session_store import (
    SAMPLE_INTERVAL_SECONDS,
    SessionReport,
    SessionStore,
    SessionSummary,
    WeeklySchedule,
    find_active_schedule,
)


class WebcamMonitor:
    def __init__(
        self,
        detector: PersonDetector,
        camera_index: int = 0,
        capacity_limit: int = 30,
        session_store: SessionStore | None = None,
        settings_path: Path | None = None,
    ) -> None:
        self.detector = detector
        self.camera_index = camera_index
        self.capacity_monitor = CapacityMonitor(capacity_limit)
        self.session_store = session_store or SessionStore()
        self.settings_path = settings_path
        self._crossing_counter = LineCrossingCounter(
            self.session_store.get_counting_line()
        )
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._capture: Any | None = None
        self._thread: threading.Thread | None = None
        self._latest_jpeg: bytes | None = None
        self._frame_id = 0
        self._people_count = 0
        self._tracked_ids: tuple[int, ...] = ()
        self._entry_count = 0
        self._exit_count = 0
        self._fps = 0.0
        self._processed_frames = 0
        self._paused = False
        self._running = False
        self._message = "Monitor is not running"
        self._active_session_id: int | None = None
        self._active_schedule_id: int | None = None
        self._last_sample_time: float | None = None
        self._last_schedule_check = 0.0

    def start(self) -> None:
        with self._lock:
            if self._running:
                raise RuntimeError("The webcam monitor is already running.")

        capture = cv2.VideoCapture(self.camera_index)
        if not capture.isOpened():
            capture.release()
            raise ValueError(f"Could not open webcam device index: {self.camera_index}")

        with self._lock:
            self.capacity_monitor.reset()
            self._capture = capture
            self._latest_jpeg = None
            self._frame_id = 0
            self._people_count = 0
            self._tracked_ids = ()
            self._entry_count = 0
            self._exit_count = 0
            self._fps = 0.0
            self._processed_frames = 0
            self._paused = False
            self._running = True
            self._message = "Camera connected"
            self._active_session_id = None
            self._active_schedule_id = None
            self._last_sample_time = None
            self._crossing_counter.reset_tracks()
            self._last_schedule_check = 0.0
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            if thread is None:
                return
            self._stop_event.set()
        thread.join(timeout=5)
        if thread.is_alive():
            raise RuntimeError("The webcam monitor did not stop within five seconds.")

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            if not self._running:
                raise RuntimeError("The webcam monitor is not running.")
            self._paused = paused
            if paused:
                self._tracked_ids = ()
                self._crossing_counter.reset_tracks()
            self._message = "Detection is paused" if paused else "Camera connected"

    def set_capacity_limit(self, capacity_limit: int) -> None:
        if type(capacity_limit) is not int or capacity_limit <= 0:
            raise ValueError("Capacity limit must be a positive integer.")
        with self._lock:
            if self._active_session_id is not None:
                raise RuntimeError("Capacity cannot change during a session.")
            if capacity_limit == self.capacity_monitor.capacity_limit:
                return
            settings = load_settings(self.settings_path)
            save_settings(
                replace(settings, capacity_limit=capacity_limit),
                self.settings_path,
            )
            self.capacity_monitor.reset(capacity_limit)

    def start_session(self) -> int:
        with self._lock:
            if not self._running:
                raise RuntimeError("The webcam monitor is not running.")
            if self._active_session_id is not None:
                raise RuntimeError("A monitoring session is already active.")
            session_id = self.session_store.start_session(
                self.capacity_monitor.capacity_limit,
                self.camera_index,
            )
            self._active_session_id = session_id
            self._active_schedule_id = None
            self._last_sample_time = None
            self._entry_count = 0
            self._exit_count = 0
            return session_id

    def end_session(self) -> SessionSummary:
        with self._lock:
            if self._active_session_id is None:
                raise RuntimeError("There is no active monitoring session.")
            return self._end_active_session_locked(
                cancel_schedule_occurrence=self._active_schedule_id is not None
            )

    def list_sessions(self, limit: int = 20) -> list[SessionSummary]:
        return self.session_store.list_sessions(limit)

    def get_report(self, days: int = 7) -> SessionReport:
        return self.session_store.get_report(days)

    def list_schedules(self) -> list[WeeklySchedule]:
        return self.session_store.list_schedules()

    def schedule_has_sessions(self, schedule_id: int) -> bool:
        return self.session_store.schedule_has_sessions(schedule_id)

    def save_schedule(
        self,
        schedule_id: int | None,
        name: str,
        start_time: str,
        end_time: str,
        weekdays: tuple[int, ...],
        enabled: bool,
    ) -> WeeklySchedule:
        return self.session_store.save_schedule(
            schedule_id,
            name,
            start_time,
            end_time,
            weekdays,
            enabled,
        )

    def delete_schedule(self, schedule_id: int) -> None:
        self.session_store.delete_schedule(schedule_id)

    def get_counting_line(self) -> CountingLine | None:
        with self._lock:
            return self._crossing_counter.line

    def set_counting_line(self, line: CountingLine | None) -> None:
        with self._lock:
            if self._active_session_id is not None:
                raise RuntimeError("The counting line cannot change during a session.")
            self.session_store.set_counting_line(line)
            self._crossing_counter.set_line(line)

    def export_csv(self) -> Path:
        return self.session_store.export_csv()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "paused": self._paused,
                "people_count": self._people_count,
                "tracked_ids": list(self._tracked_ids),
                "entry_count": self._entry_count,
                "exit_count": self._exit_count,
                "counting_line_configured": self._crossing_counter.line is not None,
                "smoothed_people_count": self.capacity_monitor.smoothed_count,
                "capacity_limit": self.capacity_monitor.capacity_limit,
                "capacity_status": self.capacity_monitor.status.value,
                "fps": round(self._fps, 1),
                "processed_frames": self._processed_frames,
                "message": self._message,
                "active_session_id": self._active_session_id,
                "active_schedule_id": self._active_schedule_id,
            }

    def get_latest_frame(self) -> tuple[int, bytes | None]:
        with self._lock:
            return self._frame_id, self._latest_jpeg

    def _end_active_session_locked(
        self,
        cancel_schedule_occurrence: bool = False,
    ) -> SessionSummary:
        session_id = self._active_session_id
        if session_id is None:
            raise RuntimeError("There is no active monitoring session.")
        summary = self.session_store.end_session(
            session_id,
            cancel_schedule_occurrence=cancel_schedule_occurrence,
        )
        self._entry_count = summary.entry_count
        self._exit_count = summary.exit_count
        self._active_session_id = None
        self._active_schedule_id = None
        self._last_sample_time = None
        return summary

    def _update_scheduled_session(self, current_time: datetime) -> None:
        schedules = self.session_store.list_schedules()
        matching_schedule = find_active_schedule(schedules, current_time)
        with self._lock:
            if self._active_session_id is not None:
                if self._active_schedule_id is None and matching_schedule is None:
                    return
                if (
                    self._active_schedule_id is not None
                    and matching_schedule is not None
                    and matching_schedule.schedule_id == self._active_schedule_id
                ):
                    return
                self._end_active_session_locked()

            if matching_schedule is None:
                return
            if matching_schedule.schedule_id is None:
                raise ValueError("A saved schedule must have an ID.")
            local_now = current_time.astimezone()
            if self.session_store.schedule_occurrence_cancelled(
                matching_schedule.schedule_id,
                local_now.date(),
            ):
                return
            self._active_session_id = self.session_store.start_session(
                self.capacity_monitor.capacity_limit,
                self.camera_index,
                started_at=current_time,
                schedule_id=matching_schedule.schedule_id,
            )
            self._active_schedule_id = matching_schedule.schedule_id
            self._last_sample_time = None
            self._entry_count = 0
            self._exit_count = 0

    def _record_crossings(
        self,
        tracked_people: dict[int, tuple[float, float]],
        frame_width: int,
        frame_height: int,
    ) -> None:
        with self._lock:
            crossings = self._crossing_counter.update(
                tracked_people,
                frame_width,
                frame_height,
                time.monotonic(),
            )
            if self._active_session_id is None:
                return
            for direction in crossings:
                self.session_store.record_crossing(
                    self._active_session_id,
                    direction,
                )
                if direction == "entry":
                    self._entry_count += 1
                else:
                    self._exit_count += 1

    def _record_session_sample(self, monotonic_time: float) -> None:
        with self._lock:
            if (
                self._active_session_id is None
                or self._paused
                or (
                    self._last_sample_time is not None
                    and monotonic_time - self._last_sample_time < SAMPLE_INTERVAL_SECONDS
                )
            ):
                return
            self.session_store.record_sample(
                self._active_session_id,
                self.capacity_monitor.smoothed_count,
                self.capacity_monitor.capacity_limit,
                self.camera_index,
                self.capacity_monitor.status,
            )
            self._last_sample_time = monotonic_time

    def _run(self) -> None:
        capture = self._capture
        if capture is None:
            raise RuntimeError("The webcam capture was not initialized.")

        started_at = time.perf_counter()
        try:
            while not self._stop_event.is_set():
                success, frame = capture.read()
                if not success:
                    with self._lock:
                        self._message = "No frame received from camera"
                    break

                with self._lock:
                    paused = self._paused

                if paused:
                    annotated_frame = frame
                    tracked_people: dict[int, tuple[float, float]] = {}
                else:
                    annotated_frame, people_count, tracked_people = (
                        self.detector.process_tracking_frame(frame)
                    )
                    with self._lock:
                        self.capacity_monitor.update(people_count)
                        self._people_count = people_count
                        self._tracked_ids = tuple(tracked_people)
                        self._processed_frames += 1
                        elapsed = max(time.perf_counter() - started_at, 1e-9)
                        self._fps = self._processed_frames / elapsed
                        self._message = "Camera connected"

                monotonic_now = time.monotonic()
                if monotonic_now - self._last_schedule_check >= SAMPLE_INTERVAL_SECONDS:
                    self._update_scheduled_session(datetime.now().astimezone())
                    self._last_schedule_check = monotonic_now
                frame_height, frame_width = frame.shape[:2]
                self._record_crossings(
                    tracked_people,
                    frame_width,
                    frame_height,
                )
                self._record_session_sample(monotonic_now)

                status = self.get_status()
                cv2.putText(
                    annotated_frame,
                    f"FPS: {status['fps']:.1f}",
                    (20, 80),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    1,
                    (0, 255, 0),
                    2,
                    cv2.LINE_AA,
                )
                encoded, buffer = cv2.imencode(".jpg", annotated_frame)
                if not encoded:
                    with self._lock:
                        self._message = "Could not encode camera frame"
                    continue

                with self._lock:
                    self._latest_jpeg = buffer.tobytes()
                    self._frame_id += 1
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as error:
            with self._lock:
                self._message = f"Monitoring error: {error}"
        except Exception as error:
            with self._lock:
                self._message = f"Monitoring error: {error}"
        finally:
            with self._lock:
                if self._active_session_id is not None:
                    try:
                        self._end_active_session_locked()
                    except (OSError, sqlite3.Error, RuntimeError, ValueError) as error:
                        self._message = f"Unable to close monitoring session: {error}"
            capture.release()
            with self._lock:
                self._capture = None
                self._running = False
                self._tracked_ids = ()
                self._crossing_counter.reset_tracks()
                if self._message == "Camera connected" or self._message == "Detection is paused":
                    self._message = "Monitor stopped"
