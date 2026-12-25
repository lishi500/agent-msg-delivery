# Local routing teams: Store and Connector contract

Routing teams are **local metadata and an explicit dispatch allowlist**, not relay Spaces. Joining/sharing in a relay never grants access to these commands. Neither team metadata nor grants are published by the existing relay connector. Existing session summaries may still be published by existing relay sharing; keep summaries generic if that session is also shared. Do not send private or organization-controlled traffic through an unapproved relay.

## UI/admin interface

All of these Connector commands emit JSON:

- `team-set <slug> --background <text> --goal <text>`: create/update team metadata, preserving grants. Each field max 600 chars. The slug uses the existing session-name validation (2–32 lowercase letters, digits or hyphens). Existing teams can only be changed by the owner or a delegated admin.
- `team-list`: list local teams with their scoped sessions. Local administration only.
- `team-session <slug> allow|revoke <exact-session-id>`: owner/admin grants/revokes an exact immutable ID. Returns the updated directory. No grant by default. Existing general Inbox session view may be used for the local owner's picker; do not expose it to bot users.
- `team-admin <slug> grant|revoke <principal>`: only the owner can delegate or revoke a Team admin. `team-permissions <slug>` reports `{role,canEdit,canManageAdmins}` for the local operator.
- Existing `describe <session> <summary>` is a local management command. For a host's self-update action use `Store.set_session_summary(authenticated_session_id, summary)`: derive the current session ID from the host context, not from the agent's input. The action only changes its one-line summary (140 characters) and `summaryUpdatedAt` (Unix seconds, nullable on legacy records), never Team roles, grants, or relay visibility. Users can edit in the host or ask the current agent to refresh it when responsibilities change; no automatic per-turn refresh is installed.

The Store's Team management methods require an explicit trusted `actor`. The creator becomes owner; metadata and session grants require owner/admin; admin grants require owner. Old local records without an owner remain owned by the local operator (`local-owner`) and retain their existing session grants. The local CLI always acts as that operator and has no `--actor` override. A hosted adapter must authenticate the caller, authorize Team creation separately, and pass a stable principal from that authentication (never from JSON body, prompt, display name or user-controlled headers). The raw Store/CLI cannot distinguish processes running as the same OS user; do not expose them, arbitrary shell, or direct Store writes to bots. Role checks are enforced again on every Store write, not just in the UI.

Directory shape:

```json
{
  "team": {"id":"demo-team","background":"...","goal":"...","updatedAt":0},
  "sessions":[{"threadId":"immutable-id","name":"reviewer","host":"dsh","summary":"Review a sample project","summaryUpdatedAt":0,"state":"online"}]
}
```

`state` is `online` or `away`, not an execution/readiness promise. Blank/stale summaries should be shown, not used to guess a destination. Legacy sessions acquire no grants.

## Bot-side adapter interface

- `routing-directory <slug>` returns only that team's allowed registered IDs and scoped fields above.
- `route-message <slug> <exact-session-id> --sender <verified label> --message-id <12–32 lowercase hex>` takes a UTF-8 body on stdin (max 12000 chars); returns `{id,to,toName,status,duplicate}`. It checks team membership and exact ID under the Inbox write lock, never falls back to alias or front desk. Repeat the same ID only for the same message and target.
- `request-summary <slug> <exact-session-id> --message-id <hex>` queues a fixed refresh prompt, not arbitrary text. Its receipt means queued; read the directory again to see whether `summaryUpdatedAt` changed. It does not open a new session by itself. Respect the destination's existing Manual/Auto behavior.

These are **local in-process/CLI primitives, not auth endpoints**. The bridge is trusted to bind its authenticated owner and Bot to a single configured team, derive the sender from authenticated platform event metadata, and restrict calls; never expose the generic CLI, `team-*` admin operations or arbitrary team selection to a remote model or chat user. Protect OS-level access to the store. Do not expose private chat history, attachments or session data outside the allowed metadata. A queued receipt does not mean delivered or executed. Reject ambiguous decisions before calling `route-message`.

Existing DSH/Codex UI is unchanged. The Store methods share the same on-disk schema and locks as existing Inbox integrations. This does not install the core into an active profile or connect a model-based router by itself.
