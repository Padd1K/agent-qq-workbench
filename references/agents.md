# 接入其他 Agent

任意 Agent 可以调用 `workbench.py --home STATE_DIRECTORY ask --question 问题 --option 选项`，读取 JSON 的 `status`、`answer`、`source`。`native_fallback` 表示必须在原界面重新询问，不能视为默认同意。`--approval` 仅表达用户对所展示内容的确认，主程序仍必须遵循宿主审批。

多个 Agent 共享一个机器人的状态目录和接收进程，各请求独立编号。发送模块在本机配置一次即可复用。

DeepSeek Harness 可用同一套 CLI 提问，并已支持编号续接：完成提醒由宿主插件在 `agent/turn-stopping` 时发送，QQ 指令通过插件发布的回环端点注入原会话，编号与电脑端共用同一段历史（详见 [DeepSeek 接入](deepseek.md)）。DSH 的钩子进程运行在一次性低完整性沙箱里，写不了状态目录，因此不能依赖 Codex 兼容钩子直接发消息；其原生审批界面也未接管，`ask` 的答案不能替代宿主审批。

Codex 生命周期通过 `hook` 子命令接收原始 UTF-8 JSON。Stop 注册本地会话并发送编号；PermissionRequest 和匹配的 PreToolUse 显示并等待桌面/QQ首个答案。合并配置时保留已有其它处理器，使用宿主 Hooks 页面审核信任变更。
