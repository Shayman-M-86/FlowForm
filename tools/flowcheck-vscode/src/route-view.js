const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const escape = value => String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const short = target => String(target).split('.').at(-1).replaceAll('_', ' ');
const clip = (value, length = 21) => value.length > length ? `${value.slice(0, length - 1)}…` : value;

function routeLabel(row) {
  return String(row.route || row.symbol || 'Route').replace(/:app\..*$/, '')
    .replace(/^\w+/, method => method.toUpperCase()).replace(/\{(\w+):\w+\}/g, ':$1');
}

function counts(item) {
  const unknown = item.steps.filter(step => step.resource === 'unknown').length;
  return `${item.database} DB · ${item.external} external${unknown ? ` · ${unknown} unknown` : ''}`;
}

function graphSvg(row, dark = true) {
  const paths = row.paths || [];
  const visible = paths.slice(0, 3);
  const height = Math.max(70, 14 + visible.length * 90 + (paths.length > 3 ? 25 : 0));
  const colors = dark
    ? { bg: '#252526', text: '#e8e8e8', muted: '#adadad', border: '#454549', db: '#82bded', api: '#8fd1b4', unknown: '#e8c27a', card: '#303034' }
    : { bg: '#f3f3f3', text: '#242424', muted: '#636363', border: '#d1d1d1', db: '#14659d', api: '#17714f', unknown: '#936117', card: '#ffffff' };
  const svg = [`<svg xmlns="http://www.w3.org/2000/svg" width="440" height="${height}" viewBox="0 0 440 ${height}" role="img" aria-label="External call paths">`,
    `<rect width="440" height="${height}" rx="7" fill="${colors.bg}"/>`,
    `<defs><marker id="arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6" fill="${colors.muted}"/></marker></defs>`,
    `<g font-family="Arial, sans-serif" font-size="11" fill="${colors.text}">`];
  if (!visible.length) svg.push(`<text x="12" y="36">No modeled external operations.</text>`);
  visible.forEach((item, index) => {
    const y = 16 + index * 90;
    const exit = item.exit === 'EXIT' ? 'RETURN' : item.exit === 'RAISE' ? 'RAISE' : 'BOUNDED';
    svg.push(`<text x="12" y="${y}" fill="${colors.muted}" font-size="10" letter-spacing="0.7">PATH ${index + 1} · ${escape(counts(item))}</text>`);
    svg.push(`<text x="428" y="${y}" text-anchor="end" fill="${colors.muted}" font-size="10">${exit}</text>`);
    const steps = item.steps.slice(0, 3);
    if (item.steps.length > 3) steps.push({ resource: 'more', target: `+${item.steps.length - 3} calls` });
    if (!steps.length) steps.push({ resource: 'none', target: 'No external calls' });
    const width = Math.min(190, (416 - (steps.length - 1) * 20) / steps.length);
    steps.forEach((step, stepIndex) => {
      const x = 12 + stepIndex * (width + 20);
      const tint = step.resource === 'database' ? colors.db : step.resource === 'external' ? colors.api : colors.unknown;
      const label = { database: 'DATABASE', external: 'EXTERNAL', unknown: 'UNRESOLVED', more: 'CONTINUED', none: 'LOCAL' }[step.resource];
      svg.push(`<rect x="${x}" y="${y + 13}" width="${width}" height="48" rx="6" fill="${colors.card}" stroke="${colors.border}"/>`);
      svg.push(`<rect x="${x}" y="${y + 20}" width="3" height="34" rx="1" fill="${tint}"/>`);
      svg.push(`<text x="${x + 10}" y="${y + 30}" fill="${tint}" font-size="9" letter-spacing="0.5">${label}</text>`);
      svg.push(`<text x="${x + 10}" y="${y + 48}" font-size="12">${escape(clip(short(step.target), Math.max(9, Math.floor((width - 18) / 6.5))))}</text>`);
      if (stepIndex) svg.push(`<path d="M${x - 17} ${y + 37}H${x - 5}" stroke="${colors.muted}" fill="none" marker-end="url(#arrow)"/>`);
    });
  });
  if (paths.length > 3) svg.push(`<text x="12" y="${height - 12}" fill="${colors.muted}">+${paths.length - 3} more paths in the full graph</text>`);
  svg.push('</g></svg>');
  return svg.join('');
}

function routeHover(vscode, context, row, root) {
  const content = new vscode.MarkdownString('', true);
  const dark = ![1, 4].includes(vscode.window.activeColorTheme?.kind);
  const svg = graphSvg(row, dark);
  const directory = path.join(context.globalStorageUri.fsPath, 'route-hovers');
  fs.mkdirSync(directory, { recursive: true });
  const filename = `${crypto.createHash('sha256').update(svg).digest('hex')}.svg`;
  const file = path.join(directory, filename);
  if (!fs.existsSync(file)) fs.writeFileSync(file, svg);
  content.baseUri = vscode.Uri.file(`${directory}${path.sep}`);
  content.appendMarkdown(`**External calls**${row.complete ? '' : '　$(warning) Partial analysis'}\n\n`);
  content.appendText(routeLabel(row));
  content.appendMarkdown(`\n\n![Call-path graph](${filename})\n\n`);
  content.appendMarkdown(`${row.paths.length} modeled ${row.paths.length === 1 ? 'path' : 'paths'} · Boundary calls\n\n`);
  const args = encodeURIComponent(JSON.stringify([root, row.symbol, row.route]));
  content.appendMarkdown(`[View full graph](command:flowcheck.showRoutePaths?${args})`);
  content.isTrusted = { enabledCommands: ['flowcheck.showRoutePaths'] };
  return content;
}

function detailsHtml(row) {
  return `<!DOCTYPE html><html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<style>body{font-family:var(--vscode-font-family);color:var(--vscode-foreground);padding:20px;max-width:1100px}h1{font-size:20px}header{display:flex;gap:16px;align-items:center}section{border-top:1px solid var(--vscode-panel-border);padding:20px 0}ol{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:12px}li{background:var(--vscode-editor-background);border:1px solid var(--vscode-panel-border);border-radius:6px;padding:12px;max-width:280px}small{display:block;color:var(--vscode-descriptionForeground)}code{display:block;overflow-wrap:anywhere;font-size:11px;margin-top:6px}pre{white-space:pre-wrap}p{color:var(--vscode-descriptionForeground)}.status{font-size:12px}</style></head><body>
<h1>${escape(routeLabel(row))}</h1><p>${row.complete ? 'Modeled call paths' : 'Partial analysis — unknown or bounded paths are included'}</p>
${row.paths.map((item, index) => `<section><header><strong>Path ${index + 1}</strong><span class="status">${escape(counts(item))} · ${escape(item.exit)}</span></header>
<ol>${item.steps.map(step => `<li><small>${escape(step.resource.toUpperCase())}</small><strong>${escape(short(step.target))}</strong><code>${escape(step.target)}</code><small>${escape(step.file || '')}:${step.line || ''}</small></li>`).join('') || '<li>No external calls</li>'}</ol>
${item.conditions.filter(conditions => conditions.length).map(conditions => `<p>When ${escape(conditions.join(' and '))}</p>`).join('')}</section>`).join('')}
<details><summary>Analysis notes and scope</summary><p>${escape(row.scope)}</p><ul>${(row.notes || []).map(note => `<li>${escape(note)}</li>`).join('')}</ul></details></body></html>`;
}

module.exports = { graphSvg, routeHover, detailsHtml, routeLabel };
