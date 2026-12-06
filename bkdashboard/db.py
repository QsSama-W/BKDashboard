"""SQLite layer: schema, migrations, small helpers."""

import json
import os
import sqlite3
import threading
import time

from . import conf

_local = threading.local()
_init_lock = threading.Lock()

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS users (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        name       TEXT UNIQUE NOT NULL,
        pw_hash    TEXT NOT NULL,
        pw_salt    TEXT NOT NULL,
        pw_iter    INTEGER NOT NULL,
        created    INTEGER,
        updated    INTEGER,
        last_login INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        sid       TEXT PRIMARY KEY,
        user_id   INTEGER NOT NULL,
        ip        TEXT,
        ua        TEXT,
        created   INTEGER,
        last_seen INTEGER,
        expires   INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS login_log (
        id     INTEGER PRIMARY KEY AUTOINCREMENT,
        ts     INTEGER,
        ip     TEXT,
        ua     TEXT,
        ok     INTEGER,
        reason TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        id      INTEGER PRIMARY KEY AUTOINCREMENT,
        ts      INTEGER,
        actor   TEXT,
        kind    TEXT,
        message TEXT,
        extra   TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS metrics (
        ts       INTEGER PRIMARY KEY,
        cpu      REAL,
        mem      REAL,
        disk_pct REAL,
        net_rx   REAL,
        net_tx   REAL,
        io_r     REAL,
        io_w     REAL,
        load1    REAL
    )""",
    """CREATE TABLE IF NOT EXISTS settings (
        key   TEXT PRIMARY KEY,
        value TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_login_ts ON login_log(ts)",
    "CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts)",
    "CREATE INDEX IF NOT EXISTS idx_sess_seen ON sessions(last_seen)",
]

SCHEMA_VERSION = 1


def conn():
    c = getattr(_local, "conn", None)
    if c is None:
        os.makedirs(os.path.dirname(conf.DB_PATH), exist_ok=True)
        c = sqlite3.connect(conf.DB_PATH, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA busy_timeout=8000")
        _local.conn = c
    return c


def close_local():
    """Close this thread's SQLite handle (call when a worker thread ends)."""
    c = getattr(_local, "conn", None)
    if c is not None:
        try:
            c.close()
        except Exception:
            pass
        _local.conn = None


def q(sql, args=()):
    cur = conn().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    return rows


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    c = conn()
    cur = c.execute(sql, args)
    c.commit()
    last = cur.lastrowid
    cur.close()
    return last


def xmany(sql, seq):
    c = conn()
    c.executemany(sql, seq)
    c.commit()


def migrate():
    with _init_lock:
        c = conn()
        ver = c.execute("PRAGMA user_version").fetchone()[0]
        if ver < 1:
            for stmt in SCHEMA:
                c.execute(stmt)
            c.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
            c.commit()
        # additive migrations go here (ver < 2, ...), never destructive
        if not q1("SELECT value FROM meta WHERE key='installed_at'"):
            x("INSERT OR REPLACE INTO meta(key,value) VALUES('installed_at',?)", (str(int(time.time())),))


def get_setting(key, default=None):
    row = q1("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key, value):
    x("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))


def log_event(actor, kind, message, extra=None):
    try:
        x("INSERT INTO events(ts,actor,kind,message,extra) VALUES(?,?,?,?,?)",
          (int(time.time()), actor or "-", kind, message,
           json.dumps(extra, ensure_ascii=False) if extra else None))
        x("DELETE FROM events WHERE id < (SELECT MAX(id)-5000 FROM events)")
    except Exception:
        pass


def add_metric(row):
    try:
        x("INSERT OR REPLACE INTO metrics(ts,cpu,mem,disk_pct,net_rx,net_tx,io_r,io_w,load1) "
          "VALUES(?,?,?,?,?,?,?,?,?)",
          (row["ts"], row["cpu"], row["mem"], row["disk_pct"], row["net_rx"],
           row["net_tx"], row["io_r"], row["io_w"], row["load1"]))
        if int(time.time()) % 600 < 2:
            x("DELETE FROM metrics WHERE ts < ?", (int(time.time()) - 7 * 86400,))
    except Exception:
        pass
