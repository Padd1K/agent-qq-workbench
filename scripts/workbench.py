"""CLI, completion hook, and owner-message dispatch for Agent QQ Workbench."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

def emit(value):
    print(json.dumps(value, ensure_ascii=True))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("hook", "receive", "doctor"):
        sub.add_parser(name)
    run = sub.add_parser("run")
    run.add_argument("id")
    ask = sub.add_parser("ask")
    ask.add_argument("--question", required=True)
    ask.add_argument("--option", action="append", default=[])
    ask.add_argument("--approval", action="store_true")
    args = parser.parse_args()
    home = args.home.expanduser().resolve()
    os.environ["AGENT_QQ_HOME"] = str(home)
    import notify_qq as notifications
    import sessions
    config = json.loads((home / "config.json").read_text(encoding="utf-8-sig"))
    if args.action == "doctor":
        emit({"enabled": bool(config.get("enabled")), "provider": (home / "provider.json").is_file(),
              "codex": bool(shutil.which("codex")), "session_registry": (home / "sessions.sqlite").is_file()})
        return
    if not config.get("enabled"):
        emit({} if args.action == "hook" else {"status": "disabled"})
        return
    send = lambda text: notifications.send(config, text)
    if args.action == "run":
        runtime = json.loads((home / "continuation.json").read_text(encoding="utf-8-sig"))
        executable = runtime.get("codex") or shutil.which("codex")
        if not executable:
            raise RuntimeError("Codex not found")
        sessions.run(home, args.id, executable, send)
        return
    if args.action == "receive":
        # Only the locally installed authenticated provider invokes this boundary.
        message = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        runtime = json.loads((home / "continuation.json").read_text(encoding="utf-8-sig"))
        if not runtime.get("enabled"):
            emit({"feedback": "QQ 续接尚未启用"})
            return
        identity, created = sessions.enqueue(home, message, config["official_bot"]["recipient_openid"])
        if created:
            executable = Path(sys.executable).with_name("pythonw.exe")
            if not executable.is_file():
                executable = Path(sys.executable)
            try:
                subprocess.Popen([str(executable), str(Path(__file__).resolve()), "--home", str(home), "run", identity],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            except Exception:
                with sessions.database(home) as db:
                    db.execute("UPDATE jobs SET state='failed',error='spawn_failed' WHERE id=?", (identity,))
                raise
        emit({"feedback": "已接收新一轮任务" if created else "这条消息已处理，请勿重复发送"})
        return
    if args.action == "ask":
        event = {"hook_event_name": "PermissionRequest" if args.approval else "PreToolUse",
                 "tool_name": "request_user_input", "agent_name": "Agent", "cwd": os.getcwd(),
                 "tool_input": {"questions": [{"title": args.question, "options": args.option}]}}
        from interactive_qq import interact
        def result_builder(event, response):
            return {"status": "native_fallback"} if response["mode"] == "desktop" else {
                "status": "answered", "answer": response["text"], "mode": response["mode"], "source": response["source"]}
        emit(interact(event, config, result_builder) or {"status": "native_fallback"})
        return
    event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    if notifications.event_kind(event) == "complete":
        if not os.environ.get("AGENT_QQ_CONTINUATION"):
            code = sessions.register(home, event)
            project = Path(event["cwd"]).name
            send(f"【Codex 一轮已结束 #{code}】\n项目：{project}\n下一轮回复：{code} 你的新任务\n编号有效期 7 天。")
        emit({})
    else:
        from interactive_qq import interact
        emit(interact(event, config))

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Hooks fail open, owner-command errors are safe structured responses.
        if "receive" in sys.argv:
            import sessions
            emit({"feedback": str(exc) if isinstance(exc, sessions.Rejected) else "本地桥接错误，请在电脑查看"})
        else:
            emit({})
        # Never turn an exception into an approval.
