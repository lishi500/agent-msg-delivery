# Contributing

Bug reports, fixes, translations and test results from apps we could not try are welcome.

## Reporting a problem

Include the output of `python3 core/doctor.py --offline`, the app and its version, the operating system, and what you saw.
Take out names, paths and relay addresses you do not want public. **Never** post an invitation, a device token, or anything
from `~/.agent-msg-delivery/spaces`. Security problems: see [SECURITY.md](SECURITY.md).

## Making a change

1. For a larger change, open an issue first.
2. Work with a throwaway inbox, so nothing reaches your real sessions:
   `AGENT_MSG_DELIVERY_HOME=<temp folder> AGENT_INBOX_RUNTIME=<temp folder>/inbox`.
3. Add or update a test, and run the suites of the parts you touched ([commands](#tests)). They use temporary
   folders and need Python 3.9+; some need Node 22.12+.
4. Say in the pull request what you tried in the real app and what you did not.

## Tests

Once: `npm ci` in `server/relay-cloudflare` and in `hosts/opencode/gui`. Then, from the repository root:

```sh
python3 ui/build.py --check
python3 -m unittest discover -s tests
node --test tests/ui.test.mjs ui/tests/inbox.test.mjs
(cd core && python3 -m unittest discover -s tests)
(cd server/relay && python3 -m unittest discover -s tests)
(cd server/relay-cloudflare && python3 -m unittest discover -s tests && node --test tests/*.test.mjs)
(cd hosts/claude-code && claude plugin test agent-inbox)
python3 -m unittest discover -s hosts/claude-code/agent-inbox/tests
python3 -m unittest discover -s hosts/codex/tests
node --test hosts/codex/tests/*.test.mjs
(cd hosts/cursor && python3 -m unittest discover -s tests && node --test tests/*.test.mjs)
(cd hosts/antigravity && python3 -m unittest discover -s tests)
(cd hosts/dsh && node --test tests/*.test.js)
for host in copilot opencode workbuddy doubao-work pull_mcp; do python3 -m unittest discover -s hosts/$host/tests; done
node --test hosts/copilot/tests/*.test.mjs
(cd hosts/opencode/gui && npm run build && npm test)
(cd skills/dispatch-local-agents && python3 -m unittest discover -s tests)
```

Tests use temporary folders, never your real inbox. If `DSH_HOME` is set, unset it when you try `update.py` against
another home folder.

## Rules of the code

- `core/` uses Python's standard library only and runs on Python 3.7, macOS, Linux and Windows. Plugins, installers and
  tests may use 3.9.
- All writes to the inbox go through `core/inbox_store.py`, under its lock.
- Nothing enters a session unless the user delivered it or turned Auto on there. When it is unclear whether a message
  arrived, record that; do not send it again on a guess.
- The panels are generated: edit `ui/templates` or `ui/locales`, then run `python3 ui/build.py`. Translations are explained
  in [ui/CONTRIBUTING.md](ui/CONTRIBUTING.md).
- When a plugin or relay changes, raise its version.

Contributions are under the [MIT license](LICENSE).
