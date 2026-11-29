"""SQLite connection management, schema initialization, and transaction helpers."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import aiosqlite

from app.config import settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS user_profile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_addr TEXT NOT NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unread' CHECK (status IN ('unread', 'read', 'archived')),
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'urgent')),
    category TEXT NOT NULL DEFAULT 'personal' CHECK (category IN ('personal', 'work', 'bills', 'newsletters')),
    received_at TEXT NOT NULL,
    read_at TEXT
);

CREATE TABLE IF NOT EXISTS email_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reply_to_email_id INTEGER REFERENCES emails(id) ON DELETE SET NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'sent_simulated')),
    created_at TEXT NOT NULL,
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS calendar_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    location TEXT,
    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled', 'cancelled')),
    created_by TEXT NOT NULL DEFAULT 'agent' CHECK (created_by IN ('user', 'agent')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payee TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise >= 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'upcoming' CHECK (status IN ('upcoming', 'due', 'overdue', 'paid_simulated')),
    category TEXT NOT NULL CHECK (category IN ('utilities', 'rent', 'insurance', 'subscriptions', 'education')),
    notes TEXT,
    created_at TEXT NOT NULL,
    paid_at TEXT
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool_call', 'tool_result')),
    content TEXT NOT NULL,
    tool_data_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
    message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    tool_name TEXT NOT NULL,
    action_summary TEXT NOT NULL,
    action_args_json TEXT NOT NULL,
    snapshot_json TEXT,
    snapshot_hash TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'superseded')),
    result_json TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pending_action_id INTEGER REFERENCES pending_actions(id) ON DELETE SET NULL,
    action_type TEXT NOT NULL CHECK (
        action_type IN ('tool_call', 'approval_granted', 'approval_rejected', 'approval_edited', 'error')
    ),
    tool_name TEXT,
    summary_redacted TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('success', 'failure', 'pending', 'rejected')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_emails_status ON emails(status);
CREATE INDEX IF NOT EXISTS idx_emails_category ON emails(category);
CREATE INDEX IF NOT EXISTS idx_events_time ON calendar_events(start_time, end_time);
CREATE INDEX IF NOT EXISTS idx_bills_status ON bills(status);
CREATE INDEX IF NOT EXISTS idx_bills_due ON bills(due_date);
CREATE INDEX IF NOT EXISTS idx_pending_status ON pending_actions(status);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_activity_time ON activity_log(created_at);
"""


def _ensure_parent_dir(db_path: str) -> None:
    if db_path != ":memory:" and not db_path.startswith("file:"):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)


async def open_connection(
    db_path: str | None = None,
    busy_timeout_ms: int | None = None,
) -> aiosqlite.Connection:
    """Open an aiosqlite connection configured for safe concurrency.

    Uses isolation_level=None so transactions are controlled explicitly
    (e.g. via BEGIN IMMEDIATE), sets PRAGMA busy_timeout, enables foreign keys,
    and enables WAL mode for file-backed databases.
    """
    target_path = db_path or settings.DB_PATH
    timeout_ms = busy_timeout_ms if busy_timeout_ms is not None else settings.SQLITE_BUSY_TIMEOUT_MS
    _ensure_parent_dir(target_path)

    conn = await aiosqlite.connect(target_path, isolation_level=None)
    conn.row_factory = aiosqlite.Row
    await conn.execute(f"PRAGMA busy_timeout = {int(timeout_ms)}")
    await conn.execute("PRAGMA foreign_keys = ON")
    if target_path != ":memory:":
        await conn.execute("PRAGMA journal_mode = WAL")
        await conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@asynccontextmanager
async def get_db(db_path: str | None = None) -> AsyncIterator[aiosqlite.Connection]:
    """Yield a configured SQLite connection for read operations."""
    conn = await open_connection(db_path=db_path)
    try:
        yield conn
    finally:
        await conn.close()


@asynccontextmanager
async def immediate_transaction(
    db_path: str | None = None,
    conn: aiosqlite.Connection | None = None,
) -> AsyncIterator[aiosqlite.Connection]:
    """Execute a write transaction using BEGIN IMMEDIATE.

    SQLite acquires a RESERVED write lock immediately before any reads occur,
    preventing read-then-write lock-upgrade deadlocks and concurrent double execution.
    Commits on clean exit; rolls back on unhandled exceptions.
    """
    owns_conn = conn is None
    target_conn = conn if conn is not None else await open_connection(db_path=db_path)
    try:
        await target_conn.execute("BEGIN IMMEDIATE")
        yield target_conn
        await target_conn.execute("COMMIT")
    except Exception:
        if target_conn.in_transaction:
            await target_conn.execute("ROLLBACK")
        raise
    finally:
        if owns_conn:
            await target_conn.close()


async def init_db(db_path: str | None = None) -> None:
    """Initialize SQLite database file and create all tables and indexes."""
    async with immediate_transaction(db_path=db_path) as conn:
        for statement in SCHEMA_SQL.strip().split(";"):
            stmt = statement.strip()
            if stmt:
                await conn.execute(stmt)
