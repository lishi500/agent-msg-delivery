# Updating Agent Msg Delivery

## For users: one command, per-host results

Get the new code into a checkout you trust, then run from its root (Python 3.9+):

```sh
python3 update.py                              # preview; no plugin files are changed
python3 update.py --apply                      # update eligible installed plugins
python3 update.py --host cursor --host codex --apply
```

The updater checks generated UI first. It updates hosts independently and prints a result for each one. A failure is reported separately; it does not roll back a different host that updated successfully. Follow the reported reload directions. The updater does not install missing plugins, pull Git, edit host-wide settings directly, deploy a remote relay, or restart applications. To refresh a standard shared Python core, run `python3 core/install.py` separately; the batch updater does not overwrite a custom core or inbox. Codex’s installer carries its own core copy in the plugin cache.

| Host | Supported updates | Reload |
|---|---|---|
| Claude Code | Verified user-scope installation from this checkout’s local marketplace, or an explicitly selected compatible local mirror. Uses the official CLI; managed scopes and unknown sources are left alone. | Start a new Claude session. |
| Codex | Enabled `agent-inbox@agent-msg-delivery` from the standard staged local marketplace, using the official CLI. Its staged and installed MCP configurations must agree; the updater preserves them including the inbox path. Disabled/legacy/unknown installs are skipped. | Restart Codex Desktop. |
| Cursor | Recognized local Agent Msg Delivery install. Updates plugin code and assets, not local hooks, MCP registration, or inbox configuration. | Reload the window or restart. |
| Antigravity | Recognized local Agent Msg Delivery install. Updates the panel and sidecar files, not local hooks, sidecar declaration, or inbox configuration. | Restart Antigravity. |
| DSH | Verified directory link to this checkout, or an explicitly selected local mirror with a matching bundle contract. Leaves the bundle patch and profile alone; it never removes or re-installs a package. | Restart the web host for the selected profile. |
| Perplexity | None: the plugin is in the account. Run `python3 hosts/perplexity/install.py` and upload the file again. | Start a new session. |
| Copilot | Refreshes an **existing, verified** personal Canvas in `COPILOT_HOME` (default `~/.copilot`). For global stdio, validates the command and existing mailbox binding only. It never rewrites MCP permissions, allowlists, config, or runtime. | Open a new Copilot desktop session after a Canvas upgrade; reload MCP separately if needed. |
| OpenCode | Read-only check of this checkout’s global GUI and legacy stdio declarations under `XDG_CONFIG_HOME` (default `~/.config`). The GUI runs in place: the updater checks the exported bundle exists but neither builds it nor proves its freshness. | Run `npm run build --prefix hosts/opencode/gui` explicitly after changing its source, then reopen OpenCode. |
| Doubao Work | Read-only check of the generated `~/.agent-msg-delivery/bin/doubao-inbox-mcp` launcher, if present. This is not proof of host registration or trust. The direct STDIO fields are managed in the app and are not discovered or edited. | Reload the connector in Doubao Work. |
| WorkBuddy | Read-only check of generated user MCP entries in `.workbuddy` / `.workbuddy-ai`. Project registrations are not searched; no trust or enable state is rewritten. | Reload MCP servers or reopen WorkBuddy. |

`UNCHANGED` for an in-place adapter means only that the checked local wiring resolves to this checkout and the fixed mailbox is registered. It does not certify that the host is using that registration, that a GUI build is fresh, or that any Manual/Auto or delivery capability has been verified. Leave ambiguous, customized, project-level, or host-managed registrations alone. The new-host checks also run on Windows, but automatic replacement of an existing desktop installation (including Copilot Canvas) remains disabled there; these checks are not Windows runtime validation.

### Copilot Canvas ownership and rollback

```sh
python3 hosts/copilot/install_canvas.py                             # preview a new install
python3 hosts/copilot/install_canvas.py --apply                     # install with an ownership receipt
python3 hosts/copilot/install_canvas.py --upgrade                   # preview an existing owned tree
python3 hosts/copilot/install_canvas.py --upgrade --apply           # update verified owned files
python3 update.py --host copilot --apply                            # same upgrade, default Canvas location
```

