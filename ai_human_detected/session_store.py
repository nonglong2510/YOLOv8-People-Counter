import csv
import os
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from ai_human_detected.capacity import CapacityStatus
from ai_human_detected.counting import CountingLine

SAMPLE_INTERVAL_SECONDS = 1.0


@dataclass(frozen=True)
class SessionSummary:
    session_id: int
    started_at: datetime
    ended_at: datetime | None
    capacity_limit: int
    camera_index: int
    sample_count: int
    average_people: float | None
    peak_people: int
    near_capacity_seconds: float
    at_or_over_capacity_seconds: float
    observed_seconds: float
    entry_count: int
    exit_count: int
    schedule_id: int | None
    demo_batch_id: str | None


@dataclass(frozen=True)
class WeeklySchedule:
    schedule_id: int | None
    name: str
    start_time: time
    end_time: time
    weekdays: tuple[int, ...]
    enabled: bool


@dataclass(frozen=True)
class DailyReport:
    report_date: date
    session_count: int
    demo_session_count: int
    entry_count: int
    exit_count: int
    sample_count: int
    average_people: float | None
    peak_people: int


@dataclass(frozen=True)
class SessionReport:
    start_date: date
    end_date: date
    session_count: int
    demo_session_count: int
    entry_count: int
    exit_count: int
    sample_count: int
    average_people: float | None
    peak_people: int
    daily: tuple[DailyReport, ...]


def find_active_schedule(
    schedules: list[WeeklySchedule],
    current_time: datetime | None = None,
) -> WeeklySchedule | None:
    now = current_time or datetime.now().astimezone()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Schedule evaluation requires a timezone-aware timestamp.")
    local_now = now.astimezone()
    weekday = local_now.weekday()
    clock = local_now.time().replace(second=0, microsecond=0, tzinfo=None)
    return next(
        (
            schedule
            for schedule in schedules
            if schedule.enabled
            and weekday in schedule.weekdays
            and schedule.start_time <= clock < schedule.end_time
        ),
        None,
    )


def session_database_path() -> Path:
    if os.name == "nt":
        app_data = os.environ.get("APPDATA")
        if app_data:
            return Path(app_data) / "AIHumanDetected" / "sessions.sqlite3"
    data_home = os.environ.get("XDG_DATA_HOME")
    base_path = Path(data_home) if data_home else Path.home() / ".local" / "share"
    return base_path / "ai-human-detected" / "sessions.sqlite3"


def _utc_timestamp(value: datetime | None) -> datetime:
    timestamp = value or datetime.now(timezone.utc)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("Timestamps must include timezone information.")
    return timestamp.astimezone(timezone.utc)


def _format_timestamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds")


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


class SessionStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or session_database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS monitoring_schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
                );
                CREATE TABLE IF NOT EXISTS schedule_weekdays (
                    schedule_id INTEGER NOT NULL REFERENCES monitoring_schedules(id)
                        ON DELETE CASCADE,
                    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
                    PRIMARY KEY (schedule_id, weekday)
                );
                CREATE TABLE IF NOT EXISTS schedule_occurrence_cancellations (
                    schedule_id INTEGER NOT NULL REFERENCES monitoring_schedules(id)
                        ON DELETE CASCADE,
                    occurrence_date TEXT NOT NULL,
                    PRIMARY KEY (schedule_id, occurrence_date)
                );
                CREATE TABLE IF NOT EXISTS monitoring_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    capacity_limit INTEGER NOT NULL CHECK (capacity_limit > 0),
                    camera_index INTEGER NOT NULL CHECK (camera_index >= 0),
                    entry_count INTEGER NOT NULL DEFAULT 0 CHECK (entry_count >= 0),
                    exit_count INTEGER NOT NULL DEFAULT 0 CHECK (exit_count >= 0),
                    schedule_id INTEGER REFERENCES monitoring_schedules(id),
                    demo_batch_id TEXT
                );
                CREATE TABLE IF NOT EXISTS counting_line_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    x1 REAL NOT NULL,
                    y1 REAL NOT NULL,
                    x2 REAL NOT NULL,
                    y2 REAL NOT NULL,
                    inside_sign INTEGER NOT NULL CHECK (inside_sign IN (-1, 1))
                );
                CREATE TABLE IF NOT EXISTS occupancy_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER NOT NULL REFERENCES monitoring_sessions(id),
                    sampled_at TEXT NOT NULL,
                    people_count INTEGER NOT NULL CHECK (people_count >= 0),
                    capacity_limit INTEGER NOT NULL CHECK (capacity_limit > 0),
                    camera_index INTEGER NOT NULL CHECK (camera_index >= 0),
                    status TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_occupancy_samples_session_time
                    ON occupancy_samples(session_id, sampled_at);
                """
            )
            session_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(monitoring_sessions)"
                )
            }
            if "schedule_id" not in session_columns:
                connection.execute(
                    """
                    ALTER TABLE monitoring_sessions
                    ADD COLUMN schedule_id INTEGER REFERENCES monitoring_schedules(id)
                    """
                )
            if "demo_batch_id" not in session_columns:
                connection.execute(
                    "ALTER TABLE monitoring_sessions ADD COLUMN demo_batch_id TEXT"
                )
            for column in ("entry_count", "exit_count"):
                if column not in session_columns:
                    connection.execute(
                        f"""
                        ALTER TABLE monitoring_sessions
                        ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0
                        CHECK ({column} >= 0)
                        """
                    )

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def start_session(
        self,
        capacity_limit: int,
        camera_index: int,
        started_at: datetime | None = None,
        schedule_id: int | None = None,
        demo_batch_id: str | None = None,
    ) -> int:
        if type(capacity_limit) is not int or capacity_limit <= 0:
            raise ValueError("Capacity limit must be a positive integer.")
        if type(camera_index) is not int or camera_index < 0:
            raise ValueError("Camera index must be a non-negative integer.")
        if schedule_id is not None and (
            type(schedule_id) is not int or schedule_id <= 0
        ):
            raise ValueError("Schedule ID must be a positive integer.")
        if demo_batch_id is not None and (
            not isinstance(demo_batch_id, str)
            or not demo_batch_id.strip()
            or len(demo_batch_id) > 80
        ):
            raise ValueError("Demo batch ID must be a non-empty string up to 80 characters.")

        timestamp = _format_timestamp(_utc_timestamp(started_at))
        with self._connect() as connection:
            if schedule_id is not None:
                schedule = connection.execute(
                    "SELECT enabled FROM monitoring_schedules WHERE id = ?",
                    (schedule_id,),
                ).fetchone()
                if schedule is None or not schedule["enabled"]:
                    raise ValueError("Scheduled sessions require an enabled schedule.")
            cursor = connection.execute(
                """
                INSERT INTO monitoring_sessions
                    (started_at, capacity_limit, camera_index, schedule_id, demo_batch_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    timestamp,
                    capacity_limit,
                    camera_index,
                    schedule_id,
                    demo_batch_id.strip() if demo_batch_id else None,
                ),
            )
            return int(cursor.lastrowid)

    def save_schedule(
        self,
        schedule_id: int | None,
        name: str,
        start_time: str,
        end_time: str,
        weekdays: tuple[int, ...],
        enabled: bool,
    ) -> WeeklySchedule:
        if schedule_id is not None and (
            type(schedule_id) is not int or schedule_id <= 0
        ):
            raise ValueError("Schedule ID must be a positive integer.")
        clean_name = name.strip() if isinstance(name, str) else ""
        if not clean_name:
            raise ValueError("Schedule name cannot be empty.")
        if len(clean_name) > 40:
            raise ValueError("Schedule name cannot exceed 40 characters.")
        try:
            start = datetime.strptime(start_time, "%H:%M").time()
            end = datetime.strptime(end_time, "%H:%M").time()
        except (TypeError, ValueError) as error:
            raise ValueError("Schedule times must use the HH:MM format.") from error
        if start.strftime("%H:%M") != start_time or end.strftime("%H:%M") != end_time:
            raise ValueError("Schedule times must use the HH:MM format.")
        if start >= end:
            raise ValueError("Schedule end time must be later than its start time.")
        if type(enabled) is not bool:
            raise ValueError("Schedule enabled value must be a boolean.")
        if not isinstance(weekdays, (tuple, list, set)) or not weekdays:
            raise ValueError("Select at least one weekday for the schedule.")
        if any(type(day) is not int or day < 0 or day > 6 for day in weekdays):
            raise ValueError("Weekdays must be integers from 0 (Monday) to 6 (Sunday).")
        selected_days = tuple(sorted(set(weekdays)))

        with self._connect() as connection:
            if schedule_id is not None:
                existing = connection.execute(
                    "SELECT id FROM monitoring_schedules WHERE id = ?",
                    (schedule_id,),
                ).fetchone()
                if existing is None:
                    raise ValueError(f"Schedule {schedule_id} does not exist.")

            if enabled:
                candidates = connection.execute(
                    """
                    SELECT id, start_time, end_time FROM monitoring_schedules
                    WHERE enabled = 1 AND id != COALESCE(?, -1)
                    """,
                    (schedule_id,),
                ).fetchall()
                for candidate in candidates:
                    candidate_start = datetime.strptime(
                        candidate["start_time"], "%H:%M"
                    ).time()
                    candidate_end = datetime.strptime(
                        candidate["end_time"], "%H:%M"
                    ).time()
                    overlaps = start < candidate_end and end > candidate_start
                    if not overlaps:
                        continue
                    candidate_days = {
                        row["weekday"]
                        for row in connection.execute(
                            """
                            SELECT weekday FROM schedule_weekdays
                            WHERE schedule_id = ?
                            """,
                            (candidate["id"],),
                        )
                    }
                    if candidate_days.intersection(selected_days):
                        raise ValueError(
                            f"Schedule overlaps enabled schedule {candidate['id']}."
                        )

            if schedule_id is None:
                cursor = connection.execute(
                    """
                    INSERT INTO monitoring_schedules
                        (name, start_time, end_time, enabled)
                    VALUES (?, ?, ?, ?)
                    """,
                    (clean_name, start_time, end_time, int(enabled)),
                )
                saved_id = int(cursor.lastrowid)
            else:
                connection.execute(
                    """
                    UPDATE monitoring_schedules
                    SET name = ?, start_time = ?, end_time = ?, enabled = ?
                    WHERE id = ?
                    """,
                    (clean_name, start_time, end_time, int(enabled), schedule_id),
                )
                saved_id = schedule_id

            connection.execute(
                "DELETE FROM schedule_weekdays WHERE schedule_id = ?",
                (saved_id,),
            )
            connection.executemany(
                "INSERT INTO schedule_weekdays (schedule_id, weekday) VALUES (?, ?)",
                ((saved_id, day) for day in selected_days),
            )

        return WeeklySchedule(
            saved_id,
            clean_name,
            start,
            end,
            selected_days,
            enabled,
        )

    def get_counting_line(self) -> CountingLine | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT x1, y1, x2, y2, inside_sign FROM counting_line_config WHERE id = 1"
            ).fetchone()
        if row is None:
            return None
        return CountingLine(
            x1=row["x1"],
            y1=row["y1"],
            x2=row["x2"],
            y2=row["y2"],
            inside_sign=row["inside_sign"],
        )

    def set_counting_line(self, line: CountingLine | None) -> None:
        with self._connect() as connection:
            if line is None:
                connection.execute("DELETE FROM counting_line_config WHERE id = 1")
                return
            connection.execute(
                """
                INSERT INTO counting_line_config (id, x1, y1, x2, y2, inside_sign)
                VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    x1 = excluded.x1,
                    y1 = excluded.y1,
                    x2 = excluded.x2,
                    y2 = excluded.y2,
                    inside_sign = excluded.inside_sign
                """,
                (line.x1, line.y1, line.x2, line.y2, line.inside_sign),
            )

    def list_schedules(self) -> list[WeeklySchedule]:
        with self._connect() as connection:
            schedules = connection.execute(
                "SELECT * FROM monitoring_schedules ORDER BY id"
            ).fetchall()
            weekday_rows = connection.execute(
                "SELECT schedule_id, weekday FROM schedule_weekdays ORDER BY weekday"
            ).fetchall()

        weekdays_by_schedule: dict[int, list[int]] = {}
        for row in weekday_rows:
            weekdays_by_schedule.setdefault(row["schedule_id"], []).append(row["weekday"])
        return [
            WeeklySchedule(
                schedule_id=row["id"],
                name=row["name"],
                start_time=datetime.strptime(row["start_time"], "%H:%M").time(),
                end_time=datetime.strptime(row["end_time"], "%H:%M").time(),
                weekdays=tuple(weekdays_by_schedule.get(row["id"], [])),
                enabled=bool(row["enabled"]),
            )
            for row in schedules
        ]

    def schedule_has_sessions(self, schedule_id: int) -> bool:
        if type(schedule_id) is not int or schedule_id <= 0:
            raise ValueError("Schedule ID must be a positive integer.")
        with self._connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM monitoring_sessions WHERE schedule_id = ?",
                (schedule_id,),
            ).fetchone()[0]
        return count > 0

    def schedule_occurrence_cancelled(
        self,
        schedule_id: int,
        occurrence_date: date,
    ) -> bool:
        if type(schedule_id) is not int or schedule_id <= 0:
            raise ValueError("Schedule ID must be a positive integer.")
        if type(occurrence_date) is not date:
            raise ValueError("Occurrence date must be a date.")
        with self._connect() as connection:
            cancellation = connection.execute(
                """
                SELECT 1 FROM schedule_occurrence_cancellations
                WHERE schedule_id = ? AND occurrence_date = ?
                """,
                (schedule_id, occurrence_date.isoformat()),
            ).fetchone()
        return cancellation is not None

    def delete_schedule(self, schedule_id: int) -> None:
        if type(schedule_id) is not int or schedule_id <= 0:
            raise ValueError("Schedule ID must be a positive integer.")
        with self._connect() as connection:
            session_count = connection.execute(
                "SELECT COUNT(*) FROM monitoring_sessions WHERE schedule_id = ?",
                (schedule_id,),
            ).fetchone()[0]
            if session_count:
                raise ValueError(
                    "This schedule has session history; disable it instead of deleting it."
                )
            cursor = connection.execute(
                "DELETE FROM monitoring_schedules WHERE id = ?",
                (schedule_id,),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"Schedule {schedule_id} does not exist.")

    def record_sample(
        self,
        session_id: int,
        people_count: int,
        capacity_limit: int,
        camera_index: int,
        status: CapacityStatus,
        sampled_at: datetime | None = None,
    ) -> None:
        if type(session_id) is not int or session_id <= 0:
            raise ValueError("Session ID must be a positive integer.")
        if type(people_count) is not int or people_count < 0:
            raise ValueError("People count must be a non-negative integer.")
        if type(capacity_limit) is not int or capacity_limit <= 0:
            raise ValueError("Capacity limit must be a positive integer.")
        if type(camera_index) is not int or camera_index < 0:
            raise ValueError("Camera index must be a non-negative integer.")
        if not isinstance(status, CapacityStatus):
            raise ValueError("Status must be a CapacityStatus value.")

        timestamp = _format_timestamp(_utc_timestamp(sampled_at))
        with self._connect() as connection:
            session = connection.execute(
                "SELECT started_at, ended_at FROM monitoring_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if session is None:
                raise ValueError(f"Monitoring session {session_id} does not exist.")
            if session["ended_at"] is not None:
                raise ValueError(f"Monitoring session {session_id} has ended.")
            if timestamp < session["started_at"]:
                raise ValueError("Sample timestamp cannot be before the session start.")

            previous = connection.execute(
                """
                SELECT sampled_at FROM occupancy_samples
                WHERE session_id = ?
                ORDER BY sampled_at DESC, id DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if previous is not None and timestamp < previous["sampled_at"]:
                raise ValueError("Sample timestamps must be in chronological order.")

            connection.execute(
                """
                INSERT INTO occupancy_samples
                    (session_id, sampled_at, people_count, capacity_limit,
                     camera_index, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    timestamp,
                    people_count,
                    capacity_limit,
                    camera_index,
                    status.value,
                ),
            )

    def record_crossing(self, session_id: int, direction: str) -> None:
        if type(session_id) is not int or session_id <= 0:
            raise ValueError("Session ID must be a positive integer.")
        if direction not in ("entry", "exit"):
            raise ValueError("Crossing direction must be 'entry' or 'exit'.")
        column = "entry_count" if direction == "entry" else "exit_count"
        with self._connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE monitoring_sessions
                SET {column} = {column} + 1
                WHERE id = ? AND ended_at IS NULL
                """,
                (session_id,),
            )
            if cursor.rowcount == 1:
                return
            session = connection.execute(
                "SELECT ended_at FROM monitoring_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if session is None:
                raise ValueError(f"Monitoring session {session_id} does not exist.")
            raise ValueError(f"Monitoring session {session_id} has ended.")

    def end_session(
        self,
        session_id: int,
        ended_at: datetime | None = None,
        *,
        cancel_schedule_occurrence: bool = False,
    ) -> SessionSummary:
        if type(cancel_schedule_occurrence) is not bool:
            raise ValueError("Schedule occurrence cancellation must be a boolean.")
        timestamp = _utc_timestamp(ended_at)
        with self._connect() as connection:
            session = connection.execute(
                """
                SELECT started_at, ended_at, schedule_id
                FROM monitoring_sessions WHERE id = ?
                """,
                (session_id,),
            ).fetchone()
            if session is None:
                raise ValueError(f"Monitoring session {session_id} does not exist.")
            if session["ended_at"] is not None:
                raise ValueError(f"Monitoring session {session_id} has already ended.")
            if cancel_schedule_occurrence and session["schedule_id"] is None:
                raise ValueError("Only scheduled sessions can cancel a schedule occurrence.")
            if timestamp < _parse_timestamp(session["started_at"]):
                raise ValueError("Session end time cannot be before its start time.")
            last_sample = connection.execute(
                """
                SELECT sampled_at FROM occupancy_samples
                WHERE session_id = ?
                ORDER BY sampled_at DESC, id DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if (
                last_sample is not None
                and timestamp < _parse_timestamp(last_sample["sampled_at"])
            ):
                raise ValueError("Session end time cannot be before its last sample.")

            if cancel_schedule_occurrence:
                occurrence_date = (
                    _parse_timestamp(session["started_at"]).astimezone().date()
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO schedule_occurrence_cancellations
                        (schedule_id, occurrence_date)
                    VALUES (?, ?)
                    """,
                    (session["schedule_id"], occurrence_date.isoformat()),
                )
            connection.execute(
                "UPDATE monitoring_sessions SET ended_at = ? WHERE id = ?",
                (_format_timestamp(timestamp), session_id),
            )
        return self.get_summary(session_id)

    def get_summary(
        self,
        session_id: int,
        as_of: datetime | None = None,
    ) -> SessionSummary:
        current_time = _utc_timestamp(as_of)
        with self._connect() as connection:
            session = connection.execute(
                "SELECT * FROM monitoring_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if session is None:
                raise ValueError(f"Monitoring session {session_id} does not exist.")
            samples = connection.execute(
                """
                SELECT sampled_at, people_count, status
                FROM occupancy_samples
                WHERE session_id = ?
                ORDER BY sampled_at, id
                """,
                (session_id,),
            ).fetchall()

        started_at = _parse_timestamp(session["started_at"])
        ended_at = (
            _parse_timestamp(session["ended_at"])
            if session["ended_at"] is not None
            else None
        )
        summary_end = ended_at or current_time
        weighted_people = 0.0
        observed_seconds = 0.0
        near_capacity_seconds = 0.0
        at_or_over_capacity_seconds = 0.0

        for index, sample in enumerate(samples):
            sample_time = _parse_timestamp(sample["sampled_at"])
            next_time = (
                _parse_timestamp(samples[index + 1]["sampled_at"])
                if index + 1 < len(samples)
                else summary_end
            )
            interval = max(0.0, (next_time - sample_time).total_seconds())
            duration = min(interval, SAMPLE_INTERVAL_SECONDS)
            observed_seconds += duration
            weighted_people += sample["people_count"] * duration
            if sample["status"] == CapacityStatus.NEAR_CAPACITY.value:
                near_capacity_seconds += duration
            elif sample["status"] in (
                CapacityStatus.AT_CAPACITY.value,
                CapacityStatus.OVER_CAPACITY.value,
            ):
                at_or_over_capacity_seconds += duration

        average_people = (
            weighted_people / observed_seconds if observed_seconds else None
        )
        return SessionSummary(
            session_id=session_id,
            started_at=started_at,
            ended_at=ended_at,
            capacity_limit=session["capacity_limit"],
            camera_index=session["camera_index"],
            sample_count=len(samples),
            average_people=average_people,
            peak_people=max((sample["people_count"] for sample in samples), default=0),
            near_capacity_seconds=near_capacity_seconds,
            at_or_over_capacity_seconds=at_or_over_capacity_seconds,
            observed_seconds=observed_seconds,
            entry_count=session["entry_count"],
            exit_count=session["exit_count"],
            schedule_id=session["schedule_id"],
            demo_batch_id=session["demo_batch_id"],
        )

    def list_sessions(self, limit: int = 20) -> list[SessionSummary]:
        if type(limit) is not int or limit <= 0:
            raise ValueError("Session limit must be a positive integer.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM monitoring_sessions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self.get_summary(row["id"]) for row in rows]

    def get_report(
        self,
        days: int = 7,
        end_date: date | None = None,
    ) -> SessionReport:
        if type(days) is not int or not 1 <= days <= 365:
            raise ValueError("Report days must be an integer from 1 to 365.")
        if end_date is not None and type(end_date) is not date:
            raise ValueError("Report end date must be a date.")

        local_now = datetime.now().astimezone()
        report_end = end_date or local_now.date()
        report_start = report_end - timedelta(days=days - 1)
        timezone_info = local_now.tzinfo
        range_start = datetime.combine(
            report_start,
            time.min,
            tzinfo=timezone_info,
        ).astimezone(timezone.utc)
        range_end = datetime.combine(
            report_end + timedelta(days=1),
            time.min,
            tzinfo=timezone_info,
        ).astimezone(timezone.utc)
        start_timestamp = _format_timestamp(range_start)
        end_timestamp = _format_timestamp(range_end)

        with self._connect() as connection:
            sessions = connection.execute(
                """
                SELECT date(started_at, 'localtime') AS report_date,
                       COUNT(*) AS session_count,
                       SUM(CASE WHEN demo_batch_id IS NOT NULL THEN 1 ELSE 0 END)
                           AS demo_session_count,
                       COALESCE(SUM(entry_count), 0) AS entry_count,
                       COALESCE(SUM(exit_count), 0) AS exit_count
                FROM monitoring_sessions
                WHERE started_at >= ? AND started_at < ?
                GROUP BY report_date
                """,
                (start_timestamp, end_timestamp),
            ).fetchall()
            samples = connection.execute(
                """
                SELECT date(s.started_at, 'localtime') AS report_date,
                       COUNT(o.id) AS sample_count,
                       AVG(o.people_count) AS average_people,
                       COALESCE(MAX(o.people_count), 0) AS peak_people
                FROM monitoring_sessions AS s
                LEFT JOIN occupancy_samples AS o ON o.session_id = s.id
                WHERE s.started_at >= ? AND s.started_at < ?
                GROUP BY report_date
                """,
                (start_timestamp, end_timestamp),
            ).fetchall()

        rows_by_date: dict[date, dict[str, int | float | None]] = {}
        for row in sessions:
            row_date = date.fromisoformat(row["report_date"])
            rows_by_date[row_date] = {
                "session_count": row["session_count"],
                "demo_session_count": row["demo_session_count"],
                "entry_count": row["entry_count"],
                "exit_count": row["exit_count"],
                "sample_count": 0,
                "average_people": None,
                "peak_people": 0,
            }
        for row in samples:
            row_date = date.fromisoformat(row["report_date"])
            values = rows_by_date.setdefault(
                row_date,
                {
                    "session_count": 0,
                    "demo_session_count": 0,
                    "entry_count": 0,
                    "exit_count": 0,
                    "sample_count": 0,
                    "average_people": None,
                    "peak_people": 0,
                },
            )
            values["sample_count"] = row["sample_count"]
            values["average_people"] = row["average_people"]
            values["peak_people"] = row["peak_people"]

        daily_reports = []
        for offset in range(days):
            report_date = report_start + timedelta(days=offset)
            values = rows_by_date.get(report_date, {})
            average = values.get("average_people")
            daily_reports.append(
                DailyReport(
                    report_date=report_date,
                    session_count=int(values.get("session_count") or 0),
                    demo_session_count=int(values.get("demo_session_count") or 0),
                    entry_count=int(values.get("entry_count") or 0),
                    exit_count=int(values.get("exit_count") or 0),
                    sample_count=int(values.get("sample_count") or 0),
                    average_people=None if average is None else float(average),
                    peak_people=int(values.get("peak_people") or 0),
                )
            )
        daily = tuple(daily_reports)
        total_samples = sum(item.sample_count for item in daily)
        average_people = (
            sum(
                (item.average_people or 0.0) * item.sample_count
                for item in daily
            )
            / total_samples
            if total_samples
            else None
        )
        return SessionReport(
            start_date=report_start,
            end_date=report_end,
            session_count=sum(item.session_count for item in daily),
            demo_session_count=sum(item.demo_session_count for item in daily),
            entry_count=sum(item.entry_count for item in daily),
            exit_count=sum(item.exit_count for item in daily),
            sample_count=total_samples,
            average_people=average_people,
            peak_people=max((item.peak_people for item in daily), default=0),
            daily=daily,
        )

    def export_csv(self, path: Path | None = None) -> Path:
        export_path = path or self.path.with_name("session-reports.csv")
        summaries = self.list_sessions(limit=2**31 - 1)
        export_path.parent.mkdir(parents=True, exist_ok=True)
        with export_path.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(
                (
                    "session_id",
                    "started_at",
                    "ended_at",
                    "capacity_limit",
                    "camera_index",
                    "sample_count",
                    "average_people",
                    "peak_people",
                    "near_capacity_seconds",
                    "at_or_over_capacity_seconds",
                    "observed_seconds",
                    "entry_count",
                    "exit_count",
                    "schedule_id",
                    "demo_batch_id",
                )
            )
            for summary in reversed(summaries):
                writer.writerow(
                    (
                        summary.session_id,
                        _format_timestamp(summary.started_at),
                        _format_timestamp(summary.ended_at)
                        if summary.ended_at
                        else "",
                        summary.capacity_limit,
                        summary.camera_index,
                        summary.sample_count,
                        ""
                        if summary.average_people is None
                        else f"{summary.average_people:.2f}",
                        summary.peak_people,
                        f"{summary.near_capacity_seconds:.2f}",
                        f"{summary.at_or_over_capacity_seconds:.2f}",
                        f"{summary.observed_seconds:.2f}",
                        summary.entry_count,
                        summary.exit_count,
                        ""
                        if summary.schedule_id is None
                        else summary.schedule_id,
                        summary.demo_batch_id or "",
                    )
                )
        return export_path
