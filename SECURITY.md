# Security policy

## Private reports

Use the repository's **Security → Report a vulnerability** flow if private vulnerability reporting is enabled. If it is not available, ask a maintainer in a public issue for a private contact channel **without posting vulnerability details or credentials**. Include the affected version or commit, supported host and OS, expected and observed behavior, and a sanitized description. Do not include real messages, tokens, account identifiers, or full debug logs. Do not test against another person's relay or machine without their authorization.

## Trust boundaries

- The Inbox store and local operator CLI trust the current OS account. The Store is not a remotely authenticated administration API. Message text is kept there unencrypted: received messages in the Store, and messages sent to other machines in `~/.agent-msg-delivery/sent.jsonl` (delete that file at any time). Do not expose the connector CLI, raw state files, plugin endpoints, or arbitrary shell to bots or the public Internet.
- Configure a relay only for authorized participants. HTTPS protects transport; relay operators can read stored messages and attachments. Do not send data to relays outside your trust boundary. Invite codes, device credentials, one-time browser admin links, and Web session tokens are secrets.
- Native handoff requires a trusted current conversation or desktop binding. If a host cannot provide that, do not substitute an unrestricted local endpoint. Auto is opt-in; ambiguous handoffs are not retried automatically.
- Review an installer before running it, particularly one that requires root. Use the documented platform limitations and a new, isolated profile when evaluating installation or upgrades.
