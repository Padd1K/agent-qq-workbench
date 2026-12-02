"""Use the installed first-party Desktop MCP service for a single chat."""
from __future__ import annotations
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

class DesktopUnavailable(RuntimeError):
    pass

class DeliveryUnknown(RuntimeError):
    pass

def capture_runtime(home):
    pipe = os.environ.get("CODEX_APP_TOOLS_PIPE_PATH")
    node = os.environ.get("CODEX_MCP_NODE_PATH")
    candidates = list((Path.home() / ".codex/plugins/cache/openai-bundled/codex-app-tools").glob("*/server.mjs"))
    if not pipe or not node or not Path(node).is_file() or not candidates:
        return False
    server = max(candidates, key=lambda item: item.stat().st_mtime)
    value = {"command": [node, str(server)], "cwd": str(server.parent),
             "env": {"CODEX_APP_TOOLS_PIPE_PATH": pipe, "CODEX_APP_TOOLS_DEFERRED": "1"}}
    target = Path(home) / "desktop-runtime.json"
    temporary = target.with_suffix("." + str(os.getpid()) + ".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    os.replace(temporary, target)
    return True

class Client:
    def __init__(self, runtime, thread, timeout=30):
        self.thread, self.timeout, self.sequence = thread, timeout, 0
        self.messages = queue.Queue()
        try:
            self.process = subprocess.Popen(runtime["command"], cwd=runtime["cwd"],
                env=dict(os.environ, **runtime.get("env", {})), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except (OSError, KeyError):
            raise DesktopUnavailable("Desktop MCP service unavailable") from None
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.call("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "agent-qq-workbench", "version": "2.1.1"}})
            self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.close()
            raise DesktopUnavailable("Desktop MCP initialization failed") from None

    def _read(self):
        for line in iter(self.process.stdout.readline, b""):
            try:
                self.messages.put(json.loads(line))
            except ValueError:
                pass
        self.messages.put(None)

    def _write(self, value):
        self.process.stdin.write((json.dumps(value, ensure_ascii=True) + "\n").encode())
        self.process.stdin.flush()

    def call(self, method, params):
        self.sequence += 1
        identity = self.sequence
        self._write({"jsonrpc": "2.0", "id": identity, "method": method, "params": params})
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                response = self.messages.get(timeout=max(.01, deadline - time.monotonic()))
            except queue.Empty:
                break
            if response is None:
                break
            if response.get("id") == identity:
                if response.get("error"):
                    raise DesktopUnavailable("Desktop MCP rejected request")
                return response.get("result", {})
        raise DesktopUnavailable("Desktop MCP response unavailable")

    def tool(self, name, arguments):
        result = self.call("tools/call", {"name": name, "arguments": arguments,
            "_meta": {"openai/threadId": self.thread}})
        if result.get("isError"):
            raise DesktopUnavailable("Desktop tool reported an error")
        texts = [item["text"] for item in result.get("content", []) if item.get("type") == "text"]
        try:
            return json.loads(texts[0]) if texts else {}
        except ValueError:
            raise DesktopUnavailable("Desktop tool returned invalid data") from None

    def read(self):
        value = self.tool("read_thread", {"threadId": self.thread, "includeTurns": False})
        if value.get("thread", {}).get("id") != self.thread:
            raise DesktopUnavailable("Desktop chat identity mismatch")
        return value

    def send(self, prompt):
        try:
            value = self.tool("send_message_to_thread", {"threadId": self.thread, "prompt": prompt})
            if value.get("threadId") != self.thread:
                raise DesktopUnavailable("Desktop target mismatch")
            return value
        except Exception:
            # A timeout may occur after acceptance. Never replay automatically.
            raise DeliveryUnknown("Desktop delivery outcome unknown") from None

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                try:
                    stream.close()
                except OSError:
                    pass

def marker(identity):
    return "QQ-REQ:" + identity[:16]

def dispatch(home, identity, send, client_factory=Client):
    import sessions
    session = sessions.claim(home, identity)
    if session is None:
        return False
    client = None
    state, error = "failed", "desktop_unavailable"
    try:
        runtime = json.loads((Path(home) / "desktop-runtime.json").read_text(encoding="utf-8-sig"))
        client = client_factory(runtime, session["origin_thread"])
        client.read()
        with sessions.database(home) as db:
            db.execute("UPDATE jobs SET state='submitting' WHERE id=?", (identity,))
        prompt = f"【来自 QQ · 会话 #{session['code']} · {marker(identity)}】\n" + session["prompt"]
        client.send(prompt)
        state, error = "submitted", None
    except DeliveryUnknown:
        state, error = "delivery_unknown", "desktop_delivery_unknown"
    except Exception:
        pass
    finally:
        if client:
            client.close()
        with sessions.database(home) as db:
            db.execute("UPDATE jobs SET state=?,error=? WHERE id=? AND state IN ('running','submitting')",
                       (state, error, identity))
    if state == "submitted":
        send(f"【Codex 已同步 #{session['code']}】\nQQ 指令已进入原桌面聊天；完成小结会从该聊天返回 QQ。")
        return True
    if state == "delivery_unknown":
        send(f"【Codex 投递待核对 #{session['code']}】\n桌面接口未确认结果，请先在原聊天核对；为避免重复执行，没有重发或创建分支。")
    else:
        send(f"【Codex 暂未投递 #{session['code']}】\n桌面连接不可用，请打开 Codex 并在原聊天完成一轮以刷新连接，然后重发新消息。")
    return False

def finish_jobs(home, event):
    import sessions
    with sessions.database(home) as db:
        rows = db.execute('''SELECT j.id FROM jobs j JOIN sessions s ON s.code=j.code
            WHERE s.thread=? AND j.state IN ('submitting','submitted','delivery_unknown')''',
            (event.get("session_id"),)).fetchall()
    if not rows:
        return
    remaining = {row["id"]: marker(row["id"]).encode("ascii") for row in rows}
    matched = set()
    try:
        filename = event.get("transcript_path")
        with open(filename, "rb") as stream:
            overlap = b""
            while remaining:
                block = stream.read(65536)
                if not block:
                    break
                data = overlap + block
                for identity, needle in list(remaining.items()):
                    if needle in data:
                        matched.add(identity)
                        del remaining[identity]
                overlap = data[-128:]
    except (OSError, TypeError):
        return
    with sessions.database(home) as db:
        for identity in matched:
            db.execute("UPDATE jobs SET state='done',error=NULL,result=? WHERE id=? AND state IN ('submitting','submitted','delivery_unknown')",
                       (sessions.last_message(event), identity))
