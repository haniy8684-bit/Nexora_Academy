"""Snapshots are ordinary files on backup media. SQLite only opens local staged copies."""
import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from . import security
from .policy import canonical, digest, require
from .runtime import local_root
from .storage import connect, event, receipt, transaction, verify


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(engine, token, destination):
    with receipt(engine.root, "snapshot"):
        return _snapshot(engine, token, destination)


def _snapshot(engine, token, destination):
    dest = Path(destination).expanduser().resolve()
    local_root(engine.root, drive=dest)
    def authorize():
        if isinstance(token, security.Session) and not engine.db.execute(
                "SELECT active FROM actors WHERE id='founder'").fetchone()[0]:
            require(engine.db.execute("""SELECT 1 FROM sessions s JOIN security k ON s.generation=k.generation
                    WHERE s.digest=? AND s.expires>?""", (digest(token._bearer), int(time.time()))).fetchone(),
                    "Revocation export authorization expired")
        else:
            require(engine.authenticate(token)["role"] == "founder", "Only founder may export a snapshot")
    authorize()
    with tempfile.TemporaryDirectory(dir=engine.root) as tmp:
        local = Path(tmp) / "snapshot.sqlite3"
        with closing(connect(local)) as replica:
            engine.db.backup(replica, pages=128)
            head = verify(replica)
            generation = replica.execute("SELECT generation FROM security").fetchone()[0]
        expected = file_sha(local)
        with transaction(engine.db):
            verify(engine.db)
            authorize()
            # If the security generation changed while copying, the caller must retry.
            require(engine.db.execute("SELECT generation FROM security").fetchone()[0] == generation,
                    "Security generation changed during snapshot. Retry.")
            folder = dest / uuid.uuid4().hex
            folder.mkdir(parents=True, exist_ok=False)
            target = folder / local.name
            with local.open("rb") as src, target.open("xb") as out:
                shutil.copyfileobj(src, out)
            require(file_sha(target) == expected, "Snapshot copy verification failed")
            manifest = {"format": 1, "sha256": expected, "audit_head": head}
            with (folder / "manifest.json").open("x", encoding="utf-8") as manifest_file:
                manifest_file.write(canonical(manifest))
            if isinstance(token, security.Session) and not engine.db.execute(
                    "SELECT active FROM actors WHERE id='founder'").fetchone()[0]:
                engine.db.execute("DELETE FROM sessions WHERE digest=?", (digest(token._bearer),))
            event(engine.db, "founder", "backup", sha256=expected, snapshot=folder.name)
        return {"folder": str(folder), **manifest}


@contextmanager
def verified_copy(root, folder, expected):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    require(manifest["format"] == 1 and manifest["sha256"] == expected, "Snapshot pin mismatch")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        local = Path(tmp) / "verified.sqlite3"
        shutil.copyfile(folder / "snapshot.sqlite3", local)
        require(file_sha(local) == expected, "Snapshot hash mismatch")
        with closing(connect(local)) as db:
            require(verify(db) == manifest["audit_head"], "Backup audit head mismatch")
        yield local


def verify_backup(root, folder, expected):
    folder = Path(folder).expanduser().resolve()
    root = local_root(root, drive=folder.parent)
    root.mkdir(parents=True, exist_ok=True)
    with (
        receipt(root, "verify_backup"), verified_copy(root, folder, expected) as copy,
        closing(connect(copy)) as db,
    ):
        return {"sha256": expected, "schema": db.execute("PRAGMA user_version").fetchone()[0],
                "stopped": bool(db.execute("SELECT stopped FROM control").fetchone()[0])}


def restore(root, folder, expected, token, *, operation="restore", new_token=None, new_recovery=None,
            authorized=False):
    require(operation in {"restore", "migrate", "recover_founder"}, "Unknown restore operation")
    folder = Path(folder).expanduser().resolve()
    root = local_root(root, drive=folder.parent)
    root.mkdir(parents=True, exist_ok=True)
    target = root / "core.sqlite3"
    with receipt(root, operation):
        require(not target.exists(), "Restore requires a fresh runtime")
        with verified_copy(root, folder, expected) as local:
            with closing(connect(local)) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if operation == "recover_founder":
                    require(version == 2, "V0.1 has no recovery credential")
                    security.change(db, operation, token, new_token=new_token, new_recovery=new_recovery,
                                    authorized=authorized)
                else:
                    security.owner(db, token)
                with transaction(db):
                    if operation == "migrate":
                        require(version == 1 and authorized is True, "Authorized V0.1 migration required")
                        hashed = security.fingerprint(new_token)
                        require(token not in (new_token, new_recovery), "Fresh independent credentials required")
                        require(not db.execute("SELECT 1 FROM actors WHERE credential=?", (hashed,)).fetchone(),
                                "Credential already assigned")
                        security.install(db, new_token, new_recovery)
                        db.execute("INSERT INTO retired SELECT credential FROM actors WHERE id='founder'")
                        db.execute("UPDATE actors SET credential=? WHERE id='founder'", (hashed,))
                        event(db, "founder", "migrate", previous_schema=1)
                    else:
                        require(version == 2, "Use authorized V0.1 migration")
                    security.pause(db)
                    db.execute("UPDATE security SET generation=generation+1")
                    event(db, "founder", "restore_paused", backup_sha256=expected)
                verify(db)
            os.link(local, target)
    return {"runtime": str(root), "stopped": True}
