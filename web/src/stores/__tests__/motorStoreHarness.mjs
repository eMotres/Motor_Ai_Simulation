// The REAL motorStore in node: bundled with esbuild, only the browser-bound neighbours (sign-in, i18n, the fetch interceptor)
// replaced.  `serve` answers the requests, `calls` and `events` record what the store sent and announced.
import { fileURLToPath } from 'node:url';

class Storage {
  values = new Map();
  getItem(k) { return this.values.has(k) ? this.values.get(k) : null; }
  setItem(k, v) { this.values.set(k, String(v)); }
  removeItem(k) { this.values.delete(k); }
  clear() { this.values.clear(); }
  key(i) { return [...this.values.keys()][i] ?? null; }
  get length() { return this.values.size; }
}

export const calls = [];
export const events = [];
let answer = () => null;
/** (method, path, body) => { status?, json } ; null = 404 */
export const serve = (fn) => { answer = fn; };
export const reset = () => { calls.length = 0; events.length = 0; localStorage.clear(); };
export const sent = (method, path) => calls.filter((c) => c.method === method && c.path === path);

globalThis.localStorage = new Storage();
globalThis.window = {
  localStorage: globalThis.localStorage,
  dispatchEvent: (e) => { events.push({ type: e.type, detail: e.detail }); return true; },
  addEventListener() {}, removeEventListener() {},
};
globalThis.__storeWriter = true;
globalThis.fetch = async (url, init = {}) => {
  const u = new URL(String(url));
  const method = (init.method ?? 'GET').toUpperCase();
  const body = init.body ? JSON.parse(init.body) : undefined;
  calls.push({ method, path: u.pathname, query: Object.fromEntries(u.searchParams), body });
  const a = await answer(method, u.pathname, body, Object.fromEntries(u.searchParams));
  const status = a?.status ?? (a ? 200 : 404);
  return new Response(JSON.stringify(a?.json ?? {}), { status, headers: { 'Content-Type': 'application/json' } });
};

/** The namespace of a REAL module, `entry` relative to this file; several entries share ONE copy of their neighbours, as on the page. */
export async function loadModule(...entries) {
  const { build } = await import('esbuild');
  const stubs = {
    localAuth: `export const canWriteServer = () => globalThis.__storeWriter;
      export const getStoredUser = () => ({ email: 'a@example.com' }); export const getStoredToken = () => 't';`,
    apiAuth: `export const setGeoGetter = () => {}; export const currentGeoJson = () => globalThis.__geoCopy ?? null;
      export const currentMatJson = () => null;`,
    nsT: 'export const nsT = () => (key) => key;',
  };
  const out = await build({
    stdin: {
      contents: entries.map((e) => `export * from ${JSON.stringify(e)};`).join('\n'),
      resolveDir: fileURLToPath(new URL('.', import.meta.url)), loader: 'ts',
    },
    bundle: true, platform: 'node', format: 'esm', write: false, logLevel: 'silent',
    define: { 'import.meta.env': JSON.stringify({ VITE_API_URL: 'http://test-api' }) },
    plugins: [{
      name: 'store-harness',
      setup(b) {
        b.onResolve({ filter: /\/(localAuth|apiAuth|nsT)$/ }, (a) => ({ path: a.path.split('/').pop(), namespace: 'stub' }));
        b.onLoad({ filter: /.*/, namespace: 'stub' }, (a) => ({ contents: stubs[a.path], loader: 'js' }));
      },
    }],
  });
  const js = out.outputFiles[0].text;
  return import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`);
}

export const loadStore = async () => (await loadModule('../motorStore.ts')).useMotorStore;
