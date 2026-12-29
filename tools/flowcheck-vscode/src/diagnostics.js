const path = require('node:path');
const { sourcePath } = require('./runner');

function isInput(root, file) {
  const relative = path.relative(root, file).split(path.sep).join('/');
  return (relative.startsWith('app/') && relative.endsWith('.py'))
    || ['pyproject.toml', 'CLAUDE.md', 'uv.lock', 'pyrightconfig.json', 'ruff.toml', '.ruff.toml'].includes(relative);
}

function diagnosticRange(vscode, document, finding) {
  const line = Math.min(finding.line - 1, document.lineCount - 1);
  const text = document.lineAt(line).text;
  const offset = finding.column - 1;
  // Astroid uses UTF-8 byte columns; VS Code uses UTF-16 code units.
  const character = finding.provider === 'flowcheck'
    ? Buffer.from(text, 'utf8').subarray(0, offset).toString('utf8').length
    : finding.provider === 'ruff' ? [...text].slice(0, offset).join('').length : offset;
  const start = Math.min(character, text.length);
  const end = Math.min(text.length, Math.max(start + 1, text.trimEnd().length));
  return new vscode.Range(line, start, line, end);
}

async function diagnosticEntries(vscode, root, findings) {
  const grouped = new Map();
  for (const finding of findings) {
    const absolute = sourcePath(root, finding.path);
    if (!grouped.has(absolute)) grouped.set(absolute, []);
    grouped.get(absolute).push(finding);
  }
  return Promise.all([...grouped].map(async ([file, items]) => {
    const uri = vscode.Uri.file(file);
    const document = await vscode.workspace.openTextDocument(uri);
    return [uri, items.map(finding => {
      const parts = [finding.message];
      if (finding.evidence?.length) parts.push(`Evidence:\n${finding.evidence.join('\n')}`);
      if (finding.suggestion) parts.push(`Suggested action: ${finding.suggestion}`);
      const diagnostic = new vscode.Diagnostic(
        diagnosticRange(vscode, document, finding), parts.join('\n\n'),
        finding.severity === 'error' ? vscode.DiagnosticSeverity.Error : vscode.DiagnosticSeverity.Warning,
      );
      diagnostic.source = 'Flowcheck';
      diagnostic.code = finding.rule;
      return diagnostic;
    })];
  }));
}

module.exports = { isInput, diagnosticRange, diagnosticEntries };
