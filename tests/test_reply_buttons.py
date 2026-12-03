import sys
from pathlib import Path
import unittest
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from reply_buttons import reply_buttons, completion_buttons
import notify_qq
import interactive_qq

class ReplyButtonsTest(unittest.TestCase):
    def test_approval_is_explicit_one_time_and_request_bound(self):
        result = reply_buttons({"id": "A1B2C3D4", "kind": "permission"})
        self.assertEqual([x["text"] for x in result], ["A1B2C3D4 同意", "A1B2C3D4 拒绝", "A1B2C3D4 桌面"])
        self.assertTrue(all(x["submit"] for x in result))
        self.assertIn("本次", result[0]["label"])

    def test_options_reuse_existing_number_resolution(self):
        event = {"tool_input": {"questions": [{"options": ["PDF", "Word", "图片"]}]}}
        result = reply_buttons({"id": "A1B2C3D4", "kind": "question", "display": event["tool_input"]})
        self.assertEqual(result[1]["text"], "A1B2C3D4 2")
        self.assertEqual(interactive_qq.resolved_answer(event, result[1]["text"].split(" ", 1)[1]), "选项 2：Word")
        self.assertFalse(result[-2]["submit"])

    def test_multiple_questions_require_composed_answer(self):
        result = reply_buttons({"id": "A1B2C3D4", "kind": "question", "display": {
            "questions": [{"options": ["甲", "乙"]}, {"options": ["是", "否"]}]}})
        self.assertEqual([x["label"] for x in result], ["填写回答", "回到电脑"])

    def test_labels_and_layout_are_bounded(self):
        result = reply_buttons({"id": "A1B2C3D4", "kind": "question", "display": {
            "questions": [{"options": ["很长的选项说明" * 5] * 20}]}})
        self.assertLessEqual(len(result), 8)
        self.assertTrue(all(len(x["label"]) <= 10 for x in result))
        with self.assertRaises(ValueError):
            reply_buttons({"id": "bad; command", "kind": "permission"})

    def test_unsupported_or_failed_provider_falls_back(self):
        with patch.object(notify_qq, "provider", return_value=object()):
            self.assertFalse(notify_qq.send_card({}, "message", []))
        with patch.object(notify_qq, "provider", side_effect=RuntimeError("offline")):
            self.assertFalse(notify_qq.send_card({}, "message", []))

    def test_completion_button_prefills_without_starting_another_task(self):
        buttons = completion_buttons("S0123ABCD")
        self.assertEqual(buttons[0]["text"], "S0123ABCD ")
        self.assertFalse(buttons[0]["submit"])
        self.assertEqual(completion_buttons("wrong"), [])

    def test_completion_keeps_summary_and_reply_binding(self):
        message = "【Codex 一轮已结束】\n任务小结：已完成\n会话编号：S0123ABCD"
        with patch.object(notify_qq, "send_card", return_value=True) as card, patch.object(notify_qq, "send") as text:
            notify_qq.send_completion({}, message, reply_to="incoming-message")
        self.assertEqual(card.call_args.args[1], message)
        self.assertEqual(card.call_args.kwargs["reply_to"], "incoming-message")
        text.assert_not_called()
        with patch.object(notify_qq, "send_card", return_value=False), patch.object(notify_qq, "send") as text:
            notify_qq.send_completion({}, message, reply_to="incoming-message")
        text.assert_called_once_with({}, message, reply_to="incoming-message")

    def test_reconnect_retries_before_sending_one_card(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "qq-ready").mkdir()
            request = {"id": "A1B2C3D4", "kind": "permission", "deadline": time.time() + 60}
            cancelled = SimpleNamespace(is_set=lambda: False, wait=lambda seconds: False)
            with patch.object(interactive_qq, "ROOT", root), \
                    patch.object(interactive_qq, "ensure_bridge", side_effect=[False, True]) as ready, \
                    patch.object(interactive_qq.notifications, "send_card", return_value=True) as card, \
                    patch.object(interactive_qq.notifications, "send") as text:
                interactive_qq.notify_in_background({}, request, "operation", "header", "footer", cancelled)
            self.assertEqual(ready.call_count, 2)
            card.assert_called_once()
            text.assert_not_called()
            self.assertTrue((root / "qq-ready/A1B2C3D4.flag").is_file())

    def test_long_requests_never_offer_remote_approval_buttons(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "qq-ready").mkdir()
            request = {"id": "A1B2C3D4", "kind": "permission", "deadline": time.time() + 60}
            cancelled = SimpleNamespace(is_set=lambda: False)
            with patch.object(interactive_qq, "ROOT", root), \
                    patch.object(interactive_qq, "ensure_bridge", return_value=True), \
                    patch.object(interactive_qq.notifications, "send_card") as card, \
                    patch.object(interactive_qq.notifications, "send") as text:
                interactive_qq.notify_in_background({}, request, "x" * 6501, "header", "footer", cancelled)
            card.assert_not_called()
            text.assert_called_once()
            self.assertFalse((root / "qq-ready/A1B2C3D4.flag").exists())

if __name__ == "__main__":
    unittest.main()
