const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const vm = require('node:vm');

const source = readFileSync(resolve(__dirname, '../infra/auth0/actions/provision-user.js'), 'utf8');
const uuid = '00000000-0000-0000-0000-000000000001';

function scenario(metadata = {}, responses = []) {
  const calls = [], claims = [], updates = [], denied = [];
  const context = {
    exports: {}, AbortSignal, console: { log() {} },
    fetch: async (url, init) => { calls.push({ url, init }); return responses.shift(); },
  };
  vm.runInNewContext(source, context);
  const event = {
    user: { user_id: 'auth0|example', email: 'example@example.com', email_verified: true, app_metadata: metadata },
    secrets: { AUTH0_DOMAIN: 'tenant.invalid', FLOWFORM_API_URL: 'https://api.invalid', FLOWFORM_AUDIENCE: 'flowform', PROVISIONER_CLIENT_ID: 'client', PROVISIONER_CLIENT_SECRET: 'secret' },
  };
  const api = {
    cache: { get() { return undefined; }, set() {} },
    user: { setAppMetadata: (...args) => updates.push(args) },
    access: { deny: (...args) => denied.push(args) },
    accessToken: { setCustomClaim: (...args) => claims.push(args) },
  };
  return { calls, claims, updates, denied, event, api, run: () => context.exports.onExecutePostLogin(event, api) };
}

test('valid migrated UUID is reused without network calls', async () => {
  const s = scenario({ user_id: uuid });
  await s.run();
  assert.equal(s.calls.length, 0);
  assert.deepEqual(s.claims, [['https://flow-form.com.au/user_id', uuid]]);
});

test('legacy numeric metadata is provisioned and replaced with the database UUID', async () => {
  const s = scenario({ user_id: 12 }, [
    { ok: true, json: async () => ({ access_token: 'machine-token', expires_in: 3600 }) },
    { ok: true, json: async () => ({ user_id: uuid }) },
  ]);
  await s.run();
  assert.deepEqual(s.updates, [['user_id', uuid]]);
  assert.equal(s.calls[1].url, 'https://api.invalid/users/provision');
  assert.equal(s.calls[1].init.headers.Authorization, 'Bearer machine-token');
  assert.equal(JSON.parse(s.calls[1].init.body).auth0_user_id, 'auth0|example');
  assert.equal(s.denied.length, 0);
});

test('environment-specific metadata key and configured claim are respected', async () => {
  const s = scenario({ staging_user: uuid, user_id: 'old' });
  s.event.secrets.FLOWFORM_USER_ID_METADATA_KEY = 'staging_user';
  s.event.secrets.FLOWFORM_USER_ID_CLAIM = 'https://example.com/user_id';
  await s.run();
  assert.deepEqual(s.claims, [['https://example.com/user_id', uuid]]);
  assert.equal(s.calls.length, 0);
});

test('failed provisioning denies login without issuing a claim', async () => {
  const s = scenario({}, [{ ok: false, status: 503 }]);
  await s.run();
  assert.equal(s.denied.length, 1);
  assert.equal(s.claims.length, 0);
  assert.equal(s.updates.length, 0);
});

test('invalid provision response cannot become an access-token claim', async () => {
  const s = scenario({}, [
    { ok: true, json: async () => ({ access_token: 'machine-token', expires_in: 3600 }) },
    { ok: true, json: async () => ({ user_id: 'numeric-or-malformed-id' }) },
  ]);
  await s.run();
  assert.equal(s.denied.length, 1);
  assert.equal(s.claims.length, 0);
});
