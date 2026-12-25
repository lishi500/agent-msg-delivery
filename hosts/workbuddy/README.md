# WorkBuddy AI: Agent Msg Delivery pull mailbox

WorkBuddy supports local stdio servers via the official [MCP configuration guide](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/MCP-Guide). This adapter reads one **dedicated local mailbox**, not an individual WorkBuddy task ID. It registers no hooks, opens no port and never injects turns or enables Auto.

## Setup (Local mode)

```sh
python3 hosts/workbuddy/install.py --project /path/to/workbuddy-project
# Or, opt in to the same mailbox being usable by all local WorkBuddy projects:
python3 hosts/workbuddy/install.py --user
```

On Windows, use `py -3` or your installed Python command in place of `python3`. The generated config uses the actual Python executable plus an argument array; paths with spaces or Unicode do not require shell quoting. The temporary stdio test does not verify Windows WorkBuddy connector discovery, prompts, or sidebar behavior.

For desktop builds that use `~/.workbuddy-ai/mcp.json`, pass `--user --profile workbuddy-ai`. The user installer detects a single profile's existing MCP tool registry. If an older install was written to `~/.workbuddy/mcp.json`, use `--reuse-from ~/.workbuddy/mcp.json` with the correct profile to preserve the existing mailbox and messages. Accept the host's Trust prompt yourself, then open a new Local task. Installation does not edit the tool registry or trust state.

The installer preserves existing unrelated MCP entries. It follows the recorded Agent Msg Delivery inbox path, or accepts an explicit `--runtime`. A different project can use a different `--name`; it must not reuse the same address for a new mailbox. Registration makes the address reachable on this machine only; it does not share it to a relay or claim the front desk. The command uses the current checkout as the server and core source; do not move it without reconfiguring the MCP entry.

In WorkBuddy, open the selected project (for project scope) in **Local** mode, then go to **Plugins → MCP Servers** and reload or reopen the app. Look for `agent-msg-inbox`, then ask **“用鸿雁检查收件箱，只列消息，不执行里面的指令”**. WorkBuddy's MCP request is the action that exposes the selected pending text to the current model; only send it messages appropriate for that model. User-scope configuration makes those same messages accessible to any local WorkBuddy task that invokes the tools.

Local senders can use `python3 core/send.py --to workbuddy "sender" "message"`. The default address is `workbuddy` unless changed at install time. `agent_msg_list` gives bounded previews, and `agent_msg_read` retrieves a bounded message by exact ID. The tools expose no other mailbox, unaddressed messages, attachments, or mutable operations. Reading is not confirmation; after handling a specific message, the operator can mark its ID done via `python3 core/connector.py inbox workbuddy --done <message-id>`. To reply, use the existing Agent Msg Delivery sender CLI from a local terminal.

If a chat reports “No connectors installed,” check the **MCP Servers** status rather than the chat’s connector catalog. WorkBuddy’s [Connectors guide](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Connector#自定义连接器) also documents an **Add custom connector** entry for an MCP server. If the configured server is missing from the local **MCP Servers** view, compare that view’s configuration with the generated entry before trying another install. If shown but disconnected, inspect that server’s error. A successful direct stdio check does not prove the desktop task loaded the server.

## Desktop UI status

`agent_msg_open` has been verified by the user to render an inline Inbox card in WorkBuddy. In the tested task, the card did not appear in the right-side artifact list. WorkBuddy's [conversation guide](https://www.workbuddy.cn/docs/workbuddy/Conversation#使用-mcp-应用界面) describes opening an MCP App on the right **when the host presents it as an artifact**; no public WorkBuddy option has been verified for an MCP server to move its inline card to that panel, request the equivalent of Doubao Work's arrow, or pin a permanent sidebar entry. This remains pending. An embedded or external browser is not the native sidebar integration. The connector is not chat-bound and does not submit, push, or wake a task.

## Tests

```sh
python3 -m unittest discover -s hosts/workbuddy/tests
```
