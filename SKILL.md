---
name: agent-qq-workbench
description: Connect coding agents to a locally configured QQ bridge for completion messages, parallel desktop and QQ questions, and synchronized numbered continuation for Codex desktop chats and DeepSeek Harness sessions. Use when installing this project or integrating another agent with its CLI.
---

Use `scripts/workbench.py --help` as the executable interface. Obtain the absolute shared state directory from the existing installation, then run `--home PATH doctor`. Keep it outside this repository.

For QQ assistant/project/chat navigation and direct task messages, follow [assistant menu](references/menu.md). Keep eight-hex-digit question replies on their existing route; forward all other authenticated owner events to `receive`. An empty `feedback` means the card was already sent. A selected chat expires after one idle hour; menu selection itself never starts a task.

For installation, follow README.md. The private QQ provider must already exist or be supplied separately by the owner; the repository deliberately ships no QQ transport implementation. See [provider protocol](references/provider.md). Preserve existing credentials and recipient binding.

For questions, call `ask` and use a `status: answered` result to continue the current task. On `native_fallback`, use the agent's native question interface. An approval answer authorizes only the displayed action and does not replace host permission checks.

Providers may implement `send_card` for clickable question/approval buttons; see the provider protocol. A click sends the existing request-bound reply, so owner, expiry and first-answer checks still apply. Text and desktop answers remain available; multiple questions require a composed answer.

Codex Stop events produce a stable session number and final-response summary. With `backend: desktop`, authenticated QQ commands go through the installed official Desktop MCP `send_message_to_thread` tool into the original chat, using runtime connection metadata refreshed by Stop. Desktop and QQ then share one history and native tool/approval settings. Verify a real backend message appears in that original desktop chat. Connection errors and unknown delivery outcomes must remain visible; do not switch to a CLI fork when synchronization was requested. Keep prior branches intact and read their relevant history into the original chat when migrating.

DeepSeek Harness uses a host plugin instead of Codex hooks, because DSH runs hook commands inside a throwaway sandbox that cannot write the state directory: install [integrations/deepseek](integrations/deepseek/README.md), keep `continuation.json` enabled, and let the per-session backend route DSH codes to the loopback endpoint. Verify one real DSH turn delivers a numbered notice in QQ and that a QQ instruction appears in the same chat.

For DeepSeek Harness and other agents, read [agent integration](references/agents.md). Sharing one state directory uses one robot receiver; a different machine requires a shared server or a separate robot.

Before distributing, run `python build_release.py --private-config ABSOLUTE_LOCAL_CONFIG`. This checks the allowlist against actual configured identifiers and secrets without displaying them. Only the generated archive and checked repository files are shareable; runtime state and private provider stay local.
