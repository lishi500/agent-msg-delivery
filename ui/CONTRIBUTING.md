# Contributing Inbox translations

The checked-in dictionaries in [`ui/locales/`](<locales>) are the source of truth. The generator embeds their contents and the [`InboxI18n` helper](<templates/inbox-i18n.js>) into each host artifact. Hosts have no runtime locale-file dependency and do not import locale files from the network. Do not hand-edit `BEGIN GENERATED: inbox-i18n` blocks.

## Layout

Add a directory using a BCP 47 language tag, such as `fr` or `zh-CN`:

```text
ui/locales/<tag>/meta.json
ui/locales/<tag>/common.json
ui/locales/<tag>/pull.json
ui/locales/<tag>/opencode.json
ui/locales/<tag>/dsh.json
```

- `meta.json` is required and contains exactly `{"label": "Français"}`. Prefer the language's own name for the picker. No separate locale manifest exists; the directories are discovered in deterministic order. Case-insensitive duplicate tags are an error.
- Catalogs are flat JSON dictionaries with string keys and string values; JSON comments, duplicate keys, array/object values, and invalid Unicode are rejected. Message bodies, sender names, and routing metadata are not translated.
- Add a new key to the matching **English** namespace first. Each English namespace file is required. A non-English locale can omit keys or whole namespace files to fall back to English; unknown translation keys are rejected so typos do not silently disappear. If an English host namespace overrides a common key, its placeholder names must still match `common` because the latter can be used as fallback.
- `common` holds shared UI wording. Host-specific labels belong in `pull`, `opencode`, or `dsh`. Use the same key intentionally in a host namespace only when overriding a shared message. The four older hosts other than DSH receive `common` only; DSH, the pull MCP UI and OpenCode each receive `common` plus their own namespace.
- Use single-brace placeholders, for example `"waiting": "{count} messages waiting for {name}"`. A translation may reorder or repeat placeholders but must use the same names as the English entry in that namespace. Names may include ASCII letters, digits and underscores, and may not start with a digit. A double-brace spelling such as `{{name}}` is not a supported placeholder. Do not use HTML markup for localized labels; render translations as text (not `innerHTML`).

## Runtime contract

- `InboxI18n.locales()` returns `[{id, label}, ...]` for the language selector.
- `InboxI18n.resolve(requested)` tries the exact supported tag, then less-specific tags, then a sole supported regional variant of that language, then `en`. For instance, `en-US` resolves to `en`, and `zh` resolves to `zh-CN` when that is the only supported Chinese locale. If multiple regional variants exist without a matching base locale, no arbitrary regional variant is picked.
- `InboxI18n.t(locale, key, params?, namespace='common')` searches the chosen locale's requested namespace, that locale's `common`, English's requested namespace, English's `common`, then the key itself. It interpolates provided own properties in `{name}` placeholders and leaves unknown placeholders visible.
- `InboxI18n.catalog(namespace='common')` returns fresh `locale -> {key: string}` dictionaries with the same fallback order. Placeholder strings remain intact for callers. Use `t` for interpolation unless your host SDK has compatible placeholder syntax.

### Where a contributed locale appears

- The shared MCP/Canvas panel displays generated locales in its language picker. Choosing a language only redraws the view; it does not open a new conversation or change delivery mode.
- OpenCode and DSH use their host’s locale service; the host must expose the corresponding locale for the plugin to use it. DSH currently maps `zh-CN` to its native `zh` identifier.
- Codex, Cursor, Antigravity and Claude Code consume the common catalog for migrated labels but still render in English until a host locale source and the remaining host-specific strings are wired. A new locale pack does not by itself make those entire panels multilingual.

## Regenerate and verify

```sh
python3 ui/build.py
python3 ui/build.py --check
python3 -m unittest discover -s tests -p test_ui_build.py
```

Commit the changed catalogs plus the resulting generated blocks. If a target is missing its marker pair, generation fails before any host is written; add exactly one indented `// BEGIN GENERATED: inbox-i18n` and matching `// END GENERATED: inbox-i18n` in its adapter source. `--check` validates inputs and reports generated drift without modifying files. Run relevant host tests too; when shipping OpenCode, rebuild the GUI package after regenerating its TypeScript source:

```sh
npm run build --prefix hosts/opencode/gui
npm test --prefix hosts/opencode/gui
```
