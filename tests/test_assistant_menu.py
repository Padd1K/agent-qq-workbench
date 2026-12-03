from datetime import datetime, timezone
import concurrent.futures
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import assistant_menu as menu
import sessions
import workbench


class MenuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.sequence = 0
        self.thread = str(uuid.uuid4())
        self.items = [{"id": self.thread, "cwd": str(self.home), "title": "原桌面聊天",
                       "updated": time.time(), "backend": "desktop"}]

    def message(self, content):
        self.sequence += 1
        return {"id": str(self.sequence), "content": content,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "author": {"user_openid": "test-owner"}}

    def receive(self, content, **kwargs):
        return menu.receive(self.home, self.message(content), "test-owner",
                            load_catalog=lambda home, backend: [{**row, "backend": backend} for row in self.items], **kwargs)

    def click(self, card, label):
        button = next(button for button in card["buttons"] if button["label"].startswith(label))
        return self.receive(button["text"])

    def select(self, backend="Codex"):
        home = self.receive("你好助手")
        projects = self.click(home, backend)
        chats = self.click(projects, "1.")
        selected = self.click(chats, "1.")
        return selected

    def test_navigation_never_starts_a_job_and_next_text_routes_to_original_chat(self):
        selected = self.select()
        self.assertIn("原桌面聊天", selected["text"])
        self.assertFalse(selected["buttons"][0]["submit"])
        with sessions.database(self.home) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        routed = self.receive("检查当前项目")
        identity, created = sessions.enqueue(self.home, routed["task"], "test-owner")
        self.assertTrue(created)
        with sessions.database(self.home) as db:
            row = db.execute("SELECT s.thread,s.backend,j.prompt FROM jobs j JOIN sessions s ON s.code=j.code WHERE j.id=?", (identity,)).fetchone()
        self.assertEqual(tuple(row), (self.thread, "desktop", "检查当前项目"))

    def test_deepseek_uses_same_registry_and_correct_backend(self):
        self.select("DS")
        routed = self.receive("继续")
        sessions.enqueue(self.home, routed["task"], "test-owner")
        with sessions.database(self.home) as db:
            self.assertEqual(db.execute("SELECT backend FROM sessions").fetchone()[0], "deepseek")

    def test_unselected_text_is_only_a_menu_and_switching_exits_direct_mode(self):
        self.assertNotIn("task", self.receive("普通文字"))
        selected = self.select()
        self.click(selected, "选择助手")
        self.assertNotIn("task", self.receive("新文字"))
        self.select()
        self.assertIn("已退出", self.receive("退出对话")["feedback"])
        self.assertNotIn("task", self.receive("不能投递"))

    def test_wrong_owner_expired_event_and_naive_timestamp_are_rejected_before_state_write(self):
        for update in ({"author": {"id": "stranger"}}, {"timestamp": "2000-01-01T00:00:00Z"},
                       {"timestamp": "2026-12-03T00:00:00"}, {"id": ""}):
            with self.assertRaises(sessions.Rejected):
                menu.receive(self.home, {**self.message("你好助手"), **update}, "test-owner")
        self.assertFalse((self.home / "sessions.sqlite").exists())

    def test_old_expired_and_forged_buttons_do_not_change_target(self):
        card = self.receive("你好助手")
        self.receive("你好助手")
        self.assertIn("过期", self.click(card, "Codex")["feedback"])
        card = self.receive("你好助手")
        with sessions.database(self.home) as db:
            db.execute("UPDATE assistant_menus SET expires=0")
        self.assertIn("过期", self.click(card, "DS")["feedback"])
        self.assertNotIn("task", self.receive("QQM " + "A" * 24 + " 99"))

    def test_duplicate_selection_and_direct_task_do_not_repeat_actions(self):
        original = self.message("你好助手")
        menu.receive(self.home, original, "test-owner")
        self.assertIn("已处理", menu.receive(self.home, original, "test-owner")["feedback"])
        self.select()
        original = self.message("新任务")
        first = menu.receive(self.home, original, "test-owner")
        self.assertIn("task", first)
        self.assertNotIn("task", menu.receive(self.home, original, "test-owner"))

    def test_concurrent_clicks_consume_a_menu_only_once(self):
        card = self.receive("你好助手")
        messages = [self.message(button["text"]) for button in card["buttons"]]
        def click(event):
            return menu.receive(self.home, event, "test-owner", load_catalog=lambda *_: self.items)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(click, messages))
        self.assertEqual(sum("buttons" in row for row in results), 1)
        self.assertEqual(sum("过期" in row.get("feedback", "") for row in results), 1)

    def test_direct_mode_expires_and_pending_answers_are_not_new_tasks(self):
        self.select()
        (self.home / "pending").mkdir()
        (self.home / "pending" / "ABCDEF12.json").write_text(json.dumps({"active": True, "deadline": time.time() + 60}))
        self.assertNotIn("task", self.receive("2"))
        self.assertNotIn("task", self.receive("这是回答"))
        (self.home / "pending" / "ABCDEF12.json").unlink()
        self.assertNotIn("task", self.receive("ABCDEF12 同意"))
        with sessions.database(self.home) as db:
            db.execute("UPDATE assistant_chats SET expires=0")
        self.assertNotIn("task", self.receive("过期后不能自动投递"))

    def test_pages_include_all_projects_and_same_project_chats(self):
        for number in range(6):
            project = self.home / str(number)
            project.mkdir()
            self.items.append({**self.items[0], "id": str(uuid.uuid4()), "cwd": str(project)})
        self.items.append({**self.items[0], "id": str(uuid.uuid4()), "title": "第二个聊天"})
        projects = self.click(self.receive("你好助手"), "Codex")
        self.assertIn("2 个聊天", projects["text"])
        chats = self.click(projects, "1.")
        self.assertIn("第二个聊天", chats["text"])
        projects = self.click(chats, "返回项目")
        more = self.click(projects, "下一页")
        self.assertIn("7.", more["text"])
        self.assertLessEqual(len(more["buttons"]), 10)

    def test_sidebar_project_keeps_chats_with_different_working_directories_together(self):
        project_folder = self.home / "semester"
        project_folder.mkdir()
        items = [menu._item({"id": str(uuid.uuid4()), "cwd": str(folder), "title": title,
                             "projectId": "same-sidebar-project", "projectName": "semester"}, "desktop")
                 for folder, title in ((project_folder, "通知项目"), (self.home, "AIML学习"))]
        groups = menu._groups(items)
        self.assertEqual(len(groups), 1, "同一个桌面侧栏项目被按 cwd 拆成了两个 QQ 项目")
        self.assertEqual({item["title"] for item in groups[0]}, {"通知项目", "AIML学习"})
        projects = menu._projects(self.home, "test-owner", "desktop", items)
        self.assertIn("semester（2 个聊天）", projects["text"])
        chats = menu._chats(self.home, "test-owner", "desktop", groups[0])
        self.assertIn("AIML学习", chats["text"])
        self.assertIn("semester", chats["text"])
        selected = self.click(chats, "2.")
        with sessions.database(self.home) as db:
            cwd = db.execute("SELECT cwd FROM sessions").fetchone()[0]
        self.assertEqual(Path(cwd), self.home.resolve(), "项目归属改变时不能更改聊天原工作目录")

    def test_catalog_reads_sidebar_project_metadata_before_grouping(self):
        folder = self.home / "semester"
        folder.mkdir()
        sessions.register(self.home, {"session_id": self.thread, "cwd": str(self.home)})
        (self.home / "desktop-runtime.json").write_text('{}')
        rows = [{"id": str(uuid.uuid4()), "cwd": str(cwd), "title": title,
                 "kind": "codex", "hostId": "local", "projectId": "sidebar-project"}
                for cwd, title in ((folder, "通知项目"), (self.home, "AIML学习"))]
        class Client:
            def __init__(self, *args, **kwargs):
                pass
            def tool(self, name, arguments):
                if name == "list_projects":
                    return {"projects": [{"projectId": "sidebar-project", "hostId": "local",
                                          "label": "semester", "path": str(folder)}]}
                return {"threads": rows, "nextCursor": None}
            def close(self):
                pass
        with patch("desktop_mcp.Client", Client), patch("desktop_mcp.capture_runtime"):
            items = menu.catalog(self.home, "desktop")
        self.assertEqual(len(menu._groups(items)), 1)
        self.assertEqual(menu._project_name(items[0]), "semester")
        self.assertEqual({Path(item["cwd"]) for item in items}, {folder.resolve(), self.home.resolve()})

    def test_every_chat_is_reachable_across_explicitly_numbered_pages(self):
        self.items = [{**self.items[0], "id": str(uuid.uuid4()), "title": f"任务 {index}"} for index in range(9)]
        projects = self.click(self.receive("你好助手"), "Codex")
        card = self.click(projects, "1.")
        self.assertIn("共 9 个聊天 · 第 1/3 页", card["text"])
        self.assertIn("还有更多", card["text"])
        for page in (2, 3):
            card = self.click(card, "下一页")
            self.assertIn(f"第 {page}/3 页", card["text"])
        self.assertIn("任务 8", card["text"])
        self.assertFalse(any(button["label"].startswith("下一页") for button in card["buttons"]))

    def test_sidebar_projects_with_same_directory_stay_separate(self):
        items = [menu._item({"id": str(uuid.uuid4()), "cwd": str(self.home),
                             "projectId": project_id, "projectName": project_id}, "desktop")
                 for project_id in ("first-project", "second-project")]
        self.assertEqual(len(menu._groups(items)), 2)

    def test_missing_host_shows_retry_and_does_not_enable_direct_mode(self):
        card = self.receive("你好助手")
        with patch.object(menu, "catalog", side_effect=OSError("private detail")):
            result = menu.receive(self.home, self.message(card["buttons"][0]["text"]), "test-owner")
        self.assertIn("暂不可连接", result["text"])
        self.assertNotIn("private detail", result["text"])
        self.assertNotIn("task", self.receive("不应投递"))

    def test_menu_registration_preserves_transcript_busy_check(self):
        rollout = self.home / "rollout.jsonl"
        rollout.write_text(json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}))
        sessions.register(self.home, {"session_id": self.thread, "cwd": str(self.home), "transcript_path": str(rollout)})
        self.select()
        with self.assertRaises(sessions.Rejected):
            sessions.enqueue(self.home, self.receive("不能同时启动")["task"], "test-owner")

    def test_cli_uses_passive_card_and_falls_back_to_feedback(self):
        (self.home / "config.json").write_text(json.dumps({"enabled": True, "official_bot": {"recipient_openid": "test-owner"}}))
        (self.home / "continuation.json").write_text('{"enabled":true}')
        for accepted in (True, False):
            event = self.message("<@123> 你好助手")
            stream = io.TextIOWrapper(io.BytesIO(json.dumps(event).encode()), encoding="utf-8")
            output = io.StringIO()
            with patch.object(sys, "argv", ["workbench.py", "--home", str(self.home), "receive"]), \
                 patch.object(sys, "stdin", stream), patch.object(sys, "stdout", output), \
                 patch("notify_qq.send_card", return_value=accepted) as sender, patch("subprocess.Popen") as spawn:
                workbench.main()
            sender.assert_called_once()
            self.assertEqual(sender.call_args.kwargs["reply_to"], event["id"])
            spawn.assert_not_called()
            feedback = json.loads(output.getvalue())["feedback"]
            self.assertEqual(not feedback, accepted)
            if not accepted:
                self.assertIn("QQM ", feedback)


if __name__ == "__main__":
    unittest.main()
