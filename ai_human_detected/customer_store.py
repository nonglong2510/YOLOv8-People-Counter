import re
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ai_human_detected.session_store import session_database_path

_MEMBER_CODE_PATTERN = re.compile(r"[A-Za-z0-9-]{3,32}\Z")
_LOYALTY_VISIT_INTERVAL = 5


@dataclass(frozen=True)
class LoyaltyMember:
    member_id: int
    member_code: str
    display_name: str | None
    consented_at: datetime
    created_at: datetime
    visit_count: int
    last_visit_at: datetime | None
    last_offer_type: str | None


@dataclass(frozen=True)
class LoyaltyVisit:
    visit_id: int
    member_id: int
    visit_number: int
    visited_at: datetime
    offer_type: str | None


class DuplicateMemberCodeError(ValueError):
    pass


class LoyaltyMemberNotFoundError(LookupError):
    pass


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamps must include timezone information.")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _member_code(value: str) -> str:
    if not isinstance(value, str) or not _MEMBER_CODE_PATTERN.fullmatch(value):
        raise ValueError("Member code must contain 3 to 32 letters, numbers, or hyphens.")
    return value.upper()


def _display_name(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Display name must be text.")
    clean_name = value.strip()
    if len(clean_name) > 50:
        raise ValueError("Display name cannot exceed 50 characters.")
    return clean_name or None


class CustomerStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or session_database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS loyalty_members (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    member_code TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT,
                    consented_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS loyalty_visits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    member_id INTEGER NOT NULL REFERENCES loyalty_members(id)
                        ON DELETE CASCADE,
                    visit_number INTEGER NOT NULL CHECK (visit_number > 0),
                    visited_at TEXT NOT NULL,
                    offer_type TEXT CHECK (
                        offer_type IS NULL OR offer_type IN ('welcome', 'loyalty')
                    ),
                    UNIQUE (member_id, visit_number)
                );
                CREATE INDEX IF NOT EXISTS idx_loyalty_visits_member_time
                    ON loyalty_visits(member_id, visited_at);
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

    @staticmethod
    def _member_from_row(row: sqlite3.Row) -> LoyaltyMember:
        return LoyaltyMember(
            member_id=row["id"],
            member_code=row["member_code"],
            display_name=row["display_name"],
            consented_at=datetime.fromisoformat(row["consented_at"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            visit_count=row["visit_count"],
            last_visit_at=(
                datetime.fromisoformat(row["last_visit_at"])
                if row["last_visit_at"] is not None
                else None
            ),
            last_offer_type=row["last_offer_type"],
        )

    @staticmethod
    def _visit_from_row(row: sqlite3.Row) -> LoyaltyVisit:
        return LoyaltyVisit(
            visit_id=row["id"],
            member_id=row["member_id"],
            visit_number=row["visit_number"],
            visited_at=datetime.fromisoformat(row["visited_at"]),
            offer_type=row["offer_type"],
        )

    def create_member(
        self,
        member_code: str,
        display_name: str | None,
        consent: bool,
    ) -> LoyaltyMember:
        if type(consent) is not bool or not consent:
            raise ValueError("The customer must consent to loyalty record keeping.")
        clean_code = _member_code(member_code)
        clean_name = _display_name(display_name)
        now = datetime.now(timezone.utc)
        timestamp = _format_timestamp(now)
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO loyalty_members
                        (member_code, display_name, consented_at, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (clean_code, clean_name, timestamp, timestamp),
                )
                member_id = int(cursor.lastrowid)
        except sqlite3.IntegrityError as error:
            if "loyalty_members.member_code" in str(error):
                raise DuplicateMemberCodeError("Member code already exists.") from error
            raise
        return self.get_member(member_id)

    def list_members(
        self,
        query: str | None = None,
        limit: int = 200,
    ) -> list[LoyaltyMember]:
        if type(limit) is not int or limit < 1 or limit > 200:
            raise ValueError("Member limit must be between 1 and 200.")
        clean_query = query.strip().upper() if isinstance(query, str) else ""
        if len(clean_query) > 32:
            raise ValueError("Search query cannot exceed 32 characters.")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT m.id, m.member_code, m.display_name, m.consented_at,
                    m.created_at, COUNT(v.id) AS visit_count,
                    MAX(v.visited_at) AS last_visit_at,
                    (
                        SELECT recent.offer_type
                        FROM loyalty_visits AS recent
                        WHERE recent.member_id = m.id
                        ORDER BY recent.visit_number DESC
                        LIMIT 1
                    ) AS last_offer_type
                FROM loyalty_members AS m
                LEFT JOIN loyalty_visits AS v ON v.member_id = m.id
                WHERE ? = '' OR m.member_code LIKE ?
                GROUP BY m.id
                ORDER BY COALESCE(MAX(v.visited_at), m.created_at) DESC, m.id DESC
                LIMIT ?
                """,
                (clean_query, f"%{clean_query}%", limit),
            ).fetchall()
        return [self._member_from_row(row) for row in rows]

    def get_member(self, member_id: int) -> LoyaltyMember:
        if type(member_id) is not int or member_id < 1:
            raise ValueError("Member ID must be a positive integer.")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT m.id, m.member_code, m.display_name, m.consented_at,
                    m.created_at, COUNT(v.id) AS visit_count,
                    MAX(v.visited_at) AS last_visit_at,
                    (
                        SELECT recent.offer_type
                        FROM loyalty_visits AS recent
                        WHERE recent.member_id = m.id
                        ORDER BY recent.visit_number DESC
                        LIMIT 1
                    ) AS last_offer_type
                FROM loyalty_members AS m
                LEFT JOIN loyalty_visits AS v ON v.member_id = m.id
                WHERE m.id = ?
                GROUP BY m.id
                """,
                (member_id,),
            ).fetchone()
        if row is None:
            raise LoyaltyMemberNotFoundError("Member does not exist.")
        return self._member_from_row(row)

    def update_display_name(
        self,
        member_id: int,
        display_name: str | None,
    ) -> LoyaltyMember:
        if type(member_id) is not int or member_id < 1:
            raise ValueError("Member ID must be a positive integer.")
        clean_name = _display_name(display_name)
        with self._connect() as connection:
            result = connection.execute(
                "UPDATE loyalty_members SET display_name = ? WHERE id = ?",
                (clean_name, member_id),
            )
        if result.rowcount == 0:
            raise LoyaltyMemberNotFoundError("Member does not exist.")
        return self.get_member(member_id)

    def record_visit(
        self,
        member_id: int,
        visited_at: datetime | None = None,
    ) -> LoyaltyVisit:
        if type(member_id) is not int or member_id < 1:
            raise ValueError("Member ID must be a positive integer.")
        timestamp = _format_timestamp(visited_at or datetime.now(timezone.utc))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            member = connection.execute(
                "SELECT id FROM loyalty_members WHERE id = ?",
                (member_id,),
            ).fetchone()
            if member is None:
                raise LoyaltyMemberNotFoundError("Member does not exist.")
            previous_visits = connection.execute(
                "SELECT COUNT(*) AS visit_count FROM loyalty_visits WHERE member_id = ?",
                (member_id,),
            ).fetchone()["visit_count"]
            visit_number = previous_visits + 1
            offer_type = (
                "welcome"
                if visit_number == 1
                else "loyalty"
                if visit_number % _LOYALTY_VISIT_INTERVAL == 0
                else None
            )
            cursor = connection.execute(
                """
                INSERT INTO loyalty_visits
                    (member_id, visit_number, visited_at, offer_type)
                VALUES (?, ?, ?, ?)
                """,
                (member_id, visit_number, timestamp, offer_type),
            )
            visit_id = int(cursor.lastrowid)
            row = connection.execute(
                """
                SELECT id, member_id, visit_number, visited_at, offer_type
                FROM loyalty_visits WHERE id = ?
                """,
                (visit_id,),
            ).fetchone()
        return self._visit_from_row(row)

    def list_visits(self, member_id: int, limit: int = 100) -> list[LoyaltyVisit]:
        if type(member_id) is not int or member_id < 1:
            raise ValueError("Member ID must be a positive integer.")
        if type(limit) is not int or limit < 1 or limit > 100:
            raise ValueError("Visit limit must be between 1 and 100.")
        with self._connect() as connection:
            member = connection.execute(
                "SELECT id FROM loyalty_members WHERE id = ?",
                (member_id,),
            ).fetchone()
            if member is None:
                raise LoyaltyMemberNotFoundError("Member does not exist.")
            rows = connection.execute(
                """
                SELECT id, member_id, visit_number, visited_at, offer_type
                FROM loyalty_visits
                WHERE member_id = ?
                ORDER BY visit_number DESC
                LIMIT ?
                """,
                (member_id, limit),
            ).fetchall()
        return [self._visit_from_row(row) for row in rows]

    def delete_member(self, member_id: int) -> None:
        if type(member_id) is not int or member_id < 1:
            raise ValueError("Member ID must be a positive integer.")
        with self._connect() as connection:
            result = connection.execute(
                "DELETE FROM loyalty_members WHERE id = ?",
                (member_id,),
            )
        if result.rowcount == 0:
            raise LoyaltyMemberNotFoundError("Member does not exist.")
