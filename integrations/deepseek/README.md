# DeepSeek Harness integration

Completion notices and numbered QQ continuation for DeepSeek Harness (DSH) 0.2.x,
sharing the state directory, robot and receiver with the Codex setup.

## Why a host plugin instead of a hook

The documented Codex-compatible path is `@deepseek-ai/dsh-hooks-codex` with
`hooks.deepseek.json`. That plugin loads and its Stop hook fires, but DSH executes
hook commands inside a throwaway low-integrity sandbox:

    PROBE {"workspace":"PermissionError","desktop":"PermissionError",
           "temp":"OK","wintemp":"PermissionError","dshhome":"PermissionError"}

The bridge then fails with `sqlite3.OperationalError: attempt to write a readonly
database` and, being a hook, exits 0 silently. Permission presets do not change
this; the sandbox is applied to hooks unconditionally. The plugin below therefore
does the Stop notification from the host process, which has normal user rights,
and publishes a loopback endpoint so QQ instructions can re-enter a live session.

## Files

- `index.js` — DSH host plugin: `agent/turn-stopping` notification plus the
  loopback endpoint (`POST /prompt`, `GET /health`, `GET /sessions`).
- `adapter.py` — spawned per finished turn; sends the notice, registers the
  session number, releases the queued job.
- `cordis.patch.example.yml` — profile patch entry.

## Install

1. Copy this folder somewhere stable, for example
   `~/.dsh/profiles/<profile>/node_modules/@local/dsh-qq-notify`, and drop the
   plugin name from the example patch or keep the folder name identical.
2. Add the entry from `cordis.patch.example.yml` to the profile's
   `cordis.patch.yml`, filling `home` (shared state directory) and `scripts`
   (absolute path to this repository's `scripts` folder).
3. Keep `continuation.json` with `"enabled": true`; the DeepSeek backend is chosen
   per session row, so `"backend": "desktop"` stays valid for Codex codes.
4. Reload the plugin (toggle it in the plugin manager) or restart the app.

## Continuation protocol

1. QQ message `SXXXXXXXX <instruction>` reaches the receiver.
2. `workbench.py receive` validates sender, timestamp and the code, then queues a job.
3. `workbench.py run` reads `sessions.backend`; for `deepseek` it calls
   `scripts/deepseek_continuation.py`, which posts the instruction to the endpoint
   recorded in `<home>/deepseek-endpoint.json`.
4. The plugin admits it through the session controller (followup), so the turn runs
   in the same chat with the same history.
5. When that turn stops, the adapter sends the summary plus the same session number
   and marks the job done.

The endpoint binds `127.0.0.1` only and requires the `x-qq-bridge` token from that
file; the port is chosen by the OS when `injectPort` is omitted.

## Cards

When the provider implements `send_card`, the completion notice goes out as a
Markdown card and the owner's actions are buttons:

- approval: `1 同意本次` / `2 拒绝` / `3 回到电脑`, each submitting the
  request-bound reply;
- single question: one button per option (`1`…`6`), plus `填写回答` and
  `回到电脑`;
- completion: `填写下一步任务`, which only pre-fills the session code
  (`enter=false`) so the owner adds the instruction before sending.

A click is an ordinary QQ message starting with the request/session code, so the
receiver still checks sender, expiry and first-answer-wins. If the card cannot be
sent the bridge falls back to text. Command buttons insert an `@bot` mention, so
the receiver strips that prefix before matching. A card acknowledgement does not
replace DSH's native permission prompt.

## Limits

- Questions (`ask`) work through the documented CLI; DSH's native approval UI is
  not bridged, so an answer never replaces host permission checks.
- If DSH is not running, the endpoint file is stale and the bridge answers
  "DeepSeek 续接未完成" instead of queueing silently.
- A reinstall of the skill overwrites `scripts/workbench.py` and
  `scripts/sessions.py`; re-apply the backend patch or copy them again.
- The completion summary is the last `assistant/message` event of the turn. In
  DSH 0.2.2 `session.eventsSnapshot` is array-like but not a function, so the
  plugin reads it directly and falls back to `agent.frozenMessages`; calling it
  used to throw and silently sent the empty-summary fallback text.
