"""Persistent workspace storage. Redis only holds recoverable or short-lived state."""
from contextlib import contextmanager
from functools import lru_cache
from queue import Empty, LifoQueue
import os
from pathlib import Path
from threading import Lock

import psycopg
from psycopg.rows import dict_row
from pymongo import MongoClient
from redis import Redis


SCHEMA = """
CREATE TABLE IF NOT EXISTS court_users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS court_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES court_users(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS court_password_resets (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES court_users(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS court_cases (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES court_users(id) ON DELETE CASCADE,
    seat TEXT NOT NULL CHECK (seat IN ('p', 'd')),
    docket JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS court_cases_owner ON court_cases (owner_id, updated_at DESC);
ALTER TABLE court_cases ADD COLUMN IF NOT EXISTS practice_key TEXT;
CREATE TABLE IF NOT EXISTS court_mcp_tokens (
    token_hash TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES court_cases(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS court_materials (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES court_cases(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    version INT NOT NULL DEFAULT 0,
    evidence_code TEXT,
    UNIQUE (case_id, evidence_code)
);
CREATE TABLE IF NOT EXISTS court_runs (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES court_cases(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES court_runs(id) ON DELETE CASCADE,
    fork_revision INT,
    change JSONB,
    model_id TEXT NOT NULL,
    current_revision INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS court_runs_case ON court_runs (case_id, created_at DESC);
ALTER TABLE court_runs ADD COLUMN IF NOT EXISTS title TEXT;
CREATE TABLE IF NOT EXISTS court_checkpoints (
    run_id TEXT NOT NULL REFERENCES court_runs(id) ON DELETE CASCADE,
    revision INT NOT NULL,
    snapshot JSONB NOT NULL,
    PRIMARY KEY (run_id, revision)
);
CREATE TABLE IF NOT EXISTS court_jobs (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES court_cases(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    input JSONB NOT NULL,
    result JSONB,
    attempts INT NOT NULL DEFAULT 0,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS court_jobs_ready ON court_jobs (status, available_at);
CREATE TABLE IF NOT EXISTS court_guide_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES court_users(id) ON DELETE CASCADE,
    case_id TEXT REFERENCES court_cases(id) ON DELETE SET NULL,
    state JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS court_guide_sessions_owner ON court_guide_sessions (user_id, updated_at DESC);
"""

_initialized = set()
_lock = Lock()
_POOL_MAX = 8
_pools: dict[str, LifoQueue] = {}


def _connection_pool(dsn):
    with _lock:
        pool = _pools.get(dsn)
        if pool is None:
            pool = LifoQueue(maxsize=_POOL_MAX)
            _pools[dsn] = pool
        return pool


def _acquire_connection(dsn, pool):
    while True:
        try:
            connection = pool.get_nowait()
        except Empty:
            return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5)
        if not connection.closed:
            return connection
        try:
            connection.close()
        except Exception:
            pass


class StorageUnavailable(Exception):
    pass


def enabled():
    return bool(os.getenv("COURT_POSTGRES_URL"))


@contextmanager
def database():
    dsn = os.getenv("COURT_POSTGRES_URL")
    if not dsn:
        raise StorageUnavailable("请先配置 PostgreSQL，或打开公开案例体验。")
    pool = _connection_pool(dsn)
    connection = _acquire_connection(dsn, pool)
    reusable = True
    try:
        if dsn not in _initialized:
            with _lock:
                if dsn not in _initialized:
                    with connection.transaction():
                        connection.execute("SELECT pg_advisory_xact_lock(93510573)")
                        connection.execute(SCHEMA)
                    _initialized.add(dsn)
        yield connection
        connection.commit()
    except BaseException:
        reusable = False
        try:
            connection.rollback()
            reusable = not connection.closed and not getattr(connection, "broken", False)
        except Exception:
            try:
                connection.close()
            except Exception:
                pass
        raise
    finally:
        if not reusable or connection.closed or getattr(connection, "broken", False):
            try:
                connection.close()
            except Exception:
                pass
        else:
            try:
                pool.put_nowait(connection)
            except Exception:
                try:
                    connection.close()
                except Exception:
                    pass


@lru_cache
def _mongo(url):
    return MongoClient(url, serverSelectionTimeoutMS=5000)


def documents():
    url = os.getenv("COURT_MONGO_URL")
    if not url:
        raise StorageUnavailable("请配置 MongoDB 后再处理附件。")
    return _mongo(url)[os.getenv("COURT_MONGO_DATABASE", "tingsong")]


@lru_cache
def _redis(url):
    return Redis.from_url(url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1)


def cache():
    url = os.getenv("COURT_REDIS_URL")
    return _redis(url) if url else None


def attachments():
    path = Path(os.getenv("COURT_FILE_DIR", Path(__file__).resolve().parents[1] / ".hearing-data"))
    path.mkdir(parents=True, exist_ok=True)
    return path
