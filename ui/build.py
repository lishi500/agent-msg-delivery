#!/usr/bin/env python3
"""Embed the shared Inbox views in host-local artifacts; no external build dependencies."""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'ui' / 'templates'
LOCALES = ROOT / 'ui' / 'locales'
I18N = 'inbox-i18n'
WEB = ('inbox-model', 'inbox-template')
PRODUCT = WEB + ('inbox-product',)
TARGETS = {
    'hosts/codex/plugins/agent-inbox/panel.html': (I18N, *PRODUCT),
    'hosts/cursor/panel.html': (I18N, *WEB),
    'hosts/antigravity/panel.html': (I18N, *WEB),
    'hosts/dsh/lib/client.js': (I18N, *WEB),
    'hosts/claude-code/agent-inbox/hooks/register.tsx': (I18N, 'inbox-model'),
    'hosts/pull_mcp/inbox.html': (I18N, *PRODUCT),
    'hosts/opencode/gui/src/gui.tsx': (I18N, 'inbox-model', 'inbox-product'),
}
TARGET_NAMESPACES = {
    'hosts/dsh/lib/client.js': ('common', 'dsh'),
    'hosts/pull_mcp/inbox.html': ('common', 'pull'),
    'hosts/opencode/gui/src/gui.tsx': ('common', 'opencode'),
}
NAMESPACES = ('common', 'dsh', 'opencode', 'pull')
# A language plus optional script, region, variants, extensions and private-use suffix.
# We intentionally exclude private-use-only and grandfathered legacy identifiers.
LOCALE_TAG = re.compile(
    r'[a-z]{2,8}(?:-[a-z]{4})?(?:-(?:[a-z]{2}|[0-9]{3}))?'
    r'(?P<variants>(?:-(?:[a-z0-9]{5,8}|[0-9][a-z0-9]{3}))*)'
    r'(?P<extensions>(?:-[0-9a-wy-z](?:-[a-z0-9]{2,8})+)*)(?:-x(?:-[a-z0-9]{1,8})+)?',
    re.ASCII | re.IGNORECASE,
)
PLACEHOLDER = re.compile(r'(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\}(?!\})')
DATA_MARKER = '/* INBOX LOCALE DATA */ {}'
TS = re.compile(r'/\* @ts (.*?) \*/')


def load_json(path):
    def pairs(items):
        data = {}
        for key, value in items:
            if key in data:
                raise ValueError(f'duplicate key {key!r}')
            data[key] = value
        return data

    def bad_number(value):
        raise ValueError(f'invalid JSON literal {value}')

    try:
        return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=pairs, parse_constant=bad_number)
    except ValueError as error:
        raise ValueError(f'{path}: {error}') from error


def validate_string(value, location):
    if not isinstance(value, str):
        raise ValueError(f'{location}: expected a string')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as error:
        raise ValueError(f'{location}: expected valid Unicode') from error


def valid_locale_tag(tag):
    match = LOCALE_TAG.fullmatch(tag)
    if match is None:
        return False
    variants = match['variants'].lower().split('-')[1:]
    singletons = [part for part in match['extensions'].lower().split('-') if len(part) == 1]
    return len(variants) == len(set(variants)) and len(singletons) == len(set(singletons))


def load_locales(directory):
    """Read and validate shape, English coverage, and named placeholders."""
    locales = {}
    seen = set()
    expected = {'meta.json'} | {f'{namespace}.json' for namespace in NAMESPACES}
    for folder in sorted(directory.iterdir(), key=lambda path: path.name):
        if not folder.is_dir() or folder.is_symlink() or not valid_locale_tag(folder.name):
            raise ValueError(f'{folder}: expected a BCP 47 locale directory')
        if folder.name.lower() in seen:
            raise ValueError(f'{folder}: duplicate locale tag (case-insensitive)')
        seen.add(folder.name.lower())
        for child in sorted(folder.iterdir()):
            if child.name not in expected or child.is_symlink() or not child.is_file():
                raise ValueError(f'{child}: unexpected locale file')
        path = folder / 'meta.json'
        meta = load_json(path)
        if not isinstance(meta, dict) or set(meta) != {'label'}:
            raise ValueError(f'{path}: expected an object with one label')
        validate_string(meta['label'], f'{path}: label')
        if not meta['label'].strip():
            raise ValueError(f'{path}: label must not be blank')
        catalogs = {}
        for namespace in NAMESPACES:
            path = folder / f'{namespace}.json'
            if folder.name != 'en' and not path.exists():
                continue  # Partial locales may rely on the English catalog.
            data = load_json(path)
            if not isinstance(data, dict):
                raise ValueError(f'{path}: expected a flat string dictionary')
            for key, value in data.items():
                if not key:
                    raise ValueError(f'{path}: empty translation key')
                validate_string(key, f'{path}: key {key!r}')
                validate_string(value, f'{path}: {key!r}')
            catalogs[namespace] = data
        locales[folder.name] = {'label': meta['label'], 'catalogs': catalogs}
    if 'en' not in locales:
        raise ValueError(f'{directory}: missing English baseline (en)')
    baseline = locales['en']['catalogs']
    common = baseline['common']
    for namespace, data in baseline.items():
        if namespace == 'common':
            continue
        for key in sorted(data.keys() & common.keys()):
            if set(PLACEHOLDER.findall(data[key])) != set(PLACEHOLDER.findall(common[key])):
                raise ValueError(f'{directory / "en" / (namespace + ".json")}: {key!r}: placeholder mismatch with common fallback')
    for locale, details in locales.items():
        if locale == 'en':
            continue
        for namespace, data in details['catalogs'].items():
            english = baseline[namespace]
            for key, value in data.items():
                location = f'{directory / locale / (namespace + ".json")}: {key!r}'
                if key not in english:
                    raise ValueError(f'{location}: key is absent from the English {namespace} baseline')
                names = set(PLACEHOLDER.findall(value))
                required = set(PLACEHOLDER.findall(english[key]))
                if names != required:
                    raise ValueError(f'{location}: placeholder mismatch (expected {sorted(required)}, got {sorted(names)})')
    return locales


