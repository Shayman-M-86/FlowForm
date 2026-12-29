const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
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
    if (await predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.fail('Timed out waiting for an editor result.');
}

async function runTask() {
  const tasks = await vscode.tasks.fetchTasks();
  const task = tasks.find(task => task.name === 'FlowCheck: Check Backend');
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
  const root = path.join(process.env.FLOWCHECK_EDITOR_FIXTURE, 'backend');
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

  const route = report.route_paths.find(item => item.symbol.endsWith('participants.routes.list_participants')) || report.route_paths[0];
  assert.ok(route, 'The saved analysis must include mounted route paths.');
  const routeUri = vscode.Uri.file(path.join(root, route.file));
  const routeDocument = await vscode.workspace.openTextDocument(routeUri);
  const routeEditor = await vscode.window.showTextDocument(routeDocument);
  const nameColumn = routeDocument.lineAt(route.line - 1).text.indexOf('def ') + 4;
  const routePosition = new vscode.Position(route.line - 1, nameColumn);
  const hasRouteHover = async () => {
    const hovers = await vscode.commands.executeCommand('vscode.executeHoverProvider', routeUri, routePosition);
    return (hovers || []).some(hover => hover.contents.some(content =>
      content.value?.includes('External calls') && content.value.includes('Call-path graph') && content.value.includes('View full graph')));
  };
  await eventually(async () => hasRouteHover());
  console.log('PASS: real route hover contains the graph image, short summary and details link');
  await vscode.commands.executeCommand('flowcheck.showRoutePaths', root, route.symbol, route.route);
  await eventually(() => vscode.window.tabGroups.all.some(group => group.tabs.some(tab => tab.label === 'Flowcheck: call paths')));
  await vscode.commands.executeCommand('workbench.action.closeActiveEditor');
  if (process.env.FLOWCHECK_SCREENSHOT) {
    await vscode.commands.executeCommand('workbench.action.closePanel');
    await vscode.commands.executeCommand('workbench.action.closeSidebar');
    const commands = await vscode.commands.getCommands();
    for (const command of ['workbench.action.closeAuxiliaryBar', 'notifications.clearAll']) {
      if (commands.includes(command)) await vscode.commands.executeCommand(command);
    }
    await vscode.window.showTextDocument(routeDocument);
    routeEditor.selection = new vscode.Selection(routePosition, routePosition);
    routeEditor.revealRange(new vscode.Range(Math.max(0, routePosition.line - 3), 0, routePosition.line + 12, 0), vscode.TextEditorRevealType.AtTop);
    await vscode.commands.executeCommand('editor.action.showHover');
    await new Promise(resolve => setTimeout(resolve, 1800));
    fs.mkdirSync(path.dirname(process.env.FLOWCHECK_SCREENSHOT), { recursive: true });
    execFileSync('import', ['-window', 'root', process.env.FLOWCHECK_SCREENSHOT]);
    console.log(`SCREENSHOT: ${process.env.FLOWCHECK_SCREENSHOT}`);
    await vscode.commands.executeCommand('editor.action.hideHover');
  }

  const edit = new vscode.WorkspaceEdit();
  edit.replace(uri, new vscode.Range(0, 0, document.lineCount, 0), '');
  assert.equal(await vscode.workspace.applyEdit(edit), true);
  await eventually(() => vscode.languages.getDiagnostics(uri).length === 0);
  assert.equal(await hasRouteHover(), false, 'Editing another input must invalidate cached route hovers.');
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
