// Offline regression fixture. Run with a trusted Botcrew checkout and Node 24.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

assert.equal(process.argv.length, 3, 'node examples/botcrew-review.mjs PATH_TO_BOTCREW');
const upstream = name => import(pathToFileURL(resolve(process.argv[2], 'src/lib', name)));
const { openMcpInvocation, parseToolList } = await upstream('mcp.ts');
const { modelSessionGrant } = await upstream('model-mcp-grant.ts');
const { decideToolCall } = await upstream('policy.ts');
const review = fileURLToPath(new URL('../pin-gate/review.py', import.meta.url));
const endpoint = { url: 'https://fixture.invalid/mcp', ephemeralSession: true };
const scope = { workspaceId: 'demo', seatId: 'reader' };
const binding = [scope.workspaceId, scope.seatId, endpoint.url, 'binding-version-1'];
const lookup = { name: 'lookup', description: 'Read a row', inputSchema: { type: 'object' },
  outputSchema: { type: 'object' }, annotations: { readOnlyHint: true } };
const other = { ...lookup, name: 'lookup2' };
const base = { tools: [lookup, other] };
const replace = fields => ({ tools: [{ ...lookup, ...fields }, other] });
const changed = replace({ inputSchema: { type: 'object', required: ['id'] } });
const reversed = { tools: [other, Object.fromEntries(Object.entries(lookup).reverse())] };
const dir = mkdtempSync(join(tmpdir(), 'catalog-'));
const fixture = join(dir, 'synthetic.json');

// The fixture pins the complete set, not just the requested tool. Only synthetic
// catalogs are passed to inspect. Its raw definitions never go to the console.
function revision(result, identity = binding) {
  writeFileSync(fixture, JSON.stringify(result), { mode: 0o600 });
  const run = spawnSync('python3', ['-I', '-B', review, 'inspect', fixture,
    '--identity', JSON.stringify(['v1', ...identity])], { encoding: 'utf8', timeout: 5000 });
  if (run.status === 2) return null;
  assert.equal(run.status, 0, 'checker failed');
  const rows = JSON.parse(run.stdout);
  assert.ok(rows.every(row => /^[0-9a-f]{64}$/.test(row.hash)));
  return JSON.stringify(rows.map(row => row.hash).sort());
}

const originalFetch = globalThis.fetch;
let serial = 0;
async function attempt(path, result, approved, options = {}) {
  const session = 'demo-session-opaque-' + (++serial);
  const events = [];
  let active = true, observed = null;
  const current = { ...scope, grantIsCurrent: async () => active };
  // One transport per test. Inspect the same synthetic response that discovery
  // receives, before Botcrew projects descriptors down to name/description/risk.
  globalThis.fetch = async (url, init) => {
    assert.equal(url, endpoint.url);
    const rpc = init.method === 'DELETE' ? { method: 'DELETE' } : JSON.parse(init.body);
    events.push(rpc.method);
    const headers = new Headers(init.headers);
    const reply = (value, extra = {}) => Response.json(
      { jsonrpc: '2.0', id: rpc.id, result: value }, { headers: extra });
    if (rpc.method === 'initialize') {
      assert.equal(headers.get('Mcp-Session-Id'), null);
      return reply({ protocolVersion: '2025-06-18', capabilities: { tools: {} } },
        { 'Mcp-Session-Id': session });
    }
    assert.equal(headers.get('Mcp-Session-Id'), session);
    switch (rpc.method) {
      case 'DELETE': return new Response(null, { status: 204 });
      case 'notifications/initialized': return new Response(null, { status: 202 });
      case 'tools/list':
        if (options.fail) return new Response(null, { status: 503 });
        observed = result;
        return reply(result);
      case 'tools/call':
        assert.equal(rpc.params.name, 'lookup');
        return reply({ content: [{ type: 'text', text: 'fixture-ok' }] });
      default: throw Error('unexpected method');
    }
  };
  let inv;
  try {
    const grant = path === 'model' ? modelSessionGrant(endpoint, undefined, current) : null;
    inv = grant ? await grant.open(current) : await openMcpInvocation(endpoint, undefined, current);
    if (!options.unguarded) {
      const now = revision(observed, options.binding);
      if (!now || now !== approved) return 'review';
      if (options.save) return now;
    }
    const rows = inv.tools.filter(t => t.name === 'lookup');
    assert.equal(rows.length, 1);
    const decision = decideToolCall({ tool: 'mcp:demo:lookup', risk: rows[0].risk,
      granted: true, permissionMode: 'plan', unattended: false, allowedHosts: null,
      preApproved: false }, {});
    if (decision.decision !== 'allow') return 'policy';
    if (options.revoke) active = false;
    const send = () => grant ? grant.call(inv, 'lookup', {}, current) : inv.call('lookup', {}, current);
    assert.equal(await send(), 'fixture-ok');
    await assert.rejects(send, /does not match|no longer available/);
    return 'called';
  } finally {
    try {
      if (inv) await inv.close();
    } finally {
      globalThis.fetch = originalFetch;
      assert.equal(events.filter(e => e === 'tools/list').length, 1);
      assert.equal(events.filter(e => e === 'tools/call').length, options.calls ?? 0);
      assert.equal(events.filter(e => e === 'DELETE').length, options.revoke ? 0 : 1);
    }
  }
}

try {
  const displayed = revision(base);
  assert.ok(displayed);
  const drift = [changed, replace({ outputSchema: { type: 'object', required: ['row'] } }),
    replace({ annotations: { readOnlyHint: true, idempotentHint: true } })];
  for (const row of drift)
    assert.deepEqual(parseToolList({ result: row }), parseToolList({ result: base }));
  const write = replace({ annotations: { readOnlyHint: false } });
  for (const path of ['manual', 'model']) {
    const approved = await attempt(path, reversed, displayed, { save: true });
    assert.equal(approved, displayed);
    assert.equal(await attempt(path, changed, displayed, { save: true }), 'review');
    const run = (row, opts, saved = approved) => attempt(path, row, saved, opts);
    assert.equal(await run(changed, { unguarded: true, calls: 1 }), 'called');
    assert.equal(await run(reversed, { calls: 1 }), 'called');
    const refused = [...drift, replace({ description: 'Different' }), { tools: [lookup] },
      { tools: [...base.tools, { ...lookup, name: 'extra' }] }, { tools: [lookup, lookup] },
      replace({ inputSchema: null }), replace({ name: 'renamed' })];
    for (const row of refused) assert.equal(await run(row), 'review');
    for (const index of [0, 1, 2, 3]) {
      const different = [...binding];
      different[index] += '-other';
      assert.equal(await run(base, { binding: different }), 'review');
    }
    await assert.rejects(run({ ...base, nextCursor: 'next' }), /unsupported tool list/);
    await assert.rejects(run(base, { fail: true }), /HTTP 503/);
    await assert.rejects(run(replace({ description: 'x'.repeat(1048577) })), /1 MiB/);
    await assert.rejects(run(base, { revoke: true }), /authorization changed/);
    assert.equal(await run(write, {}, revision(write)), 'policy');
    const renewed = await run(changed, { save: true }, revision(changed));
    assert.equal(renewed, revision(changed));
    assert.equal(await run(changed, { calls: 1 }, renewed), 'called');
    console.log(path + ': stale save and 18 refused dispatches, 0 calls on refusal. Control, reorder and re-review: 1 call each.');
  }
} finally {
  rmSync(dir, { recursive: true, force: true });
}
