const { spawn } = require('node:child_process');

// One bounded Python worker per workspace/interpreter/provider selection.
// A cancellation terminates the process group; the next check starts fresh.
function createWorkerRunner(parseReport, { spawnProcess = spawn, timeout = 180_000 } = {}) {
  const workers = new Map();
  let nextId = 0;

  function stop(entry, error = new Error('Flowcheck worker stopped.')) {
    if (entry.stopped) return;
    entry.stopped = true;
    if (workers.get(entry.key) === entry) workers.delete(entry.key);
    const pending = entry.pending;
    entry.pending = undefined;
    pending?.finish(error);
    if (entry.child.exitCode === null && entry.child.pid) {
      if (process.platform === 'win32') {
        const killer = spawnProcess('taskkill', ['/pid', String(entry.child.pid), '/t', '/f'], { windowsHide: true, stdio: 'ignore' });
        killer.on('error', () => entry.child.kill());
        killer.unref();
      } else {
        try { process.kill(-entry.child.pid, 'SIGTERM'); }
        catch { entry.child.kill(); }
      }
    }
  }

  function start({ root, python, providers, log }) {
    const key = JSON.stringify([root, python, providers]);
    const args = ['-m', 'flowcheck.worker', '--root', root, '--providers', providers];
    log(`${python} ${args.map(arg => JSON.stringify(arg)).join(' ')}`);
    const child = spawnProcess(python, args, { cwd: root, windowsHide: true, detached: process.platform !== 'win32', stdio: ['pipe', 'pipe', 'pipe'] });
    const entry = { key, root, child, buffer: '', stderr: '', pending: undefined };
    workers.set(key, entry);
    child.on('error', error => stop(entry, new Error(`Could not run Flowcheck: ${error.message}. Check the selected Python environment.`)));
    child.stdin.on('error', error => stop(entry, error));
    child.on('exit', (code, signal) => stop(entry, new Error(`Flowcheck worker exited (${signal || code}). ${entry.stderr}`)));
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', text => { entry.stderr = (entry.stderr + text).slice(-16 * 1024); });
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', text => {
      entry.buffer += text;
      if (entry.buffer.length > 16 * 1024 * 1024) {
        stop(entry, new Error('Flowcheck worker response is too large.'));
        return;
      }
      let end;
      while ((end = entry.buffer.indexOf('\n')) !== -1) {
        const line = entry.buffer.slice(0, end);
        entry.buffer = entry.buffer.slice(end + 1);
        let response;
        try { response = JSON.parse(line); }
        catch { stop(entry, new Error('Flowcheck worker did not return JSON.')); return; }
        const pending = entry.pending;
        if (!pending || response.protocol_version !== 1 || response.id !== pending.id) {
          stop(entry, new Error('Unsupported Flowcheck worker response.'));
          return;
        }
        entry.pending = undefined;
        if (entry.stderr) { pending.log(entry.stderr); entry.stderr = ''; }
        pending.finish(undefined, response);
        for (const stream of [child.stdin, child.stdout, child.stderr]) stream.unref?.();
        child.unref();
        if (response.recycle || response.restart) stop(entry);
      }
    });
    return entry;
  }

  async function run(options) {
    const { root, python, providers, signal, log } = options;
    for (let attempt = 0; attempt < 2; attempt++) {
      if (signal.aborted) throw new Error('Flowcheck cancelled.');
      const key = JSON.stringify([root, python, providers]);
      let entry = workers.get(key);
      if (entry?.pending) { stop(entry); entry = undefined; }
      entry = entry || start(options);
      const current = entry;
      const response = await new Promise((resolve, reject) => {
        const id = ++nextId;
        const abort = () => stop(current, new Error('Flowcheck cancelled.'));
        const timer = setTimeout(() => stop(current, new Error('Flowcheck worker timed out.')), timeout);
        current.pending = {
          id, log,
          finish(error, value) {
            clearTimeout(timer);
            signal.removeEventListener('abort', abort);
            if (error) reject(error); else resolve(value);
          },
        };
        signal.addEventListener('abort', abort, { once: true });
        for (const stream of [current.child.stdin, current.child.stdout, current.child.stderr]) stream.ref?.();
        current.child.ref();
        if (signal.aborted) { abort(); return; }
        current.child.stdin.write(`${JSON.stringify({ id })}\n`);
      });
      if (response.restart) continue;
      return parseReport(root, JSON.stringify(response.report), response.exit_code);
    }
    throw new Error('Flowcheck environment keeps changing; run the check again.');
  }

  run.dispose = root => {
    for (const entry of workers.values()) if (!root || entry.root === root) stop(entry);
  };
  return run;
}

module.exports = { createWorkerRunner };
