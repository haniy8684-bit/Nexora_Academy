import hashlib
import json
import os
import runpy
import secrets
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from zipfile import ZipFile

from deployment.build_package import FILES, build
from deployment.critical_branches import expected, monitor
from nexora.backup import snapshot
from nexora.engine import Engine
from nexora.policy import CHECKS
from nexora.quality import screen
from nexora.storage import connect, event, verify

ROOT = Path(__file__).resolve().parents[1]


class DeliveryTest(unittest.TestCase):
    def test_critical_probe_distinguishes_unreached_and_observed_edges(self):
        source = "def verdict(items):\n    for item in items:\n        if item:\n            return True\n    return False\n"
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "council.py"
            path.write_text(source, encoding="utf-8")
            namespace = runpy.run_path(str(path))
            inventory = expected([path])
            self.assertEqual(len(inventory), 4)
            api = sys.monitoring
            tool = api.PROFILER_ID
            api.use_tool_id(tool, "branch calibration")
            try:
                hits = monitor(tool, lambda filename: path.name if filename == str(path) else None)
                api.set_events(tool, api.events.PY_START)
                self.assertFalse(namespace["verdict"]([]))
                self.assertEqual(len(hits), 1)
                self.assertFalse(namespace["verdict"]([False]))
                self.assertEqual(len(hits), 3)
                self.assertTrue(namespace["verdict"]([True]))
                self.assertEqual(hits, inventory)
            finally:
                api.set_events(tool, 0)
                api.free_tool_id(tool)

    def test_each_quality_domain_rejects_absent_evidence(self):
        for domain, keys in CHECKS.items():
            with self.subTest(domain=domain):
                result, evidence = screen(domain, "{}", {"grade": 4, "goal": "fixture"})
                self.assertEqual(result, "reject")
                self.assertEqual(set(evidence), set(keys))

    def test_security_screen_rejects_claimed_external_transfer(self):
        body = json.dumps({"screening": {"permission_checks": ["test only"], "synthetic_only": True,
                                         "external_transfers": 1}})
        self.assertEqual(screen("security", body, {})[0], "reject")

    def test_cli_lifecycle(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            args = [sys.executable, "-B", "-m", "nexora", "--runtime", str(root / "runtime")]
            recovery = secrets.token_urlsafe(32)
            def cli(*options, token="", **env):
                return subprocess.run([*args, *map(str, options)], cwd=ROOT, capture_output=True, check=False,
                                      env={**os.environ, "NEXORA_TOKEN": token, "NEXORA_RECOVERY": recovery, **env}, encoding="utf-8")
            token = secrets.token_urlsafe(32)
            setup = cli("init", "fixture", "--authorize", token=token)
            self.assertEqual(setup.returncode, 0, setup.stderr)
            self.assertTrue(json.loads(setup.stdout)["initialized"])
            self.assertTrue(token not in setup.stdout + setup.stderr and recovery not in setup.stdout + setup.stderr)
            result = cli("dashboard", root / "report.html", token=token)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("محاكاة", (root / "report.html").read_text(encoding="utf-8"))
            self.assertNotEqual(cli("verify", token="unauthorized").returncode, 0)
            self.assertEqual(len(json.loads(cli("verify", token=token).stdout)["audit_head"]), 64)

            def result(*options, **env):
                process = cli(*options, token=token, **env)
                self.assertEqual(process.returncode, 0, process.stderr)
                return json.loads(process.stdout)

            self.assertIn("executive", result("roles")["simulated_role_catalog"])
            self.assertTrue(result("council-roles")["council"])
            data = root / "args.json"
            data.write_text(json.dumps({"role": "executive", "principal": "fixture-agent"}), encoding="utf-8")
            actor = result("act", "enroll", data, NEXORA_AGENT_TOKEN=secrets.token_urlsafe(32))
            self.assertEqual(set(actor), {"id"})
            data.write_text(json.dumps({"target": actor["id"]}), encoding="utf-8")
            self.assertIsNone(result("act", "revoke", data))
            self.assertNotEqual(cli("inspect", "unknown", token=token).returncode, 0)
            backup = result("backup", root / "backups")
            pin, folder = backup["sha256"], backup["folder"]
            self.assertEqual(result("verify-backup", folder, pin)["schema"], 2)
            fresh = [sys.executable, "-B", "-m", "nexora", "--runtime"]
            args = [*fresh, str(root / "restored")]
            result("restore", folder, pin)
            self.assertTrue(result("verify")["audit_head"])
            args = [*fresh, str(root / "recovered")]
            replacement = secrets.token_urlsafe(32)
            result("recover-backup", folder, pin, "--authorize", NEXORA_NEW_TOKEN=replacement,
                   NEXORA_NEW_RECOVERY=secrets.token_urlsafe(32))
            token = replacement
            revoked = result("revoke-founder", "--authorize", "--backup-to", root / "revoked")
            self.assertEqual(len(revoked["sha256"]), 64)

    def test_archive_manifest_allowlist_and_reproducibility(self):
        with tempfile.TemporaryDirectory() as name:
            archive = Path(name) / "a.zip"
            sha = build(archive)
            self.assertEqual(build(Path(name) / "b.zip"), sha)
            with ZipFile(archive) as z:
                manifest = json.loads(z.read("MANIFEST.json"))
                self.assertEqual(set(manifest), set(FILES))
                self.assertEqual(set(z.namelist()), set(FILES) | {"MANIFEST.json"})
                for path, expected in manifest.items():
                    self.assertEqual(hashlib.sha256(z.read(path)).hexdigest(), expected)
                    self.assertNotIn(Path(path).suffix, (".db", ".sqlite3", ".env", ".pyc", ".pem", ".key"))

    def test_notebook_verified_extraction_without_cloud(self):
        # Execute in a clean interpreter with an in-memory stand-in for Colab Secrets.
        from nexora.cloud import Vault
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            archive = work / "package.zip"
            sha = build(archive)
            founder, recovery, key = (secrets.token_urlsafe(32) for _ in range(3))
            Engine.initialize(work / "first", "fixture", founder, recovery, authorized=True)
            vault = Vault(work / "vault", work / "first", key)
            baseline = vault.establish(founder, authorized=True)
            settings = {"NEXORA_TOKEN": founder, "NEXORA_PACKAGE": str(archive),
                        "NEXORA_VAULT": str(vault.directory), "NEXORA_VAULT_KEY": key,
                        "NEXORA_PACKAGE_SHA256": sha, "NEXORA_BACKUP_SHA256": baseline}
            script = """
import json, os, sys, types
from pathlib import Path
google = types.ModuleType('google')
colab = types.ModuleType('google.colab')
colab.userdata = types.SimpleNamespace(get=os.environ.__getitem__)
sys.modules.update({'google': google, 'google.colab': colab, 'google.colab.userdata': colab.userdata})
notebook = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
for cell in notebook['cells']:
    if cell['cell_type'] == 'code':
        exec(compile(''.join(cell['source']), '<notebook>', 'exec'))
assert status['new_runtime'] and status['stopped']
from nexora.policy import Denied
import secrets
try:
    execute(founder_session, 'restart', reason='synthetic / missing clearance')
except Denied:
    pass
else:
    raise AssertionError('Missing clearance accepted')
issued = execute(founder_session, 'enroll', principal='synthetic-executive', role='executive',
                 agent_credential=secrets.token_urlsafe(32))
assert set(issued) == {'id'}
"""
            for pin, success in ((sha, True), ("wrong", False)):
                result = subprocess.run([sys.executable, "-B", "-c", script, str(ROOT/"colab/Nexora_Bootstrap.ipynb")],
                                        cwd=work, env={**os.environ, **settings, "TMP": str(work),
                                        "TEMP": str(work), "TMPDIR": str(work), "NEXORA_PACKAGE_SHA256": pin},
                                        capture_output=True, check=False)
                self.assertEqual(result.returncode == 0, success, "Notebook simulation failed")
                self.assertTrue(all(v.encode() not in result.stdout + result.stderr for v in (founder, recovery, key)))

    def test_live_backup_while_another_connection_writes(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "local"
            token = secrets.token_urlsafe(32)
            Engine.initialize(root, "fixture", token, secrets.token_urlsafe(32), authorized=True)
            opened, finish = Event(), Event()
            def write():
                with closing(Engine(root)) as writer:
                    writer.db.execute("BEGIN IMMEDIATE")
                    event(writer.db, "founder", "test_only")
                    opened.set()
                    finish.wait(0.2)
                    writer.db.commit()
            with closing(Engine(root)) as engine, ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(write)
                self.assertTrue(opened.wait(5))
                try:
                    info = snapshot(engine, token, Path(scratch) / "backup")
                finally:
                    finish.set()
                future.result()
            with closing(connect(Path(info["folder"]) / "snapshot.sqlite3")) as copy:
                self.assertEqual(verify(copy), info["audit_head"])
