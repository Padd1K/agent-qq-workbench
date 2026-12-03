# 本地连接程序接口

仓库不包含 QQ API 调用程序。把已配置的机器人连接程序保存在仓库外，`provider.json` 中填写其绝对模块路径。该文件和真实配置只存在于 `--home` 数据目录。

Python 模块提供：

```python
def send(config: dict, message: str):
    """向本地配置绑定的唯一接收人发送文本；失败抛出异常。"""

def ensure_bridge() -> bool:
    """确保共享接收程序在线；每个机器人只运行一个接收程序。"""
```

可选实现 `send_card(config, message, buttons) -> bool`，用于问题和单次审批的按钮卡片。每个按钮包含 `label`（最多 10 字符）、`text`（携带请求编号的原始回复）、`submit`（true 为点击即发送，false 为预填后手动填写）。发送成功返回 true；未实现、不可用或发送失败时，桥接程序回退文字消息。

完成提醒也使用此接口，可选参数 `reply_to` 保留原 QQ 消息的被动回复关系。“填写下一步任务”只预填会话编号，不自动启动新任务。正文应保留 Agent、项目、完整的小结片段及会话编号；无按钮时也可以发送单纯的 Markdown 卡片。

QQ 官方单聊可使用 Markdown 正文和指令按钮实现。按钮点击后按原样发送 `text`，继续通过已有接收程序的身份、有效期和一次性答案校验。只有完整内容发送完成后才允许远程确认；长内容转电脑处理。多道问题使用“填写回答”，不把一个选项误认为所有题的答案。

接口依据：[QQ 官方单聊消息及键盘协议](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_messages.post.html)。具体 QQ API 调用实现仍留在本机，不随仓库分发。

接收程序先校验平台签名或已验证的网关连接，再核对绑定的发送者。八位提问编号仍走原回答路径；其余消息（菜单、按钮、会话指令和普通文字）将原始可信事件 JSON 写入以下命令的标准输入：

```text
python scripts/workbench.py --home STATE_DIRECTORY receive
```

事件字段为 `id`（平台消息唯一 ID）、`timestamp`（ISO 8601，带时区）、`content` 和 `author.user_openid`。命令会再次校验发送人、时间、会话状态与消息去重。读取 stdout 的 `feedback`，非空时用平台被动回复接口确认；空字符串表示卡片已发出。菜单要求 `send_card` 支持可选 `reply_to`，无卡片能力则返回文字菜单。参见 [助手菜单](menu.md)。不要把 access token 放入参数或事件。

现有提问接收程序按 `pending/ID.json` 验证存活 PID、有效期、完整消息已发送标记和允许的答案类型。以 `os.link` / `fs.linkSync` 排他发布 `answers/ID.json`：

```json
{"request_id":"A1B2C3D4","mode":"answer","text":"用户回答","source":"qq","owner_openid":"BOUND_OWNER","received_at":0}
```

问题允许 `answer`、`desktop`；审批只允许明确的 `allow`、`deny`、`desktop`，模糊文本不能产生批准。写完临时文件后排他链接到目标文件，已有答案不得覆盖。桌面窗口使用同一协议，先提交的一边胜出。

`config.json` 由本地连接程序维护，至少包含 `enabled` 和 `official_bot.recipient_openid`。发送所需的其它字段仅由本地模块消费。

公开项目可用 `tests/mock_provider.py` 跑离线验证。它仅记录消息，不连接 QQ。
