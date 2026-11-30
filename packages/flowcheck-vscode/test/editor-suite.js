const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vscode = require('vscode');

const broken = `import httpx
from pydantic import BaseModel

class Data(BaseModel):
    value: int

def create():
    return httpx.AsyncClient()

def redundant():
    data = Data(value=1)
    return Data.model_validate(data)
`;

async function eventually(predicate) {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.fail('Timed out waiting for editor diagnostics.');
}

async function runTask() {
  const tasks = await vscode.tasks.fetchTasks();
  const task = tasks.find(task => task.name === 'Flowcheck: Check Workspace');
  assert.ok(task, 'The repository task must be discoverable by VS Code.');
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { listener.dispose(); reject(new Error('Task did not complete.')); }, 30_000);
    const listener = vscode.tasks.onDidEndTaskProcess(event => {
      if (event.execution.task.name !== task.name) return;
      clearTimeout(timer); listener.dispose(); resolve(event.exitCode);
    });
    vscode.tasks.executeTask(task).catch(error => { clearTimeout(timer); listener.dispose(); reject(error); });
  });
}

async function run() {
  const root = process.env.FLOWCHECK_EDITOR_FIXTURE;
  const directory = path.join(root, 'app/features/editor_fixture');
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, '__init__.py'), '');
  const file = path.join(directory, 'service.py');
  fs.writeFileSync(file, broken);
  const uri = vscode.Uri.file(file);
  const document = await vscode.workspace.openTextDocument(uri);
  await vscode.window.showTextDocument(document);
  await vscode.extensions.getExtension('flowform.flowcheck').activate();
  // Allow the initial fixture writes to reach the filesystem watcher.
  await new Promise(resolve => setTimeout(resolve, 1000));
  const report = await vscode.commands.executeCommand('flowcheck.checkWorkspace');
  assert.ok(report?.diagnostics, 'The command must complete successfully.');
  const relative = path.relative(root, file).split(path.sep).join('/');
  const baselineExitCode = report.diagnostics.some(d => d.path !== relative && d.severity === 'error') ? 1 : 0;
  const findings = vscode.languages.getDiagnostics(uri);
  const error = findings.find(d => d.code === 'FF-R2-001');
  const warning = findings.find(d => d.code === 'FF-R5-001');
  assert.ok(error, 'An architectural error must appear in the actual editor diagnostic collection.');
  assert.ok(warning, 'A semantic warning must appear in the actual editor diagnostic collection.');
  assert.equal(error.severity, vscode.DiagnosticSeverity.Error);
  assert.equal(warning.severity, vscode.DiagnosticSeverity.Warning);
  assert.equal(error.range.start.line, 7);
  assert.match(error.message, /Suggested action:/);
  assert.equal(error.source, 'Flowcheck');
  console.log('PASS: real editor error/warning ranges, severities, source and hover text');

  const edit = new vscode.WorkspaceEdit();
  edit.replace(uri, new vscode.Range(0, 0, document.lineCount, 0), '');
  assert.equal(await vscode.workspace.applyEdit(edit), true);
  await eventually(() => vscode.languages.getDiagnostics(uri).length === 0);
  assert.equal(await document.save(), true);
  await new Promise(resolve => setTimeout(resolve, 1000));
  await vscode.commands.executeCommand('flowcheck.checkWorkspace');
  assert.equal(vscode.languages.getDiagnostics(uri).length, 0);
  console.log('PASS: editing invalidates cross-file results; corrected check removes errors');

  fs.writeFileSync(file, broken);
  await new Promise(resolve => setTimeout(resolve, 1000));
  assert.equal(await runTask(), 1);
  await eventually(() => vscode.languages.getDiagnostics(uri).some(d => d.code === 'FF-R2-001'));
  const taskFindings = vscode.languages.getDiagnostics(uri);
  assert.ok(taskFindings.some(d => d.code === 'FF-R5-001' && d.severity === vscode.DiagnosticSeverity.Warning));
  console.log('PASS: real VS Code task problem matcher publishes inline errors and warnings');

  fs.writeFileSync(file, '');
  await new Promise(resolve => setTimeout(resolve, 1000));
  assert.equal(await runTask(), baselineExitCode);
  await eventually(() => vscode.languages.getDiagnostics(uri).length === 0);
  console.log('PASS: rerunning the corrected task clears previous inline diagnostics');
}

module.exports = { run };
