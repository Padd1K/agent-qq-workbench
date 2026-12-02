---
name: agent-qq-workbench
description: Connect coding agents to a locally configured QQ bridge for completion messages, parallel desktop and QQ questions, and numbered Codex session continuation. Use when installing this project or integrating another agent with its CLI.
---

Use `scripts/workbench.py --help` as the executable interface. Obtain the absolute shared state directory from the existing installation, then run `--home PATH doctor`. Keep it outside this repository.

For installation, follow README.md. The private QQ provider must already exist or be supplied separately by the owner; the repository deliberately ships no QQ transport implementation. See [provider protocol](references/provider.md). Preserve existing credentials and recipient binding.

For questions, call `ask` and use a `status: answered` result to continue the current task. On `native_fallback`, use the agent's native question interface. An approval answer authorizes only the displayed action and does not replace host permission checks.

Codex Stop events produce a stable session number and final-response summary. Authenticated QQ commands enqueue a new turn through `codex exec resume`. A startup writer conflict falls back once to `codex exec fork`, preserving context in a separate QQ branch while retaining the number. Later QQ turns use that branch; the original desktop chat stays independent. Sandboxing and hook trust remain enforced. Verify the desktop-owned source scenario as well as ordinary CLI resume before reporting continuation tested.

For DeepSeek Harness and other agents, read [agent integration](references/agents.md). Sharing one state directory uses one robot receiver; a different machine requires a shared server or a separate robot.

Before distributing, run `python build_release.py --private-config ABSOLUTE_LOCAL_CONFIG`. This checks the allowlist against actual configured identifiers and secrets without displaying them. Only the generated archive and checked repository files are shareable; runtime state and private provider stay local.
