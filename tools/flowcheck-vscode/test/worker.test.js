const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { PassThrough, Writable } = require('node:stream');
const { test } = require('node:test');
const { createWorkerRunner } = require('../src/worker');
const { parseReport } = require('../src/runner');

function fixture(t, respond, timeout = 1000) {
  const children = [];
  const run = createWorkerRunner(parseReport, {
    timeout,
    spawnProcess(python, args, options) {
      const child = new EventEmitter();
      Object.assign(child, { python, args, options, exitCode: null, ref() {}, unref() {}, kill() {} });
      child.stdout = new PassThrough(); child.stderr = new PassThrough();
      child.reply = response => child.stdout.write(`${JSON.stringify(response)}\n`);
      child.stdin = new Writable({ write(chunk, encoding, done) {
        const request = JSON.parse(String(chunk));
        queueMicrotask(() => respond(child, request, children.indexOf(child)));
        done();
      } });
      children.push(child);
      return child;
    },
  });
  t.after(() => run.dispose());
  const options = () => ({ root: '/workspace', python: '/python', providers: 'none', signal: new AbortController().signal, log() {} });
  return { run, children, options };
}

function reply(child, request, extra = {}) {
  child.reply({ protocol_version: 1, id: request.id, exit_code: 0,
    report: { schema_version: 1, command: 'check', diagnostics: [] }, ...extra });
}

test('reuses a worker and separates workspace, interpreter and providers', async t => {
  const { run, children, options } = fixture(t, reply);
  await run(options()); await run(options());
  assert.equal(children.length, 1);
  assert.deepEqual(children[0].args, ['-m', 'flowcheck.worker', '--root', '/workspace', '--providers', 'none']);
  await run({ ...options(), providers: 'ruff' });
  await run({ ...options(), python: '/other-python' });
  await run({ ...options(), root: '/other-workspace' });
  assert.equal(children.length, 4);
  run.dispose('/workspace');
  await run(options());
  assert.equal(children.length, 5);
});

test('recycles a bounded worker after its final response', async t => {
  const { run, children, options } = fixture(t, (child, request) => reply(child, request, { recycle: true }));
  await run(options()); await run(options());
  assert.equal(children.length, 2);
});

test('restarts and resubmits when configuration or dependencies changed', async t => {
  const { run, children, options } = fixture(t, (child, request, index) => {
    if (index === 0) child.reply({ protocol_version: 1, id: request.id, restart: true });
    else reply(child, request);
  });
  assert.deepEqual((await run(options())).diagnostics, []);
  assert.equal(children.length, 2);
});

test('does not loop indefinitely when the environment keeps changing', async t => {
  const { run, children, options } = fixture(t, (child, request) => child.reply({ protocol_version: 1, id: request.id, restart: true }));
  await assert.rejects(run(options()), /environment keeps changing/);
  assert.equal(children.length, 2);
});

test('cancellation rejects the old request and starts a fresh worker next time', async t => {
  const { run, children, options } = fixture(t, (child, request, index) => { if (index > 0) reply(child, request); });
  const controller = new AbortController();
  const pending = run({ ...options(), signal: controller.signal });
  controller.abort();
  await assert.rejects(pending, /cancelled/);
  await run(options());
  assert.equal(children.length, 2);
});

test('rejects corrupt protocol messages and recovers on the next check', async t => {
  const { run, children, options } = fixture(t, (child, request, index) => {
    if (index === 0) child.stdout.write('not json\n'); else reply(child, request);
  });
  await assert.rejects(run(options()), /did not return JSON/);
  await run(options());
  assert.equal(children.length, 2);
});

test('rejects mismatched request ids', async t => {
  const { run, options } = fixture(t, (child, request) => reply(child, { id: request.id + 1 }));
  await assert.rejects(run(options()), /Unsupported Flowcheck worker response/);
});

test('analysis errors are shown as failures and do not poison the next request', async t => {
  let calls = 0;
  const { run, children, options } = fixture(t, (child, request) => {
    if (calls++ === 0) reply(child, request, { exit_code: 2, report: { schema_version: 1, error: 'Invalid Python' } });
    else reply(child, request);
  });
  await assert.rejects(run(options()), /Invalid Python/);
  await run(options());
  assert.equal(children.length, 1);
});

test('timeout discards an unresponsive worker', async t => {
  const { run, options } = fixture(t, () => {}, 10);
  await assert.rejects(run(options()), /timed out/);
});
