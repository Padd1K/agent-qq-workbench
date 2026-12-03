import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import interactive_qq as interaction


class InteractiveTests(unittest.TestCase):
    def simulate(self, event, mode, text, owner="OWNER"):
        config = {"enabled": True, "official_bot": {"recipient_openid": "OWNER"}}
        sent = []
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            def send(config, message):
                sent.append(message)
                request_path = next((base / "pending").glob("*.json"))
                request = json.loads(request_path.read_text())
                interaction.atomic_json(base / "answers" / request_path.name, {
                    "request_id": request["id"], "owner_openid": owner,
                    "received_at": request["created_at"] + .001, "mode": mode, "text": text,
                })
            with patch.object(interaction, "ROOT", base), patch.object(interaction, "ensure_bridge", return_value=True), \
                    patch.object(interaction.notifications, "send", side_effect=send), patch.object(interaction.notifications, "send_card", return_value=False), patch.object(interaction.notifications, "record"), \
                    patch.object(interaction, "launch_desktop", return_value=SimpleNamespace(poll=lambda: None)):
                result = interaction.interact(event, config)
            self.assertFalse(list((base / "pending").glob("*.json")))
            self.assertFalse(list((base / "answers").glob("*.json")))
        return result, sent

    def test_question_content_and_returned_answer(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "request_user_input_async",
                 "cwd": "C:\\项目\\中文", "tool_input": {"questions": [{
                     "title": "导出哪种格式？", "options": ["PDF", "Word"]}]}}
        result, sent = self.simulate(event, "answer", "2")
        self.assertIn("导出哪种格式？", sent[0])
        self.assertIn("2. Word", sent[0])
        self.assertIn("选项 2：Word", result["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_one_time_approval_and_rejection(self):
        event = {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                 "tool_input": {"command": "example command", "description": "example reason"}}
        for mode in ("allow", "deny"):
            result, sent = self.simulate(event, mode, "同意" if mode == "allow" else "拒绝")
            self.assertIn("example command", sent[0])
            self.assertIn("example reason", sent[0])
            self.assertEqual(result["hookSpecificOutput"]["decision"]["behavior"], mode)
            self.assertNotIn("scope", result["hookSpecificOutput"]["decision"])

    def test_desktop_fallback_does_not_approve(self):
        event = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {}}
        result, _ = self.simulate(event, "desktop", "桌面")
        self.assertEqual(result, {})

    def test_wrong_owner_is_never_accepted(self):
        event = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {}}
        with self.assertRaises(interaction.notifications.NotifyError):
            self.simulate(event, "allow", "同意", owner="OTHER_USER")

    def test_desktop_answer_does_not_wait_for_qq_network(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "request_user_input_async",
                 "tool_input": {"questions": [{"title": "测试问题"}]}}
        config = {"enabled": True, "official_bot": {"recipient_openid": "OWNER"}}
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            def launch(request_path):
                request = json.loads(request_path.read_text())
                interaction.atomic_json(base / "answers" / request_path.name, {
                    "request_id": request["id"], "owner_openid": "OWNER", "received_at": time.time(),
                    "mode": "answer", "text": "立即使用桌面回答", "source": "desktop"})
                return SimpleNamespace(poll=lambda: None)
            def offline_network(config, request, content, header, footer, cancelled):
                cancelled.wait(2)
            with patch.object(interaction, "ROOT", base), patch.object(interaction, "launch_desktop", side_effect=launch), \
                    patch.object(interaction, "notify_in_background", side_effect=offline_network), \
                    patch.object(interaction.notifications, "record"):
                started = time.monotonic()
                result = interaction.interact(event, config)
                elapsed = time.monotonic() - started
            self.assertLess(elapsed, .5)
            self.assertIn("桌面确认窗口", result["hookSpecificOutput"]["permissionDecisionReason"])
            self.assertIn("立即使用桌面回答", result["hookSpecificOutput"]["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
