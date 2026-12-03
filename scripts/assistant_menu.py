"""Owner-only QQ navigation over the existing desktop session backends."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
import uuid

import sessions

MENU_TTL = 600
CHAT_TTL = 3600
PAGE_SIZE = 4
TRIGGERS = ("你好助手", "助手菜单", "菜单", "/menu", "切换助手")
EXIT = ("退出对话", "退出助手", "/exit")


def normalize(content):
    return re.sub(r"^(?:<@!?[0-9A-Za-z]+>\s*|@\S+\s+)+", "", str(content or "")).strip()


def authenticate(message, owner):
    author = message.get("author") or {}
    if not owner or (author.get("user_openid") or author.get("id")) != owner:
        raise sessions.Rejected("发送者未授权")
    if not message.get("id"):
        raise sessions.Rejected("消息唯一编号缺失")
    try:
        stamp = datetime.fromisoformat(str(message["timestamp"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError()
        age = time.time() - stamp.timestamp()
        if age < -60 or age > 600:
            raise ValueError()
    except (ValueError, KeyError, TypeError, OverflowError):
        raise sessions.Rejected("消息已过期或缺少有效时间") from None


def setup(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS assistant_menus (
            token TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL, actions TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS assistant_chats (
            owner TEXT PRIMARY KEY, code TEXT NOT NULL, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS assistant_messages (
            id TEXT PRIMARY KEY, created REAL NOT NULL);
    ''')


def clean(value, limit=180):
    return " ".join(str(value or "").split())[:limit]


def _item(raw, backend):
    try:
        identity = str(uuid.UUID(str(raw.get("id", "")).removeprefix("session-")))
        cwd = str(raw.get("cwd") or "")
        if not cwd or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
            return None
        return {"id": identity, "cwd": str(Path(cwd).resolve()), "backend": backend,
                "title": clean(raw.get("title") or "会话 " + identity[:8]),
                "project_id": str(raw.get("projectId") or "") if backend == "desktop" else "",
                "project_name": clean(raw.get("projectName"), 70),
                "project_path": str(raw.get("projectPath") or cwd),
                "updated": float(raw.get("updatedAt") or raw.get("updated") or 0)}
    except (ValueError, TypeError, OSError):
        return None


def catalog(home, backend):
    """Read host APIs only; never open or create a new agent conversation."""
    if backend == "desktop":
        from desktop_mcp import Client, DesktopUnavailable, capture_runtime
        capture_runtime(home)
        runtime = json.loads((Path(home) / "desktop-runtime.json").read_text(encoding="utf-8-sig"))
        with sessions.database(home) as db:
            seed = db.execute("SELECT thread FROM sessions WHERE COALESCE(backend,'') IN ('','desktop') "
                              "ORDER BY updated DESC LIMIT 1").fetchone()
        if not seed:
            raise DesktopUnavailable("No desktop caller")
        client = Client(runtime, seed[0], timeout=7)
        rows, cursor = [], None
        try:
            try:
                projects = client.tool("list_projects", {}).get("projects", [])
            except DesktopUnavailable:
                projects = []
            projects = {project["projectId"]: project for project in projects
                        if project.get("hostId") == "local" and project.get("projectId")}
            # Bound remote work: at most 150 recent chats, with project/chat pagination below.
            for _ in range(3):
                arguments = {"mode": "history", "source": "codex", "hostId": "local",
                             "archived": False, "limit": 50}
                if cursor:
                    arguments["cursor"] = cursor
                page = client.tool("list_threads", arguments)
                rows.extend(raw for raw in page.get("threads", [])
                            if raw.get("kind") == "codex" and raw.get("hostId") == "local")
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            rows = [{**raw, "projectName": projects.get(raw.get("projectId"), {}).get("label", ""),
                     "projectPath": projects.get(raw.get("projectId"), {}).get("path") or raw.get("cwd")}
                    for raw in rows]
        finally:
            client.close()
    elif backend == "deepseek":
        from deepseek_continuation import list_sessions
        # Querying the endpoint first ensures that an offline host isn't shown as ready.
        rows = list_sessions()
        with sessions.database(home) as db:
            old = db.execute("SELECT thread AS id,cwd,updated FROM sessions WHERE backend='deepseek' "
                             "ORDER BY updated DESC LIMIT 150").fetchall()
        known = {str(row["id"]).removeprefix("session-"): dict(row) for row in old}
        for row in rows:
            identity = str(row.get("id", "")).removeprefix("session-")
            known[identity] = {**known.get(identity, {}), **row}
        rows = list(known.values())
    else:
        raise ValueError("Unknown assistant")
    items = [_item(raw, backend) for raw in rows]
    return sorted({item["id"]: item for item in items if item}.values(),
                  key=lambda item: item["updated"], reverse=True)


def _action(label, kind, **data):
    return {"label": label, "kind": kind, **data}


def _card(home, owner, title, body, actions, prefill=None):
    token = secrets.token_hex(12).upper()
    buttons = [{"label": action["label"][:10], "text": f"QQM {token} {index}", "submit": True}
               for index, action in enumerate(actions, 1)]
    if prefill:
        buttons.insert(0, {"label": "填写任务", "text": prefill + " ", "submit": False})
    with sessions.database(home) as db:
        setup(db)
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM assistant_menus WHERE owner=? OR expires<?", (owner, time.time()))
        db.execute("INSERT INTO assistant_menus VALUES (?,?,?,?)",
                   (token, owner, time.time() + MENU_TTL, json.dumps(actions)))
    fallback = "\n".join(f"{action['label']}：{button['text']}" for action, button in
                         zip(actions, buttons[1:] if prefill else buttons))
    return {"text": f"【{title}】\n{body}", "buttons": buttons,
            "fallback": f"【{title}】\n{body}\n按钮不可用时发送以下命令：\n{fallback}"}


def _clear(home, owner):
    with sessions.database(home) as db:
        db.execute("DELETE FROM assistant_chats WHERE owner=?", (owner,))


def _home(home, owner):
    _clear(home, owner)
    return _card(home, owner, "你好，助手在这里", "请选择助手，再选择项目和原聊天。\n此菜单只切换目标，选择后再发送任务。",
                 [_action("Codex", "app", backend="desktop"), _action("DS", "app", backend="deepseek")])


def _groups(items):
    projects = {}
    for item in items:
        key = ("project", item["project_id"]) if item.get("project_id") else ("cwd", os.path.normcase(item["cwd"]))
        projects.setdefault(key, []).append(item)
    return list(projects.values())


def _project_name(item):
    path = item.get("project_path") or item["cwd"]
    return clean(item.get("project_name") or Path(path).name or path, 70)


def _page_note(total, offset, noun):
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    note = f"共 {total} 个{noun} · 第 {offset // PAGE_SIZE + 1}/{pages} 页"
    if offset + PAGE_SIZE < total:
        note += "\n还有更多，请点‘下一页’。"
    return note


def _projects(home, owner, backend, items, offset=0):
    groups = _groups(items)
    name = "Codex" if backend == "desktop" else "DS"
    actions, lines = [], []
    for number, group in enumerate(groups[offset:offset + PAGE_SIZE], offset + 1):
        project = _project_name(group[0])
        lines.append(f"{number}. {project}（{len(group)} 个聊天）\n   {clean(group[0].get('project_path') or group[0]['cwd'], 140)}")
        actions.append(_action(f"{number}.{project}", "project", backend=backend, items=group))
    if offset:
        actions.append(_action("上一页", "projects", backend=backend, items=items, offset=offset - PAGE_SIZE))
    if offset + PAGE_SIZE < len(groups):
        actions.append(_action("下一页 ▶", "projects", backend=backend, items=items, offset=offset + PAGE_SIZE))
    actions.extend([_action("刷新项目", "app", backend=backend), _action("选择助手", "home")])
    note = "\n显示最近 150 个本机聊天内的项目。" if backend == "desktop" else "\n显示已加载或已注册的 DS 会话项目。"
    return _card(home, owner, f"{name} · 最近项目", _page_note(len(groups), offset, "项目") + "\n\n" +
                 "\n".join(lines) + note + "\n点击项目查看聊天。", actions)


def _chats(home, owner, backend, items, offset=0):
    name = "Codex" if backend == "desktop" else "DS"
    actions, lines = [], []
    for number, item in enumerate(items[offset:offset + PAGE_SIZE], offset + 1):
        lines.append(f"{number}. {item['title']}\n   会话 {item['id'][:8]}")
        actions.append(_action(f"{number}.{item['title']}", "chat", item=item))
    if offset:
        actions.append(_action("上一页", "project", backend=backend, items=items, offset=offset - PAGE_SIZE))
    if offset + PAGE_SIZE < len(items):
        actions.append(_action("下一页 ▶", "project", backend=backend, items=items, offset=offset + PAGE_SIZE))
    actions.extend([_action("返回项目", "app", backend=backend), _action("选择助手", "home")])
    return _card(home, owner, f"{name} · {_project_name(items[0])}",
                 _page_note(len(items), offset, "聊天") + "\n\n" + "\n".join(lines) + "\n选择要继续的原聊天。", actions)


def _pending_question(home):
    for filename in (Path(home) / "pending").glob("*.json"):
        if (Path(home) / "answers" / filename.name).exists():
            continue
        try:
            pending = json.loads(filename.read_text(encoding="utf-8-sig"))
            if pending.get("active") and float(pending.get("deadline", 0)) > time.time():
                return True
        except (OSError, ValueError, TypeError):
            continue
    return False


def receive(home, message, owner, triggers=TRIGGERS, load_catalog=None):
    """Return a menu card, plain feedback, or a rewritten numbered task event."""
    authenticate(message, owner)
    load_catalog = load_catalog or catalog
    content = normalize(message.get("content"))
    with sessions.database(home) as db:
        setup(db)
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM assistant_messages WHERE created<?", (time.time() - 86400,))
        identity = hashlib.sha256((owner + "\0" + str(message["id"])).encode()).hexdigest()
        if not db.execute("INSERT OR IGNORE INTO assistant_messages VALUES (?,?)", (identity, time.time())).rowcount:
            return {"feedback": "这条消息已处理，请勿重复发送"}
    if content in triggers:
        return _home(home, owner)
    if content in EXIT:
        _clear(home, owner)
        with sessions.database(home) as db:
            db.execute("DELETE FROM assistant_menus WHERE owner=?", (owner,))
        return {"feedback": "已退出当前对话。发送‘你好助手’重新选择；已提交的任务会继续运行。"}
    if content.upper().startswith("QQM"):
        match = re.fullmatch(r"QQM ([0-9A-F]{24}) ([1-9][0-9]?)", content, re.I)
        if not match:
            return {"feedback": "菜单命令无效，请发送‘你好助手’打开新菜单。"}
        index = int(match[2]) - 1
        with sessions.database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT actions FROM assistant_menus WHERE token=? AND owner=? AND expires>?",
                             (match[1].upper(), owner, time.time())).fetchone()
            actions = json.loads(row[0]) if row else []
            if index < len(actions):
                # Consume before any slow host lookup: only one click can choose this card.
                db.execute("DELETE FROM assistant_menus WHERE token=?", (match[1].upper(),))
        if index >= len(actions):
            return {"feedback": "菜单已过期或已切换，请发送‘你好助手’重新选择。"}
        action = actions[index]
        kind = action["kind"]
        if kind == "home":
            return _home(home, owner)
        if kind == "app":
            _clear(home, owner)
            backend = action["backend"]
            try:
                items = load_catalog(home, backend)
            except Exception:
                name = "Codex" if backend == "desktop" else "DS"
                return _card(home, owner, f"{name} 暂不可连接",
                             "请保持电脑和应用在线。Codex 重启后需在桌面完成一轮以刷新连接；DS 需启用宿主插件。",
                             [_action("重试", "app", backend=backend), _action("选择助手", "home")])
            if not items:
                return _card(home, owner, "暂无可用项目", "请先在电脑打开一个项目聊天。",
                             [_action("刷新", "app", backend=backend), _action("选择助手", "home")])
            return _projects(home, owner, backend, items)
        if kind in ("projects", "project"):
            function = _projects if kind == "projects" else _chats
            return function(home, owner, action["backend"], action["items"], action.get("offset", 0))
        if kind == "chat":
            item = action["item"]
            code = sessions.register(home, {"session_id": item["id"], "cwd": item["cwd"]}, backend=item["backend"])
            with sessions.database(home) as db:
                db.execute("INSERT INTO assistant_chats VALUES (?,?,?) ON CONFLICT(owner) DO UPDATE "
                           "SET code=excluded.code,expires=excluded.expires", (owner, code, time.time() + CHAT_TTL))
            name = "Codex" if item["backend"] == "desktop" else "DS"
            return _card(home, owner, f"已进入 {name} 对话", f"项目：{_project_name(item)}\n"
                         f"聊天：{item['title']}\n编号：{code}\n接下来直接发送文字即可布置任务。"
                         "\n1 小时无消息后需重新选择；发送‘退出对话’停止接收新指令。",
                         [_action("切换项目", "app", backend=item["backend"]), _action("选择助手", "home"),
                          _action("退出对话", "exit")], prefill=code)
        if kind == "exit":
            _clear(home, owner)
            return _home(home, owner)
        return {"feedback": "菜单操作无效，请重新打开菜单。"}
    if _pending_question(home) or re.match(r"^[0-9a-f]{8}(?:[\s:：]|$)", content, re.I):
        return {"feedback": "请使用最新问题卡片或‘问题编号 回答’回复；此消息没有作为新任务发送。"}
    with sessions.database(home) as db:
        selected = db.execute("SELECT code FROM assistant_chats WHERE owner=? AND expires>?",
                              (owner, time.time())).fetchone()
        if selected:
            db.execute("UPDATE assistant_chats SET expires=? WHERE owner=?", (time.time() + CHAT_TTL, owner))
    if not selected or not content:
        return _home(home, owner)
    return {"task": {**message, "content": selected["code"] + " " + content}}
