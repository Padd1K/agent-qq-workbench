# Agent QQ Workbench

让 Agent 完成后发 QQ 提醒，在电脑或 QQ 回答问题和批准一次操作，并在一轮结束后用会话编号发新任务。支持 Codex 桌面/CLI 与 DeepSeek Harness。

## 使用体验

完成提醒包含 `S` 开头的会话编号，例如 `S0123ABCD`。向绑定的机器人回复：

```text
S0123ABCD 请继续实现导出功能，并验证结果
```

v2.1 默认使用桌面同步后端：本机接收程序确认身份后，通过已安装的 Codex 官方桌面 MCP 服务，把指令送入编号对应的原桌面聊天。桌面会显示 QQ 指令，Agent 在同一聊天继续工作；完成小结再通过 Stop 钩子回到 QQ，双方使用同一段历史。连接失败会明确提示，不自动创建分支。提问/审批仍使用独立的八位编号，完整内容同时出现在电脑确认窗口和 QQ，先提交的一方生效。

同一个机器人也可以同时服务 DeepSeek Harness：DSH 的会话编号走本机回环端点注入原会话，Codex 的编号继续走桌面后端，两边按编号自动分流、互不串台（见 [DeepSeek 接入](references/deepseek.md)）。

## 安装

需要 Python 3.10+（含 Tkinter）、保持运行且已登录的 Codex 桌面应用、应用随附的 codex-app-tools MCP 插件，以及独立配置好的本地 QQ 连接程序。Windows 为主要验证平台。无第三方 Python 依赖。

1. 克隆本仓库，将真实状态放在仓库之外的目录。
2. 将三个 `*.example.json` 复制到该目录，分别命名为 `config.json`、`provider.json`、`continuation.json`。填写本机 provider 模块绝对路径和现有接收人绑定，保持 `backend: desktop`，完成配置后将对应 `enabled` 设为 true。
3. 按 [provider 接口](references/provider.md) 接入现有机器人。实际 QQ API 调用代码不在本仓库。多个 Agent 复用同一状态目录、同一接收进程。
4. 运行 `python scripts/workbench.py --home STATE_DIRECTORY doctor`，确认配置存在。
5. 运行 `python scripts/workbench.py --home STATE_DIRECTORY render-hooks --output hooks.candidate.json` 生成候选。将其合并到现有 Codex 用户 Hooks，保留其它处理器，然后在 Hooks 设置审核信任。候选不会自动安装。Stop 可异步执行，其余同步等待，超时分别 20 / 660 秒，具体格式以当前宿主版本为准。
6. 在原桌面聊天完成一轮。Stop 钩子会保存本次桌面连接信息到本地 `desktop-runtime.json`，绑定会话编号并发到 QQ。每次重启桌面应用后，先在原聊天完成一轮以刷新连接，再使用 QQ 续接。该文件含本机连接信息，始终留在仓库外。

DeepSeek Harness 不安装 Codex 钩子：把 `integrations/deepseek` 放进 DSH profile 的 `node_modules/@local/dsh-qq-notify`，在 `cordis.patch.yml` 增加该插件条目并填好 `home` 与 `scripts`，重载插件即可。DSH 的钩子进程被限制在一次性沙箱里，写不了状态目录，所以完成提醒由宿主插件发送，续接则由插件发布的回环端点注入原会话。步骤与端点约定见 [integrations/deepseek](integrations/deepseek/README.md)。

独立调用示例：

```text
python scripts/workbench.py --home STATE_DIRECTORY ask --question "选择导出格式" --option PDF --option Word
python scripts/workbench.py --home STATE_DIRECTORY ask --approval --question "批准所展示的完整操作"
```

更多 Agent 接入见 [references/agents.md](references/agents.md)。

## 续接边界

桌面同步后端使用官方随附 MCP 服务的 `read_thread` 核对目标，再调用 `send_message_to_thread`。参数通过标准 MCP JSON-RPC 传递，按该插件要求提供当前聊天 metadata。后台不新启动模型 CLI，不接管原聊天的文件写入锁，也不复制聊天记录来冒充合并。桌面原有模型、工作区、工具和审批配置继续生效。

投递分为提交中、已提交和结果未知。超时不能证明未投递，程序会锁住该请求并提示在桌面核对，不自动重发。Stop 钩子在原聊天记录中找到对应 QQ 请求标识后关闭任务。旧版独立 CLI 后端只在明确选择非 desktop 后端时保留，它的分支会话不具备双端同步；新版默认不使用。

仅已绑定发送者可启动任务；消息 10 分钟内有效；会话编号有效期 7 天；重复消息不会重复启动；同会话只能有一个未完成的桥接任务。读取已知会话记录检测电脑端正在进行的轮次，当前轮尚未结束时提示稍后再发。

后端按会话分流：编号所属会话登记为 `backend=deepseek` 时走 DSH 插件端点，其余按 `continuation.json` 的 `backend`（默认 `desktop`）处理。DSH 未运行时插件不发布端点，桥会回复「DeepSeek 续接未完成」而不是静默排队；该轮结束时插件再把任务置为完成并回发新小结。DSH 的原生审批界面不接管，`ask` 的答案不构成授权。

完成提醒会尽量作为「被动回复」绑定到你刚发的那条 QQ 消息：QQ 官方机器人对主动消息有配额，主动发送可能返回消息 ID 却不到达。由 QQ 指令触发的回合因此稳定可达；从电脑端直接发起的回合若没有近期消息可绑定，可能收不到提醒，此时在 QQ 随便发一条消息即可重新拿到编号。

电脑需要开机、联网，Codex 桌面保持运行，且登录和额度可用。已有旧版分支不会被修改或删除；切换同步后应把编号重新指向原桌面聊天，并在原聊天补充旧分支摘要。完成小结取最终回复的前 1000 字符，截断会标明，并隐藏本地配置中的已知凭据。程序不会绕过额度或自动购买 API。崩溃遗留的未完成任务保持锁定以避免重放，需在电脑核对后处理本地数据库。

## 隐私和发布

仓库包含通用交互、队列、桌面 UI 和接口协议；实际 QQ API 程序、账号、密钥、绑定、聊天与任务日志留在本机。完整问题和续接结果会发送给本地绑定的 QQ 接收人。任务输出保存在状态目录的 jobs 内，按私人文件管理。

发布前运行 `python build_release.py --private-config /path/to/local/config.json`。打包器只收集明确允许的源码/说明/测试，扫描实际配置值、私人电脑路径、凭据模式和 QQ API 调用端点。Git 提交还应使用 noreply 邮箱并扫描全部历史对象。`.gitignore` 不能清除已经提交的秘密。

## 验证

```text
python -m unittest discover -s tests -v
python build_release.py
```

测试覆盖未知发送者、重放、忙碌、过期编号、并发排他、续接参数、shell 内容按原样传递、桌面/QQ 首答胜出，以及按会话选择 Codex/DeepSeek 后端与 DSH 端点未发布时的失败提示。真实 QQ 验证需要本地私有 provider。
