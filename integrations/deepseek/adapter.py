"""DeepSeek Harness turn-completion adapter for Agent QQ Workbench.

The host plugin spawns this script when a turn stops, because DSH runs hook
commands inside a throwaway low-integrity sandbox that cannot write the shared
state directory. Runs with the user's normal privileges.

Usage (all arguments are supplied by the plugin):
    python adapter.py --home STATE_DIR --scripts REPO/scripts --agent LABEL --payload JSON
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path


def append_log(home: Path, message: str) -> None:
    try:
        with (home / "dsh-notify.log").open("a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {message}\n")
    except OSError:
        pass


def release_jobs(home: Path, code: str | None, session_id: str) -> None:
    """A finished DeepSeek turn satisfies the QQ job that started it."""
    try:
        import sessions
        with sessions.database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            if code:
                db.execute("UPDATE jobs SET state='done' WHERE code=? AND state='running'", (code,))
            db.execute("UPDATE jobs SET state='done' WHERE state='running' AND code IN "
                       "(SELECT code FROM sessions WHERE thread=? OR head_thread=?)",
                       (session_id, session_id))
    except Exception:
        pass


def reply_target(home: Path, code: str | None) -> str:
    """The owner's QQ message that started this round, if any."""
    if not code:
        return ""
    try:
        import sessions
        return sessions.reply_target(home, code)
    except Exception:
        return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True)
    parser.add_argument("--scripts", required=True)
    parser.add_argument("--agent", default="DeepSeek Harness")
    parser.add_argument("--payload", required=True)
    args = parser.parse_args()

    home = Path(args.home).expanduser().resolve()
    scripts = Path(args.scripts).expanduser().resolve()
    sys.path.insert(0, str(scripts))
    os.environ["AGENT_QQ_HOME"] = str(home)

    payload = json.loads(args.payload)
    session_id = str(payload.get("sessionId") or "")
    if session_id.startswith("session-"):
        session_id = session_id[len("session-"):]
    cwd = str(payload.get("cwd") or "")
    text = str(payload.get("text") or "")

    import notify_qq
    config = json.loads((home / "config.json").read_text(encoding="utf-8-sig"))
    if not config.get("enabled"):
        return 0

    project = Path(cwd).name if cwd else "未指定项目"
    header = f"【{args.agent} 一轮已结束】\n项目：{project}"
    try:
        runtime = json.loads((home / "continuation.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        runtime = {}
    continuation = bool(runtime.get("enabled"))

    body = ""
    code = None
    if continuation and session_id and Path(cwd).is_dir():
        try:
            import sessions
            event = {"session_id": session_id, "cwd": cwd, "last_assistant_message": text}
            suffix = sessions.completion_suffix(home, event, config, backend="deepseek")
            code = suffix.split("会话编号：", 1)[1].split("\n", 1)[0].strip()
            body = suffix
        except Exception as error:
            append_log(home, f"continuation suffix failed: {type(error).__name__}: {error}")
    if not body and text:
        summary = text.strip()
        if len(summary) > 1000:
            summary = summary[:1000] + "\n（小结已截断，完整结果见电脑。）"
        body = "\n任务小结：\n" + summary

    notify_qq.send_completion(config, header + body, reply_to=reply_target(home, code))
    release_jobs(home, code, session_id)
    preview = " ".join(body.split())[:80]
    append_log(home, f"sent {project} code={code or '-'} chars={len(body)} head={preview or '-'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:  # notifications must never break the turn
        try:
            append_log(Path(sys.argv[sys.argv.index("--home") + 1]), f"error: {type(error).__name__}: {error}")
        except Exception:
            pass
        raise SystemExit(0)
