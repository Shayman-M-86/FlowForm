const fs = require('node:fs');
const path = require('node:path');
const { pythonPath, createFlowcheckRunner, sourcePath } = require('./runner');
const { diagnosticEntries, isInput } = require('./diagnostics');
const { suppressionFixes } = require('./suppressions');
const { routeHover, detailsHtml } = require('./route-view');

// A repository folder and its nested backend workspace share one worker,
// one diagnostic collection and one set of route paths.
function backendRoot(folder) {
  const root = folder.uri.fsPath;
  const backend = path.join(root, 'backend');
  return fs.existsSync(path.join(backend, '../tools/flowcheck/pyproject.toml'))
    && fs.existsSync(path.join(backend, 'app/__init__.py')) ? backend : root;
}

function createExtension(vscode, context, run = createFlowcheckRunner()) {
  const rootByFolder = new Map();
  function analysisRoot(folder) {
    if (!rootByFolder.has(folder.uri.fsPath)) rootByFolder.set(folder.uri.fsPath, backendRoot(folder));
    return rootByFolder.get(folder.uri.fsPath);
  }
  const output = vscode.window.createOutputChannel('Flowcheck');
  const diagnostics = vscode.languages.createDiagnosticCollection('flowcheck');
  const states = new Map();
  const watchers = new Map();
  const log = message => output.appendLine(message);

  function stateFor(folder) {
    const key = analysisRoot(folder);
    if (!states.has(key)) states.set(key, { generation: 0, controller: undefined, uris: [] });
    return states.get(key);
  }

  function invalidate(folder) {
    const state = stateFor(folder);
    state.generation++;
    state.controller?.abort();
    for (const uri of state.uris) diagnostics.delete(uri);
    state.uris = [];
    state.routePaths = [];
    state.pathPanel?.dispose();
    state.pathPanel = undefined;
  }

  function watch(folder) {
    if (folder.uri.scheme !== 'file') return;
    const watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(analysisRoot(folder),
      '{app/**/*.py,pyproject.toml,uv.lock,CLAUDE.md,pyrightconfig.json,ruff.toml,.ruff.toml}'));
    for (const event of ['onDidChange', 'onDidCreate', 'onDidDelete']) {
      watcher[event](() => invalidate(folder));
    }
    watchers.set(folder.uri.fsPath, watcher);
  }

  for (const folder of vscode.workspace.workspaceFolders || []) watch(folder);

  async function chooseFolder() {
    const folders = (vscode.workspace.workspaceFolders || []).filter(f => f.uri.scheme === 'file');
    if (!folders.length) {
      vscode.window.showErrorMessage('Open the FlowForm repository folder before running Flowcheck.');
      return;
    }
    const active = vscode.window.activeTextEditor?.document.uri;
    const folder = active && vscode.workspace.getWorkspaceFolder(active);
    // Prefer a specifically opened backend folder in the multi-root workspace.
    const backend = folders.find(f => fs.existsSync(path.join(analysisRoot(f), '../tools/flowcheck/pyproject.toml')));
    if (backend) return folders.find(f => f.uri.fsPath === analysisRoot(backend)) || backend;
    if (folder?.uri.scheme === 'file') return folder;
    return folders.length === 1 ? folders[0] : vscode.window.showWorkspaceFolderPick({ placeHolder: 'Choose the FlowForm repository' });
  }

  async function checkWorkspace() {
    if (!vscode.workspace.isTrusted) {
      vscode.window.showErrorMessage('Trust this workspace before running Flowcheck.');
      return;
    }
    const folder = await chooseFolder();
    if (!folder) return;
    const root = analysisRoot(folder);
    const dirty = vscode.workspace.textDocuments.filter(doc => doc.isDirty && doc.uri.scheme === 'file' && isInput(root, doc.uri.fsPath));
    if (dirty.length) {
      const choice = await vscode.window.showWarningMessage('Flowcheck analyses saved files. Save the modified application and configuration files first?', 'Save and Check');
      if (choice !== 'Save and Check') return;
      if (!(await Promise.all(dirty.map(doc => doc.save()))).every(Boolean)) {
        vscode.window.showErrorMessage('Flowcheck could not save every modified input file.');
        return;
      }
    }
    if (vscode.workspace.textDocuments.some(doc => doc.isDirty && doc.uri.scheme === 'file' && isInput(root, doc.uri.fsPath))) {
      vscode.window.showErrorMessage('An input changed while preparing the check. Save it and run Flowcheck again.');
      return;
    }
    invalidate(folder);
    const state = stateFor(folder);
    const generation = state.generation;
    const controller = new AbortController();
    state.controller = controller;
    const config = vscode.workspace.getConfiguration('flowcheck', folder.uri);
    return vscode.window.withProgress({
      location: vscode.ProgressLocation.Notification, title: `Flowcheck: ${folder.name}`, cancellable: true,
    }, async (_, token) => {
      const cancellation = token.onCancellationRequested(() => controller.abort());
      try {
        log(`\nChecking ${root}`);
        const report = await run({ root, python: pythonPath(root, config.get('pythonPath', '')),
          providers: config.get('providers', 'none'), signal: controller.signal, log });
        if (controller.signal.aborted || generation !== state.generation) return;
        const entries = await diagnosticEntries(vscode, root, report.diagnostics);
        if (controller.signal.aborted || generation !== state.generation) return;
        for (const [uri, items] of entries) diagnostics.set(uri, items);
        state.uris = entries.map(([uri]) => uri);
        state.routePaths = report.route_paths || [];
        for (const item of report.diagnostics) log(`${item.path}:${item.line}:${item.column}: ${item.severity} ${item.rule} ${item.message}`);
        const errors = report.diagnostics.filter(d => d.severity === 'error').length;
        const warnings = report.diagnostics.length - errors;
        const coverage = report.semantic_analysis;
        const partial = coverage?.complete === false ? ` Semantic coverage is partial (${coverage.unresolved?.length || 0} unresolved sites).` : '';
        const summary = `Flowcheck: ${errors} errors, ${warnings} warnings.${partial}`;
        log(summary);
        for (const site of coverage?.unresolved || []) log(`Unresolved: ${site.path}:${site.line} ${site.target}: ${site.reason}`);
        if (entries.length) await vscode.commands.executeCommand('workbench.actions.view.problems');
        vscode.window.showInformationMessage(summary);
        return report;
      } catch (error) {
        if (!controller.signal.aborted && generation === state.generation) {
          log(error.stack || error.message);
          output.show(true);
          vscode.window.showErrorMessage(`Flowcheck failed: ${error.message}`);
        }
      } finally {
        cancellation.dispose();
        if (state.controller === controller) state.controller = undefined;
      }
    });
  }

  // Quick fixes: suppress a finding with a justified flowcheck comment.
  const suppressionActions = {
    provideCodeActions(document, _range, codeActionContext) {
      const actions = [];
      const seen = new Set();
      for (const diagnostic of codeActionContext.diagnostics) {
        if (diagnostic.source !== 'Flowcheck') continue;
        for (const fix of suppressionFixes(document, diagnostic)) {
          if (seen.has(fix.title)) continue;
          seen.add(fix.title);
          const action = new vscode.CodeAction(fix.title, vscode.CodeActionKind.QuickFix);
          action.diagnostics = [diagnostic];
          if (fix.kind === 'insert') {
            action.edit = new vscode.WorkspaceEdit();
            action.edit.insert(document.uri, new vscode.Position(fix.line, fix.character), fix.text);
          } else {
            action.command = { title: fix.title, command: 'flowcheck.insertSuppression',
              arguments: [document.uri, fix.line, fix.character, fix.prefix, fix.suffix] };
          }
          actions.push(action);
        }
      }
      return actions;
    },
  };

  async function insertSuppression(uri, line, character, prefix, suffix) {
    const editor = await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(uri));
    // The reason is required, so it is a selected placeholder to type over.
    const snippet = new vscode.SnippetString().appendText(prefix).appendPlaceholder('reason').appendText(suffix);
    return editor.insertSnippet(snippet, new vscode.Position(line, character));
  }

  context.subscriptions.push(output, diagnostics,
    vscode.languages.registerHoverProvider({ language: 'python', scheme: 'file' }, {
      provideHover(document, position, token) {
        if (!vscode.workspace.isTrusted || document.isDirty || token?.isCancellationRequested) return;
        const folder = vscode.workspace.getWorkspaceFolder(document.uri);
        if (!folder) return;
        if (vscode.workspace.textDocuments.some(doc => doc.isDirty && isInput(analysisRoot(folder), doc.uri.fsPath))) return;
        const rows = (stateFor(folder).routePaths || []).filter(row =>
          sourcePath(analysisRoot(folder), row.file) === document.uri.fsPath
          && position.line + 1 >= row.start_line && position.line + 1 <= row.end_line);
        if (!rows.length) return;
        return new vscode.Hover(rows.map(row => routeHover(vscode, context, row, analysisRoot(folder))));
      },
    }),
    vscode.languages.registerCodeActionsProvider({ language: 'python', scheme: 'file' }, suppressionActions,
      { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }),
    vscode.commands.registerCommand('flowcheck.insertSuppression', insertSuppression),
    vscode.commands.registerCommand('flowcheck.showRoutePaths', (root, symbol, route) => {
      if (!vscode.workspace.isTrusted) return;
      const state = states.get(root);
      const row = state?.routePaths?.find(item => item.symbol === symbol && item.route === route);
      if (!row || vscode.workspace.textDocuments.some(doc => doc.isDirty && isInput(root, doc.uri.fsPath))) return;
      state.pathPanel?.dispose();
      const panel = vscode.window.createWebviewPanel('flowcheck.routePaths', 'Flowcheck: call paths', vscode.ViewColumn.Beside, { enableScripts: false });
      panel.webview.html = detailsHtml(row);
      state.pathPanel = panel;
      context.subscriptions.push(panel);
    }),
    vscode.commands.registerCommand('flowcheck.checkWorkspace', checkWorkspace),
    vscode.commands.registerCommand('flowcheck.showOutput', () => output.show()),
    vscode.commands.registerCommand('flowcheck.clearDiagnostics', () => {
      for (const folder of vscode.workspace.workspaceFolders || []) invalidate(folder);
      diagnostics.clear();
    }),
    vscode.workspace.onDidChangeTextDocument(event => {
      if (!event.contentChanges.length || event.document.uri.scheme !== 'file') return;
      const folder = vscode.workspace.getWorkspaceFolder(event.document.uri);
      if (folder && isInput(analysisRoot(folder), event.document.uri.fsPath)) invalidate(folder);
    }),
    vscode.workspace.onDidChangeConfiguration(event => {
      for (const folder of vscode.workspace.workspaceFolders || []) {
        if (event.affectsConfiguration('flowcheck', folder.uri)) {
          invalidate(folder);
          run.dispose?.(analysisRoot(folder));
        }
      }
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(event => {
      for (const folder of event.removed) {
        invalidate(folder);
        run.dispose?.(analysisRoot(folder));
        watchers.get(folder.uri.fsPath)?.dispose();
        watchers.delete(folder.uri.fsPath);
        states.delete(analysisRoot(folder));
        rootByFolder.delete(folder.uri.fsPath);
      }
      for (const folder of event.added) watch(folder);
    }),
    { dispose() {
      for (const state of states.values()) { state.controller?.abort(); state.pathPanel?.dispose(); }
      run.dispose?.();
      for (const watcher of watchers.values()) watcher.dispose();
    } },
  );
}

module.exports = { createExtension };
