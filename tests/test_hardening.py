"""Development checks for evidence screening, runtime storage and private prompts."""
import getpass
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from nexora import runtime
from nexora.__main__ import private
from nexora.cloud import colab_secret
from nexora.policy import Denied
from nexora.quality import screen


class ScreeningTest(unittest.TestCase):
    @given(st.one_of(st.integers(), st.booleans(), st.none(), st.text(), st.floats(allow_nan=False)))
    def test_security_requires_integer_zero_transfers(self, transfers):
        packet = {"screening": {"external_transfers": transfers, "synthetic_only": True,
                                "permission_checks": ["synthetic"]}}
        verdict, _ = screen("security", json.dumps(packet), {})
        self.assertEqual(verdict == "pass", type(transfers) is int and transfers == 0)

    @given(st.lists(st.one_of(st.text(), st.none(), st.integers()), max_size=8))
    def test_sources_require_nonempty_list_of_nonblank_text(self, refs):
        body = json.dumps({"screening": {"solution_trace": "fixture", "source_refs": refs}})
        verdict, _ = screen("scientific", body, {})
        self.assertEqual(verdict == "pass", bool(refs) and all(isinstance(s, str) and s.strip() for s in refs))

    def test_invalid_packets(self):
        for body in ("{", "null", '{"screening":false}'):
            self.assertEqual(screen("scientific", body, {})[0], "reject")
        with self.assertRaisesRegex(ValueError, "Unknown"):
            screen("unknown", "{}", {})


class ColabTest(unittest.TestCase):
    def test_provider_unavailable_and_redaction(self):
        with patch.dict(sys.modules, {"google.colab.userdata": None}), self.assertRaisesRegex(ValueError, "Colab Secrets unavailable"):
            colab_secret("FIXTURE")

        def failed_reader(name):
            raise RuntimeError("sensitive fixture detail")

        with self.assertRaisesRegex(Denied, "Required Colab Secret unavailable") as failure:
            colab_secret("FIXTURE", failed_reader)
        self.assertIsNone(failure.exception.__context__)
        self.assertNotIn("sensitive", str(failure.exception))


class RuntimeTest(unittest.TestCase):
    def test_linux_mount_and_memory_observations(self):
        with tempfile.TemporaryDirectory() as work, patch.object(runtime.sys, "platform", "linux"):
            root = Path(work).resolve()
            with patch.object(Path, "exists", return_value=False):
                self.assertEqual(runtime.local_root(root), root)
                self.assertIsNone(runtime.resources(root)["available_ram_bytes"])
            with patch.object(Path, "exists", return_value=True):
                with patch.object(Path, "read_text", return_value="1 2 3 / /other rw - ext4 local rw"):
                    self.assertEqual(runtime.local_root(root), root)
                    self.assertIsNone(runtime.resources(root)["available_ram_bytes"])
                mounts = f"1 2 3 / / rw - ext4 local rw\n2 3 4 / {root} rw - nfs remote rw"
                with patch.object(Path, "read_text", return_value=mounts), self.assertRaisesRegex(Denied, "local"):
                    runtime.local_root(root)

    def test_portable_resource_fallback(self):
        with (tempfile.TemporaryDirectory() as work, patch.object(runtime.sys, "platform", "darwin"),
              patch.object(runtime, "os", wraps=os) as runtime_os):
            runtime_os.name = "posix"
            self.assertEqual(runtime.local_root(work), Path(work).resolve())
            self.assertIsNone(runtime.resources(work)["available_ram_bytes"])

    def test_private_prompt_requires_non_echoing_terminal(self):
        with patch.dict("os.environ", {}, clear=True), patch("sys.stdin.isatty", return_value=False), self.assertRaisesRegex(Denied, "private terminal"):
            private("FIXTURE")
        with patch.dict("os.environ", {}, clear=True), patch("sys.stdin.isatty", return_value=True):
            with patch.object(getpass, "getpass", return_value="fixture"):
                self.assertEqual(private("FIXTURE"), "fixture")
            with patch.object(getpass, "getpass", side_effect=getpass.GetPassWarning), self.assertRaisesRegex(ValueError, "non-echoing"):
                private("FIXTURE")
