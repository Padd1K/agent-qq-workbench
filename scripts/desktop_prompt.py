"""Desktop confirmation window sharing a one-time reply slot with QQ."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import sys
import time
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from _bridge_paths import DATA_DIR, SCRIPT_DIR
ROOT = DATA_DIR


def claim_answer(request_path, mode, text):
    """Publish one complete answer without overwriting a QQ or desktop winner."""
    if not request_path.exists():
        return False
    request = json.loads(request_path.read_text(encoding="utf-8"))
    if time.time() >= request["deadline"]:
        return False
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    target = ROOT / "answers" / (request["id"] + ".json")
    temporary = target.with_suffix("." + secrets.token_hex(8) + ".tmp")
    value = {"request_id": request["id"], "mode": mode, "text": text, "source": "desktop",
             "owner_openid": config["official_bot"]["recipient_openid"], "received_at": time.time()}
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")
        os.link(temporary, target)
        return True
    except FileExistsError:
        return False
    finally:
        temporary.unlink(missing_ok=True)


def show(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    display = request["display"]
    window = tk.Tk()
    window.title(display.get("agent_name", "Agent") + " 确认 · " + display["project"])
    window.geometry("760x650")
    window.minsize(620, 500)
    window.option_add("*Font", ("Microsoft YaHei UI", 10))
    style = ttk.Style(window)
    if "vista" in style.theme_names():
        style.theme_use("vista")
    body = ttk.Frame(window, padding=18)
    body.pack(fill="both", expand=True)
    title = "需要你审批这次操作" if request["kind"] == "permission" else "Agent 正在等你回答"
    ttk.Label(body, text=title, font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
    ttk.Label(body, text=f"项目：{display['project']}    编号：{request['id']}").pack(anchor="w", pady=(6, 3))
    ttk.Label(body, text="电脑和 QQ 都可以回复，先提交的一边生效。", foreground="#475569").pack(anchor="w", pady=(0, 10))
    scroll_area = ttk.Frame(body)
    scroll_area.pack(fill="both", expand=True)
    canvas = tk.Canvas(scroll_area, highlightthickness=0)
    scrollbar = ttk.Scrollbar(scroll_area, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    editable_area = ttk.Frame(canvas)
    inner_window = canvas.create_window((0, 0), window=editable_area, anchor="nw")
    editable_area.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda event: canvas.itemconfigure(inner_window, width=event.width))
    content = ScrolledText(editable_area, height=10, wrap="word", font=("Microsoft YaHei UI", 10), padx=8, pady=8)
    content.insert("1.0", display["content"])
    content.configure(state="disabled")
    content.pack(fill="both", expand=True)
    feedback = ttk.Label(body, text="")
    timer = ttk.Label(body, text="", foreground="#64748b")
    choice_vars = []
    questions = display.get("questions", [])
    if request["kind"] == "question":
        for index, question in enumerate(questions, 1):
            if not question.get("options"):
                continue
            frame = ttk.LabelFrame(editable_area, text=f"问题 {index} 的选项", padding=6)
            frame.pack(fill="x", pady=(8, 0))
            variable = tk.StringVar(value="")
            for number, option in enumerate(question["options"], 1):
                label = option if isinstance(option, str) else str(option.get("label", ""))
                ttk.Radiobutton(frame, text=f"{number}. {label}", variable=variable, value=label).pack(anchor="w")
            choice_vars.append((index, variable))
        ttk.Label(editable_area, text="也可直接输入回答（多道题可写 1=答案；2=答案）：").pack(anchor="w", pady=(10, 3))
        answer = ScrolledText(editable_area, height=3, wrap="word", font=("Microsoft YaHei UI", 10))
        answer.pack(fill="x")
    feedback.pack(anchor="w", pady=(7, 0))
    buttons = ttk.Frame(body)
    buttons.pack(fill="x", pady=(8, 4))

    def submit(mode, text):
        if claim_answer(request_path, mode, text):
            window.destroy()
        else:
            feedback.configure(text="该请求已在另一端处理或已结束。")
            window.after(500, window.destroy)

    def answer_question():
        text = answer.get("1.0", "end").strip()
        if not text and choice_vars and all(variable.get() for _, variable in choice_vars):
            if len(questions) == 1:
                text = choice_vars[0][1].get()
            elif len(choice_vars) == len(questions):
                text = "；".join(f"{index}={variable.get()}" for index, variable in choice_vars)
        if not text:
            feedback.configure(text="请选择选项或输入回答后提交。", foreground="#b45309")
            return
        submit("answer", text)

    if request["kind"] == "permission":
        ttk.Button(buttons, text="同意本次操作", command=lambda: submit("allow", "同意")).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="拒绝本次操作", command=lambda: submit("deny", "拒绝")).pack(side="left")
    else:
        ttk.Button(buttons, text="提交回答", command=answer_question).pack(side="left")
    ttk.Button(buttons, text="回到 Codex 原生弹窗", command=lambda: submit("desktop", "桌面")).pack(side="right")
    timer.pack(anchor="w", pady=(4, 0))
    window.protocol("WM_DELETE_WINDOW", lambda: submit("desktop", "桌面"))

    def refresh():
        if not request_path.exists() or (ROOT / "answers" / (request["id"] + ".json")).exists():
            window.destroy()
            return
        remaining = max(0, int(request["deadline"] - time.time()))
        timer.configure(text=f"请求还剩 {remaining // 60:02d}:{remaining % 60:02d}；本窗口可立即操作。")
        if remaining == 0:
            window.destroy()
            return
        window.after(250, refresh)
    window.after(250, refresh)
    window.mainloop()


if __name__ == "__main__":
    selected = Path(sys.argv[1]).resolve()
    if selected.parent != (ROOT / "pending").resolve():
        raise SystemExit("Unexpected request path")
    try:
        show(selected)
    except (OSError, ValueError, KeyError, tk.TclError):
        # The hook detects a closed desktop process and falls back to Codex.
        raise SystemExit(1)
