"""DeepSeek continuation backend for agent-qq-workbench.

The DeepSeek Harness desktop process publishes a loopback endpoint; this module
forwards one queued QQ instruction to it. The turn then runs inside the original
session, so the chat history and the plugin's completion notice (with the next
session code) continue as usual.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib import error, request

ENDPOINT_FILE = Path(os.environ.get("DSH_QQ_ENDPOINT") or Path.home() / ".dsh" / "qq-continuation.json")
STALE_SECONDS = 3600


def _endpoint() -> tuple[int, str]:
    record = json.loads(ENDPOINT_FILE.read_text(encoding="utf-8"))
    port = int(record.get("port") or 0)
    if port <= 0:
        raise RuntimeError("DeepSeek 续接端点未发布（应用可能未运行）")
    return port, str(record.get("token") or "")


def _post(path: str, payload: dict, timeout: float = 15.0) -> dict:
    port, token = _endpoint()
    data = json.dumps(payload).encode("utf-8")
    req = request.Request(f"http://127.0.0.1:{port}{path}", data=data, method="POST",
                          headers={"content-type": "application/json", "x-qq-bridge": token})
    try:
        with request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error", detail)
        except ValueError:
            pass
        raise RuntimeError(f"DeepSeek 拒绝了续接请求：{detail}") from None


def list_sessions() -> list[dict]:
    """The already-authenticated local host plugin supplies live session metadata."""
    port, token = _endpoint()
    req = request.Request(f"http://127.0.0.1:{port}/sessions", headers={"x-qq-bridge": token})
    with request.urlopen(req, timeout=7) as response:
        value = json.loads(response.read(1_000_001).decode("utf-8"))
    rows = value.get("sessions")
    if not isinstance(rows, list):
        raise RuntimeError("Invalid DeepSeek session catalog")
    return rows


def _expire_stale(home: Path) -> None:
    import sessions
    try:
        with sessions.database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET state='failed',error='stale' WHERE state='running' AND created<?",
                       (time.time() - STALE_SECONDS,))
    except Exception:
        pass


def run(home: Path, identity: str, send) -> bool:
    import sessions
    _expire_stale(Path(home))
    session = sessions.claim(home, identity)
    if session is None:
        return False
    code = session["code"]
    target = session.get("head_thread") or session["thread"]
    reply_to = sessions.reply_target(home, code)
    try:
        send(f"【DeepSeek 开始 #{code}】\n已接收 QQ 新指令，正在续接原会话。", reply_to=reply_to)
        result = _post("/prompt", {"sessionId": target, "text": session["prompt"]})
        if not result.get("accepted"):
            raise RuntimeError(str(result.get("error") or "续接请求未被接受"))
    except Exception as exc:
        with sessions.database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET state='failed',error=? WHERE id=?",
                       (type(exc).__name__, identity))
        detail = str(exc) or "未知错误"
        send(f"【DeepSeek 续接未完成 #{code}】\n原因：{detail}\n请在电脑查看，或打开 DeepSeek Harness 后重新发送。",
             reply_to=reply_to)
        return False
    return True
