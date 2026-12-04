"""V0.2 founder lifecycle. Secret arguments never enter audit details."""
import hmac
import secrets
import time

from .policy import Denied, digest, require
from .storage import event, one, transaction, verify


def fingerprint(secret):
    require(isinstance(secret, str) and secret.isascii() and secret.isprintable()
            and not any(c.isspace() for c in secret) and 32 <= len(secret) <= 512,
            "Use an independently generated secret of at least 32 characters")
    return digest(secret)


def install(db, token, recovery):
    token_hash, recovery_hash = fingerprint(token), fingerprint(recovery)
    require(not hmac.compare_digest(token_hash, recovery_hash), "Independent credentials required")
    require(not db.execute("SELECT 1 FROM actors WHERE credential=?", (recovery_hash,)).fetchone(),
            "Credential already assigned")
    db.execute("""CREATE TABLE security(id INTEGER PRIMARY KEY CHECK(id=1), academy TEXT UNIQUE NOT NULL,
                recovery TEXT UNIQUE NOT NULL, generation INTEGER NOT NULL)""")
    db.execute("CREATE TABLE retired(digest TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE sessions(digest TEXT PRIMARY KEY, expires INTEGER NOT NULL,
                generation INTEGER NOT NULL)""")
    db.execute("INSERT INTO security VALUES(1,?,?,1)", (secrets.token_hex(16), recovery_hash))
    db.execute("PRAGMA user_version=2")


def unused(db, value):
    hashed = fingerprint(value)
    collision = db.execute("""
        SELECT 1 FROM actors WHERE credential=?
        UNION ALL SELECT 1 FROM security WHERE recovery=?
        UNION ALL SELECT 1 FROM retired WHERE digest=?
        UNION ALL SELECT 1 FROM sessions WHERE digest=?
        LIMIT 1
    """, (hashed,) * 4).fetchone()
    require(collision is None, "A fresh independent credential is required")
    return hashed


def owner(db, token):
    require(isinstance(token, str), "Founder authorization required")
    row = one(db, "SELECT credential,active FROM actors WHERE id='founder'")
    require(row["active"] and hmac.compare_digest(row["credential"], digest(token)),
            "Founder authorization required")


def change(db, action, proof, *, new_token=None, new_recovery=None, authorized=False):
    require(action in {"rotate", "revoke_founder", "recover_founder"}, "Unknown security action")
    with transaction(db):
        verify(db)
        db.execute("SAVEPOINT lifecycle")
        try:
            require(authorized is True, "Explicit founder authorization required")
            sec = one(db, "SELECT * FROM security")
            if action == "recover_founder":
                require(isinstance(proof, str) and hmac.compare_digest(sec["recovery"], digest(proof)),
                        "Recovery authorization required")
                replacement = unused(db, new_recovery)
                require(new_token != new_recovery, "Independent credentials required")
            else:
                owner(db, proof)
            previous = one(db, "SELECT credential FROM actors WHERE id='founder'")[0]
            if action != "revoke_founder":
                new_hash = unused(db, new_token)
            if action == "recover_founder":
                db.execute("INSERT INTO retired VALUES(?)", (sec["recovery"],))
                db.execute("UPDATE security SET recovery=?", (replacement,))
            db.execute("INSERT OR IGNORE INTO retired VALUES(?)", (previous,))
            if action == "revoke_founder":
                db.execute("UPDATE actors SET active=0 WHERE id='founder'")
            else:
                db.execute("UPDATE actors SET credential=?,active=1 WHERE id='founder'", (new_hash,))
            db.execute("UPDATE security SET generation=generation+1")
            if action != "rotate":
                pause(db)
            grant = None
            if action == "revoke_founder":
                # One short-lived export after revocation lets the founder persist
                # the disabled state. It cannot authenticate to the engine.
                grant = Session(secrets.token_urlsafe(32))
                db.execute("INSERT INTO sessions SELECT ?,?,generation FROM security",
                           (digest(grant._bearer), int(time.time()) + 300))
            event(db, "founder", action)
        except Denied:
            db.execute("ROLLBACK TO lifecycle")
            event(db, "unverified", "security_denied", operation=action)
        else:
            return grant
    raise Denied("Security change denied. Verify authorization and fresh independent credentials.")


def pause(db):
    db.execute("UPDATE control SET stopped=1,epoch=epoch+1")
    db.execute("UPDATE tasks SET state='failed' WHERE state='running'")


class Session:
    """In-memory capability. Notebook display and serialization never return its bearer."""
    __slots__ = ("_bearer",)

    def __init__(self, bearer):
        self._bearer = bearer

    def __reduce__(self):
        raise TypeError("Session handles cannot be serialized")


def session(db, token, ttl=1800):
    """Return an opaque, short-lived handle to the trusted in-process caller."""
    require(type(ttl) is int and 1 <= ttl <= 3600, "Session TTL must be 1..3600 seconds")
    with transaction(db):
        verify(db)
        try:
            owner(db, token)
        except Denied:
            event(db, "unverified", "session_denied")
        else:
            handle = secrets.token_urlsafe(32)
            db.execute("INSERT INTO sessions SELECT ?,?,generation FROM security",
                       (digest(handle), int(time.time()) + ttl))
            event(db, "founder", "session_open", lifetime_seconds=ttl)
            return Session(handle)
    raise Denied("Founder authorization required")
