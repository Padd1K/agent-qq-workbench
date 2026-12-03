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
        ''')
        db.execute("BEGIN IMMEDIATE")
        index = db.execute("SELECT sql FROM sqlite_master WHERE name='one_active_job'").fetchone()
        if index is None or "delivery_unknown" not in index[0]:
            db.execute("DROP INDEX IF EXISTS one_active_job")
            db.execute("CREATE UNIQUE INDEX one_active_job ON jobs(code) WHERE state IN ('queued','running','submitting','submitted','delivery_unknown')")
        columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
        for name in ("head_thread", "head_transcript", "backend"):
            if name not in columns:
                db.execute(f"ALTER TABLE sessions ADD COLUMN {name} TEXT")
        job_columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
        if "msg_id" not in job_columns:
            db.execute("ALTER TABLE jobs ADD COLUMN msg_id TEXT")
        db.commit()
        yield db
        db.commit()
    finally:
        db.close()


def register(home, event, backend=""):
    thread = str(uuid.UUID(str(event.get("session_id", ""))))
    cwd = str(Path(event["cwd"]).resolve())
    if not Path(cwd).is_dir():
        raise Rejected("工作目录不存在")
    transcript = str(event.get("transcript_path") or "")
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT code FROM sessions WHERE thread=?", (thread,)).fetchone()
        code = old[0] if old else "S" + secrets.token_hex(4).upper()
        db.execute('''INSERT INTO sessions(code,thread,cwd,updated,transcript,backend) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(thread) DO UPDATE SET cwd=excluded.cwd,
                updated=excluded.updated, transcript=COALESCE(NULLIF(excluded.transcript, ''), sessions.transcript),
                backend=COALESCE(NULLIF(excluded.backend, ''), sessions.backend)''',
            (code, thread, cwd, time.time(), transcript, backend))
    return code


def summary(text, config=None):
    text = str(text or "").strip()
    def hide(value):
        nonlocal text
        if isinstance(value, dict):
            for name, child in value.items():
                if isinstance(child, (str, int)) and child and re.search(
                        r"secret|token|api_key|openid|recipient_qq|sender_qq|app_id", name, re.I):
                    if len(str(child)) >= 5:
                        text = text.replace(str(child), "[已隐藏]")
                elif isinstance(child, (dict, list)):
                    hide(child)
        elif isinstance(value, list):
            for child in value:
                hide(child)
    hide(config or {})
    text = re.sub(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{24,})", "[已隐藏]", text)
    text = re.sub(r"\[([^\]]+)\]\([^\n)]+\)", r"\1", text)
    text = text.replace("**", "")
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    if not text:
        return "本轮已结束，但未取得可发送的最终回复，请在电脑查看完整结果。"
    if len(text) > 1000:
        text = text[:1000] + "\n（小结已截断，完整结果见电脑。）"
    return text


def last_message(event):
    if event.get("last_assistant_message"):
        return str(event["last_assistant_message"])
    try:
        with open(event.get("transcript_path") or "", "rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 1_000_000))
            lines = stream.read().splitlines()
        for line in reversed(lines):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            payload = item.get("payload") or {}
            if (item.get("type") == "event_msg" and payload.get("type") == "agent_message"
                    and payload.get("phase") in (None, "final_answer")):
                return str(payload.get("message") or "")
            if (item.get("type") == "response_item" and payload.get("type") == "message"
                    and payload.get("role") == "assistant" and payload.get("phase") in (None, "final_answer")):
                return "\n".join(str(part.get("text", "")) for part in payload.get("content", [])
                                 if part.get("type") in ("output_text", "text"))
    except (OSError, ValueError):
        pass
    return ""


def completion_suffix(home, event, config=None, backend=""):
    from desktop_mcp import finish_jobs
    finish_jobs(home, event)
    code = register(home, event, backend)
    return ("\n任务小结：\n" + summary(last_message(event), config) +
            f"\n会话编号：{code}\n下一轮回复：{code} 你的新任务\n编号有效期 7 天。")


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
        if transcript_busy(session["transcript"]) or transcript_busy(session["head_transcript"]):
            raise Rejected("电脑端会话仍在运行，请结束当前轮后再发送")
        try:
            db.execute("INSERT INTO jobs(id,code,prompt,state,created,msg_id) VALUES(?,?,?,'queued',?,?)",
                       (identity, code, prompt, time.time(), str(message["id"])))
        except sqlite3.IntegrityError:
            raise Rejected("该会话已有任务等待或正在执行") from None
    return identity, True


def reply_target(home, code):
    """The QQ message that started the latest round, for a passive reply."""
    try:
        with database(home) as db:
            row = db.execute("SELECT msg_id FROM jobs WHERE code=? AND COALESCE(msg_id,'')<>'' "
                             "ORDER BY created DESC LIMIT 1", (code,)).fetchone()
        return str(row["msg_id"]) if row else ""
    except sqlite3.Error:
        return ""


def claim(home, identity):
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute('''SELECT j.*,s.thread,s.cwd,s.transcript,s.head_thread,s.head_transcript FROM jobs j
            JOIN sessions s ON s.code=j.code WHERE j.id=? AND j.state='queued' ''',
            (identity,)).fetchone()
        if row is None:
            return None
        if (time.time() - row["created"] > 600 or transcript_busy(row["transcript"])
                or transcript_busy(row["head_transcript"])):
            db.execute("UPDATE jobs SET state='failed',error='stale_or_busy' WHERE id=?", (identity,))
            return None
        db.execute("UPDATE jobs SET state='running',pid=? WHERE id=?", (os.getpid(), identity))
        session = dict(row)
        session["origin_thread"] = session["thread"]
        session["thread"] = session["head_thread"] or session["thread"]
        return session


def command(executable, session, operation="resume"):
    # Send instructions over stdin. No shell interpolation or permission bypass flags.
    return [str(executable), "exec", "--sandbox", "workspace-write", "-c",
            'approval_policy="on-request"', operation, "--skip-git-repo-check",
            "--json", session["thread"], "-"]


def run(home, identity, executable, send, runner=subprocess.run):
    session = claim(home, identity)
    if session is None:
        return False
    state, error, result = "failed", None, ""
    head = None
    forked = bool(session.get("head_thread"))
    try:
        send(f"【Codex 开始 #{session['code']}】\n已接收 QQ 新指令，正在续接原会话。")
        # Keep stdout/stderr private. Terminal output may contain user file contents.
        output = Path(home) / "jobs"
        output.mkdir(exist_ok=True)
        env = dict(os.environ, AGENT_QQ_CONTINUATION="1")
        logfile = output / (identity + ".jsonl")
        with logfile.open("wb") as stream:
            completed = runner(command(executable, session), cwd=session["cwd"],
                               input=session["prompt"].encode("utf-8"), stdout=stream,
                               stderr=stream, env=env, timeout=86400, shell=False,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        initial = logfile.read_text(encoding="utf-8", errors="replace")
        events = []
        for line in initial.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        # Only a startup writer conflict is safe to retry. A started task may
        # already have performed operations, so never replay it automatically.
        if (completed.returncode != 0 and "already has an active writer" in initial
                and not any(event.get("type") in ("turn.started", "item.started", "item.completed") for event in events)):
            send(f"【Codex 续接方式 #{session['code']}】\n桌面仍占用原聊天，将保留上下文创建 QQ 分支。后续编号不变，原桌面聊天保持独立。")
            with logfile.open("ab") as stream:
                stream.write(b'\n{"type":"bridge.fork_fallback"}\n')
                completed = runner(command(executable, session, "fork"), cwd=session["cwd"],
                    input=session["prompt"].encode("utf-8"), stdout=stream, stderr=stream, env=env,
                    timeout=86400, shell=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            forked = True
        events = []
        for line in logfile.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        for event in events:
            if event.get("type") == "thread.started":
                try:
                    head = str(uuid.UUID(str(event["thread_id"])))
                except (ValueError, KeyError):
                    pass
        if completed.returncode == 0:
            state = "done"
            for event in events:
                item = event.get("item") or {}
                if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                    result = str(item.get("text", ""))
        else:
            if "already has an active writer" in logfile.read_text(encoding="utf-8", errors="replace"):
                error = "writer_conflict"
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
            if head and head != session["origin_thread"]:
                codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
                candidates = list((codex_home / "sessions").rglob("*" + head + "*.jsonl"))
                transcript = str(candidates[0]) if candidates else ""
                db.execute("UPDATE sessions SET head_thread=?,head_transcript=? WHERE code=?",
                           (head, transcript, session["code"]))
    headline = "一轮已结束" if state == "done" else "续接未完成，请在电脑查看"
    text = f"【Codex {headline} #{session['code']}】"
    if state == "done":
        try:
            config = json.loads((Path(home) / "config.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            config = {}
        text += "\n任务小结：\n" + summary(result, config)
    if error:
        detail = {"writer_conflict": "聊天仍被其它窗口占用，分支续接也未成功，请在电脑查看。"}.get(error, error)
        text += "\n原因：" + detail
    if forked and ((head and head != session["origin_thread"]) or session.get("head_thread")):
        text += "\n续接位置：QQ 分支（保留上下文；原桌面聊天独立）。"
    text += f"\n下一轮回复：{session['code']} 你的新任务\n编号有效期 7 天。"
    send(text)
    return state == "done"
