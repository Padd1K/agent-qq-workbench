import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
import sessions
import workbench


class DeepSeekBackendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / "config.json").write_text('{"enabled": true}', encoding="utf-8")
        (self.home / "provider.json").write_text(
            json.dumps({"module": str(PROJECT / "tests" / "mock_provider.py")}), encoding="utf-8")
        (self.home / "continuation.json").write_text(
            '{"enabled": true, "backend": "desktop"}', encoding="utf-8")
        patcher = patch("notify_qq.send")
        patcher.start()
        self._send_patch = patcher
        self.addCleanup(patcher.stop)

    def job(self, backend):
        thread = str(uuid.uuid4())
        code = sessions.register(self.home, {"session_id": thread, "cwd": str(self.home)}, backend=backend)
        self.msg_id = f"message-{thread}"
        message = {"id": self.msg_id, "timestamp": datetime.now(timezone.utc).isoformat(),
                   "author": {"user_openid": "owner-test"}, "content": code + " 请继续当前任务"}
        identity, created = sessions.enqueue(self.home, message, "owner-test")
        self.assertTrue(created)
        return identity

    def dispatch(self, identity):
        with patch.object(sys, "argv", ["workbench.py", "--home", str(self.home), "run", identity]), \
             patch("deepseek_continuation.run") as deepseek_run, \
             patch("desktop_mcp.dispatch") as desktop_dispatch:
            workbench.main()
        return deepseek_run, desktop_dispatch

    def test_backend_column_survives_codex_registration(self):
        thread = str(uuid.uuid4())
        sessions.register(self.home, {"session_id": thread, "cwd": str(self.home)}, backend="deepseek")
        sessions.register(self.home, {"session_id": thread, "cwd": str(self.home)})
        other = sessions.register(self.home, {"session_id": str(uuid.uuid4()), "cwd": str(self.home)})
        with sessions.database(self.home) as db:
            rows = dict(db.execute("SELECT code, backend FROM sessions").fetchall())
        self.assertEqual(rows[sessions.register(self.home, {"session_id": thread, "cwd": str(self.home)})], "deepseek")
        self.assertEqual(rows[other], "")

    def test_deepseek_session_uses_plugin_endpoint(self):
        deepseek_run, desktop_dispatch = self.dispatch(self.job("deepseek"))
        deepseek_run.assert_called_once()
        desktop_dispatch.assert_not_called()

    def test_codex_session_keeps_desktop_backend(self):
        deepseek_run, desktop_dispatch = self.dispatch(self.job(""))
        desktop_dispatch.assert_called_once()
        deepseek_run.assert_not_called()

    def test_missing_endpoint_fails_the_job_instead_of_queueing(self):
        identity = self.job("deepseek")
        with patch.object(sys, "argv", ["workbench.py", "--home", str(self.home), "run", identity]), \
             patch("deepseek_continuation._post", side_effect=RuntimeError("endpoint unavailable")):
            workbench.main()
        with sessions.database(self.home) as db:
            state, error = db.execute("SELECT state, error FROM jobs WHERE id=?", (identity,)).fetchone()
        self.assertEqual(state, "failed")
        self.assertEqual(error, "RuntimeError")

    def test_reply_target_is_the_message_that_started_the_round(self):
        identity = self.job("deepseek")
        with sessions.database(self.home) as db:
            code = db.execute("SELECT code FROM jobs WHERE id=?", (identity,)).fetchone()[0]
        self.assertEqual(sessions.reply_target(self.home, code), self.msg_id)

    def test_notification_forwards_the_reply_target(self):
        import importlib.util
        import notify_qq
        spec = importlib.util.spec_from_file_location("mock_provider", PROJECT / "tests" / "mock_provider.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self._send_patch.stop()
        with patch.object(notify_qq, "provider", return_value=module):
            notify_qq.send({"enabled": True}, "正文", reply_to="m-123")
        self.assertEqual(module.replies[-1], "m-123")
        self.assertEqual(module.messages[-1], "正文")


if __name__ == "__main__":
    unittest.main()
