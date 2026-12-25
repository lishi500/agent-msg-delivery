# Native Inbox notification support

The desired notification is a **user-only Pending count above the conversation composer**, with an action that opens the host's native Inbox side panel. A browser tab, chat message, tool result or operating-system notification is not the same feature.

## OpenCode Desktop 2.4.3

Implemented with the official `ComposerPill` registry. The plugin's shared snapshot updates both the side Panel and the pill every three seconds; the click runs `ctx.layout.open` for the routed session. No model message is sent. The user verified a new marker in the native side panel and the `3 pending` click opening the panel. See `hosts/opencode/README.md`.

## Doubao Work 2.38.21

The user verified an MCP Inbox card and the host-provided arrow opening it in the right side tab. The [official help](https://www.doubao.com/work/docs/llms.txt), [custom plugins](https://www.doubao.com/work/docs/zh-cn/articles/705018132598-plugins.md) and [tabs](https://www.doubao.com/work/docs/zh-cn/articles/422061799820-tabs.md) document no third-party composer bar registry, update lifecycle or programmatic focus API for that host arrow. No input-box notification has been implemented. A Skill or resumed CLI task would involve the model and is not a substitute for a human-only indicator.

## GitHub Copilot Desktop 1.5.0

The user verified native Inbox Canvas opening and message reading. The installed SDK includes Canvas lifecycle, elicitation dialogs, and user timeline logging, but those are distinct from a composer notification registry. Its `extension_context` attachment feature can appear as composer pills; those attachments are forwarded on the next `session.send`, so it must not be used to fake a purely human-facing Inbox badge. No independent clickable Pending notification above the composer has been implemented.

Unsupported here means **no suitable public contract was verified in these versions**, not that future releases cannot support it. Do not inject into another application's DOM or write private state to simulate a native feature. Pending counts inside our own Inbox surfaces remain separate from host-level notifications.
