"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"
POOL_LIMIT = 4


class _Pool:
    """Reuse warm connections so per-command latency is not dominated by WAL
    setup and teardown.  Checkout is exclusive, so a pooled connection is only
    ever used by one caller at a time."""

    def __init__(self, limit=POOL_LIMIT):
        self.limit = limit
        self.lock = threading.Lock()
        self.idle = {}

    def checkout(self, path):
        key = str(path)
        with self.lock:
            stack = self.idle.get(key)
            while stack:
                conn = stack.pop()
                try:
                    conn.execute("SELECT 1")
                    return conn
                except sqlite3.Error:
                    conn.close()
        return None

    def checkin(self, path, conn):
        key = str(path)
        with self.lock:
            stack = self.idle.setdefault(key, [])
            if len(stack) < self.limit:
                stack.append(conn)
                return
        conn.close()

    def clear(self):
        with self.lock:
            stacks, self.idle = self.idle, {}
        for stack in stacks.values():
            for conn in stack:
                conn.close()


POOL = _Pool()


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def initialize(conn):
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    planned = [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known:
        applied = {row[0] for row in conn.execute("SELECT name FROM service_metadata")}
        if all(key in applied for key, path in planned if path.is_file()):
            return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in planned:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def connect(path=None):
    path = Path(path) if path is not None else location()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        # WAL + NORMAL is durable across process crashes and cannot corrupt the
        # store; it only risks losing the last commits on an OS-level power cut.
        # It keeps single-row sign-off commits well under the station's budget.
        conn.execute("PRAGMA synchronous=NORMAL")
        initialize(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def transaction(path=None, *, write=True):
    path = Path(path) if path is not None else location()
    pooled = str(path) != ":memory:"
    conn = POOL.checkout(path) if pooled else None
    if conn is None:
        conn = connect(path)
        pooled = pooled and str(path) != ":memory:"
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        conn.rollback()
        raise
    finally:
        if pooled:
            POOL.checkin(path, conn)
        else:
            conn.close()
