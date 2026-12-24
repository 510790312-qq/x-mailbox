"""Database access: PostgreSQL (psycopg) or embedded SQLite.

SQLite support exists for the all-in-one Windows package, where running a
PostgreSQL server is impractical. It is a thin compatibility layer: the
repositories keep issuing the same SQL, and this module translates the few
PostgreSQL-isms they use (%s placeholders, ANY(%s), advisory lock,
INTERVAL, BIGSERIAL/ADD COLUMN IF NOT EXISTS in the schema) and converts
datetime/bool values to and from SQLite storage formats.
"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources
import os
import re
import sqlite3
import threading
from urllib.parse import unquote, urlsplit

import click
from flask import Flask, current_app, g
from flask.cli import with_appcontext

try:
    import psycopg
except ImportError:  # all-in-one package ships without psycopg
    psycopg = None


class DatabaseError(Exception):
    """Raised for SQLite failures, mirroring psycopg.Error's role."""


DB_ERRORS = (DatabaseError,) + ((psycopg.Error,) if psycopg is not None else ())

_sqlite_lock = threading.RLock()
_BOOL_COLUMNS = {"bound", "token_valid"}
_DATETIME_COLUMNS = {
    "last_refresh_time", "bound_at", "expires_at", "locked_until",
    "refresh_lease_expires_at", "created_at", "updated_at",
    "verification_code_received_at", "pinned_at",
}


def _is_sqlite_url(url: str) -> bool:
    return isinstance(url, str) and url.startswith("sqlite:")


def _sqlite_path(url: str) -> str:
    rest = url[len("sqlite:"):]
    if rest in (":memory:", "//:memory:"):
        return ":memory:"
    if rest.startswith("//"):
        # sqlite:///relative.db, sqlite:////abs/path.db,
        # sqlite:///C:/path.db (Windows drive)
        path = unquote(urlsplit(url).path)
        if re.match(r"^/[A-Za-z]:/", path):
            path = path[1:]
        elif url.startswith("sqlite:////"):
            pass  # absolute POSIX path, keep leading /
        else:
            path = path.lstrip("/")
        return path
    return unquote(rest)


