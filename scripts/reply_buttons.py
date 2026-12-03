"""Transport-neutral buttons that send ordinary, request-bound answers."""
import re

def completion_buttons(code):
    if not re.fullmatch(r"S[0-9A-F]{8}", str(code)):
        return []
    return [{"label": "填写下一步任务", "text": code + " ", "submit": False}]

def reply_buttons(request):
    identity = str(request.get("id", ""))
    if not re.fullmatch(r"[A-F0-9]{8}", identity):
        raise ValueError("Invalid request id")
    def button(label, answer, submit=True):
        return {"label": label[:10], "text": identity + " " + answer, "submit": submit}
    if request.get("kind") == "permission":
        return [button("1 同意本次", "同意"), button("2 拒绝", "拒绝"), button("3 回到电脑", "桌面")]
    if request.get("kind") != "question":
        return []
    questions = request.get("display", {}).get("questions") or []
    buttons = []
    if len(questions) == 1:
        for index, option in enumerate(questions[0].get("options") or [], 1):
            if index > 6:
                break
            label = option if isinstance(option, str) else str(option.get("label", ""))
            buttons.append(button(f"{index} {label}", str(index)))
    buttons.append(button("填写回答", "", submit=False))
    buttons.append(button("回到电脑", "桌面"))
    return buttons
