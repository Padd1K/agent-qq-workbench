"""Transport boundary. Actual QQ credentials and API implementation stay local."""
import importlib.util
import json
from pathlib import Path
import re
from _bridge_paths import DATA_DIR

class NotifyError(Exception):
    pass

def provider():
    settings = json.loads((DATA_DIR / "provider.json").read_text(encoding="utf-8-sig"))
    filename = Path(settings["module"]).expanduser().resolve()
    if not filename.is_file():
        raise NotifyError("Private provider is not installed")
    spec = importlib.util.spec_from_file_location("agent_qq_private_provider", filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def send(config, message, reply_to=""):
    # A passive reply (bound to the QQ message that started the round) is the
    # only reliable way to reach the owner: official bots throttle proactive
    # messages. Providers that do not support it still get the plain call.
    import inspect
    module = provider()
    if reply_to and "reply_to" in inspect.signature(module.send).parameters:
        return module.send(config, message, reply_to=reply_to)
    return module.send(config, message)

def ensure_bridge():
    return provider().ensure_bridge()


def send_card(config, message, buttons, reply_to=""):
    """Optional provider capability; callers retain the text fallback."""
    try:
        method = getattr(provider(), "send_card", None)
        if not method:
            return False
        import inspect
        if reply_to and "reply_to" in inspect.signature(method).parameters:
            return bool(method(config, message, buttons, reply_to=reply_to))
        return bool(method(config, message, buttons))
    except Exception:
        return False


def send_completion(config, message, reply_to=""):
    from reply_buttons import completion_buttons
    match = re.search(r"S[0-9A-F]{8}(?![0-9A-F])", str(message))
    buttons = completion_buttons(match[0]) if match else []
    if not send_card(config, message, buttons, reply_to=reply_to):
        send(config, message, reply_to=reply_to)

def record(message):
    # No prompts, account identifiers, or local filenames in diagnostics.
    pass

def event_kind(event):
    name = event.get("hook_event_name")
    if name == "Stop":
        return "complete"
    if name == "PermissionRequest":
        return "permission"
    tool = str(event.get("tool_name", ""))
    if name == "PreToolUse" and (re.search(r"(^|[.:/_])request_user_input(_async)?$", tool)
                                    or tool in ("AskUserQuestion", "ExitPlanMode")):
        return "question"
    return None