class _SQLiteCursor:
    def __init__(self, cursor: sqlite3.Cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._cursor.close()
        return False

    def execute(self, sql, params=()):
        sql, params = _translate_sql(sql, params)
        try:
            self._cursor.execute(sql, params)
        except sqlite3.Error as error:
            raise DatabaseError(str(error)) from None
        return self

    def _convert(self, row):
        if row is None:
            return None
        names = [col[0] for col in self._cursor.description or ()]
        converted = []
        for name, value in zip(names, row):
            if name in _BOOL_COLUMNS and value is not None:
                value = bool(value)
            elif name in _DATETIME_COLUMNS and isinstance(value, str):
                value = _parse_datetime(value)
            converted.append(value)
        return tuple(converted)

    def fetchone(self):
        return self._convert(self._cursor.fetchone())

    def fetchall(self):
        return [self._convert(row) for row in self._cursor.fetchall()]

    def fetchmany(self, size=1):
        return [self._convert(row) for row in self._cursor.fetchmany(size)]


class _SQLiteConnection:
    is_sqlite = True

    def __init__(self, path: str):
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
        self._connection = sqlite3.connect(
            path, timeout=30, check_same_thread=False
        )
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA busy_timeout=30000")
        self._connection.execute("PRAGMA foreign_keys=ON")

    def execute(self, sql, params=()):
        return _SQLiteCursor(self._connection.cursor()).execute(sql, params)

    def cursor(self, name=None):
        return _SQLiteCursor(self._connection.cursor())

    def commit(self):
        try:
            self._connection.commit()
        except sqlite3.Error as error:
            raise DatabaseError(str(error)) from None

    def rollback(self):
        try:
            self._connection.rollback()
        except sqlite3.Error as error:
            raise DatabaseError(str(error)) from None

    def close(self):
        self._connection.close()


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _format_datetime(value: datetime) -> str:
    # Match SQLite CURRENT_TIMESTAMP / datetime() text format so string
    # comparisons in SQL stay chronological.
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def _translate_sql(sql: str, params):
    params = list(params or ())
    if "pg_advisory_xact_lock" in sql:
        return "SELECT 1", []
    sql = sql.replace(
        "EXCLUDED.updated_at + INTERVAL '15 minutes'",
        "datetime(EXCLUDED.updated_at, '+15 minutes')",
    )
    # Expand = ANY(%s) with a list parameter into IN (?, ?, ...)
    while "= ANY(%s)" in sql:
        index = sql[:sql.index("= ANY(%s)")].count("%s")
        values = params[index]
        placeholders = ", ".join("?" for _ in values) or "NULL"
        sql = sql.replace("= ANY(%s)", f"IN ({placeholders})", 1)
        params[index:index + 1] = list(values)
    sql = sql.replace("%s", "?")
    converted = []
    for param in params:
        if isinstance(param, datetime):
            converted.append(_format_datetime(param))
        elif isinstance(param, bool):
            converted.append(int(param))
        else:
            converted.append(param)
    return sql, converted


def connect_database(url: str):
    if _is_sqlite_url(url):
        return _SQLiteConnection(_sqlite_path(url))
    if psycopg is None:
        raise DatabaseError(
            "PostgreSQL support (psycopg) is not installed in this package; "
            "use a sqlite: DATABASE_URL"
        )
    return psycopg.connect(url)


def get_db():
    connection = g.get("db")
    if connection is None:
        connection = connect_database(current_app.config["DATABASE_URL"])
        g.db = connection
    return connection


def close_db(error: BaseException | None = None) -> None:
    connection = g.pop("db", None)
    if connection is None:
        return

    if error is not None:
        _run_cleanup(connection.rollback, "database rollback", error)
    _run_cleanup(connection.close, "database close", error)


def _run_cleanup(
    operation: Callable[[], object],
    description: str,
    primary_error: BaseException | None,
) -> None:
    try:
        operation()
    except BaseException as cleanup_error:
        if primary_error is None:
            raise
        primary_error.add_note(f"{description} failed: {cleanup_error!r}")


@contextmanager
def transaction(connection=None) -> Iterator:
    active_connection = connection if connection is not None else get_db()
    # Serialize SQLite access: replaces the advisory lock / row locking the
    # PostgreSQL code relies on, and avoids "database is locked" errors.
    lock = _sqlite_lock if getattr(active_connection, "is_sqlite", False) else None
    if lock is not None:
        lock.acquire()
    try:
        try:
            yield active_connection
        except BaseException as error:
            _run_cleanup(active_connection.rollback, "database rollback", error)
            raise

        try:
            active_connection.commit()
        except BaseException as error:
            _run_cleanup(active_connection.rollback, "database rollback", error)
            raise
    finally:
        if lock is not None:
            lock.release()


def read_schema() -> str:
    return (
        resources.files("mail_manager")
        .joinpath("schema.sql")
        .read_text(encoding="utf-8")
    )


def execute_schema(connection, sql: str) -> None:
    if not getattr(connection, "is_sqlite", False):
        connection.execute(sql)
        return
    for statement in sql.split(";"):
        statement = statement.strip()
        if not statement:
            continue
        statement = statement.replace(
            "BIGSERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT"
        )
        # SQLite has no ADD COLUMN IF NOT EXISTS; ignore duplicates.
        statement = re.sub(
            r"ADD COLUMN IF NOT EXISTS", "ADD COLUMN", statement,
            flags=re.IGNORECASE,
        )
        try:
            connection.execute(statement)
        except DatabaseError as error:
            if "duplicate column" not in str(error).lower():
                raise


@click.command("init-db")
@with_appcontext
def init_db_command() -> None:
    connection = connect_database(current_app.config["DATABASE_URL"])
    primary_error = None
    try:
        with transaction(connection):
            execute_schema(connection, read_schema())
    except BaseException as error:
        primary_error = error
        raise
    finally:
        _run_cleanup(connection.close, "database close", primary_error)
    click.echo("Initialized the database.")


def init_app(app: Flask) -> None:
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
