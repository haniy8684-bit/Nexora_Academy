"""SQLite transactions, append-only event chain and immutable artifact checks."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime

from .policy import canonical, digest, require

SCHEMA = """
CREATE TABLE control(id INTEGER PRIMARY KEY CHECK(id=1), stopped INTEGER NOT NULL,
 epoch INTEGER NOT NULL, head TEXT NOT NULL, entries INTEGER NOT NULL);
INSERT INTO control VALUES(1,0,0,'',0);
CREATE TABLE actors(id TEXT PRIMARY KEY, principal TEXT UNIQUE NOT NULL, role TEXT NOT NULL,
 credential TEXT UNIQUE NOT NULL, qualification TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
 subjects TEXT NOT NULL DEFAULT '[]', first_grade INTEGER NOT NULL DEFAULT 1,
 last_grade INTEGER NOT NULL DEFAULT 12);
CREATE TABLE briefs(id TEXT PRIMARY KEY, subject TEXT NOT NULL, grade INTEGER NOT NULL,
 track TEXT NOT NULL, curriculum TEXT NOT NULL, goal TEXT NOT NULL, kind TEXT NOT NULL);
CREATE TABLE tasks(id TEXT PRIMARY KEY, brief TEXT NOT NULL REFERENCES briefs(id),
 owner TEXT NOT NULL REFERENCES actors(id), state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
 estimated_mib INTEGER NOT NULL DEFAULT 0);
CREATE TABLE deps(task TEXT REFERENCES tasks(id), prerequisite TEXT REFERENCES tasks(id),
 PRIMARY KEY(task,prerequisite));
CREATE TABLE versions(task TEXT REFERENCES tasks(id), revision INTEGER, body TEXT NOT NULL,
 sha TEXT NOT NULL, author TEXT REFERENCES actors(id), PRIMARY KEY(task,revision));
CREATE TABLE reviews(task TEXT, revision INTEGER, domain TEXT, stage TEXT, actor TEXT REFERENCES actors(id),
 verdict TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY(task,revision,domain,stage),
 FOREIGN KEY(task,revision) REFERENCES versions(task,revision));
CREATE TABLE events(seq INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL,
 action TEXT NOT NULL, detail TEXT NOT NULL, previous TEXT NOT NULL, sha TEXT NOT NULL);
CREATE TABLE clearances(epoch INTEGER PRIMARY KEY, expert TEXT REFERENCES actors(id), evidence TEXT NOT NULL);
PRAGMA user_version=1;
"""


def connect(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def one(db, sql, args=()):
    row = db.execute(sql, args).fetchone()
    require(row is not None, "Record not found")
    return row


def state_digest(db):
    """Bind control and authorization records to the most recent audit event."""
    import hashlib
    stamp = hashlib.sha256()
    tables: tuple[tuple[str, str], ...] = (
        ("actors", "SELECT * FROM actors ORDER BY rowid"),
        ("briefs", "SELECT * FROM briefs ORDER BY rowid"),
        ("tasks", "SELECT * FROM tasks ORDER BY rowid"),
        ("deps", "SELECT * FROM deps ORDER BY rowid"),
        ("versions", "SELECT * FROM versions ORDER BY rowid"),
        ("reviews", "SELECT * FROM reviews ORDER BY rowid"),
        ("clearances", "SELECT * FROM clearances ORDER BY rowid"),
    )
    if db.execute("PRAGMA user_version").fetchone()[0] == 2:
        tables += (
            ("security", "SELECT * FROM security ORDER BY rowid"),
            ("retired", "SELECT * FROM retired ORDER BY rowid"),
            ("sessions", "SELECT * FROM sessions ORDER BY rowid"),
        )
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nssec_cases'").fetchone():
        tables += (
            ("nssec_cases", "SELECT * FROM nssec_cases ORDER BY rowid"),
            ("nssec_plans", "SELECT * FROM nssec_plans ORDER BY rowid"),
            ("nssec_findings", "SELECT * FROM nssec_findings ORDER BY rowid"),
        )
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='education_findings' AND type='table'").fetchone():
        tables += (("education_findings", "SELECT * FROM education_findings ORDER BY rowid"),)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='education_attempts' AND type='table'").fetchone():
        tables += (("education_attempts", "SELECT * FROM education_attempts ORDER BY rowid"),)
    for table, query in tables:
        stamp.update(table.encode("ascii"))
        for row in db.execute(query):
            stamp.update(canonical(list(row)).encode("utf-8"))
            stamp.update(b"\n")
    stamp.update(canonical(list(one(db, "SELECT stopped,epoch FROM control"))).encode("utf-8"))
    return stamp.hexdigest()


def event(db, actor, action, **detail):
    control = one(db, "SELECT head,entries FROM control")
    seq = control["entries"] + 1
    stamp = datetime.now(UTC).isoformat()
    detail["state_hash"] = state_digest(db)
    values = [seq, stamp, actor, action, canonical(detail), control["head"]]
    sha = digest(canonical(values))
    db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)", (*values, sha))
    db.execute("UPDATE control SET head=?,entries=?", (sha, seq))


def verify(db):
    require(db.execute("PRAGMA user_version").fetchone()[0] in (1, 2), "Unsupported database")
    require(one(db, "PRAGMA quick_check")[0] == "ok", "SQLite integrity failure")
    require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "Broken references")
    head, count = "", 0
    for row in db.execute("SELECT * FROM events ORDER BY seq"):
        count += 1
        require(row["seq"] == count and row["previous"] == head, "Broken audit chain")
        head = digest(canonical(list(row)[:-1]))
        require(head == row["sha"], "Altered event")
    anchor = one(db, "SELECT entries,head FROM control")
    require((count, head) == tuple(anchor) and count > 0, "Invalid audit tail")
    require(json.loads(row["detail"])["state_hash"] == state_digest(db), "Altered database state")
    for row in db.execute("SELECT body,sha FROM versions"):
        require(digest(row["body"]) == row["sha"], "Altered version")
    return head


@contextmanager
def receipt(root, action):
    """Record file operations even if a failed restore never produces a database."""
    path = root / "security-operations.jsonl"
    def record(status):
        with path.open("a", encoding="utf-8") as stream:
            stream.write(canonical({"utc": datetime.now(UTC).isoformat(),
                                    "operation": action, "status": status}) + "\n")
    record("started")
    try:
        yield
    except Exception:
        record("failed")
        raise
    else:
        record("completed")