Use `--dest` with the standalone installer for an explicitly selected non-default directory. Upgrades preserve `config.json` byte for byte, including its absolute runtime and `mailboxId` (a rename of the mailbox's display label is not a rebind). A byte-hash receipt records the owned installed release. Pre-receipt trees are accepted only for the exact generated layout and package plus exact known legacy or current code bytes. A missing fixed ID, different checkout, unknown/extra file, modified owned byte, symlink/hard link or newer release is skipped/refused; do not force an update by manually writing a receipt. After the asset bytes are staged on the same filesystem, the directory is replaced using the journal described below. A normal publish/verification error restores the previous tree; an interrupted process retains the journal until inspected. Repeating an already current update makes no writes. Existing inbox data, MCP registration, and trust state are out of scope.

For a DSH profile that links to an independent local mirror, verify that source in DSH Plugins first, then include it in the preview and apply commands:

```sh
python3 update.py --dsh-profile web --dsh-source /absolute/path/to/local/inbox-bundle
python3 update.py --dsh-profile web --dsh-source /absolute/path/to/local/inbox-bundle --apply
```

A source path alone is not sufficient: the recorded dependency and the installed package link must resolve to it.
If Claude Code uses a separate local marketplace copy, supply `--claude-source` with the installed `agent-inbox`
subdirectory (not the marketplace parent). Both options may be combined in one all-host invocation:

```sh
python3 update.py --claude-source /absolute/path/to/marketplace/agent-inbox \
  --dsh-profile web --dsh-source /absolute/path/to/local/inbox-bundle --apply
```

Preview the same command without `--apply` first. If the updater skips an installation, follow its explanation rather
than forcing an upgrade over a layout it did not recognize. Cursor and Antigravity statically check the configured
shared core for the required Store and relay APIs before writing; an unrecognized or outdated core is skipped without
being loaded or overwritten.

On Windows the updater handles Codex, Cursor and Antigravity but skips Claude Code and DSH. Windows does not let a
folder be replaced while a program works in it, and Codex keeps an inbox process running for each open conversation.
Quit Codex completely before updating; if it is still open, the updater says so and changes nothing.
For DSH, remove `dsh-agent-inbox` and add it again: `dsh plugin add` over an installed copy keeps the old files.

When an individual Cursor, Antigravity, or Codex installer is needed, a fresh install uses `AGENT_INBOX_RUNTIME`,
`POC_RUNTIME_DIR`, or the recorded `inbox-location` (in that order) before falling back to the standard inbox. A rerun
preserves the installed inbox, core location and host declarations. `--runtime` is an explicit override, not a data
migration. For an existing registered Codex install, use the updater rather than manually refreshing the cache.

### Recovering an interrupted upgrade

Each replacement prepares a complete plugin tree before publishing it. When the host CLI fails, the updater restores
its staged plugin files and any verified Codex cache paths; it does not try to rewrite the host's registration state.
Close the affected app before further changes, check its official plugin inventory and registration, and do not restart
it against an uncertain cache. A sibling `.<directory-name>.agent-msg-delivery-update` journal contains `status.json` and
may contain `previous`, the original directory. If the process was interrupted, the journal blocks a new update:
inspect the phase and destination and restore `previous` to that destination if it was displaced. For
`files-restored-check-cli-inventory`, the files are already restored; reconcile the host registration using its official
CLI. Keep the journal private (staged copies can contain local configuration); move it aside only after confirming
recovery or completion. An upgrade of another host is not rolled back.

## For maintainers: change the Inbox template once

The shared Inbox templates under `ui/templates/` define sender/source formatting, Waiting/Recent limits and the common product shell. The complete Inbox/Team/Settings shell is generated into Codex, the MCP App shared by the pull hosts, and the OpenCode native source. Other host adapters share the card templates and/or view model but still have distinct Team/Settings implementations. All adapters own native controls, connection and conversation binding, and Deliver/Auto behavior. The generator inlines the selected blocks so installed plugins do not have to load templates at runtime.

```sh
python3 ui/build.py           # regenerate shared blocks after editing the template
python3 ui/build.py --check   # read-only drift check, also run in CI and by the updater
```

Commit the template changes and generated artifacts together. For host-specific changes, edit outside the generated blocks. Bump versions for versioned packages when releasing new artifacts. UI equality does not imply parity of native placement, notification, or delivery capabilities.
