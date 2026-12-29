// Quick fixes that suppress a Flowcheck finding with a justified comment.
//
// Flowcheck honours `# flowcheck: ignore[RULE] reason` on the reported line,
// or on its own line directly above it. Only one suppression comment can apply
// at either place, so an existing one is extended rather than duplicated. A
// reason is required: new comments are inserted as snippets with the reason
// selected, ready to type over.

const SUPPRESSION = /#\s*flowcheck:\s*ignore\[([^\]]*)\]/;

function ruleOf(diagnostic) {
  const code = diagnostic.code;
  return typeof code === 'object' && code !== null ? String(code.value) : String(code ?? '');
}

// The suppression comment that already governs `line`, if any: inline on the
// line itself, or a comment-only line directly above it.
function existingSuppression(document, line) {
  const own = document.lineAt(line).text;
  const inline = SUPPRESSION.exec(own);
  if (inline && own.slice(0, inline.index).trim()) return { line, text: own, match: inline };
  if (line > 0) {
    const above = document.lineAt(line - 1).text;
    const match = SUPPRESSION.exec(above);
    if (match && !above.slice(0, match.index).trim()) return { line: line - 1, text: above, match };
  }
  return undefined;
}

// Plain descriptions of the fixes for one finding; the controller turns them
// into VS Code code actions.
function suppressionFixes(document, diagnostic) {
  const rule = ruleOf(diagnostic);
  if (!rule) return [];
  const line = diagnostic.range.start.line;
  const existing = existingSuppression(document, line);
  if (existing) {
    const rules = existing.match[1].split(',').map(r => r.trim()).filter(Boolean);
    if (rules.includes(rule)) return [];
    const close = existing.match.index + existing.match[0].length - 1;
    return [{
      title: `Flowcheck: add ${rule} to the existing suppression`,
      kind: 'insert', line: existing.line, character: close,
      text: rules.length ? `, ${rule}` : rule,
    }];
  }
  const text = document.lineAt(line).text;
  const indent = /^\s*/.exec(text)[0];
  const fixes = [];
  // A comment cannot follow a backslash line continuation.
  if (!text.trimEnd().endsWith('\\')) {
    fixes.push({
      title: `Flowcheck: suppress ${rule} on this line`,
      kind: 'snippet', line, character: text.length,
      prefix: `  # flowcheck: ignore[${rule}] `, suffix: '',
    });
  }
  fixes.push({
    title: `Flowcheck: suppress ${rule} on the line above`,
    kind: 'snippet', line, character: 0,
    prefix: `${indent}# flowcheck: ignore[${rule}] `, suffix: '\n',
  });
  return fixes;
}

module.exports = { SUPPRESSION, existingSuppression, ruleOf, suppressionFixes };
