"""Single-writer checkpoints for an explicitly mounted, private backup directory.

The independently retained current SHA-256 is mandatory. A file in the backup directory
is never accepted as its own trust anchor. The active SQLite file stays on local disk.
"""
import hmac
import json
import os
import re
import tempfile
from contextlib import closing, suppress
from importlib import import_module
from pathlib import Path

from . import security
from .backup import restore, snapshot, verify_backup
from .engine import Engine
from .policy import canonical, require
from .runtime import local_root
from .storage import connect, receipt, verify


def colab_secret(name, reader=None):
    if reader is None:
        try:
            reader = import_module("google.colab.userdata").get
        except ImportError:
            raise ValueError("Colab Secrets unavailable") from None
    # Provider exceptions may contain private data. All read failures use the same denial.
    value = None
    with suppress(Exception):
        value = reader(name)
    require(isinstance(value, str) and bool(value.strip()), "Required Colab Secret unavailable: " + name)
    return value


def write_json(path, data):
    """Atomically update a local, nonsecret checkpoint cursor."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as out:
        tmp = Path(out.name)
        out.write(canonical(data))
        out.flush()
        os.fsync(out.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Vault:
    def __init__(self, directory, runtime, signing_key):
        security.fingerprint(signing_key)
        self._signing_key = signing_key.encode("ascii")
        self.directory = Path(directory).expanduser().resolve()
        self.root = local_root(runtime, drive=self.directory)
        self.marker = self.root / "cloud-state.json"
        self.profile = self.directory / "profile"

    def _sign(self, data):
        return hmac.digest(self._signing_key, canonical(data).encode(), "sha256").hex()

    def _write(self, path, data):
        # A completed record is a nonempty directory. Publishing by directory
        # rename needs no Drive hard links and cannot replace another completed record.
        with tempfile.TemporaryDirectory(dir=self.directory) as staging:
            prepared = Path(staging) / "ready"
            prepared.mkdir()
            write_json(prepared / "record.json", {"record": data, "mac": self._sign(data)})
            os.rename(prepared, path)

    def _read(self, path):
        envelope = read(path / "record.json")
        data = envelope["record"]
        require(hmac.compare_digest(self._sign(data), envelope["mac"]), "Cloud configuration authentication failed")
        return data

    def latest(self, floor):
        """Follow authenticated forward links from an independently saved checkpoint."""
        seen = set()
        pin = floor
        while True:
            require(isinstance(pin, str) and re.fullmatch("[0-9a-f]{64}", pin) and pin not in seen,
                    "Invalid checkpoint chain")
            seen.add(pin)
            link = self.directory / (pin + ".next")
            if not link.exists():
                self.locate(pin)
                return pin
            record = self._read(link)
            require(record["parent"] == pin, "Checkpoint chain mismatch")
            pin = record["sha256"]

    def _identity(self, engine):
        security.unused(engine.db, self._signing_key.decode("ascii"))
        return engine.db.execute("SELECT academy FROM security").fetchone()[0]

    def _mark(self, academy, pin):
        write_json(self.marker, {"academy": academy, "sha256": pin})

    def _checkpoint(self, engine, parent, credential, *, reserved=False):
        with receipt(self.root, "cloud_checkpoint"):
            result = snapshot(engine, credential, self.directory / "snapshots")
            pin = result["sha256"]
            folder = Path(result["folder"])
            verify_backup(self.root, folder, pin)
            academy = self._identity(engine)
            record = {"schema": 2, "academy": academy, "sha256": pin, "folder": folder.name, "parent": parent}
            self._write(self.directory / (pin + ".checkpoint"), record)
            # Exactly one successor per parent, even if two runtimes were opened.
            if parent and not reserved:
                self._write(self.directory / (parent + ".guard"), {"parent": parent, "operation": "checkpoint"})
            destination = self.directory / (parent + ".next") if parent else self.profile
            self._write(destination, {"format": 2, "academy": academy, "sha256": pin, "parent": parent})
            checked, published = self.locate(pin)
            require(checked == record and published == folder, "Published checkpoint readback failed")
            self._mark(academy, pin)
            return pin

    def establish(self, founder, *, authorized=False):
        """Attach an already initialized or migrated local account to a NEW cloud profile."""
        require(authorized is True, "Explicit checkpoint authorization required")
        with closing(Engine(self.root)) as engine:
            verify(engine.db)
            security.owner(engine.db, founder)
            self._identity(engine)
            require(not self.marker.exists(), "Runtime already bound to a vault")
            self.directory.mkdir(parents=True, exist_ok=False)
            return self._checkpoint(engine, None, founder)

    def locate(self, pin, *, pending_recovery=False):
        require(isinstance(pin, str) and re.fullmatch("[0-9a-f]{64}", pin), "Independent SHA-256 required")
        profile = self._read(self.profile)
        record = self._read(self.directory / (pin + ".checkpoint"))
        require(profile["format"] == record["schema"] == 2 and profile["academy"] == record["academy"]
                and record["sha256"] == pin and re.fullmatch("[0-9a-f]{32}", record["folder"]),
                "Invalid checkpoint configuration")
        require(not (self.directory / (pin + ".next")).exists(), "Stale checkpoint")
        require(pending_recovery or not (self.directory / (pin + ".guard")).exists(),
                "Interrupted checkpoint. Explicit recovery required at checkpoint " + pin)
        if record["parent"]:
            parent = record["parent"]
            require(re.fullmatch("[0-9a-f]{64}", parent) and self._read(self.directory / (parent + ".next")) ==
                    {"format": 2, "academy": record["academy"], "sha256": pin, "parent": parent}, "Uncommitted checkpoint")
        else:
            require(profile["sha256"] == pin, "Uncommitted initial checkpoint")
        return record, self.directory / "snapshots" / record["folder"]

    def resume(self, founder, pin):
        self.root.mkdir(parents=True, exist_ok=True)
        with receipt(self.root, "cloud_resume"):
            return self._resume(founder, pin)

    def _resume(self, founder, pin):
        record, folder = self.locate(pin)
        cold = not (self.root / "core.sqlite3").exists()
        if cold:
            restore(self.root, folder, pin, founder)
        else:
            require(self.marker.is_file() and read(self.marker) ==
                    {"academy": record["academy"], "sha256": pin}, "Existing runtime belongs to another checkpoint")
        with closing(Engine(self.root)) as engine:
            verify(engine.db)
            security.owner(engine.db, founder)
            require(self._identity(engine) == record["academy"], "Wrong academy")
            if cold:
                self._mark(record["academy"], pin)
            return {"new_runtime": cold, "stopped": bool(engine.db.execute("SELECT stopped FROM control").fetchone()[0])}

    def checkpoint(self, founder, pin):
        self.resume(founder, pin)
        with closing(Engine(self.root)) as engine:
            security.owner(engine.db, founder)
            return self._checkpoint(engine, pin, founder)

    def perform(self, founder, pin, actor, action, **inputs):
        """Founder authorizes checkpointing to this vault, actor authorizes the actual action."""
        self.resume(founder, pin)
        with closing(Engine(self.root)) as engine:
            if action == "enroll":
                require(inputs.get("agent_credential") != self._signing_key.decode("ascii"),
                        "Independent agent credential required")
            self._write(self.directory / (pin + ".guard"), {"parent": pin, "operation": "command"})
            try:
                result = engine.perform(actor, action, **inputs)
            finally:
                new_pin = self._checkpoint(engine, pin, founder, reserved=True)
        return {"result": result, "sha256": new_pin}

    def change_credentials(self, pin, action, proof, *, new_token=None, new_recovery=None, authorized=False):
        """Authenticate and commit a new security epoch; report success only after readback.

        Call from one exclusive notebook. Keep old/new secrets offline until the new
        independent pin is saved. Cold recovery operates on a verified staged copy.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        with receipt(self.root, "cloud_security_change"):
            return self._change(pin, action, proof, new_token, new_recovery, authorized)

    def _change(self, pin, action, proof, new_token, new_recovery, authorized):
        require(authorized is True, "Explicit authorization required")
        require(self._signing_key.decode("ascii") not in (new_token, new_recovery), "Independent keys required")
        record, folder = self.locate(pin, pending_recovery=action == "recover_founder")
        cold_recovery = action == "recover_founder" and not (self.root / "core.sqlite3").exists()
        if cold_recovery:
            restore(self.root, folder, pin, proof, operation=action, new_token=new_token,
                    new_recovery=new_recovery, authorized=True)
            self._mark(record["academy"], pin)
        else:
            if action != "recover_founder":
                self.resume(proof, pin)
            require(self.marker.exists() and read(self.marker) ==
                    {"academy": record["academy"], "sha256": pin}, "Runtime checkpoint mismatch")
        with closing(Engine(self.root)) as engine:
            require(self._identity(engine) == record["academy"], "Wrong academy")
            export = new_token
            if not cold_recovery:
                # Reserve the current cloud generation only after validating the
                # operation on a private local copy. A failed proof cannot freeze it.
                with (
                    tempfile.TemporaryDirectory(dir=self.root) as trial,
                    closing(connect(Path(trial) / "trial.sqlite3")) as test_db,
                ):
                    engine.db.backup(test_db)
                    security.change(test_db, action, proof, new_token=new_token, new_recovery=new_recovery,
                                    authorized=True)
            guard = self.directory / (pin + ".guard")
            if not (action == "recover_founder" and guard.exists()):
                self._write(guard, {"parent": pin, "operation": action})
            if not cold_recovery:
                grant = security.change(engine.db, action, proof, new_token=new_token, new_recovery=new_recovery,
                                        authorized=True)
                if action == "revoke_founder":
                    export = grant
            return self._checkpoint(engine, pin, export, reserved=True)
