const assert = require('node:assert/strict');
const { execFile } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { promisify } = require('node:util');
const { createExtension } = require('../src/controller');
const { runFlowcheck } = require('../src/runner');
const { fixture, harness } = require('./support');

test('real Flowcheck findings reach editor diagnostics and match the repository task', async t => {
  const repository = path.resolve(__dirname, '../../../backend');
  const python = path.join(repository, '.venv', ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']));
  assert.ok(fs.existsSync(python), 'Install the Flowcheck group before running the integration test.');
  const root = fixture(t);
  fs.rmSync(path.join(root, 'app'), { recursive: true });
  fs.cpSync(path.join(repository, 'app'), path.join(root, 'app'), { recursive: true });
  for (const file of ['pyproject.toml', 'CLAUDE.md']) fs.copyFileSync(path.join(repository, file), path.join(root, file));
  const directory = path.join(root, 'app/features/editor_fixture');
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, '__init__.py'), '');
  const file = path.join(directory, 'service.py');
  fs.writeFileSync(file, 'import httpx\n\nasync def create():\n    return httpx.AsyncClient()\n');
  const h = harness(root);
  h.settings = { pythonPath: python };
  createExtension(h.vscode, h.context);
  t.after(h.dispose);
  const result = await h.check();
  assert.deepEqual(h.errors, []);
  assert.ok(result.diagnostics.some(d => d.rule === 'FF-R2-001' && d.path.endsWith('editor_fixture/service.py')));
  const item = h.items.get(file).find(d => d.code === 'FF-R2-001');
  assert.equal(item.severity, 0);
  assert.equal(item.range.start.line, 3);
  assert.match(item.message, /Suggested action:/);
  const task = JSON.parse(fs.readFileSync(path.join(repository, '../.vscode/tasks.json'))).tasks.find(task => task.label === 'FlowCheck: Check Backend');
  // Use the installed interpreter for the throwaway fixture, which has no lockfile.
  const args = task.args.slice(task.args.indexOf('-m'));
  let stdout;
  try { ({ stdout } = await promisify(execFile)(python, args, { cwd: root })); }
  catch (error) { assert.equal(error.code, 1); stdout = error.stdout; }
  const pattern = task.problemMatcher.pattern;
  const matches = stdout.split('\n').map(line => line.match(new RegExp(pattern.regexp))).filter(Boolean);
  const matched = matches.find(m => m[pattern.code] === 'FF-R2-001' && m[pattern.file].endsWith('editor_fixture/service.py'));
  assert.ok(matched, 'The VS Code task must recognize actual Flowcheck text output.');
  assert.equal(matched[pattern.line], '4');
  assert.equal(matched[pattern.severity], 'error');
  fs.writeFileSync(file, 'async def create(client):\n    return client\n');
  await h.check();
  assert.ok(!(h.items.get(file) || []).some(d => d.code === 'FF-R2-001'), 'Correcting the violation removes its underline.');
  fs.writeFileSync(file, 'async def broken(\n');
  await assert.rejects(runFlowcheck({ root, python, providers: 'none', signal: new AbortController().signal, log() {} }));
});
