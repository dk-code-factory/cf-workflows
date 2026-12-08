"""Prose rule permutations use bytes and reports, never a workflow fixture.

Git collection, actual edits/commits and recovery remain in test_prose. These
cases execute the production classifiers and validators with I/O forbidden.
"""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, prose

PR = 'https://github.com/owner/repo/pull/7'
REPOSITORY = 'github.com/owner/repo'
GUIDE = (b'Intro stays.\n\nRun `make setup` before builds.\n'
         b'See [install](install.md); it takes 5 minutes. The parser MUST be configured.\n'
         b'```sh\nmake setup --fast\n```\n\nTail stays.\n')
MODULE = b'def add(a, b):\n    """Add the two numbers that are given."""\n    return a + b\n'


def report(*, ste=False, changed=True):
    value = {'complete': True, 'changed_locations': ([{'path': 'docs/guide.md', 'start': 3, 'end': 3,
                                                     'reason': 'Clearer wording.'}] if changed else []),
             'validation': ['Meaning and protected syntax checked against the source.'],
             'unresolved_ambiguities': [], 'reference_verification_limits': []}
    if changed:
        value['commit_message'] = 'Clarify changed prose'
    else:
        value['no_op'] = {'reason': 'The changed prose is clear.', 'sources': ['docs/guide.md']}
    if ste:
        value['compliance'] = 'not_claimed'
    return value


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('prose rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(RuleCase):
    def test_preset_cannot_expand_authority_or_target(self):
        authorization = {'push': {'request_id': 'r1', 'instruction': 'push it', 'source': 'user'}}
        closed = Mock(side_effect=AssertionError('invalid entry must not reach installation or engine'))
        with patch.object(prose.dk_pr_fix, 'verify_preflight_installation', closed):
            for label, request, invocation in [
                    ('authorization', {'pr': PR, 'instructions': 'Clean.', 'authorizations': authorization}, None),
                    ('repository target', {'repository': REPOSITORY, 'instructions': 'Clean.'}, None),
                    ('finalizers', {'pr': PR, 'instructions': 'Clean.'}, {'options': {'finalizers': []}}),
                    ('permissions', {'pr': PR, 'instructions': 'Clean.'}, {'permissions': {'push': True}}),
                    ('skills', {'pr': PR, 'instructions': 'Clean.'}, {'skills': []})]:
                with self.subTest(label):
                    result = prose.preflight('dk-plain-english', request=request, configuration=None,
                                             invocation=invocation, deployment={}, repository=Path('/unit/repository'),
                                             transport=closed)
                    self.assertEqual(result['preflight'], 'rejected', result)
        closed.assert_not_called()
        with self.assertRaisesRegex(admission.AdmissionError, 'consumes no reference sources'):
            prose.check_references('dk-plain-english', [{'id': 'spec', 'path': '/unit/spec', 'sha256': 'a' * 64}])
        self.assertEqual(prose.check_references('dk-plain-english', None), ({}, []))

    def test_installed_entries_reject_authority_expansion_before_the_shared_ingress(self):
        closed = Mock(side_effect=AssertionError('invalid installed entry reached the shared ingress'))
        grant = {'push': {'request_id': 'r1', 'instruction': 'push it', 'source': 'user'}}
        with patch.object(prose.dk_pr_fix, 'preflight', closed):
            for changes, expected in (
                    ({'request': {'pr': PR, 'instructions': 'Clean.', 'authorizations': grant}}, 'request.authorizations'),
                    ({'invocation': {'options': {'finalizers': []}}}, 'invocation'),
                    ({'invocation': {'permissions': {'push': True}}}, 'invocation')):
                with self.subTest(expected=expected):
                    arguments = {'request': {'pr': PR, 'instructions': 'Clean.'}, 'invocation': None,
                                 'configuration': None, 'deployment': {}, 'repository': Path('/unit/repository'),
                                 'transport': closed, **changes}
                    result = prose.installed_preflight('dk-asd-ste100', **arguments)
                    self.assertEqual((result['preflight'], result['error']['path']), ('rejected', expected))
        closed.assert_not_called()

    def test_finalizer_order_replacement_and_explicit_empty_lists(self):
        def scope(ident, kind, target, finalizers):
            return {'id': ident, 'selector': {'kind': kind, 'id': target}, 'options': {'finalizers': finalizers},
                    'permissions': {}, 'prompts': [], 'skills': [], 'preferences': []}
        def plan(scopes, invocation=None):
            request = admission.resolve_request({'pr': PR, 'instructions': 'Fix the PR.'})
            options, _, _, _, _, locations = admission.effective(scopes, request, invocation, {})
            adapters = {name: admission.check_adapter(name, adapter, name)
                        for name, adapter in admission.BUNDLED_ADAPTERS.items()}
            roles = {name: {'sha256': 'a' * 64} for name in admission.ADMITTED_ROLES}
            tasks, _ = admission.build_plan(options, adapters, roles, {}, {}, locations)
            return options, {'snapshot': {'plan': {'tasks': tasks}}}
        repository = scope('repo', 'repository', REPOSITORY, ['plain-english', 'inspect-commits', 'asd-ste100'])
        _, ordered = plan([repository])
        self.assertEqual([task['adapter'] for task in ordered['snapshot']['plan']['tasks']
                          if task['phase'] == 'finalizers'], ['plain-english', 'inspect-commits', 'asd-ste100'])
        self.assertEqual([task['adapter'] for task in prose.occurrences(ordered)], ['plain-english', 'asd-ste100'])
        _, replaced = plan([repository, scope('pr', 'pr', PR, ['asd-ste100'])])
        self.assertEqual([task['adapter'] for task in prose.occurrences(replaced)], ['asd-ste100'])
        _, empty = plan([repository], invocation={'options': {'finalizers': []}})
        self.assertEqual(prose.occurrences(empty), [])
        options, _ = plan([])
        self.assertEqual(options['finalizers']['value'], admission.DEFAULTS['finalizers'])


class EditRules(RuleCase):
    def test_edits_that_change_meaning_syntax_or_unrelated_text_are_rejected(self):
        cases = {
            'unrelated prose': ('docs/guide.md', GUIDE, b'Intro stays.', b'The intro stays.', {2, 3}),
            'code block': ('docs/guide.md', GUIDE, b'make setup --fast', b'make setup', set(range(2, 7))),
            'code span': ('docs/guide.md', GUIDE, b'`make setup` before', b'`make init` before', {2, 3}),
            'link target': ('docs/guide.md', GUIDE, b'(install.md)', b'(setup.md)', {2, 3}),
            'number': ('docs/guide.md', GUIDE, b'takes 5 minutes', b'takes five minutes', {2, 3}),
            'requirement keyword': ('docs/guide.md', GUIDE, b'The parser MUST be configured.', b'Configure the parser.', {2, 3}),
            'python code': ('src/mod.py', MODULE, b'return a + b', b'return b + a', {1, 2}),
            'unchanged file': ('README.md', b'Unchanged prose.\n', b'Unchanged prose.', b'Other prose.', set()),
        }
        for label, (path, before, old, new, allowed) in cases.items():
            self.assertIn(old, before)
            with self.subTest(label), self.assertRaises(prose.Blocked):
                prose.check_edits(path, before, before.replace(old, new), allowed, [])
        after = GUIDE.replace(b'Run `make setup` before builds.', b'Before builds, run `make setup`.')
        self.assertEqual(prose.check_edits('docs/guide.md', GUIDE, after, {2, 3}, []), [[3, 3]])
        self.assertEqual(prose.check_edits('src/mod.py', MODULE,
                                         MODULE.replace(b'Add the two numbers that are given.', b'Add both numbers.'),
                                         {1}, []), [[2, 2]])

    def test_quoted_user_wording_is_kept_verbatim(self):
        before = b'Run it.\nTail paragraph that stays.\n'
        after = before.replace(b'Tail paragraph that stays.', b'The tail stays.')
        self.assertEqual(prose.check_edits('a.md', before, after, {0, 1}, []), [[2, 2]])
        wording = prose.constraints(['Clean up the prose but keep "Tail paragraph that stays." verbatim.'])
        self.assertEqual(wording, ['Tail paragraph that stays.'])
        with self.assertRaisesRegex(prose.Blocked, 'exact wording'):
            prose.check_edits('a.md', before, after, {0, 1}, wording)

    def test_code_edits_in_non_python_sources_and_indented_blocks_are_rejected(self):
        for label, (path, old, new) in {
                'operator': ('src/app.js', 'count > limit', 'count < limit'),
                'comment to code': ('src/app.js', '// It is the case that we check the limit here.',
                                    'if (count === 0) { return true; }'),
                'code after a block comment': ('src/edge.js', '(count > limit)', '(count < limit)'),
                'code after a block comment end': ('src/edge.js', '(count == limit)', '(count != limit)'),
                'comment-like template literal': ('src/edge.js', 'Do not remove the cache before', 'Remove the cache before'),
                'code after a regex literal': ('src/re.js', '(count > limit)', '(count < limit)'),
                'comment-like text block': ('src/A.java', 'Do not remove the cache before', 'Remove the cache before'),
                'indented code block': ('docs/indented.md', 'echo hello world', 'echo hi world'),
                'unknown file type': ('settings.json', 'It is the case that this', 'This')}.items():
            before = SOURCES[path]
            self.assertIn(old, before)
            with self.subTest(label), self.assertRaises(prose.Blocked):
                prose.check_edits(path, before.encode(), before.replace(old, new).encode(), set(range(len(before.splitlines()))), [])
        self.assertEqual(prose.prose_lines('a.c', ['int a;\n', '/* one\n', ' * two */\n', '*p = 1;\n']), {1, 2})
        self.assertEqual(prose.prose_lines('x.py', ['#!/bin/sh\n', 'x = 1  # trailing\n', '# whole\n']), {2})
        self.assertIsNone(prose.prose_lines('data.csv', ['a,b\n']))
        before = SOURCES['src/app.js'].encode()
        self.assertEqual(prose.check_edits('src/app.js', before,
            before.replace(b'It is the case that we check the limit here.', b'Check the limit.'), {1}, []), [[2, 2]])


class ReportRules(RuleCase):
    def test_no_op_needs_a_sourced_assessment_and_incomplete_passes_are_explicit(self):
        units = {'docs/guide.md': {}, 'src/mod.py': {}}
        noop = report(changed=False)
        self.assertEqual(prose.check_report('dk-plain-english', noop, units, {}, {}), noop)
        del noop['no_op']
        with self.assertRaisesRegex(admission.AdmissionError, 'sourced no-op'):
            prose.check_report('dk-plain-english', noop, units, {}, {})
        noop['complete'] = False
        self.assertEqual(prose.check_report('dk-plain-english', noop, units, {}, {})['complete'], False)

    def test_observed_session_must_be_the_admitted_skill_free_editor(self):
        task = {'claim': 'claim', 'agent': 'agent', 'role': 'leaf', 'definition_sha256': 'a' * 64,
                'readable': {'repository:docs/guide.md': 'b' * 64}, 'writes': ['repository:docs/guide.md']}
        session = {'result_ref': 'result', 'output': report(), 'observation': {
            'claim': 'claim', 'agent': 'agent', 'role': 'leaf', 'definition_sha256': 'a' * 64,
            'session_id': 'session', 'skills_loaded': [],
            'operations': [{'kind': 'write', 'target': 'repository:docs/guide.md'}]}}
        self.assertEqual(prose._observe(session, task), ('result', 'session', session['output']))
        for label, change in {
                'loaded skill': {'skills_loaded': ['some-skill']},
                'other role': {'role': 'reviewer'},
                'undeclared write': {'operations': [{'kind': 'write', 'target': 'repository:README.md'}]},
                'command': {'operations': [{'kind': 'command', 'target': 'make'}]}}.items():
            injured = {**session, 'observation': {**session['observation'], **change}}
            with self.subTest(label), self.assertRaises(prose.Blocked):
                prose._observe(injured, task)
        unreported = report()
        unreported['changed_locations'] = []
        with self.assertRaisesRegex(admission.AdmissionError, 'every edited file'):
            prose.check_report('dk-plain-english', unreported, {'docs/guide.md': {}}, {}, {'docs/guide.md': [[3, 3]]})

    def test_certification_claims_and_invented_rules_are_rejected(self):
        units = {'docs/guide.md': {}}
        actual = {'docs/guide.md': [[3, 3]]}
        for label, changes in {
                'compliance field': {'compliance': 'compliant'},
                'claim in validation': {'validation': ['The text is ASD-STE100 compliant.']},
                'certified': {'validation': ['Certified STE output.']},
                'rule number': {'validation': ['Applied rule 3.1 throughout.']},
                'negated elsewhere': {'validation': ['The output is fully ASD-STE100 compliant with no exceptions.']},
                'commit message': {'commit_message': 'Make docs ASD-STE100 compliant per rule 3.1'},
                'commit message rule': {'commit_message': 'Apply rule 2.4 to the guide'},
                'ambiguity': {'unresolved_ambiguities': [{'path': 'docs/guide.md', 'line': 9,
                                                        'text': 'Certified wording per R4.2 kept.'}]},
                'unsupplied reference': {'reference_checks': [{'reference': 'spec', 'subject': 'dictionary'}]}}.items():
            with self.subTest(label), self.assertRaises(admission.AdmissionError):
                prose.check_report('dk-asd-ste100', {**report(ste=True), **changes}, units, {}, actual)
        honest = {**report(ste=True), 'validation': ['Compliance is not claimed; rule checks were not performed.']}
        self.assertEqual(prose.check_report('dk-asd-ste100', honest, units, {}, actual), honest)
        referenced = {**report(ste=True), 'validation': ['Checked rule 1.1 of the supplied reference.'],
                      'reference_checks': [{'reference': 'spec', 'subject': 'Approved verbs.'}]}
        self.assertEqual(prose.check_report('dk-asd-ste100', referenced, units, {'spec': {}}, actual), referenced)
SOURCES = {'src/app.js': 'function ok(count, limit) {\n'
               '  // It is the case that we check the limit here.\n'
               '  if (count > limit) { return false; }\n'
               '  return true;\n'
               '}\n',
 'docs/indented.md': 'Run the following command in order to greet.\n\n    echo hello world\n',
 'src/edge.js': 'function ok(count, limit) {\n'
                '  /* Check the limit here. */ if (count > limit) { return false; }\n'
                '  /* Multi-line\n'
                '     note. */ if (count == limit) { return true; }\n'
                '  const banner = `\n'
                '// Do not remove the cache before the build.\n'
                '`;\n'
                '}\n',
 'src/re.js': 'const special = /[/*+?]/;\n'
              'function ok(count, limit) {\n'
              '  if (count > limit) { return false; }\n'
              '}\n'
              '// It is the case that this ends. */\n',
 'src/A.java': 'class A {\n'
               '  String s = """\n'
               '    He said "hi\n'
               '    // Do not remove the cache before the build.\n'
               '    """;\n'
               '}\n',
 'settings.json': '{"note": "It is the case that this is set."}\n'}


class TextRules(RuleCase):
    def test_line_indexes_split_on_line_feeds_only(self):
        lines = prose._lines('int x;\x0c\nint y;\x0cint z;\n// A comment.\n'.encode())
        self.assertEqual(lines[2], '// A comment.\n')
        self.assertEqual(prose.prose_lines('a.c', lines), {2})
        lines = prose._lines('x = 1\x0c\n# A comment.\u2028still\ny = 2\n'.encode())
        self.assertEqual(prose.prose_lines('a.py', lines), {1})

    def test_only_whole_comment_lines_outside_strings_are_prose(self):
        def lines(path, text):
            return prose.prose_lines(path, text.splitlines(True))
        self.assertEqual(lines('src/edge.js', SOURCES['src/edge.js']), {2})
        self.assertEqual(lines('a.js', 'const s = "a\\\n// in string";\n// real\n'), {2})
        self.assertEqual(lines('a.sh', 'echo "a\n# in string\n"\n# real\necho \'it\'\\\'\'s\'\n# real2\n'), {3, 5})
        self.assertEqual(lines('a.py', 's = \"\"\"\n# in string\n\"\"\"\n# real\nx = 1  # trailing\n'), {3})
        # A division keeps the lexer going; a regex literal stops it.
        self.assertEqual(lines('d.js', 'const half = total / 2; // half\n// real\nx = (a) / b;\n'), {1})
        self.assertEqual(lines('a.go', 'var s = `C:\\`\n// real\n'), {1})  # Go raw strings have no escapes.
        with self.assertRaises(prose.Blocked):  # Operators in changed prose are kept too.
            prose.check_edits('a.md', b'Use it when x > y.\n', b'Use it when x < y.\n', {0}, [])
        # A deletion-only edit is an edit, located at the line now at its position.
        guide = b'# Guide\n\nRun it.\nIt runs.\n\nEnd.\n'
        self.assertEqual(prose.check_edits('a.md', guide, guide.replace(b'It runs.\n', b''), {2, 3}, []), [[4, 4]])
        self.assertEqual(prose.check_edits('a.md', b'Run it.\nIt runs.\n', b'Run it.\n', {0, 1}, []), [[1, 1]])
        # Editing a block-comment delimiter cannot turn untouched code into comment (or back).
        source = b'int a;\n/* one\n */\nint b = 1;\n/* two */\n'
        for after in (source.replace(b' */\n', b' * more.\n', 1), source.replace(b' */\n', b'', 1)):
            with self.subTest(after=after), self.assertRaisesRegex(prose.Blocked, 'untouched line'):
                prose.check_edits('a.c', source, after, {1, 2}, [])
        self.assertEqual(prose.check_edits('a.c', source, source.replace(b'one', b'first'), {1, 2}, []), [[2, 2]])
        for path, text in {'src/re.js': SOURCES['src/re.js'],
                           'r.ts': 'function f() {\n  return /x/.test(y);\n}\n// real\n',
                           'src/A.java': SOURCES['src/A.java'],
                           'a.toml': 's = """\n# in string\n"""\n# real\n',
                           'a.sh': 'cat <<EOF\n# in heredoc\nEOF\n', 'a.yaml': 'a: |\n  # in block\n# real\n',
                           'a.cpp': 'auto s = R"(\n// raw\n)";\n// real\n',
                           'a.lua': 'local s = [[\n-- long\n]]\n-- real\n'}.items():
            with self.subTest(path):
                self.assertEqual(lines(path, text), set())  # Unlexable constructs: no editable prose.
