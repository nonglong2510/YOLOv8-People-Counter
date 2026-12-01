import argparse
import math
import random
import sqlite3
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from ai_human_detected.capacity import CapacityStatus
from ai_human_detected.session_store import SessionStore, session_database_path

DEMO_BATCH_ID = "quarter-demo-last-90-days-v1"
REPORT_DAYS = 90
CAPACITY_LIMIT = 30
SAMPLES_PER_SESSION = 60


def _timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _status(people_count: int) -> CapacityStatus:
    if people_count > CAPACITY_LIMIT:
        return CapacityStatus.OVER_CAPACITY
    if people_count == CAPACITY_LIMIT:
        return CapacityStatus.AT_CAPACITY
    if people_count >= CAPACITY_LIMIT * 0.8:
        return CapacityStatus.NEAR_CAPACITY
    return CapacityStatus.NORMAL


def _remove_batch(connection: sqlite3.Connection) -> int:
    connection.execute(
        """
        DELETE FROM occupancy_samples
        WHERE session_id IN (
            SELECT id FROM monitoring_sessions WHERE demo_batch_id = ?
        )
        """,
        (DEMO_BATCH_ID,),
    )
    cursor = connection.execute(
        "DELETE FROM monitoring_sessions WHERE demo_batch_id = ?",
        (DEMO_BATCH_ID,),
    )
    return cursor.rowcount


def _seed_batch(connection: sqlite3.Connection) -> tuple[int, int, datetime, datetime]:
    local_now = datetime.now().astimezone().replace(microsecond=0)
    last_day = local_now.date()
    first_day = last_day - timedelta(days=REPORT_DAYS - 1)
    generator = random.Random(1062026)
    session_count = 0
    sample_rows = []

    for day_offset in range(REPORT_DAYS):
        session_date = first_day + timedelta(days=day_offset)
        if session_date == last_day:
            shifts = (
                local_now - timedelta(hours=2),
                local_now - timedelta(hours=1),
            )
        else:
            shifts = (
                datetime.combine(session_date, time(11, 0), tzinfo=local_now.tzinfo),
                datetime.combine(session_date, time(18, 0), tzinfo=local_now.tzinfo),
            )

        for shift_index, started_at in enumerate(shifts):
            ended_at = started_at + timedelta(seconds=SAMPLES_PER_SESSION)
            cursor = connection.execute(
                """
                INSERT INTO monitoring_sessions
                    (started_at, ended_at, capacity_limit, camera_index,
                     entry_count, exit_count, schedule_id, demo_batch_id)
                VALUES (?, ?, ?, 0, ?, ?, NULL, ?)
                """,
                (
                    _timestamp(started_at),
                    _timestamp(ended_at),
                    CAPACITY_LIMIT,
                    generator.randint(16, 52),
                    generator.randint(14, 49),
                    DEMO_BATCH_ID,
                ),
            )
            session_id = int(cursor.lastrowid)
            session_count += 1
            baseline = generator.randint(9, 23) + (shift_index * 2)

            for sample_index in range(SAMPLES_PER_SESSION):
                rush_factor = math.sin(sample_index / (SAMPLES_PER_SESSION - 1) * math.pi)
                people_count = max(
                    0,
                    min(
                        CAPACITY_LIMIT + 6,
                        round(baseline + rush_factor * 8 + generator.randint(-3, 4)),
                    ),
                )
                sampled_at = started_at + timedelta(seconds=sample_index)
                sample_rows.append(
                    (
                        session_id,
                        _timestamp(sampled_at),
                        people_count,
                        CAPACITY_LIMIT,
                        0,
                        _status(people_count).value,
                    )
                )

    connection.executemany(
        """
        INSERT INTO occupancy_samples
            (session_id, sampled_at, people_count, capacity_limit, camera_index, status)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        sample_rows,
    )
    return session_count, len(sample_rows), first_day, last_day


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create or remove a clearly marked 90-day demo dataset."
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=session_database_path(),
        help="SQLite database path (defaults to the app database).",
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--reset",
        action="store_true",
        help="Replace only this script's existing demo batch.",
    )
    actions.add_argument(
        "--remove",
        action="store_true",
        help="Remove only this script's demo batch.",
    )
    arguments = parser.parse_args()
    database_path = arguments.database.expanduser().resolve()
    SessionStore(database_path)

    connection = sqlite3.connect(database_path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        existing_count = connection.execute(
            "SELECT COUNT(*) FROM monitoring_sessions WHERE demo_batch_id = ?",
            (DEMO_BATCH_ID,),
        ).fetchone()[0]
        if arguments.remove:
            with connection:
                removed_count = _remove_batch(connection)
            print(f"Removed {removed_count} demo sessions from {database_path}")
            return
        if existing_count and not arguments.reset:
            print(
                f"Demo batch already exists ({existing_count} sessions). "
                "Use --reset to replace it or --remove to delete it."
            )
            return

        with connection:
            if arguments.reset:
                _remove_batch(connection)
            session_count, sample_count, start_date, end_date = _seed_batch(
                connection
            )
        print(
            f"Created {session_count} demo sessions and {sample_count} occupancy "
            f"samples from {start_date} through {end_date} in {database_path}"
        )
    finally:
        connection.close()


if __name__ == "__main__":
    main()
