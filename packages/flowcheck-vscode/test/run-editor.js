const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { runTests } = require('@vscode/test-electron');

async function main() {
  const extension = path.resolve(__dirname, '..');
  const repository = path.resolve(extension, '../..');
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'flowcheck-editor-host-'));
  try {
    const fixture = path.join(temporary, 'FlowForm');
    fs.mkdirSync(fixture);
    fs.cpSync(path.join(repository, 'app'), path.join(fixture, 'app'), { recursive: true });
    for (const file of ['pyproject.toml', 'Claude.md']) fs.copyFileSync(path.join(repository, file), path.join(fixture, file));
    const python = path.join(repository, '.venv', ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']));
    fs.mkdirSync(path.join(fixture, '.vscode'));
    fs.writeFileSync(path.join(fixture, '.vscode/settings.json'), JSON.stringify({
      'flowcheck.pythonPath': python, 'files.autoSave': 'off',
      'workbench.startupEditor': 'none', 'extensions.ignoreRecommendations': true,
      'editor.minimap.enabled': false, 'editor.fontSize': 15, 'workbench.colorTheme': 'Default Dark Modern',
    }));
    const tasks = JSON.parse(fs.readFileSync(path.join(repository, '.vscode/tasks.json')));
    tasks.tasks[0].command = python;
    delete tasks.tasks[0].windows;
    fs.writeFileSync(path.join(fixture, '.vscode/tasks.json'), JSON.stringify(tasks));
    await runTests({
      extensionDevelopmentPath: extension,
      extensionTestsPath: path.join(__dirname, 'editor-suite.js'),
      extensionTestsEnv: { FLOWCHECK_EDITOR_FIXTURE: fixture, FLOWCHECK_SCREENSHOT: process.env.FLOWCHECK_SCREENSHOT || '' },
      vscodeExecutablePath: process.env.VSCODE_EXECUTABLE_PATH || undefined,
      launchArgs: [fixture, '--disable-extensions', '--disable-workspace-trust', '--no-sandbox',
        '--user-data-dir', path.join(temporary, 'user'), '--skip-welcome', '--skip-release-notes'],
    });
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
