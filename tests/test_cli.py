import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]

class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bridge test ")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)

    def call(self, *args, **kwargs):
        return subprocess.run([sys.executable, str(PROJECT / "scripts" / "workbench.py"),
                               "--home", str(self.home), *args], capture_output=True, check=False,
                              encoding="utf-8", **kwargs)

    def test_render_without_credentials(self):
        filename = self.home / "hooks.candidate.json"
        result = self.call("render-hooks", "--output", str(filename))
        self.assertEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["installed"])
        hooks = json.loads(filename.read_text())["hooks"]
        self.assertTrue(hooks["Stop"][0]["hooks"][0]["async"])
        self.assertFalse(hooks["PermissionRequest"][0]["hooks"][0]["async"])
        if os.name == "nt":
            import base64
            command = hooks["Stop"][0]["hooks"][0]["command"]
            decoded = base64.b64decode(command.rsplit(" ", 1)[1]).decode("utf-16-le")
            self.assertIn(str(self.home.resolve()).casefold(), decoded.casefold())
            self.assertIn(" hook", decoded.replace("'", ""))

    def test_missing_configuration_fails_without_disclosing_path(self):
        result = self.call("doctor")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), {"status": "error", "error_type": "FileNotFoundError"})
        self.assertNotIn(str(self.home), result.stdout)

    def test_hook_fails_open_and_ask_reports_disabled(self):
        result = self.call("hook", input="{}")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {})
        (self.home / "config.json").write_text('{"enabled":false}', encoding="utf-8")
        result = self.call("ask", "--question", "test")
        self.assertEqual(json.loads(result.stdout)["status"], "disabled")

if __name__ == "__main__":
    unittest.main()
