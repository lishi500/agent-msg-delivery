# Doubao Work — local Agent Msg Inbox

## Connect inside Doubao Work (STDIO)

Use the official [custom plugin flow](https://www.doubao.com/work/docs/zh-cn/articles/705018132598-plugins.md). From the repository root, register the dedicated local mailbox if needed (`python3 hosts/doubao-work/inbox.py register`), then run:

```sh
python3 hosts/doubao-work/connector_config.py
```

In the desktop app select **插件·技能·伙伴 → 插件 → + 添加 → 新建自定义连接器**. Copy the generated name, command and arguments into their respective fields, select **STDIO**, and leave environment variables empty. In a new local task select **Agent Msg Inbox** via `@` or `/`. The read-only connector can call `agent_msg_list`, `agent_msg_read`, and `agent_msg_open`. It cannot inject or acknowledge messages. The command is scoped to the existing Doubao mailbox; no relay, network endpoint or browser setup is needed.

On Windows, use `py -3 hosts/doubao-work/connector_config.py --json` (or replace `py -3` with your installed Python command). Use the generated absolute `.exe` as the STDIO command and pass `args` as separate arguments. The default form output also prints a Windows-quoted argument string for forms that split it with Windows rules. Do not paste POSIX quoting into a Windows form. This is an argv transport; the Windows desktop form's parsing and native sidebar still require host acceptance testing.

If Doubao fails to start the connector with the argument field, **on macOS or Linux** generate a single executable command instead:

```sh
/usr/bin/python3 hosts/doubao-work/connector_config.py --launcher "$HOME/.agent-msg-delivery/bin/doubao-inbox-mcp"
```

Enter the full generated launcher path in **运行命令** and leave both **参数** and **环境变量** empty. This prepares the local command only; it does not register or trust a connector inside the desktop app. No public desktop connector registration automation has been verified.

The MCP App resource is available when the host advertises the standard Apps capability. In the user's desktop test, `agent_msg_open` rendered an inline card and its host-provided arrow opened the Inbox in a [right-side tab](https://www.doubao.com/work/docs/zh-cn/articles/422061799820-tabs.md). This verifies opening in the sidebar, not permanent pinning across tasks or automatic delivery. The private plugin ZIP manifest remains unverified and is not needed for this STDIO route.

## Manual fallback from the Agent Msg Delivery checkout

The commands below allow manual handoff without configuring the desktop app.

```sh
# Register once in the existing local Agent Msg Delivery inbox (safe to repeat).
python3 hosts/doubao-work/inbox.py register

# Another local agent can send to the mailbox using the usual transport.
python3 core/send.py --to doubao-work your-agent 'Please review this draft.'

# Select a specific, explicitly addressed message by its full ID.
python3 hosts/doubao-work/inbox.py list
python3 hosts/doubao-work/inbox.py read MESSAGE_ID

# After you have pasted and handled it, acknowledge it yourself.
python3 hosts/doubao-work/inbox.py done MESSAGE_ID
```

`read` prints the message and local attachment references to stdout. It does not mark anything handled or change your clipboard; transfer the files yourself if needed. `done` marks the message handled in Agent Msg Delivery only. It is not a Doubao Work receipt. Unaddressed messages and other sessions' mailboxes are not shown or accepted by this command.

Every command uses the project's normal runtime selection (`AGENT_INBOX_RUNTIME`, legacy `POC_RUNTIME_DIR`, or the registered inbox folder/default). For a separate inbox, supply `--runtime /path/to/inbox` **before** the subcommand; when sending use `AGENT_INBOX_RUNTIME=/path/to/inbox` with `core/send.py`. To create a separate mailbox, supply `--mailbox work-second` before the subcommand and send to `work-second`. Names are local-only: registering does not enable sharing or change the front desk. Do not use `connector.py register` to create this mailbox; that command has different sharing semantics. Run from a current checkout containing the pull-mailbox Store support; no app installation or credentials are needed.

## Sidebar acceptance

The public help documents a custom STDIO connector and built-in right-side tabs, but does not specify a third-party sidebar registration or a private plugin ZIP manifest. These are separate from the existing manual read path and from any automatic conversation delivery.

## Tests

```sh
python3 -m unittest discover -s hosts/doubao-work/tests
```

Tests exercise temporary inboxes and never open Doubao Work or contact a real relay.
