const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { createExtension } = require('../src/controller');
const { diagnosticRange, isInput } = require('../src/diagnostics');
const { parseReport, pythonPath, sourcePath } = require('../src/runner');
const { fixture, report, harness } = require('./support');

test('publishes errors and warnings at the source with evidence and actions', async t => {
  const root = fixture(t), h = harness(root);
  const result = report();
  result.diagnostics.push({ ...result.diagnostics[0], severity: 'warning', rule: 'FF-R6-001' });
  createExtension(h.vscode, h.context, async () => result);
  t.after(h.dispose);
  await h.check();
  const items = h.items.get(path.join(root, 'app/service.py'));
  assert.equal(items.length, 2);
  assert.deepEqual(items.map(d => d.severity), [0, 1]);
  assert.deepEqual(items[0].range.start, { line: 1, character: 13 });
  assert.equal(items[0].source, 'Flowcheck');
  assert.equal(items[0].code, 'FF-R2-001');
  assert.match(items[0].message, /Evidence:[\s\S]*Suggested action:/);
  assert.match(h.infos[0], /1 errors, 1 warnings.*partial/);
  assert.equal(h.executed, 'workbench.actions.view.problems');
});

test('a corrected check removes previous diagnostics', async t => {
  const root = fixture(t), h = harness(root);
  let result = report();
  createExtension(h.vscode, h.context, async () => result);
  t.after(h.dispose);
  await h.check();
  result = report({ diagnostics: [] });
  await h.check();
  assert.equal(h.items.size, 0);
  assert.match(h.infos.at(-1), /0 errors, 0 warnings/);
});

test('analysis failures clear old findings and show failure rather than clean success', async t => {
  const root = fixture(t), h = harness(root);
  let fail = false;
  createExtension(h.vscode, h.context, async () => {
    if (fail) throw new Error('Invalid Python');
    return report();
  });
  t.after(h.dispose);
  await h.check(); fail = true;
  await h.check();
  assert.equal(h.items.size, 0);
  assert.match(h.errors[0], /Invalid Python/);
  assert.equal(h.infos.length, 1);
});

test('editing any input clears cross-file diagnostics without starting a check', async t => {
  const root = fixture(t), h = harness(root);
  fs.writeFileSync(path.join(root, 'app/provider.py'), 'value = 1\n');
  let calls = 0;
  createExtension(h.vscode, h.context, async () => { calls++; return report(); });
  t.after(h.dispose);
  await h.check();
  await h.edit('app/provider.py');
  assert.equal(h.items.size, 0);
  assert.equal(calls, 1);
});

test('a result finishing after an edit is never published', async t => {
  const root = fixture(t), h = harness(root);
  let finish, started;
  const ready = new Promise(resolve => { started = resolve; });
  createExtension(h.vscode, h.context, async () => { started(); return new Promise(resolve => { finish = resolve; }); });
  t.after(h.dispose);
  const pending = h.check(); await ready;
  await h.edit('app/service.py');
  finish(report()); await pending;
  assert.equal(h.items.size, 0);
  assert.equal(h.infos.length, 0);
  assert.equal(h.errors.length, 0);
});

test('a newer manual run supersedes an older result', async t => {
  const root = fixture(t), h = harness(root);
  let finish, started, calls = 0;
  const ready = new Promise(resolve => { started = resolve; });
  createExtension(h.vscode, h.context, async () => {
    if (calls++ === 0) { started(); return new Promise(resolve => { finish = resolve; }); }
    return report({ diagnostics: [] });
  });
  t.after(h.dispose);
  const pending = h.check(); await ready;
  await h.check(); finish(report()); await pending;
  assert.equal(h.items.size, 0);
  assert.equal(h.infos.length, 1);
});

test('cancellation prevents publishing', async t => {
  const root = fixture(t), h = harness(root);
  let finish, started;
  const ready = new Promise(resolve => { started = resolve; });
  createExtension(h.vscode, h.context, async () => { started(); return new Promise(resolve => { finish = resolve; }); });
  t.after(h.dispose);
  const pending = h.check(); await ready;
  h.progress[0].fire(); finish(report()); await pending;
  assert.equal(h.items.size, 0);
  assert.equal(h.errors.length, 0);
});

test('unsaved inputs require explicit Save and Check', async t => {
  const root = fixture(t), h = harness(root);
  let calls = 0;
  createExtension(h.vscode, h.context, async () => { calls++; return report(); });
  t.after(h.dispose);
  await h.edit('app/service.py');
  await h.check(); assert.equal(calls, 0);
  h.choice = 'Save and Check';
  await h.check(); assert.equal(calls, 1);
});

test('untrusted workspaces do not execute Python', async t => {
  const root = fixture(t), h = harness(root);
  h.vscode.workspace.isTrusted = false;
  createExtension(h.vscode, h.context, async () => { assert.fail('Must not execute'); });
  t.after(h.dispose);
  await h.check(); assert.match(h.errors[0], /Trust/);
});

test('external file changes and Clear Diagnostics invalidate findings', async t => {
  const root = fixture(t), h = harness(root);
  createExtension(h.vscode, h.context, async () => report());
  t.after(h.dispose);
  await h.check(); h.watchers[0].create.fire(); assert.equal(h.items.size, 0);
  await h.check(); h.commands.get('flowcheck.clearDiagnostics')(); assert.equal(h.items.size, 0);
});

test('columns account for UTF-8 Astroid positions and UTF-16 editor positions', t => {
  const root = fixture(t), { vscode } = harness(root);
  const text = '    café = "😀"; make()';
  const offset = text.indexOf('make');
  const doc = { lineCount: 1, lineAt: () => ({ text }) };
  for (const [provider, column] of [
    ['flowcheck', Buffer.byteLength(text.slice(0, offset)) + 1],
    ['ruff', [...text.slice(0, offset)].length + 1],
    ['pyright', offset + 1],
  ]) {
    const range = diagnosticRange(vscode, doc, { line: 1, column, provider });
    assert.equal(range.start.character, offset);
    assert.equal(range.end.character, text.length);
  }
});

test('valid findings with exit status 1 are accepted; failed and invalid reports are rejected', t => {
  const root = fixture(t);
  assert.equal(parseReport(root, JSON.stringify(report()), 1).diagnostics.length, 1);
  for (const invalid of ['broken', JSON.stringify({ error: 'Bad Python' }), JSON.stringify({ diagnostics: [] })]) {
    assert.throws(() => parseReport(root, invalid, 2));
  }
  assert.throws(() => parseReport(root, JSON.stringify(report()), 2));
  assert.throws(() => parseReport(root, JSON.stringify(report({ diagnostics: [{ ...report().diagnostics[0], line: 0 }] })), 1));
  assert.throws(() => sourcePath(root, '../outside.py'));
  assert.throws(() => sourcePath(root, path.join(root, 'app/service.py')));
});

test('interpreter paths with spaces use workspace expansion and a local venv', t => {
  const root = fixture(t);
  const local = path.join(root, '.venv/bin/python');
  fs.mkdirSync(path.dirname(local), { recursive: true }); fs.writeFileSync(local, '');
  assert.equal(pythonPath(root), local);
  assert.equal(pythonPath(root, '${workspaceFolder}/custom python'), path.join(root, 'custom python'));
  assert.equal(pythonPath(root, 'python3.14'), 'python3.14');
  assert.equal(isInput(root, path.join(root, 'app/service.py')), true);
  assert.equal(isInput(root, path.join(root, 'README.md')), false);
  assert.equal(isInput(root, path.join(root, '../other/app/service.py')), false);
});
