const assert = require('node:assert/strict');
const { test } = require('node:test');
const { graphSvg, detailsHtml, routeLabel } = require('../src/route-view');

const step = (resource, target) => ({ resource, target, file: 'app/service.py', line: 12 });
const row = { route: 'get /projects/{project_id:int}/participants:app.features.participants.routes.list_participants',
  complete: false, scope: 'Boundary calls, not network requests.', notes: ['A conditional call was not expanded.'],
  paths: [{ database: 1, external: 1, exit: 'EXIT', conditions: [['needs_lookup = false']], steps: [
    step('database', 'app.features.participants.repository.list_participants'), step('external', 'app.integrations.email.send'),
  ] }] };

test('diagram uses short labels, readable route titles and theme-specific colors', () => {
  assert.equal(routeLabel(row), 'GET /projects/:project_id/participants');
  const dark = graphSvg(row), light = graphSvg(row, false);
  assert.match(dark, /DATABASE/);
  assert.match(dark, /list participants/);
  assert.match(dark, /EXTERNAL/);
  assert.match(dark, /marker-end="url\(#arrow\)"/);
  assert.doesNotMatch(dark, /app.features|app.integrations|conditional call/);
  assert.notEqual(dark, light);
  assert.match(light, /#f3f3f3/);
});

test('hover graph bounds visible paths and nodes while details retain every call and condition', () => {
  const full = { ...row, paths: Array.from({ length: 5 }, () => ({ ...row.paths[0], steps: Array.from({ length: 8 }, (_, n) => step('database', `read_${n}`)) })) };
  const compact = graphSvg(full), detail = detailsHtml(full);
  assert.match(compact, /\+2 more paths/);
  assert.match(compact, /\+5 calls/);
  assert.doesNotMatch(compact, /read 7/);
  assert.match(detail, /read_7/);
  assert.match(detail, /needs_lookup = false/);
  assert.match(detail, /conditional call/);
  assert.match(detail, /default-src 'none'/);
});

test('workspace source strings cannot inject markup into graphs or detail panels', () => {
  const unsafe = { ...row, notes: ['<script>alert(1)</script>'], paths: [{ ...row.paths[0], steps: [step('unknown', '<script>alert(1)</script>')] }] };
  assert.doesNotMatch(graphSvg(unsafe), /<script>/);
  assert.doesNotMatch(detailsHtml(unsafe), /<script>/);
  assert.match(detailsHtml(unsafe), /&lt;script&gt;/);
});
