const { execFile } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { promisify } = require('node:util');

const execute = promisify(execFile);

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
  return report;
}

async function runFlowcheck({ root, python, providers, signal, log }) {
  const args = ['-m', 'flowcheck', 'check', '--root', root, '--providers', providers, '--format', 'json'];
  log(`${python} ${args.map(arg => JSON.stringify(arg)).join(' ')}`);
  let result;
  let code = 0;
  try {
    result = await execute(python, args, {
      cwd: root, signal, timeout: 180_000, maxBuffer: 16 * 1024 * 1024,
      encoding: 'utf8', windowsHide: true,
    });
  } catch (error) {
    if (signal.aborted) throw error;
    if (error.stdout) log(error.stdout);
    if (error.stderr) log(error.stderr);
    if (!Number.isInteger(error.code) || error.killed) {
      throw new Error(`Could not run Flowcheck: ${error.message}. Install it with uv sync --locked --group flowcheck, or set flowcheck.pythonPath.`, { cause: error });
    }
    result = error;
    code = error.code;
  }
  if (result.stderr) log(result.stderr);
  return parseReport(root, result.stdout, code);
}

module.exports = { pythonPath, sourcePath, parseReport, runFlowcheck };
