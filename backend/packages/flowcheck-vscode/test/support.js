const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function event() {
  const listeners = new Set();
  return {
    subscribe(fn) { listeners.add(fn); return { dispose: () => listeners.delete(fn) }; },
    fire(value) { for (const listener of listeners) listener(value); },
  };
}

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'flowcheck editor '));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  fs.mkdirSync(path.join(root, 'app'), { recursive: true });
  fs.writeFileSync(path.join(root, 'app/service.py'), 'def create():\n    client = make()\n');
  return root;
}

function report(overrides = {}) {
  return { schema_version: 1, command: 'check',
    diagnostics: [{ path: 'app/service.py', line: 2, column: 14, severity: 'error',
      rule: 'FF-R2-001', provider: 'flowcheck', message: 'Construct the client during startup.',
      evidence: ['client = make()'], suggestion: 'Inject the configured client.' }],
    semantic_analysis: { complete: false, unresolved: [{ path: 'app/service.py', line: 2, target: 'make', reason: 'Unresolved effects' }] },
    ...overrides };
}

function harness(root) {
  const h = { commands: new Map(), items: new Map(), documents: new Map(), errors: [], infos: [], logs: [], watchers: [], progress: [], snippets: [] };
  const edits = event(), folders = event(), config = event();
  h.edits = edits;
  h.config = config;
  const folder = { name: path.basename(root), uri: { fsPath: root, scheme: 'file' } };
  const dispose = () => {};
  class Range {
    constructor(line, character, endLine, endCharacter) {
      this.start = { line, character }; this.end = { line: endLine, character: endCharacter };
    }
  }
  class Diagnostic {
    constructor(range, message, severity) { Object.assign(this, { range, message, severity }); }
  }
  class Position { constructor(line, character) { Object.assign(this, { line, character }); } }
  class MarkdownString {
    constructor() { this.value = ''; }
    appendText(text) { this.value += text; return this; }
    appendMarkdown(text) { this.value += text; return this; }
    appendCodeblock(text) { this.value += `\n\n\`\`\`text\n${text}\n\`\`\`\n`; return this; }
  }
  class Hover { constructor(contents) { this.contents = contents; } }
  class CodeAction { constructor(title, kind) { Object.assign(this, { title, kind }); } }
  class WorkspaceEdit {
    constructor() { this.inserts = []; }
    insert(uri, position, text) { this.inserts.push({ uri, position, text }); }
  }
  class SnippetString {
    constructor() { this.value = ''; }
    appendText(text) { this.value += text.replace(/[$}\\]/g, '\\$&'); return this; }
    appendPlaceholder(text) { this.value += `\${1:${text}}`; return this; }
  }
  function document(uri) {
    if (!h.documents.has(uri.fsPath)) {
      const text = fs.readFileSync(uri.fsPath, 'utf8');
      const doc = { uri, isDirty: false, version: 1,
        lineCount: text.split('\n').length, lineAt: i => ({ text: text.split('\n')[i] }),
        save: async () => { doc.isDirty = false; return true; } };
      h.documents.set(uri.fsPath, doc);
    }
    return h.documents.get(uri.fsPath);
  }
  h.vscode = {
    Range, Diagnostic, Position, CodeAction, WorkspaceEdit, SnippetString, MarkdownString, Hover,
    DiagnosticSeverity: { Error: 0, Warning: 1 }, CodeActionKind: { QuickFix: 'quickfix' },
    ProgressLocation: { Notification: 15 },
    ViewColumn: { Beside: 2 },
    RelativePattern: class { constructor(base, pattern) { Object.assign(this, { base, pattern }); } },
    Uri: { file: fsPath => ({ fsPath, scheme: 'file', toString: () => require('node:url').pathToFileURL(fsPath).toString() }) },
    languages: {
      registerHoverProvider: (selector, provider) => { h.hover = provider; return { dispose }; },
      registerCodeActionsProvider: (selector, provider) => { h.codeActions = provider; return { dispose }; },
      createDiagnosticCollection: () => ({
      set: (uri, items) => h.items.set(uri.fsPath, items), delete: uri => h.items.delete(uri.fsPath),
      clear: () => h.items.clear(), dispose,
    }) },
    commands: {
      registerCommand: (name, fn) => { h.commands.set(name, fn); return { dispose }; },
      executeCommand: async name => { h.executed = name; },
    },
    workspace: {
      isTrusted: true, workspaceFolders: [folder], get textDocuments() { return [...h.documents.values()]; },
      getWorkspaceFolder: uri => h.vscode.workspace.workspaceFolders.find(f => {
        const relative = path.relative(f.uri.fsPath, uri.fsPath);
        return relative !== '..' && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative);
      }),
      openTextDocument: async uri => document(uri),
      getConfiguration: () => ({ get: (key, fallback) => h.settings?.[key] ?? fallback }),
      onDidChangeTextDocument: edits.subscribe,
      onDidChangeConfiguration: config.subscribe,
      onDidChangeWorkspaceFolders: folders.subscribe,
      createFileSystemWatcher: () => {
        const change = event(), create = event(), remove = event();
        h.watchers.push({ change, create, remove });
        return { onDidChange: change.subscribe, onDidCreate: create.subscribe, onDidDelete: remove.subscribe, dispose };
      },
    },
    window: {
      createWebviewPanel: () => {
        const panel = { webview: {}, disposed: false, dispose() { this.disposed = true; } };
        h.panel = panel;
        return panel;
      },
      createOutputChannel: () => ({ appendLine: text => h.logs.push(text), show: dispose, dispose }),
      showErrorMessage: text => { h.errors.push(text); },
      showInformationMessage: text => { h.infos.push(text); },
      showWarningMessage: async () => h.choice,
      withProgress: async (_, fn) => {
        const cancel = event(); h.progress.push(cancel);
        return fn({}, { onCancellationRequested: cancel.subscribe });
      },
      showWorkspaceFolderPick: async () => h.vscode.workspace.workspaceFolders[0],
      showTextDocument: async doc => ({ document: doc,
        insertSnippet: async (snippet, position) => { h.snippets.push({ doc, snippet: snippet.value, position }); return true; } }),
    },
  };
  h.context = { subscriptions: [], globalStorageUri: { fsPath: path.join(root, '.extension-storage') } };
  h.dispose = () => h.context.subscriptions.forEach(item => item.dispose());
  h.check = () => h.commands.get('flowcheck.checkWorkspace')();
  h.edit = async file => {
    const doc = await h.vscode.workspace.openTextDocument(h.vscode.Uri.file(path.join(root, file)));
    doc.isDirty = true;
    edits.fire({ document: doc, contentChanges: [{ text: 'changed' }] });
  };
  return h;
}

module.exports = { fixture, report, harness };
