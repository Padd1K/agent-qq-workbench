"""CLI, completion hook, and owner-message dispatch for Agent QQ Workbench."""
from __future__ import annotations
import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import time

def emit(value):
    print(json.dumps(value, ensure_ascii=True))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("hook", "receive", "doctor"):
        sub.add_parser(name)
    render = sub.add_parser("render-hooks")
    render.add_argument("--output", type=Path, required=True)
    run = sub.add_parser("run")
    run.add_argument("id")
    ask = sub.add_parser("ask")
    ask.add_argument("--question", required=True)
    ask.add_argument("--option", action="append", default=[])
    ask.add_argument("--approval", action="store_true")
    codes = sub.add_parser("codes")
    codes.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    home = args.home.expanduser().resolve()
    os.environ["AGENT_QQ_HOME"] = str(home)
    import notify_qq as notifications
    import sessions
    if args.action == "render-hooks":
        argv = [sys.executable, str(Path(__file__).resolve()), "--home", str(home), "hook"]
        if os.name == "nt":
            script = "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv) + "; exit $LASTEXITCODE"
            command = "powershell.exe -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(script.encode("utf-16-le")).decode()
        else:
            command = shlex.join(argv)
        synchronous = {"type": "command", "command": command, "timeout": 660, "async": False}
        candidate = {"hooks": {
            "Stop": [{"hooks": [{**synchronous, "timeout": 20, "async": True}]}],
            "PermissionRequest": [{"hooks": [synchronous]}],
            "PreToolUse": [{"matcher": "(^|[.:/_])request_user_input(_async)?$|^AskUserQuestion$|^ExitPlanMode$",
                            "hooks": [synchronous]}]}}
        args.output.write_text(json.dumps(candidate, ensure_ascii=True, indent=2), encoding="utf-8")
        emit({"status": "candidate_written", "installed": False})
        return
    config = json.loads((home / "config.json").read_text(encoding="utf-8-sig"))
    if args.action == "codes":
        # Bootstrap: the owner can ask QQ for the current codes even before any
        # completion notice has reached the phone.
        with sessions.database(home) as db:
            rows = db.execute("SELECT code,cwd,updated,backend FROM sessions "
                              "ORDER BY updated DESC LIMIT ?", (args.limit,)).fetchall()
        emit([{"code": row["code"], "project": Path(row["cwd"]).name,
               "age_minutes": int((time.time() - row["updated"]) / 60),
               "backend": row["backend"] or ""} for row in rows])
        return
    if args.action == "doctor":
        emit({"enabled": bool(config.get("enabled")), "provider": (home / "provider.json").is_file(),
              "codex": bool(shutil.which("codex")), "session_registry": (home / "sessions.sqlite").is_file()})
        return
    if not config.get("enabled"):
        emit({} if args.action == "hook" else {"status": "disabled"})
        return
    send = lambda text, reply_to="": notifications.send(config, text, reply_to)
    if args.action == "run":
        runtime = json.loads((home / "continuation.json").read_text(encoding="utf-8-sig"))
        backend = runtime.get("backend", "desktop")
        with sessions.database(home) as db:
            row = db.execute("SELECT s.backend FROM jobs j JOIN sessions s ON s.code=j.code WHERE j.id=?",
                             (args.id,)).fetchone()
        if row is not None and row["backend"]:
            backend = row["backend"]
        if backend == "desktop":
            from desktop_mcp import dispatch
            dispatch(home, args.id, send)
            return
        if backend == "deepseek":
            from deepseek_continuation import run as deepseek_run
            deepseek_run(home, args.id, send)
            return
        if backend != "cli":
            raise ValueError("Unsupported continuation backend")
        executable = runtime.get("codex") or shutil.which("codex")
        if not executable:
            raise RuntimeError("Codex not found")
        sessions.run(home, args.id, executable, send)
        return
    if args.action == "receive":
        # Only the locally installed authenticated provider invokes this boundary.
        message = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        import assistant_menu
        owner = config["official_bot"]["recipient_openid"]
        assistant_menu.authenticate(message, owner)
        message["content"] = assistant_menu.normalize(message.get("content"))
        runtime = json.loads((home / "continuation.json").read_text(encoding="utf-8-sig"))
        if not runtime.get("enabled"):
            emit({"feedback": "QQ 续接尚未启用"})
            return
        if runtime.get("backend", "desktop") not in ("desktop", "cli", "deepseek"):
            emit({"feedback": "续接后端配置无效，请在电脑核对"})
            return
        import re
        if not re.match(r"^S[0-9a-f]{8}[\s:：]+", message["content"], re.I):
            extra = config.get("menu_triggers", [])
            extra = [value for value in extra if isinstance(value, str) and value.strip()] if isinstance(extra, list) else []
            result = assistant_menu.receive(home, message, owner, triggers=(*assistant_menu.TRIGGERS, *extra))
            if "task" in result:
                message = result["task"]
            else:
                feedback = result.get("feedback", "")
                if "buttons" in result:
                    accepted = notifications.send_card(config, result["text"], result["buttons"], reply_to=str(message["id"]))
                    feedback = "" if accepted else result["fallback"]
                emit({"feedback": feedback})
                return
        identity, created = sessions.enqueue(home, message, owner)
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
                "status": "answered", "answer": response["text"], "mode": response["mode"], "source": response.get("source", "qq")}
        emit(interact(event, config, result_builder) or {"status": "native_fallback"})
        return
    event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    if notifications.event_kind(event) == "complete":
        if not os.environ.get("AGENT_QQ_CONTINUATION"):
            from desktop_mcp import capture_runtime
            capture_runtime(home)
            notifications.ensure_bridge()
            project = Path(event["cwd"]).name
            notifications.send_completion(config, f"【Codex 一轮已结束】\n项目：{project}" + sessions.completion_suffix(home, event, config))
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
        elif "hook" in sys.argv:
            emit({})
        else:
            emit({"status": "error", "error_type": type(exc).__name__})
            raise SystemExit(1)
        # Never turn an exception into an approval.
