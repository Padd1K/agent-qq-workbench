# Agent QQ Workbench

让 Agent 完成后发 QQ 提醒，在电脑或 QQ 回答问题和批准一次操作，并在一轮结束后用会话编号发新任务。

## 使用体验

完成提醒包含 `S` 开头的会话编号，例如 `S0123ABCD`。向绑定的机器人回复：

```text
S0123ABCD 请继续实现导出功能，并验证结果
```

本机接收程序确认身份后优先恢复 Codex 会话；若桌面仍持有原聊天写入锁，则保留上下文创建 QQ 分支，编号不变，下一条 QQ 指令继续该分支。分支与原桌面聊天独立。结果小结和下一轮回复格式再发到 QQ。桌面完成的轮次也会发送最终回复小结。提问/审批使用独立的八位编号，完整内容同时出现在电脑确认窗口和 QQ，先提交的一方生效。

## 安装

需要 Python 3.10+（含 Tkinter）、已登录的 Codex CLI，以及独立配置好的本地 QQ 连接程序。Windows 为主要验证平台。无第三方 Python 依赖。

1. 克隆本仓库，将真实状态放在仓库之外的目录。
2. 将三个 `*.example.json` 复制到该目录，分别命名为 `config.json`、`provider.json`、`continuation.json`。填写本机 provider 模块绝对路径、现有接收人绑定和 Codex 可执行文件路径，完成配置后将对应 `enabled` 设为 true。
3. 按 [provider 接口](references/provider.md) 接入现有机器人。实际 QQ API 调用代码不在本仓库。多个 Agent 复用同一状态目录、同一接收进程。
4. 运行 `python scripts/workbench.py --home STATE_DIRECTORY doctor`，确认配置存在。
5. 运行 `python scripts/workbench.py --home STATE_DIRECTORY render-hooks --output hooks.candidate.json` 生成候选。将其合并到现有 Codex 用户 Hooks，保留其它处理器，然后在 Hooks 设置审核信任。候选不会自动安装。Stop 可异步执行，其余同步等待，超时分别 20 / 660 秒，具体格式以当前宿主版本为准。

独立调用示例：

```text
python scripts/workbench.py --home STATE_DIRECTORY ask --question "选择导出格式" --option PDF --option Word
python scripts/workbench.py --home STATE_DIRECTORY ask --approval --question "批准所展示的完整操作"
```

更多 Agent 接入见 [references/agents.md](references/agents.md)。

## 续接边界

新指令作为 UTF-8 stdin 传给 `codex exec resume UUID -`，绝不拼成 shell 命令。仅当启动阶段明确遇到 `already has an active writer` 且未出现任务开始或执行事件时，改用官方 `codex exec fork UUID -` 创建带上下文的分支，后续编号指向该分支。任务已经开始后的失败不会自动重试，避免重复执行。后端明确使用 workspace-write 沙箱和 on-request 审批，保留宿主钩子信任。问题和单次批准均仍通过正常审批流程。

仅已绑定发送者可启动任务；消息 10 分钟内有效；会话编号有效期 7 天；重复消息不会重复启动；同会话只能有一个桥接任务。读取已知会话记录检测电脑端正在进行的轮次。为避免竞争，QQ 开始续接后请等完成再从电脑手动运行同一会话。多个独立进程同时从桌面点击开始的竞争仍取决于宿主会话锁。

续接在本机 CLI 后台运行，电脑需要开机、联网，且 Codex 登录和额度可用。桌面原聊天不会显示独立 QQ 分支的新轮次，需要打开对应分支查看；不能声称所有消息都回写到原聊天。完成小结取最终回复的前 1000 字符，截断会标明，并隐藏本地配置中的已知凭据。程序不会绕过额度或自动购买 API。崩溃遗留的运行中任务保持锁定以避免重放，需在电脑确认进程已退出后处理本地数据库。

## 隐私和发布

仓库包含通用交互、队列、桌面 UI 和接口协议；实际 QQ API 程序、账号、密钥、绑定、聊天与任务日志留在本机。完整问题和续接结果会发送给本地绑定的 QQ 接收人。任务输出保存在状态目录的 jobs 内，按私人文件管理。

发布前运行 `python build_release.py --private-config /path/to/local/config.json`。打包器只收集明确允许的源码/说明/测试，扫描实际配置值、私人电脑路径、凭据模式和 QQ API 调用端点。Git 提交还应使用 noreply 邮箱并扫描全部历史对象。`.gitignore` 不能清除已经提交的秘密。

## 验证

```text
python -m unittest discover -s tests -v
python build_release.py
```

测试覆盖未知发送者、重放、忙碌、过期编号、并发排他、续接参数、shell 内容按原样传递，以及桌面/QQ首答胜出。真实 QQ 验证需要本地私有 provider。
