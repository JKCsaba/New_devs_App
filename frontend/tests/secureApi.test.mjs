import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import vm from 'node:vm';
import { build } from 'vite';

// Compile the real clients, replacing only their external session dependencies.
const storage = new Map();
let storageWrites = 0;
const localStorage = {
  getItem: (key) => storage.get(key) ?? null,
  setItem: (key, value) => { storageWrites += 1; storage.set(key, value); },
  removeItem: (key) => { storageWrites += 1; storage.delete(key); },
};
async function loadClient(path, dependencies = {}, globals = {}) {
  const built = await build({
    configFile: false, publicDir: false, logLevel: 'silent',
    define: {
      'import.meta.env.DEV': 'false',
      'import.meta.env.VITE_API_URL': 'undefined',
      'import.meta.env.VITE_BACKEND_URL': 'undefined',
    },
    build: { write: false, minify: false, lib: { entry: path, formats: ['cjs'] },
      rollupOptions: { output: { inlineDynamicImports: true } } },
    plugins: [{
      name: 'test-session-provider',
      enforce: 'pre',
      resolveId(source) {
        const key = Object.keys(dependencies).find((name) =>
          source.replace(/\.ts$/, '').split('/').pop() === name.split('/').pop());
        if (key) return '\0test:' + key;
      },
      load(id) {
        if (!id.startsWith('\0test:')) return;
        const key = id.slice('\0test:'.length);
        return Object.keys(dependencies[key]).map((name) =>
          `export const ${name} = globalThis.__dependencies[${JSON.stringify(key)}][${JSON.stringify(name)}];`).join('\n');
      },
    }],
  });
  const { output } = Array.isArray(built) ? built[0] : built;
  const module = { exports: {} };
  vm.runInNewContext(output.find((chunk) => chunk.isEntry).code, {
    module, exports: module.exports,
    __dependencies: dependencies,
    console, URLSearchParams, URL, atob, btoa, setTimeout, clearTimeout, localStorage,
    fetch: (...args) => globalThis.fetch(...args),
    ...globals,
  }, { filename: path });
  return module.exports;
}
const sessionSource = { auth: {} };
const { SecureAPI } = await loadClient('src/lib/secureApi.ts', {
  './supabase': { supabase: sessionSource },
  '../utils/sessionManager': { sessionManager: {} },
  '../utils/apiErrorHandler': { withRetry: null, handleApiError: null, classifyError: null },
});
const browserWindow = new EventTarget();
const { localAuthClient } = await loadClient('src/lib/localAuthClient.ts', {}, { window: browserWindow });
const originalFetch = globalThis.fetch;
afterEach(() => {
  SecureAPI.setAccessToken(null);
  globalThis.fetch = originalFetch;
});

