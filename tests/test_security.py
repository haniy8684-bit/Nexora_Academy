import json
import secrets
import os
import pickle
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from nexora import security
from nexora.backup import file_sha, restore, snapshot, verify_backup
from nexora.cloud import Vault, colab_secret
from nexora.engine import Engine
from nexora.policy import Denied, digest
from nexora.storage import SCHEMA, connect, event, transaction, verify


def key():
    return secrets.token_urlsafe(32)


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "local"
        self.token, self.recovery, self.mac = key(), key(), key()
        Engine.initialize(self.root, "synthetic-founder", self.token, self.recovery, authorized=True)
        self.engine = Engine(self.root)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.vault = Vault(self.base / "vault", self.root, self.mac)

    def test_session_bounds_denials_and_private_serialization(self):
        for ttl in (True, 0, 3601):
            with self.assertRaises(Denied):
                security.session(self.db, self.token, ttl=ttl)
        with self.assertRaises(Denied):
            security.session(self.db, key())
        self.assertEqual(self.db.execute("SELECT count(*) FROM events WHERE action='session_denied'").fetchone()[0], 1)
        handle = security.session(self.db, self.token, ttl=1)
        with self.assertRaises(TypeError):
            pickle.dumps(handle)
        with self.assertRaises(Denied):
            security.change(self.db, "recover_founder", handle, new_token=key(), new_recovery=key(), authorized=True)
        self.assertEqual(self.engine.authenticate(self.token)["id"], "founder")

    def test_credential_store_failure_propagates_without_partial_changes(self):
        before = verify(self.db)
        with patch.object(security, "owner", side_effect=OSError("fixture storage unavailable")):
            with self.assertRaises(OSError):
                security.session(self.db, self.token)
            with self.assertRaises(OSError):
                security.change(self.db, "rotate", self.token, new_token=key(), authorized=True)
        self.assertEqual(before, verify(self.db))
        self.assertEqual(self.engine.authenticate(self.token)["role"], "founder")

    def test_no_silent_or_unprotected_initialization(self):
        new = self.base / "other"
        for token, recovery, approval in [(key(), key(), False), (self.token, self.token, True), (key(), "", True)]:
            with self.assertRaises(Denied):
                Engine.initialize(new, "fixture", token, recovery, authorized=approval)
        self.assertFalse((new / "core.sqlite3").exists())
        before = file_sha(self.engine.path)
        with self.assertRaises(Denied):
            Engine.initialize(self.root, "other", key(), key(), authorized=True)
        self.assertEqual(before, file_sha(self.engine.path))

    def test_rotation_requires_owner_and_invalidates_sessions(self):
        replacement = key()
        handle = security.session(self.db, self.token)
        self.assertEqual(self.engine.authenticate(handle)["id"], "founder")
        with self.assertRaises(Denied):
            security.change(self.db, "rotate", handle, new_token=replacement, authorized=True)
        security.change(self.db, "rotate", self.token, new_token=replacement, authorized=True)
        for stale in (handle, self.token):
            with self.assertRaises(Denied):
                self.engine.authenticate(stale)
        with self.assertRaises(Denied):
            security.change(self.db, "rotate", replacement, new_token=self.token, authorized=True)
        self.assertEqual(self.engine.authenticate(replacement)["id"], "founder")

    def test_session_deadline(self):
        with patch("time.time", return_value=1000):
            handle = security.session(self.db, self.token, ttl=5)
        with patch("time.time", return_value=1005):
            with self.assertRaisesRegex(Denied, "expired"):
                self.engine.perform(handle, "stop", reason="synthetic")
        self.assertTrue(handle._bearer not in str(handle) + repr(handle))

    def test_recovery_authorization_reuse_and_audit(self):
        replacement, next_recovery = key(), key()
        for proof, approval in [(self.token, True), (key(), True), (self.recovery, False)]:
            with self.assertRaises(Denied):
                security.change(self.db, "recover_founder", proof, new_token=replacement,
                                new_recovery=next_recovery, authorized=approval)
        security.change(self.db, "recover_founder", self.recovery, new_token=replacement,
                        new_recovery=next_recovery, authorized=True)
        for old in (self.token, self.recovery):
            with self.assertRaises(Denied):
                self.engine.authenticate(old)
        with self.assertRaises(Denied):
            security.change(self.db, "recover_founder", self.recovery, new_token=key(), new_recovery=key(), authorized=True)
        self.assertEqual(self.db.execute("SELECT stopped FROM control").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM events WHERE action='security_denied'").fetchone()[0], 4)
        self.assertTrue(all(v.encode() not in self.engine.path.read_bytes()
                            for v in (self.token, self.recovery, next_recovery, replacement)))
        verify(self.db)

    def test_revocation_and_single_use_export(self):
        ordinary = security.session(self.db, self.token)
        grant = security.change(self.db, "revoke_founder", self.token, authorized=True)
        for stale in (self.token, ordinary, grant):
            with self.assertRaises(Denied):
                self.engine.authenticate(stale)
        destination = self.base / "backups"
        snapshot(self.engine, grant, destination)
        with self.assertRaises(Denied):
            snapshot(self.engine, grant, destination)
        security.change(self.db, "recover_founder", self.recovery, new_token=key(), new_recovery=key(), authorized=True)

    def test_independent_verification_and_protected_restore(self):
        self.engine.perform(self.token, "stop", reason="synthetic")
        info = snapshot(self.engine, self.token, self.base / "backups")
        folder = Path(info["folder"])
        check = verify_backup(self.base / "inspection", folder, info["sha256"])
        self.assertTrue(check["stopped"])
        self.assertFalse((self.base/"inspection/core.sqlite3").exists())
        with self.assertRaises(Denied):
            verify_backup(self.base/"inspection", folder, "0"*64)
        with self.assertRaises(Denied):
            restore(self.base/"fresh", folder, info["sha256"], key(), operation="recover_founder",
                    new_token=key(), new_recovery=key(), authorized=True)
        self.assertFalse((self.base/"fresh/core.sqlite3").exists())
        replacement = key()
        restore(self.base/"fresh", folder, info["sha256"], self.recovery, operation="recover_founder",
                new_token=replacement, new_recovery=key(), authorized=True)
        with closing(Engine(self.base/"fresh")) as restored:
            self.assertEqual(restored.authenticate(replacement)["id"], "founder")
            self.assertEqual(restored.db.execute("SELECT stopped FROM control").fetchone()[0], 1)
        self.assertEqual(file_sha(folder/"snapshot.sqlite3"), info["sha256"])

    def test_legacy_migration_needs_original_founder(self):
        folder = self.base / "legacy" / "snapshot"
        folder.mkdir(parents=True)
        old = key()
        file = folder / "snapshot.sqlite3"
        with closing(connect(file)) as db:
            db.executescript(SCHEMA)
            with transaction(db):
                db.execute("INSERT INTO actors(id,principal,role,credential,qualification) VALUES(?,?,?,?,?)",
                           ("founder", "fixture", "founder", digest(old), "local bootstrap"))
                db.execute("INSERT INTO briefs VALUES('lesson','fixture',4,'fixture','fixture','fixture','lesson')")
                event(db, "founder", "initialize", schema=1)
            head = verify(db)
        pin = file_sha(file)
        (folder/"manifest.json").write_text(json.dumps({"format": 1, "sha256": pin, "audit_head": head}), encoding="utf-8")
        fresh = self.base/"migrated"
        for mode, proof, auth in [("restore", old, False), ("migrate", key(), True), ("migrate", old, False),
                                  ("recover_founder", key(), True)]:
            with self.assertRaises(Denied):
                restore(fresh, folder, pin, proof, operation=mode, new_token=key(), new_recovery=key(), authorized=auth)
            self.assertFalse((fresh/"core.sqlite3").exists())
        new = key()
        restore(fresh, folder, pin, old, operation="migrate", new_token=new, new_recovery=key(), authorized=True)
        with closing(Engine(fresh)) as migrated:
            self.assertEqual(migrated.authenticate(new)["id"], "founder")
            self.assertEqual(migrated.db.execute("SELECT id FROM briefs").fetchone()[0], "lesson")
            self.assertEqual(migrated.db.execute("SELECT stopped FROM control").fetchone()[0], 1)
            verify(migrated.db)
        self.assertEqual(file_sha(file), pin)

    def test_profile_resumes_across_expired_runtimes(self):
        start = self.vault.establish(self.token, authorized=True)
        out = self.vault.perform(self.token, start, self.token, "authorize_brief", subject="fixture", grade=4,
                                 track="fixture", curriculum="fixture", goal="fixture", kind="lesson")
        newest = self.vault.latest(start)
        self.assertEqual(out["sha256"], newest)
        cold = Vault(self.vault.directory, self.base/"next-runtime", self.mac)
        self.assertEqual(cold.resume(self.token, newest), {"new_runtime": True, "stopped": True})
        self.assertFalse(cold.resume(self.token, newest)["new_runtime"])
        with self.assertRaises(Denied):
            cold.resume(self.token, start)
        with closing(Engine(cold.root)) as copy:
            self.assertEqual(copy.db.execute("SELECT count(*) FROM briefs").fetchone()[0], 1)

    def test_mac_and_missing_secrets_fail_closed(self):
        with self.assertRaises(Denied):
            colab_secret("NEXORA_TOKEN", lambda _: "")
        with self.assertRaises(Denied):
            colab_secret("NEXORA_TOKEN", lambda _: {}["missing"])
        pin = self.vault.establish(self.token, authorized=True)
        wrong = Vault(self.vault.directory, self.base/"fresh", key())
        with self.assertRaises(Denied):
            wrong.resume(self.token, pin)
        receipt = self.vault.directory/(pin+".checkpoint")/"record.json"
        record = json.loads(receipt.read_text(encoding="utf-8"))
        record["record"]["folder"] = "0"*32
        receipt.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(Denied):
            self.vault.latest(pin)

    def test_cli_recovery_and_rotation_never_print_credentials(self):
        replacement, next_recovery, rotated = key(), key(), key()
        def run(op, **values):
            result = subprocess.run([sys.executable, "-B", "-m", "nexora", "--runtime", str(self.root),
                                     op, "--authorize"], cwd=Path(__file__).resolve().parents[1],
                                    env={**os.environ, **values}, capture_output=True)
            sensitive = (self.token, self.recovery, replacement, next_recovery, rotated, *values.values())
            self.assertTrue(all(v.encode() not in result.stdout + result.stderr for v in sensitive))
            return result.returncode
        self.assertNotEqual(run("recover-founder", NEXORA_RECOVERY=key(), NEXORA_NEW_TOKEN=replacement,
                                NEXORA_NEW_RECOVERY=next_recovery), 0)
        self.assertEqual(run("recover-founder", NEXORA_RECOVERY=self.recovery, NEXORA_NEW_TOKEN=replacement,
                             NEXORA_NEW_RECOVERY=next_recovery), 0)
        self.assertEqual(run("rotate", NEXORA_TOKEN=replacement, NEXORA_NEW_TOKEN=rotated), 0)
        with self.assertRaises(Denied):
            self.engine.authenticate(replacement)
        self.assertEqual(self.engine.authenticate(rotated)["role"], "founder")

    def test_no_overwrite_of_existing_cloud_directory(self):
        self.vault.directory.mkdir()
        marker = self.vault.directory / "original"
        marker.write_bytes(b"original fixture")
        with self.assertRaises(FileExistsError):
            self.vault.establish(self.token, authorized=True)
        self.assertEqual(marker.read_bytes(), b"original fixture")
        self.assertFalse(self.vault.profile.exists())

    def test_cloud_revocation_and_cold_recovery(self):
        initial = self.vault.establish(self.token, authorized=True)
        new = key()
        rotated = self.vault.change_credentials(initial, "rotate", self.token, new_token=new, authorized=True)
        revoked = self.vault.change_credentials(rotated, "revoke_founder", new, authorized=True)
        cold = Vault(self.vault.directory, self.base/"new-runtime", self.mac)
        with self.assertRaises(Denied):
            cold.resume(new, revoked)
        fresh_token = key()
        recovered = cold.change_credentials(revoked, "recover_founder", self.recovery, new_token=fresh_token,
                                            new_recovery=key(), authorized=True)
        self.assertEqual(cold.latest(initial), recovered)
        self.assertTrue(cold.resume(fresh_token, recovered)["stopped"])

    def test_interrupted_security_commit_requires_authorized_recovery(self):
        pin = self.vault.establish(self.token, authorized=True)
        with self.assertRaises(Denied):
            self.vault.change_credentials(pin, "rotate", key(), new_token=key(), authorized=True)
        self.assertEqual(pin, self.vault.latest(pin))
        with patch.object(self.vault, "_checkpoint", side_effect=OSError("synthetic interruption")):
            with self.assertRaises(OSError):
                self.vault.change_credentials(pin, "rotate", self.token, new_token=key(), authorized=True)
        cold = Vault(self.vault.directory, self.base/"new-runtime", self.mac)
        with self.assertRaisesRegex(Denied, "Interrupted"):
            cold.resume(self.token, pin)
        new = key()
        recovered = cold.change_credentials(pin, "recover_founder", self.recovery, new_token=new,
                                            new_recovery=key(), authorized=True)
        self.assertEqual(cold.latest(pin), recovered)
