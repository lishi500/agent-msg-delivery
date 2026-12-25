import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('inbox_ui_build', ROOT / 'ui/build.py')
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)


class BuildTests(unittest.TestCase):
    def test_only_the_owned_block_changes_and_ts_types_are_optional(self):
        fragment = '  outside\n  // BEGIN GENERATED: inbox-model\n  old\n  // END GENERATED: inbox-model\n  outside again\n'
        snippet = 'const identity = (text/* @ts : string */) => text;'
        ts = build.render(fragment, snippet, 'inbox-model', typescript=True)
        js = build.render(fragment, snippet, 'inbox-model')
        self.assertIn('(text: string)', ts)
        self.assertIn('(text)', js)
        for result in (ts, js):
            self.assertTrue(result.startswith('  outside\n'))
            self.assertTrue(result.endswith('  outside again\n'))
        self.assertEqual(js, build.render(js, snippet, 'inbox-model'))

    def test_missing_duplicate_and_unsafe_marker_are_rejected(self):
        pair = '// BEGIN GENERATED: x\nold\n// END GENERATED: x\n'
        for text in ('missing', pair + pair):
            with self.assertRaises(ValueError):
                build.render(text, 'new', 'x')
        with self.assertRaises(ValueError):
            build.render(pair, '</SCRIPT >', 'x')

    def test_check_is_read_only_then_generation_clears_drift(self):
        with tempfile.TemporaryDirectory(prefix='agent-msg-ui-test-') as tmp:
            root = Path(tmp)
            panel = root / 'panel.js'
            source = '// BEGIN GENERATED: inbox-model\nstale\n// END GENERATED: inbox-model\n'
            panel.write_text(source, encoding='utf-8')
            with patch.multiple(build, ROOT=root, TARGETS={'panel.js': ('inbox-model',)}), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(build.main(['--check']), 1)
                self.assertEqual(panel.read_text(encoding='utf-8'), source)
                self.assertEqual(build.main([]), 0)
                self.assertEqual(build.main(['--check']), 0)


