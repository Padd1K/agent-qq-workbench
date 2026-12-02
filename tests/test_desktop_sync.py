import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sessions
import desktop_mcp

class DesktopSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.thread = str(uuid.uuid4())
        self.code = sessions.register(self.home, {"session_id": self.thread, "cwd": str(self.home)})
        (self.home / "desktop-runtime.json").write_text("{}")
        message = {"id": "fixture-message", "timestamp": datetime.now(timezone.utc).isoformat(),
                   "author": {"user_openid": "owner-test"}, "content": self.code + " 请继续当前任务"}
        self.identity, _ = sessions.enqueue(self.home, message, "owner-test")

    def test_delivery_targets_original_desktop_and_stop_closes_matching_job(self):
        with sessions.database(self.home) as db:
            db.execute("UPDATE sessions SET head_thread=?", (str(uuid.uuid4()),))
        calls = []
        origin = self.thread
        class FakeClient:
            def __init__(self, runtime, thread):
                self.thread = thread
                calls.append(("connect", thread))
            def read(self): pass
            def send(self, prompt):
                calls.append(("send", prompt))
                return {"threadId": origin}
            def close(self): pass
        self.assertTrue(desktop_mcp.dispatch(self.home, self.identity, lambda text: None, FakeClient))
        self.assertEqual(calls[0], ("connect", origin))
        self.assertIn("请继续当前任务", calls[1][1])
        with sessions.database(self.home) as db:
            self.assertEqual(db.execute("SELECT state FROM jobs").fetchone()[0], "submitted")
        unrelated = self.home / "unrelated.jsonl"
        unrelated.write_text("unrelated")
        desktop_mcp.finish_jobs(self.home, {"session_id": origin, "transcript_path": str(unrelated)})
        with sessions.database(self.home) as db:
            self.assertEqual(db.execute("SELECT state FROM jobs").fetchone()[0], "submitted")
        transcript = self.home / "rollout.jsonl"
        transcript.write_text(json.dumps({"type": "event_msg", "payload": {
            "type": "user_message", "message": calls[1][1]}}, ensure_ascii=False), encoding="utf-8")
        with transcript.open("a", encoding="utf-8") as stream:
            stream.write("\n" + "x" * 2_100_000)
        desktop_mcp.finish_jobs(self.home, {"session_id": origin, "transcript_path": str(transcript),
                                            "last_assistant_message": "桌面任务已完成"})
        with sessions.database(self.home) as db:
            row = db.execute("SELECT state,result FROM jobs").fetchone()
            self.assertEqual(tuple(row), ("done", "桌面任务已完成"))

    def test_uncertain_delivery_is_not_replayed_or_forked(self):
        class FakeClient:
            def __init__(self, *args): pass
            def read(self): pass
            def send(self, prompt): raise desktop_mcp.DeliveryUnknown()
            def close(self): pass
        messages = []
        self.assertFalse(desktop_mcp.dispatch(self.home, self.identity, messages.append, FakeClient))
        with sessions.database(self.home) as db:
            self.assertEqual(db.execute("SELECT state FROM jobs").fetchone()[0], "delivery_unknown")
        self.assertFalse(desktop_mcp.dispatch(self.home, self.identity, messages.append, FakeClient))
        self.assertIn("没有重发或创建分支", messages[-1])

    def test_unavailable_desktop_reports_failure_without_cli_fallback(self):
        (self.home / "desktop-runtime.json").unlink()
        messages = []
        self.assertFalse(desktop_mcp.dispatch(self.home, self.identity, messages.append))
        with sessions.database(self.home) as db:
            self.assertEqual(db.execute("SELECT state FROM jobs").fetchone()[0], "failed")
            self.assertIsNone(db.execute("SELECT head_thread FROM sessions").fetchone()[0])
        self.assertIn("桌面连接不可用", messages[-1])

if __name__ == "__main__":
    unittest.main()
