import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import { transformWithEsbuild } from 'vite';

// Compile the real clients, replacing only their external session dependencies.
const storage = new Map();
const localStorage = {
  getItem: (key) => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, value),
  removeItem: (key) => storage.delete(key),
};
async function loadClient(path, dependencies = {}) {
  const { code } = await transformWithEsbuild(await readFile(path, 'utf8'), path, {
    format: 'cjs',
    define: {
      'import.meta.env.DEV': 'false',
      'import.meta.env.VITE_API_URL': 'undefined',
      'import.meta.env.VITE_BACKEND_URL': 'undefined',
    },
  });
  const module = { exports: {} };
  vm.runInNewContext(code, {
    module, exports: module.exports,
    require: (name) => {
      if (!(name in dependencies)) throw new Error('Unexpected dependency: ' + name);
      return dependencies[name];
    },
    console, URLSearchParams, URL, atob, btoa, setTimeout, clearTimeout, localStorage,
    fetch: (...args) => globalThis.fetch(...args),
  }, { filename: path });
  return module.exports;
}
const sessionSource = { auth: {} };
const { SecureAPI } = await loadClient('src/lib/secureApi.ts', {
  './supabase': { supabase: sessionSource },
  '../utils/sessionManager': { sessionManager: {} },
  '../utils/apiErrorHandler': {},
});
const { localAuthClient } = await loadClient('src/lib/localAuthClient.ts');
const originalFetch = globalThis.fetch;
afterEach(() => {
  SecureAPI.setAccessToken(null);
  globalThis.fetch = originalFetch;
});

function token(tenant) {
  return 'header.' + Buffer.from(JSON.stringify({ sub: tenant, email: tenant + '@example.com',
    app_metadata: { tenant_id: tenant } })).toString('base64url') + '.signature';
}
function summary(total) {
  return { property_id: 'prop-001', total_revenue: total, currency: 'USD', reservations_count: 1 };
}
const jsonResponse = (value, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { 'Content-Type': 'application/json' },
});
const nextTurn = () => new Promise((resolve) => setImmediate(resolve));
async function until(predicate) {
  const deadline = Date.now() + 2000;
  while (!predicate()) {
    if (Date.now() > deadline) throw new Error('Timed out waiting for the request to start');
    await nextTurn();
  }
}

test('a late response cannot repopulate cache after A → B → A', async () => {
  SecureAPI.setAccessToken(token('tenant-a'));
  let release;
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    if (calls === 1) return new Promise((resolve) => { release = resolve; });
    return jsonResponse(summary('2250.00'));
  };
  const old = SecureAPI.getDashboardSummary('prop-001', { month: 3, year: 2024 });
  const rejected = assert.rejects(old, /Session changed/);
  await until(() => release);
  SecureAPI.setAccessToken(token('tenant-b'));
  SecureAPI.setAccessToken(token('tenant-a'));
  release(jsonResponse(summary('77.00')));
  await rejected;
  assert.equal((await SecureAPI.getDashboardSummary('prop-001', { month: 3, year: 2024 })).total_revenue, '2250.00');
  assert.equal(calls, 2);
});

test('retry does not send an old request under the new account', async () => {
  SecureAPI.setAccessToken(token('tenant-a'));
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    return jsonResponse({ detail: 'Temporary outage' }, 503);
  };
  const old = SecureAPI.getDashboardSummary('prop-001');
  const rejected = assert.rejects(old, /Session changed/);
  await until(() => calls > 0);
  await nextTurn(); // Let the first failure enter its retry delay.
  SecureAPI.setAccessToken(token('tenant-b'));
  await rejected;
  assert.equal(calls, 1);
});

test('normal requests still deduplicate and cache exact string totals', async () => {
  SecureAPI.setAccessToken(token('tenant-a'));
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    await nextTurn();
    return jsonResponse(summary('1.01'));
  };
  const results = await Promise.all([SecureAPI.getDashboardSummary('prop-001'), SecureAPI.getDashboardSummary('prop-001')]);
  assert.equal(results[0].total_revenue, '1.01');
  assert.equal(results[1].total_revenue, '1.01');
  assert.equal((await SecureAPI.getDashboardSummary('prop-001')).total_revenue, '1.01');
  assert.equal(calls, 1);
});

test('local login and getUser provide the response shape used by AuthContext', async () => {
  const user = { id: 'sunset', email: 'sunset@propertyflow.com', tenant_id: 'tenant-a' };
  globalThis.fetch = async (url) => jsonResponse(url.endsWith('/login') ? { access_token: token('tenant-a'), user } : user);
  const result = await localAuthClient.signInWithPassword({ email: user.email, password: 'client_a_2024' });
  assert.equal(result.error, null);
  assert.equal(result.data.session.user.tenant_id, 'tenant-a');
  assert.equal((await localAuthClient.getUser()).data.user.id, 'sunset');
});

test('an old session validation cannot sign out a newly signed-in account', async () => {
  globalThis.fetch = async () => jsonResponse({ access_token: token('tenant-a'),
    user: { id: 'sunset', email: 'sunset@propertyflow.com', tenant_id: 'tenant-a' } });
  await localAuthClient.signInWithPassword({ email: 'sunset@propertyflow.com', password: 'client_a_2024' });
  let release;
  globalThis.fetch = async (url) => {
    if (url.endsWith('/login')) return jsonResponse({ access_token: token('tenant-b'),
      user: { id: 'ocean', email: 'ocean@propertyflow.com', tenant_id: 'tenant-b' } });
    return new Promise((resolve) => { release = resolve; });
  };
  const oldValidation = localAuthClient.getSession();
  await until(() => release);
  await localAuthClient.signInWithPassword({ email: 'ocean@propertyflow.com', password: 'client_b_2024' });
  release(jsonResponse({ detail: 'Expired' }, 401));
  assert.equal((await oldValidation).data.session.user.id, 'ocean');
});

test('a late session lookup cannot overwrite a newly selected account token', async () => {
  SecureAPI.setAccessToken(null);
  let release;
  sessionSource.auth.getSession = () => new Promise((resolve) => { release = resolve; });
  const old = SecureAPI.getDashboardSummary('prop-001');
  const rejected = assert.rejects(old, /Session changed/);
  await until(() => release);
  const oceanToken = token('tenant-b');
  SecureAPI.setAccessToken(oceanToken);
  release({ data: { session: { access_token: token('tenant-a') } } });
  await rejected;
  globalThis.fetch = async (_url, options) => {
    assert.equal(options.headers.Authorization, 'Bearer ' + oceanToken);
    return jsonResponse(summary('0.00'));
  };
  assert.equal((await SecureAPI.getDashboardSummary('prop-001')).total_revenue, '0.00');
});

test('emergency session clear also discards requests already in flight', async () => {
  SecureAPI.setAccessToken(token('tenant-a'));
  let release;
  globalThis.fetch = () => new Promise((resolve) => { release = resolve; });
  const old = SecureAPI.getDashboardSummary('prop-001');
  const rejected = assert.rejects(old, /Session changed/);
  await until(() => release);
  SecureAPI.emergencySecurityClear();
  release(jsonResponse(summary('2250.00')));
  await rejected;
});
