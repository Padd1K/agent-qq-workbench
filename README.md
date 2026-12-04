# Agent QQ Workbench

**用 QQ 远程操作 Codex 和 DeepSeek Harness：回答问题、确认操作、接收总结、继续工作。**

如果这个项目对你有用，欢迎在 GitHub 点一个 [⭐ Star](https://github.com/Padd1K/agent-qq-workbench)，支持后续更新！

## 能做什么

- **支持 Codex 和 DeepSeek**：适用于 Codex 桌面/CLI 与 DeepSeek Harness。
- **在 QQ 回复与确认**：手机上查看问题，单题可点选项按钮，审批可点“同意本次 / 拒绝”；也保留文字回复和电脑端回答。
- **完成卡片 + 简短总结 + 下一步指令**：任务结束后由 QQ 机器人发送总结卡片，点“填写下一步任务”自动带上会话编号，补充指令即可继续原会话。
- **一个机器人服务两个 Agent**：同一台电脑的 Codex 和 DeepSeek 可以共用机器人，按会话编号区分。
- **发“你好助手”打开菜单**：点选 Codex / DS → 最近项目 → 原聊天，然后直接发任务；支持翻页、切换助手和“退出对话”。
- **电脑在线，手机就能继续工作**：配置完成后，保持电脑开机联网、Agent 和 QQ 接收程序运行，就不必守在电脑前。

> 审批范围：Codex 支持原生审批转发；DeepSeek 支持已接入本 skill 的问答与确认，原生审批暂不转发。

QQ 回复示例（编号以机器人消息为准）：

```text
你好助手
A1B2C3D4 选择 PDF
A1B2C3D4 同意
S0123ABCD 继续检查并修复刚才的问题
```

## 配置这个 skill

1. **准备环境**：Python 3.10+（含 Tkinter）、Node.js 22+、已登录的 Codex 或 DeepSeek Harness，以及你自己的 QQ 官方机器人。
2. **安装 skill**：下载本仓库，让 Agent 读取根目录的 [SKILL.md](SKILL.md)，按其中说明接入。
3. **配置机器人**：在仓库外创建共享状态目录，将三个 `*.example.json` 复制并改名为 `config.json`、`provider.json`、`continuation.json`，填写本机连接模块和接收人绑定，启用配置。连接模块按 [provider 接口](references/provider.md) 准备；同机两个 Agent 使用同一目录、同一接收进程。
4. **连接 Agent**：Codex 安装并信任 Hooks；DeepSeek 安装 [DSH 插件](integrations/deepseek/README.md)。具体步骤见 [详细配置](references/details.md)。
5. **验证**：在电脑上完成一轮任务，确认 QQ 收到小结与编号，再从 QQ 发送下一步指令。重启 Codex 后，先在桌面完成一轮以刷新连接。

菜单使用与接收程序升级见 [助手菜单](references/menu.md)。选中聊天后，普通文字会作为任务发送；1 小时无消息或发送“退出对话”后停止直接转发。菜单按钮有效期 10 分钟，新菜单会替换旧菜单。

**本仓库不包含实际 QQ API 调用程序、个人账号或密钥。** 真实配置、绑定和聊天记录保存在本机，Agent 工作仍受原有权限与账号额度约束。

QQ 官方机器人主动消息受平台配额限制；收不到电脑端完成提醒时，先给机器人发一条消息，再使用收到的会话编号继续。

[详细配置与原理](references/details.md) · [DeepSeek 接入](references/deepseek.md) · [其他 Agent 接入](references/agents.md)
