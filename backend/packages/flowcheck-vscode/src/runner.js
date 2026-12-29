const fs = require('node:fs');
const path = require('node:path');
const { createWorkerRunner } = require('./worker');

function pythonPath(root, configured = '', platform = process.platform) {
  if (configured) {
    const expanded = configured.replaceAll('${workspaceFolder}', root);
    return !path.isAbsolute(expanded) && /[/\\]/.test(expanded)
      ? path.resolve(root, expanded) : expanded;
  }
  const local = path.join(root, '.venv', ...(platform === 'win32'
    ? ['Scripts', 'python.exe'] : ['bin', 'python']));
  return fs.existsSync(local) ? local : platform === 'win32' ? 'python' : 'python3';
}

function sourcePath(root, relative) {
  if (typeof relative !== 'string' || path.isAbsolute(relative)) {
    throw new Error('Flowcheck returned an invalid source path.');
  }
  const absolute = path.resolve(root, relative);
  const within = path.relative(root, absolute);
  if (!within || within === '..' || within.startsWith(`..${path.sep}`)) {
    throw new Error('Flowcheck returned a source outside the workspace.');
  }
  return absolute;
}

function parseReport(root, text, exitCode) {
  let report;
  try { report = JSON.parse(text); }
  catch { throw new Error('Flowcheck did not return JSON. Check Flowcheck: Show Output and the selected Python environment.'); }
  if (typeof report?.error === 'string') throw new Error(report.error);
  if (![0, 1].includes(exitCode)) throw new Error(`Flowcheck exited with status ${exitCode}.`);
  if (report?.schema_version !== 1 || report.command !== 'check' || !Array.isArray(report.diagnostics)) {
    throw new Error('Unsupported Flowcheck diagnostic format.');
  }
  for (const item of report.diagnostics) {
    sourcePath(root, item.path);
    if (!Number.isInteger(item.line) || item.line < 1 || !Number.isInteger(item.column) || item.column < 1
      || !['error', 'warning'].includes(item.severity) || typeof item.rule !== 'string'
      || typeof item.message !== 'string') {
      throw new Error('Flowcheck returned an invalid diagnostic.');
    }
  }
  if (report.route_paths !== undefined) {
    if (!Array.isArray(report.route_paths)) throw new Error('Invalid Flowcheck route paths.');
    for (const row of report.route_paths) {
      sourcePath(root, row.file);
      if (!Number.isInteger(row.start_line) || row.start_line < 1 || !Number.isInteger(row.end_line)
        || row.end_line < row.start_line || typeof row.text !== 'string' || typeof row.scope !== 'string'
        || typeof row.complete !== 'boolean' || !Array.isArray(row.paths)) {
        throw new Error('Invalid Flowcheck route hover.');
      }
      for (const item of row.paths) {
        if (!Array.isArray(item.steps) || !Array.isArray(item.conditions)
          || !item.conditions.every(branch => Array.isArray(branch) && branch.every(condition => typeof condition === 'string'))
          || !Number.isInteger(item.database) || item.database < 0 || !Number.isInteger(item.external) || item.external < 0
          || typeof item.exit !== 'string'
          || !item.steps.every(step => ['database', 'external', 'unknown'].includes(step.resource) && typeof step.target === 'string')) {
          throw new Error('Invalid Flowcheck route path.');
        }
      }
    }
  }
  return report;
}

function createFlowcheckRunner() {
  return createWorkerRunner(parseReport);
}

const runFlowcheck = createFlowcheckRunner();

module.exports = { pythonPath, sourcePath, parseReport, runFlowcheck, createFlowcheckRunner };