class I18nBuildTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='agent-msg-i18n-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.locales = self.root / 'locales'
        self.put('en', 'meta', {'label': 'English'})
        self.put('en', 'common', {'same': 'Common', 'greeting': 'Hi {name}', 'repeat': '{given} {surname}', '__proto__': 'Data'})
        self.put('en', 'pull', {'same': 'English pull', 'only': 'Only in pull'})
        self.put('en', 'opencode', {'only': 'Only in OpenCode'})
        self.put('en', 'dsh', {'only': 'Only in DSH'})
        self.put('zh-CN', 'meta', {'label': '简体中文'})
        self.put('zh-CN', 'common', {'same': '通用', 'repeat': '{surname} {given} {given}'})

    def put(self, locale, namespace, data):
        path = self.locales / locale / f'{namespace}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return path

    def template(self):
        return (build.TEMPLATES / 'inbox-i18n.js').read_text(encoding='utf-8')

    def test_locale_reader_requires_explicit_english_and_flat_unique_strings(self):
        path = self.put('zh-CN', 'common', {})
        for invalid, message in (
            ('{"same": "A", "same": "B"}', 'duplicate key'),
            ('{"same": {"nested": "A"}}', 'expected a string'),
            ('["A"]', 'flat string dictionary'),
            ('{"same": NaN}', 'invalid JSON literal'),
            (r'{"same": "\udfff"}', 'valid Unicode'),
            ('{"": "A"}', 'empty translation key'),
            ('{"missing_key": "A"}', 'absent from the English'),
            ('{"greeting": "{renamed}"}', 'placeholder mismatch'),
            ('{"greeting": "{{name}}"}', 'placeholder mismatch'),
        ):
            with self.subTest(invalid=invalid):
                path.write_text(invalid, encoding='utf-8')
                with self.assertRaisesRegex(ValueError, message):
                    build.load_locales(self.locales)
        self.put('zh-CN', 'common', {})
        (self.locales / 'en' / 'opencode.json').unlink()
        with self.assertRaisesRegex(OSError, r'opencode\.json'):
            build.load_locales(self.locales)

    def test_host_namespace_override_cannot_break_common_placeholders(self):
        self.put('en', 'pull', {'greeting': 'Welcome {different_name}'})
        with self.assertRaisesRegex(ValueError, 'placeholder mismatch with common fallback'):
            build.load_locales(self.locales)

    def test_locale_meta_and_tags_are_checked(self):
        self.put('zh-CN', 'meta', {'label': ''})
        with self.assertRaisesRegex(ValueError, 'label must not be blank'):
            build.load_locales(self.locales)
        self.put('zh-CN', 'meta', {'label': '中文'})
        for tag in ('wrong-a', 'sl-rozaj-ROZAJ', 'en-a-one-a-two'):
            self.assertFalse(build.valid_locale_tag(tag), tag)
        for tag in ('en', 'zh-Hans-CN', 'sl-rozaj-biske', 'es-419', 'fr-FR-u-nu-latn'):
            self.assertTrue(build.valid_locale_tag(tag), tag)
        self.put('wrong-a', 'meta', {'label': 'Not a valid tag'})
        with self.assertRaisesRegex(ValueError, 'BCP 47 locale directory'):
            build.load_locales(self.locales)

    def test_check_detects_translation_drift_once_all_markers_are_staged(self):
        web = self.root / 'panel.html'
        native = self.root / 'window.tsx'
        source = '// BEGIN GENERATED: inbox-i18n\nold\n// END GENERATED: inbox-i18n\n'
        web.write_text(source, encoding='utf-8')
        native.write_text('missing markers', encoding='utf-8')
        patches = {'ROOT': self.root, 'LOCALES': self.locales,
                   'TARGETS': {web.name: (build.I18N,), native.name: (build.I18N,)},
                   'TARGET_NAMESPACES': {native.name: ('common', 'opencode')}}
        with patch.multiple(build, **patches), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            # A broken marker in the second target leaves the first target untouched.
            self.assertEqual(build.main([]), 1)
            self.assertEqual(web.read_text(encoding='utf-8'), source)
            native.write_text(source, encoding='utf-8')
            self.assertEqual(build.main([]), 0)
            self.assertEqual(build.main(['--check']), 0)
            original = web.read_text(encoding='utf-8')
            self.assertNotIn('Only in pull', original)
            typed = native.read_text(encoding='utf-8')
            self.assertIn('Only in OpenCode', typed)
            self.assertNotIn('Only in DSH', typed)
            self.assertIn('const data: Record<string, LocaleData>', typed)
            self.put('zh-CN', 'common', {'same': '更新'})
            self.assertEqual(build.main(['--check']), 1)
            self.assertEqual(web.read_text(encoding='utf-8'), original)
            self.assertEqual(build.main([]), 0)
            self.assertEqual(build.main(['--check']), 0)

    @unittest.skipUnless(shutil.which('node'), 'Node is needed to exercise the generated JavaScript')
    def test_runtime_fallback_sdk_catalog_placeholders_and_embedded_script_safety(self):
        sample = '</ScRiPt ><script>test</script> & /* @ts placeholder */\u0085\u2028\u2029'
        self.put('zh-CN', 'pull', {'only': sample})
        catalogs = build.load_locales(self.locales)
        source = '// BEGIN GENERATED: inbox-i18n\nold\n// END GENERATED: inbox-i18n\n'
        js = build.render(source, build.i18n_snippet(self.template(), catalogs, ('common', 'pull')), build.I18N)
        self.assertNotIn('</script', js.lower())
        self.assertNotIn('Only in DSH', js)
        self.assertNotIn('Only in OpenCode', js)
        self.assertIn(r'\u003c', js)
        self.assertNotIn('/* @ts', js)
        # Object-prototype properties cannot become translations or interpolation inputs.
        program = js + r'''
const assert = require('node:assert/strict');
const { locales, resolve, t, catalog } = InboxI18n;
assert.deepEqual(locales(), [{ id: 'en', label: 'English' }, { id: 'zh-CN', label: '简体中文' }]);
for (const hint of ['zh-CN','zh-cn','ZH_cn','zh','zh-TW','zh-CN-u-ca-gregory']) assert.equal(resolve(hint),'zh-CN');
for (const hint of ['en-US','de-DE','not a locale','constructor',undefined]) assert.equal(resolve(hint),'en');
assert.equal(t('zh','same',undefined,'pull'),'通用');
assert.equal(t('en','same',undefined,'pull'),'English pull');
assert.equal(t('zh','greeting',{name:'世界'}),'Hi 世界');
assert.equal(t('zh','greeting',Object.create({name:'inherited'})),'Hi {name}');
assert.equal(t('zh','repeat',{given:'A',surname:'B'}),'B A A');
assert.equal(t('en','unknown_key'),'unknown_key');
assert.equal(t('en','unknown {name}',{name:'Alice'}),'unknown Alice');
assert.equal(t('en','constructor'),'constructor');
assert.equal(t('en','__proto__'),'Data');
assert.equal(t('en','greeting',{name:'$&'}),'Hi $&');
const dictionaries = catalog('pull');
for (const { id } of locales()) for (const [key,value] of Object.entries(dictionaries[id])) assert.equal(value,t(id,key,undefined,'pull'));
console.log(JSON.stringify(t('zh-CN','only',undefined,'pull')));
'''
        result = subprocess.run(['node'], input=program, text=True, encoding='utf-8', capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), sample)
