"""Local session registry and authenticated continuation queue (stdlib only)."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import time
import uuid

TTL = 7 * 86400


class Rejected(ValueError):
    pass


@contextmanager
def database(home):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(home / "sessions.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS sessions (
                code TEXT PRIMARY KEY, thread TEXT UNIQUE NOT NULL, cwd TEXT NOT NULL,
                updated REAL NOT NULL, transcript TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, code TEXT NOT NULL, prompt TEXT NOT NULL,
                state TEXT NOT NULL, created REAL NOT NULL, pid INTEGER,
                error TEXT, result TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(code)
                WHERE state IN ('queued', 'running');
        ''')
        yield db
        db.commit()
    finally:
        db.close()


def register(home, event):
    thread = str(uuid.UUID(str(event.get("session_id", ""))))
    cwd = str(Path(event["cwd"]).resolve())
    if not Path(cwd).is_dir():
        raise Rejected("工作目录不存在")
    transcript = str(event.get("transcript_path") or "")
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT code FROM sessions WHERE thread=?", (thread,)).fetchone()
        code = old[0] if old else "S" + secrets.token_hex(4).upper()
        db.execute('''INSERT INTO sessions VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(thread) DO UPDATE SET cwd=excluded.cwd,
                updated=excluded.updated, transcript=excluded.transcript''',
            (code, thread, cwd, time.time(), transcript))
    return code


def transcript_busy(filename):
    """Refuse a new turn if the known rollout has an unfinished task."""
    if not filename:
        return False
    try:
        # The tail is enough for lifecycle events and avoids loading a whole chat.
        with open(filename, "rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 2_000_000))
            lines = stream.read().splitlines()
        for line in reversed(lines):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            payload = item.get("payload") or {}
            if item.get("type") == "event_msg":
                kind = payload.get("type")
                if kind in ("task_complete", "turn_aborted"):
                    return False
                if kind == "task_started":
                    return True
        return False
    except OSError:
        # A recorded transcript disappearing must not permit concurrent writes.
        return True


def enqueue(home, message, owner):
    sender = message.get("author", {}).get("user_openid") or message.get("author", {}).get("id")
    if not owner or sender != owner:
        raise Rejected("发送者未授权")
    content = str(message.get("content", "")).strip()
    match = re.fullmatch(r"(S[0-9A-F]{8})[\s:：]+([\s\S]{1,8000})", content, re.I)
    if not match:
        raise Rejected("请使用会话编号加任务内容")
    code, prompt = match[1].upper(), match[2].strip()
    if not prompt or not message.get("id"):
        raise Rejected("消息内容或唯一编号缺失")
    # QQ events carry timestamps. Do not replay an old delivered command after restart.
    from datetime import datetime
    try:
        timestamp = datetime.fromisoformat(str(message["timestamp"]).replace("Z", "+00:00"))
        age = time.time() - timestamp.timestamp()
    except (ValueError, KeyError):
        raise Rejected("消息缺少有效时间") from None
    if age < -60 or age > 600:
        raise Rejected("消息已过期")
    identity = hashlib.sha256((owner + "\0" + str(message["id"])).encode()).hexdigest()
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT id FROM jobs WHERE id=?", (identity,)).fetchone()
        if old:
            return identity, False
        session = db.execute("SELECT * FROM sessions WHERE code=?", (code,)).fetchone()
        if session is None or time.time() - session["updated"] > TTL:
            raise Rejected("会话编号不存在或已过期，请查看最新完成提醒")
        if transcript_busy(session["transcript"]):
            raise Rejected("电脑端会话仍在运行，请结束当前轮后再发送")
        try:
            db.execute("INSERT INTO jobs(id,code,prompt,state,created) VALUES(?,?,?,'queued',?)",
                       (identity, code, prompt, time.time()))
        except sqlite3.IntegrityError:
            raise Rejected("该会话已有任务等待或正在执行") from None
    return identity, True


def claim(home, identity):
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute('''SELECT j.*,s.thread,s.cwd,s.transcript FROM jobs j
            JOIN sessions s ON s.code=j.code WHERE j.id=? AND j.state='queued' ''',
            (identity,)).fetchone()
        if row is None:
            return None
        if time.time() - row["created"] > 600 or transcript_busy(row["transcript"]):
            db.execute("UPDATE jobs SET state='failed',error='stale_or_busy' WHERE id=?", (identity,))
            return None
        db.execute("UPDATE jobs SET state='running',pid=? WHERE id=?", (os.getpid(), identity))
        return dict(row)


def command(executable, session):
    # Send instructions over stdin. No shell interpolation or permission bypass flags.
    return [str(executable), "exec", "--sandbox", "workspace-write", "-c",
            'approval_policy="on-request"', "resume", "--skip-git-repo-check",
            "--json", session["thread"], "-"]


def run(home, identity, executable, send, runner=subprocess.run):
    session = claim(home, identity)
    if session is None:
        return False
    state, error, result = "failed", None, ""
    try:
        send(f"【Codex 开始 #{session['code']}】\n已接收 QQ 新指令，正在续接原会话。")
        # Keep stdout/stderr private. Terminal output may contain user file contents.
        output = Path(home) / "jobs"
        output.mkdir(exist_ok=True)
        env = dict(os.environ, AGENT_QQ_CONTINUATION="1")
        with (output / (identity + ".jsonl")).open("wb") as stream:
            completed = runner(command(executable, session), cwd=session["cwd"],
                               input=session["prompt"].encode("utf-8"), stdout=stream,
                               stderr=stream, env=env, timeout=86400, shell=False,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if completed.returncode == 0:
            state = "done"
            for line in (output / (identity + ".jsonl")).read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    event = json.loads(line)
                    item = event.get("item") or {}
                    if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                        result = str(item.get("text", ""))
                except ValueError:
                    pass
        else:
            error = "codex_exit_" + str(completed.returncode)
    except subprocess.TimeoutExpired:
        error = "timeout"
    except Exception as exc:
        error = type(exc).__name__
    finally:
        with database(home) as db:
            db.execute("UPDATE jobs SET state=?,error=?,result=? WHERE id=?",
                       (state, error, result, identity))
            db.execute("UPDATE sessions SET updated=? WHERE code=?", (time.time(), session["code"]))
    headline = "一轮已结束" if state == "done" else "续接未完成，请在电脑查看"
    text = f"【Codex {headline} #{session['code']}】"
    if result:
        text += "\n" + result[:1000]
    if error:
        text += "\n错误类别：" + error
    text += f"\n下一轮回复：{session['code']} 你的新任务\n编号有效期 7 天。"
    send(text)
    return state == "done"
