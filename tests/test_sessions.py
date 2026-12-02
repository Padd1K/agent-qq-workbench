import concurrent.futures
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sessions

class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.code = sessions.register(self.home, {"session_id": str(uuid.uuid4()), "cwd": str(self.home)})

    def message(self, identity="message-1", prompt="继续"):
        return {"id": identity, "content": self.code + " " + prompt,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "author": {"user_openid": "owner-test"}}

    def test_stable_code(self):
        with sessions.database(self.home) as db:
            thread = db.execute("SELECT thread FROM sessions").fetchone()[0]
        self.assertEqual(self.code, sessions.register(self.home, {"session_id": thread, "cwd": str(self.home)}))

    def test_reject_other_sender(self):
        with self.assertRaises(sessions.Rejected):
            sessions.enqueue(self.home, self.message(), "someone-else")

    def test_duplicate_and_busy(self):
        first = sessions.enqueue(self.home, self.message(), "owner-test")
        duplicate = sessions.enqueue(self.home, self.message(), "owner-test")
        self.assertTrue(first[1])
        self.assertEqual(duplicate, (first[0], False))
        with self.assertRaises(sessions.Rejected):
            sessions.enqueue(self.home, self.message("message-2"), "owner-test")

    def test_parallel_command_only_one_wins(self):
        def create(index):
            try:
                return sessions.enqueue(self.home, self.message(str(index)), "owner-test")[1]
            except sessions.Rejected:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(create, range(12))), 1)

    def test_expired_message_and_session(self):
        message = self.message()
        message["timestamp"] = "2000-01-01T00:00:00Z"
        with self.assertRaises(sessions.Rejected):
            sessions.enqueue(self.home, message, "owner-test")
        with sessions.database(self.home) as db:
            db.execute("UPDATE sessions SET updated=0")
        with self.assertRaises(sessions.Rejected):
            sessions.enqueue(self.home, self.message(), "owner-test")

    def test_transcript_detects_active_desktop_turn(self):
        transcript = self.home / "rollout.jsonl"
        transcript.write_text(json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}))
        with sessions.database(self.home) as db:
            db.execute("UPDATE sessions SET transcript=?", (str(transcript),))
        with self.assertRaises(sessions.Rejected):
            sessions.enqueue(self.home, self.message(), "owner-test")
        with transcript.open("a") as stream:
            stream.write("\n" + json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}))
        self.assertTrue(sessions.enqueue(self.home, self.message(), "owner-test")[1])

    def test_prompt_is_stdin_and_finish_releases_lock(self):
        prompt = '继续; $(touch injected) "quoted"\n多行指令'
        identity, _ = sessions.enqueue(self.home, self.message(prompt=prompt), "owner-test")
        notices = []
        def runner(argv, **kwargs):
            self.assertNotIn(prompt, argv)
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["input"].decode(), prompt)
            self.assertEqual(argv[1:4], ["exec", "--sandbox", "workspace-write"])
            self.assertFalse(any(arg.startswith("--dangerously") for arg in argv))
            kwargs["stdout"].write(json.dumps({"type": "item.completed", "item": {
                "type": "agent_message", "text": "已完成"}}).encode())
            return subprocess.CompletedProcess(argv, 0)
        self.assertTrue(sessions.run(self.home, identity, "codex", notices.append, runner))
        self.assertIn("已完成", notices[-1])
        self.assertFalse(sessions.run(self.home, identity, "codex", notices.append, runner))
        self.assertTrue(sessions.enqueue(self.home, self.message("next"), "owner-test")[1])

    def test_failed_process_releases_lock(self):
        identity, _ = sessions.enqueue(self.home, self.message(), "owner-test")
        def broken(*args, **kwargs):
            raise FileNotFoundError("private/path/never/publish")
        notices = []
        self.assertFalse(sessions.run(self.home, identity, "codex", notices.append, broken))
        self.assertIn("FileNotFoundError", notices[-1])
        self.assertNotIn("private/path", notices[-1])
        self.assertTrue(sessions.enqueue(self.home, self.message("next"), "owner-test")[1])

    def test_desktop_writer_conflict_forks_once_then_next_turn_uses_branch(self):
        identity, _ = sessions.enqueue(self.home, self.message(), "owner-test")
        branch = str(uuid.uuid4())
        calls = []
        def runner(argv, **kwargs):
            calls.append(argv)
            if len(calls) == 1:
                kwargs["stdout"].write(b"Error: thread/resume failed: thread already has an active writer\n")
                return subprocess.CompletedProcess(argv, 1)
            kwargs["stdout"].write((json.dumps({"type": "thread.started", "thread_id": branch}) + "\n" +
                json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "分支任务已完成"}})).encode())
            return subprocess.CompletedProcess(argv, 0)
        notices = []
        self.assertTrue(sessions.run(self.home, identity, "codex", notices.append, runner))
        self.assertIn("resume", calls[0])
        self.assertIn("fork", calls[1])
        self.assertIn("分支任务已完成", notices[-1])
        next_id, _ = sessions.enqueue(self.home, self.message("next"), "owner-test")
        self.assertTrue(sessions.run(self.home, next_id, "codex", notices.append, runner))
        self.assertIn("resume", calls[2])
        self.assertIn(branch, calls[2])
        self.assertEqual(len(calls), 3)

    def test_never_retries_after_turn_has_started(self):
        identity, _ = sessions.enqueue(self.home, self.message(), "owner-test")
        calls = []
        def runner(argv, **kwargs):
            calls.append(argv)
            kwargs["stdout"].write(b'{"type":"turn.started"}\nError: already has an active writer\n')
            return subprocess.CompletedProcess(argv, 1)
        self.assertFalse(sessions.run(self.home, identity, "codex", lambda text: None, runner))
        self.assertEqual(len(calls), 1)

    def test_completion_contains_summary_without_secret_and_keeps_code(self):
        event = {"session_id": str(uuid.uuid4()), "cwd": str(self.home),
                 "last_assistant_message": "已完成导出功能。secret-test-value 验证通过。"}
        config = {"official_bot": {"app_secret": "secret-test-value"}}
        notice = sessions.completion_suffix(self.home, event, config)
        self.assertIn("任务小结", notice)
        self.assertIn("已完成导出功能", notice)
        self.assertNotIn("secret-test-value", notice)
        self.assertIn(sessions.register(self.home, event), notice)

if __name__ == "__main__":
    unittest.main()
