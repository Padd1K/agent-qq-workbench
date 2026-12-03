# DeepSeek Harness 接入

DSH 与 Codex 共用同一个状态目录、同一个机器人和接收进程，靠会话编号里的后端标记分流：Codex 编号走桌面/CLI 后端，DSH 编号走本机回环端点，再注入原会话。

## 与 Codex 的差别

| | Codex | DeepSeek Harness |
| --- | --- | --- |
| 完成提醒 | Stop 钩子（可异步） | 宿主进程内的 `agent/turn-stopping` 监听 |
| 钩子能否直接发消息 | 能 | 不能：DSH 的钩子进程在一次性低完整性沙箱里，写不了状态目录（`attempt to write a readonly database`） |
| 续接入口 | `codex exec ... resume <thread>` 或桌面 MCP | 插件发布的 `POST /prompt`，由宿主会话控制器注入 |
| 编号存储 | `sessions.backend` 为空 | `sessions.backend = 'deepseek'` |

## 需要的东西

- DeepSeek Harness 0.2.x 桌面版（本机验证 0.2.2-rc.1）。
- 本仓库 `scripts/` 的绝对路径，以及可用的 Python 解释器。
- 已配置好的共享状态目录（`config.json`、`provider.json`、`continuation.json`）。
- 插件源码与安装步骤见 [integrations/deepseek](../integrations/deepseek/README.md)。

## 数据流

1. Stop：插件在 `agent/turn-stopping` 时启动 `adapter.py`，由它发送「一轮已结束 + 任务小结 + 会话编号」，并把该编号下运行中的任务置为完成。
2. QQ 指令：接收进程 `workbench.py receive` 校验发送者与编号后入队；`run` 依据会话行的 `backend` 选择 `deepseek_continuation.py`。
3. 注入：`deepseek_continuation.py` 读取 `<home>/deepseek-endpoint.json` 的端口与令牌，向 `127.0.0.1` 的 `POST /prompt` 投递；插件用 `sessionController.prompt(request, AbortSignal)` 以 followup 方式排队，原会话在下一轮执行该指令。
4. 回到 QQ：该轮结束时又走第 1 步，编号保持不变，7 天有效。

## 卡片（v2.3.0）

- 完成提醒：`notify_qq.send_completion` 发 Markdown 卡片，标题为「一轮已结束」，正文含 Agent、项目、任务小结与会话编号；底部按钮「填写下一步任务」只把编号预填到输入框（`enter=false`），不会自动开新任务。
- 提问与审批：`reply_buttons` 生成按钮；审批是「1 同意本次 / 2 拒绝 / 3 回到电脑」，单题选择最多 6 个选项，点击即提交。
- 按钮点击等价于一条以「请求编号/会话编号 + 答案」开头的普通 QQ 消息，仍由接收进程校验发送者、有效期与首个答案；卡片发送失败时自动回退纯文字。
- 指令按钮会在正文前插入 `@bot`，接收进程会先剥掉该前缀再匹配编号。
- 普通确认只授权卡片上显示的那一次操作，不代替 DSH 宿主的原生权限审批。

## 端点约定

- 只监听回环地址；端口由系统分配（可用 `injectPort` 固定），记录在 `<home>/deepseek-endpoint.json`。
- 每个请求都要带 `x-qq-bridge` 令牌；`GET /health` 返回存活与会话数，`GET /sessions` 返回可续接的会话编号与目录。
- `POST /prompt` 接受 `{"sessionId": "<uuid>", "text": "..."}`，`session-` 前缀可有可无；拒绝非法编号与空指令。

## 验证

```text
python scripts/workbench.py --home STATE doctor
python scripts/workbench.py --home STATE ask --question "测试" --option 甲 --option 乙
```

真实链路：在 DSH 完成一轮，QQ 应收到带编号的完成提醒；向机器人发送 `编号 新任务`，原会话出现该指令并在结束后回发新小结。端点未发布时（DSH 未运行），桥会明确回「DeepSeek 续接未完成」，不会静默排队。

## 边界

- 不接管 DSH 原生审批；`ask` 只是双端问答，答案不构成授权。
- 插件放在 `node_modules/@local/` 下，profile 的插件安装/清理可能移除它，按 README 重建即可。
- 重新安装技能会覆盖 `scripts/workbench.py` 与 `scripts/sessions.py`，需要重新应用后端分派补丁。