function token(tenant, claims = {}) {
  return 'header.' + Buffer.from(JSON.stringify({ sub: tenant, email: tenant + '@example.com',
    app_metadata: { tenant_id: tenant }, ...claims })).toString('base64url') + '.signature';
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

test('successful same-account refresh retries with the new token and caches normally', async () => {
  for (const emitsEvent of [false, true]) {
    SecureAPI.emergencySecurityClear();
    const old = token('tenant-a', { exp: 1,
      app_metadata: { tenant_id: 'tenant-a', role: 'member', permissions: { revenue: true, properties: true } } });
    const renewed = token('tenant-a', { exp: 2,
      app_metadata: { permissions: { properties: true, revenue: true }, role: 'member', tenant_id: 'tenant-a' } });
    SecureAPI.setAccessToken(old);
    let active = old;
    sessionSource.auth.getSession = async () => ({ data: { session: { access_token: active } } });
    sessionSource.auth.refreshSession = async () => {
      active = renewed;
      // Real providers may notify subscribers before the refresh promise resolves.
      if (emitsEvent) SecureAPI.setAccessToken(renewed);
      return { data: { session: { access_token: renewed } } };
    };
    let calls = 0;
    globalThis.fetch = async (_url, options) => {
      calls += 1;
      assert.equal(options.headers.Authorization, 'Bearer ' + (calls === 1 ? old : renewed));
      return calls === 1 ? jsonResponse({ detail: 'Expired' }, 401) : jsonResponse(summary('2250.00'));
    };
    const results = await Promise.all([SecureAPI.getDashboardSummary('prop-001'), SecureAPI.getDashboardSummary('prop-001')]);
    assert.equal(results[0].total_revenue, '2250.00');
    assert.equal(results[1].total_revenue, '2250.00');
    assert.equal((await SecureAPI.getDashboardSummary('prop-001')).total_revenue, '2250.00');
    assert.equal(calls, 2);
  }
});

test('logout or account changes during refresh cancel the old request, including A → B → A', async () => {
  for (const transitions of [[null], [token('tenant-b')], [token('tenant-b'), token('tenant-a')]]) {
    SecureAPI.setAccessToken(token('tenant-a'));
    let release;
    sessionSource.auth.getSession = async () => ({ data: { session: { access_token: token('tenant-a') } } });
    sessionSource.auth.refreshSession = () => new Promise((resolve) => { release = resolve; });
    let calls = 0;
    globalThis.fetch = async () => { calls += 1; return jsonResponse({ detail: 'Expired' }, 401); };
    const old = SecureAPI.getDashboardSummary('prop-001');
    const rejected = assert.rejects(old, /Session changed/);
    await until(() => release);
    transitions.forEach((value) => SecureAPI.setAccessToken(value));
    release({ data: { session: { access_token: token('tenant-a', { exp: 2 }) } } });
    await rejected;
    assert.equal(calls, 1);
  }
});

test('changed user, tenant, authorization or login session still invalidates requests', async () => {
  for (const claims of [{ sub: 'other-user' }, { session_id: 'new-login' }, { role: 'new-role' },
    { app_metadata: { tenant_id: 'tenant-b' } }]) {
    SecureAPI.setAccessToken(token('tenant-a'));
    let release;
    globalThis.fetch = () => new Promise((resolve) => { release = resolve; });
    const old = SecureAPI.getDashboardSummary('prop-001');
    const rejected = assert.rejects(old, /Session changed/);
    await until(() => release);
    SecureAPI.setAccessToken(token('tenant-a', claims));
    release(jsonResponse(summary('2250.00')));
    await rejected;
  }
});

function storedSession(tenant) {
  return { access_token: token(tenant), token_type: 'bearer',
    user: { id: tenant, email: tenant + '@example.com', tenant_id: tenant } };
}
function storageEvent(key, storageArea = localStorage) {
  browserWindow.dispatchEvent(Object.assign(new Event('storage'), { key, storageArea }));
}

test('storage changes use the latest shared session and notify without writing back', async () => {
  await localAuthClient.setSession(storedSession('tenant-a'));
  const events = [];
  const { data } = localAuthClient.onAuthStateChange((event, session) => events.push({ event, session }));
  try {
    const writes = storageWrites;
    storage.set('base360-auth-token', JSON.stringify(storedSession('tenant-b')));
    storageEvent('base360-auth-token');
    assert.equal(events.at(-1).session.user.id, 'tenant-b');
    // A queued clear event must read the newer login, not resurrect older state.
    storageEvent(null);
    assert.equal(events.at(-1).session.user.id, 'tenant-b');
    storage.delete('base360-auth-token');
    storageEvent('base360-auth-token');
    assert.equal(events.at(-1).event, 'SIGNED_OUT');
    assert.equal(events.at(-1).session, null);
    assert.equal(storageWrites, writes);
  } finally { data.subscription.unsubscribe(); }
});

test('storage clear and malformed sessions fail closed without write-back', async () => {
  for (const value of [null, '{', '{}', JSON.stringify({ access_token: 'x', user: null })]) {
    await localAuthClient.setSession(storedSession('tenant-a'));
    if (value === null) storage.clear();
    else storage.set('base360-auth-token', value);
    const writes = storageWrites;
    storageEvent(value === null ? null : 'base360-auth-token');
    assert.equal((await localAuthClient.getSession()).data.session, null);
    assert.equal(storageWrites, writes);
  }
});

test('unrelated storage and sessionStorage events leave the local session alone', async () => {
  await localAuthClient.setSession(storedSession('tenant-a'));
  storage.delete('base360-auth-token');
  storageEvent('unrelated-key');
  storageEvent('base360-auth-token', {});
  storageEvent(null, {});
  globalThis.fetch = async () => jsonResponse({});
  assert.equal((await localAuthClient.getSession()).data.session.user.id, 'tenant-a');
});

test('observed logout cannot run delayed cleanup against a newer shared login', async () => {
  const shared = new Map();
  const sharedStorage = {
    get length() { return shared.size; },
    key: (index) => [...shared.keys()][index] ?? null,
    getItem: (key) => shared.get(key) ?? null,
    setItem: (key, value) => shared.set(key, value),
    removeItem: (key) => shared.delete(key),
  };
  let listener;
  let release;
  let signOuts = 0;
  const { sessionManager } = await loadClient('src/utils/sessionManager.ts', {
    '../lib/supabase': { supabase: { auth: {
      onAuthStateChange: (callback) => { listener = callback; return {}; },
      signOut: async () => { signOuts += 1; shared.delete('base360-auth-token'); },
    } } },
    './StorageManager': { storageManager: { setContext() {}, clearContext() {}, set() {} },
      STORAGE_KEYS: { SESSION_METADATA: 'session_metadata' } },
    './StorageHealthChecker': { storageHealthChecker: {
      performHealthCheck: () => new Promise((resolve) => { release = resolve; }),
    } },
  }, { localStorage: sharedStorage, sessionStorage: { clear() {} }, setInterval: () => 0 });
  await listener('SIGNED_IN', storedSession('tenant-a'));
  shared.delete('base360-auth-token');
  let done = false;
  const cleanup = listener('SIGNED_OUT', null).then(() => { done = true; });
  await until(() => release || done);
  shared.set('base360-auth-token', 'new-ocean-session');
  await listener('SIGNED_IN', storedSession('tenant-b'));
  if (release) release({});
  await cleanup;
  assert.equal(signOuts, 0);
  assert.equal(shared.get('base360-auth-token'), 'new-ocean-session');
  assert.equal(sessionManager.getCurrentContext().user_id, 'tenant-b');
});

test('a pending provider logout cannot clear a newer login from another tab', async () => {
  await localAuthClient.setSession(storedSession('tenant-a'));
  let release;
  globalThis.fetch = async (url, options) => {
    if (url.endsWith('/logout')) {
      assert.equal(options.headers.Authorization, 'Bearer ' + token('tenant-a'));
      return new Promise((resolve) => { release = resolve; });
    }
    return jsonResponse({});
  };
  const logout = localAuthClient.signOut();
  await until(() => release);
  storage.set('base360-auth-token', JSON.stringify(storedSession('tenant-b')));
  storageEvent('base360-auth-token');
  release(jsonResponse({}));
  assert.equal((await logout).error, null);
  assert.equal((await localAuthClient.getSession()).data.session.user.id, 'tenant-b');
  assert.equal(JSON.parse(storage.get('base360-auth-token')).user.id, 'tenant-b');
});

test('startup migration preserves the local auth entry without clearing or rewriting it', async () => {
  for (const version of [null, '1.0.0', '1.1.0', 'unknown']) {
    const shared = new Map([['base360-auth-token', JSON.stringify(storedSession('tenant-b'))], ['cache_old', 'stale']]);
    if (version) shared.set('app_storage_version', version);
    const original = shared.get('base360-auth-token');
    let authWrites = 0;
    let clears = 0;
    const sharedStorage = {
      get length() { return shared.size; },
      key: (index) => [...shared.keys()][index] ?? null,
      getItem: (key) => shared.get(key) ?? null,
      setItem: (key, value) => { if (key === 'base360-auth-token') authWrites += 1; shared.set(key, value); },
      removeItem: (key) => { if (key === 'base360-auth-token') authWrites += 1; shared.delete(key); },
      clear: () => { clears += 1; shared.clear(); },
    };
    await loadClient('src/utils/localStorageManager.ts', {
      './StorageManager': { storageManager: {}, STORAGE_KEYS: {} },
      './StorageHealthChecker': { storageHealthChecker: {} },
      './StorageRecoverySystem': { storageRecoverySystem: {} },
    }, { localStorage: sharedStorage });
    assert.equal(shared.get('base360-auth-token'), original);
    assert.equal(shared.get('app_storage_version'), '2.0.0');
    assert.equal(shared.has('cache_old'), false);
    assert.equal(clears, 0);
    assert.equal(authWrites, 0);
  }
});