def js_string(text):
    """Encode a JSON string statically, including safe embedding inside a script."""
    # Also hide comment-openers from the TS annotation pass and lines that Python
    # str.splitlines() recognises but JavaScript permits inside string literals.
    escaped = {'<': r'\u003c', '>': r'\u003e', '&': r'\u0026', '/': r'\u002f',
               '\x85': r'\u0085', '\u2028': r'\u2028', '\u2029': r'\u2029'}
    return json.dumps(text, ensure_ascii=False).translate(str.maketrans(escaped))


def i18n_snippet(template, locales, namespaces):
    if template.count(DATA_MARKER) != 1:
        raise ValueError(f'{I18N}: expected exactly one data marker')
    # JSON.parse avoids JS object-literal __proto__ semantics for literal keys.
    # Keep each namespace on its own lines for reasonably readable diffs.
    data = {locale: {'label': value['label'], 'catalogs': {
        ns: value['catalogs'][ns] for ns in namespaces if ns in value['catalogs']
    }} for locale, value in locales.items()}
    lines = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).split('\n')
    literal = 'JSON.parse(\n' + ' +\n'.join('    ' + js_string(line) for line in lines) + '\n  )'
    return template.replace(DATA_MARKER, literal)


def render(source, snippet, name, *, typescript=False):
    """Replace exactly one marked block, leaving the host-owned text untouched."""
    start = f'// BEGIN GENERATED: {name}'
    end = f'// END GENERATED: {name}'
    if source.count(start) != 1 or source.count(end) != 1:
        raise ValueError(f'expected exactly one {name} marker pair')
    pattern = re.compile(rf'^([ \t]*){re.escape(start)}\n.*?^\1{re.escape(end)}(?=\n|$)', re.M | re.S)
    if not pattern.search(source):
        raise ValueError(f'mismatched or misindented {name} markers')
    if re.search(r'</script\b', snippet, re.I):
        raise ValueError(f'{name} contains an HTML script closing tag')
    if typescript:
        snippet = TS.sub(lambda match: match[1], snippet)
    else:
        snippet = TS.sub('', snippet)

    def replacement(match):
        indent = match[1]
        lines = [start, f'// Source: ui/templates/{name}.js — regenerate with python3 ui/build.py.',
                 *snippet.strip('\n').splitlines(), end]
        return '\n'.join(indent + line.rstrip() if line.rstrip() else '' for line in lines)

    return pattern.sub(replacement, source, count=1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='report stale generated blocks without writing files')
    args = parser.parse_args(argv)
    changes = {}
    try:
        # Validate every target before writing any of them.
        required = {name for names in TARGETS.values() for name in names}
        templates = {name: (TEMPLATES / f'{name}.js').read_text(encoding='utf-8') for name in sorted(required)}
        locales = load_locales(LOCALES) if I18N in required else {}
        for target, names in TARGETS.items():
            path = ROOT / target
            current = updated = path.read_text(encoding='utf-8')
            for name in names:
                try:
                    snippet = templates[name]
                    if name == I18N:
                        snippet = i18n_snippet(snippet, locales, TARGET_NAMESPACES.get(target, ('common',)))
                    updated = render(updated, snippet, name, typescript=path.suffix == '.tsx')
                except ValueError as error:
                    raise ValueError(f'{target}: {error}') from error
            if updated != current:
                changes[path] = updated
    except (ValueError, OSError) as error:
        print(f'Inbox UI generation failed: {error}', file=sys.stderr)
        return 1
    if args.check and changes:
        for path in changes:
            print(f'Stale Inbox UI: {path.relative_to(ROOT)}', file=sys.stderr)
        print('Run python3 ui/build.py and include the resulting host changes.', file=sys.stderr)
        return 1
    for path, updated in changes.items():
        path.write_text(updated, encoding='utf-8')
        print(f'Updated {path.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
