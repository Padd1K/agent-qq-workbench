# 接入其他 Agent

任意 Agent 可以调用 `workbench.py --home STATE_DIRECTORY ask --question 问题 --option 选项`，读取 JSON 的 `status`、`answer`、`source`。`native_fallback` 表示必须在原界面重新询问，不能视为默认同意。`--approval` 仅表达用户对所展示内容的确认，主程序仍必须遵循宿主审批。

多个 Agent 共享一个机器人的状态目录和接收进程，各请求独立编号。发送模块在本机配置一次即可复用。

DeepSeek Harness 可用上述 CLI 同步提问。其 Codex 兼容钩子只传递部分工具参数，不能宣称原生审批已完整适配；应使用完整问题调用 CLI，完成通知通过已支持的 Stop 接口。DeepSeek 自动续接需要宿主自己的正式恢复接口，当前双端同一聊天后端只适配 Codex 桌面应用。

Codex 生命周期通过 `hook` 子命令接收原始 UTF-8 JSON。Stop 注册本地会话并发送编号；PermissionRequest 和匹配的 PreToolUse 显示并等待桌面/QQ首个答案。合并配置时保留已有其它处理器，使用宿主 Hooks 页面审核信任变更。
