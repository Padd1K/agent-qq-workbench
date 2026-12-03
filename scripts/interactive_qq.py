"""Accept the first desktop or authenticated QQ answer for the originating hook."""
from __future__ import annotations

import json
import os
from pathlib import Path, PureWindowsPath
import secrets
import shutil
import subprocess
import sys
import threading
import time

import notify_qq as notifications

from _bridge_paths import DATA_DIR, SCRIPT_DIR
ROOT = DATA_DIR
WAIT_SECONDS = 600


def atomic_json(path, value):
    temporary = path.with_suffix("." + secrets.token_hex(8) + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")
    os.replace(temporary, path)


def bridge_ready():
    try:
        state = json.loads((ROOT / "bridge-status.json").read_text(encoding="utf-8"))
        return state.get("connected") is True and time.time() - state["updated_at"] < 25
    except (OSError, ValueError, KeyError):
        return False


def ensure_bridge():
    return notifications.ensure_bridge()


def question_text(event):
    data = event.get("tool_input") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = {"question": data}
    if not isinstance(data, dict):
        data = {"question": str(data)}
    if notifications.event_kind(event) == "permission":
        # Include every field affecting the requested action, rather than just a label.
        return "工具：" + str(event.get("tool_name", "")) + "\n请求内容：\n" + json.dumps(data, ensure_ascii=False, indent=2)
    questions = data.get("questions", [])
    if not questions:
        return str(data.get("question") or data.get("prompt") or json.dumps(data, ensure_ascii=False))
    parts = []
    for index, question in enumerate(questions, 1):
        parts.append(f"问题 {index}：{question.get('question') or question.get('title') or question.get('header', '')}")
        for number, option in enumerate(question.get("options", []), 1):
            if isinstance(option, str):
                label = option
            else:
                label = str(option.get("label", ""))
                if option.get("description"):
                    label += "：" + str(option["description"])
            parts.append(f"  {number}. {label}")
    return "\n".join(parts)


def resolved_answer(event, text):
    data = event.get("tool_input") or {}
    questions = data.get("questions", []) if isinstance(data, dict) else []
    if len(questions) == 1 and text.isdecimal():
        options = questions[0].get("options", [])
        index = int(text) - 1
        if 0 <= index < len(options):
            option = options[index]
            return f"选项 {text}：" + (option if isinstance(option, str) else str(option.get("label", "")))
    return text


def hook_result(event, response):
    if response["mode"] == "desktop":
        return {}
    if notifications.event_kind(event) == "permission":
        behavior = "allow" if response["mode"] == "allow" else "deny"
        decision = {"behavior": behavior}
        if behavior == "deny":
            decision["message"] = "用户已通过桌面确认窗口或绑定的 QQ 大号拒绝本次操作。"
        return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}
    answer = resolved_answer(event, response["text"])
    source = "桌面确认窗口" if response.get("source") == "desktop" else "绑定的 QQ 大号"
    reason = (f"本次问题已通过{source}获得回答，跳过重复的 Codex 原生提问。\n"
              "原问题：\n" + question_text(event) + "\n用户回答：\n" + answer +
              "\n请据此继续原任务；这只回答本次问题，不授予额外操作权限。")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                    "permissionDecision": "deny", "permissionDecisionReason": reason}}


def launch_desktop(request_path):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    executable = str(pythonw) if pythonw.exists() else sys.executable
    return subprocess.Popen([executable, str(SCRIPT_DIR / "desktop_prompt.py"), str(request_path)], cwd=ROOT,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def notify_in_background(config, request, content, header, footer, cancelled):
    ready_path = ROOT / "qq-ready" / (request["id"] + ".flag")
    try:
        while not cancelled.is_set():
            if time.time() >= request["deadline"]:
                return
            if ensure_bridge():
                break
            if cancelled.wait(1):
                return
        if cancelled.is_set():
            return
        if len(content) > 6500:
            notifications.send(config, header + "待确认内容较长，完整内容已显示在电脑确认窗口。请在电脑上处理本次请求。")
            return
        chunks = [content[index:index + 1300] for index in range(0, len(content), 1300)] or [""]
        for index, chunk in enumerate(chunks):
            if cancelled.is_set():
                return
            suffix = footer if index == len(chunks) - 1 else f"\n（第 {index + 1}/{len(chunks)} 段，后续还有内容）"
            delivered = False
            if index == len(chunks) - 1:
                from reply_buttons import reply_buttons
                delivered = notifications.send_card(config, header + chunk + suffix, reply_buttons(request))
            if not delivered:
                notifications.send(config, header + chunk + suffix)
        if not cancelled.is_set():
            ready_path.touch(exist_ok=False)
    except Exception as error:
        notifications.record("parallel QQ unavailable: " + type(error).__name__ + "; desktop remains available")
    finally:
        if cancelled.is_set():
            ready_path.unlink(missing_ok=True)


def interact(event, config, result_builder=hook_result):
    kind = notifications.event_kind(event)
    if not config.get("enabled") or kind not in ("question", "permission"):
        return {}
    content = question_text(event)
    pending = ROOT / "pending"
    answers = ROOT / "answers"
    pending.mkdir(exist_ok=True)
    answers.mkdir(exist_ok=True)
    (ROOT / "qq-ready").mkdir(exist_ok=True)
    request_id = secrets.token_hex(4).upper()
    request_path = pending / (request_id + ".json")
    answer_path = answers / (request_id + ".json")
    now = time.time()
    project = PureWindowsPath(str(event.get("cwd", ""))).name or "未指定项目"
    tool_input = event.get("tool_input") or {}
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except ValueError:
            tool_input = {}
    questions = tool_input.get("questions", []) if isinstance(tool_input, dict) else []
    request = {"id": request_id, "kind": kind, "created_at": now,
               "deadline": now + WAIT_SECONDS, "pid": os.getpid(), "active": True, "parallel": True,
               "display": {"project": project, "content": content, "questions": questions}}
    agent = str(event.get("agent_name") or "Codex")[:60]
    request["display"]["agent_name"] = agent
    label = "需要你审批" if kind == "permission" else "需要你回答"
    instruction = (f"回复：{request_id} 同意\n或：{request_id} 拒绝" if kind == "permission" else
                   f"回复：{request_id} 选项数字或你的回答\n多道题可按“1=答案；2=答案”填写。")
    footer = (f"\n{instruction}\n电脑端确认窗口同时可答，先提交的一边生效。"
              f"\n有效期 10 分钟。回复“{request_id} 桌面”可转回 Codex 原生弹窗。")
    header = f"【{agent} {label} #{request_id}】\n项目：{project}\n"
    atomic_json(request_path, request)
    cancelled = threading.Event()
    try:
        desktop = launch_desktop(request_path)
        worker = threading.Thread(target=notify_in_background,
                                  args=(config, request, content, header, footer, cancelled), daemon=True)
        worker.start()
        notifications.record(f"parallel {kind} {request_id}: desktop and QQ active")
        while time.time() < request["deadline"]:
            if answer_path.exists():
                response = json.loads(answer_path.read_text(encoding="utf-8"))
                if (response.get("request_id") != request_id
                        or response.get("owner_openid") != config["official_bot"]["recipient_openid"]
                        or not now <= response.get("received_at", 0) <= request["deadline"]):
                    raise notifications.NotifyError("Reply identity or expiry validation failed")
                allowed_modes = ("allow", "deny", "desktop") if kind == "permission" else ("answer", "desktop")
                if response.get("mode") not in allowed_modes:
                    raise notifications.NotifyError("Invalid reply action")
                result = result_builder(event, response)
                notifications.record(f"parallel {kind} {request_id}: answered via {response.get('source', 'qq')}")
                return result
            if desktop.poll() is not None:
                notifications.record(f"parallel {kind} {request_id}: window closed; native fallback")
                return {}
            time.sleep(0.1)
        notifications.record(f"interactive {kind} {request_id}: expired; desktop fallback")
        return {}
    finally:
        cancelled.set()
        request_path.unlink(missing_ok=True)
        answer_path.unlink(missing_ok=True)
        (ROOT / "qq-ready" / (request_id + ".flag")).unlink(missing_ok=True)


def main():
    if (ROOT / "desktop-first.flag").exists():
        # Emergency switch: let Codex show its native prompt without waiting.
        print("{}")
        return 0
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        result = interact(event, config)
    except Exception as error:
        notifications.record("interactive failed: " + type(error).__name__ + "; desktop fallback")
        result = {}  # Never grant permission on timeout, failure, or missing reply.
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
