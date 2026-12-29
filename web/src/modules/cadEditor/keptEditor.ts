/** The editor keeps its own start page in the browser (its service worker), with the headers of the day it was kept.  Pages kept before
 *  release 52 carry `X-Frame-Options`, and the browser then refuses the editor beside the chat although the server allows it now.  The kept
 *  page is replaced by the server's one, only when both are the same page: the build the browser holds stays whole. */
type Store = Pick<CacheStorage, 'keys' | 'open'>;

export async function renewKeptEditor(editor: string, store: Store | undefined = globalThis.caches, get: typeof fetch = (...a) => fetch(...a)): Promise<number> {
  let renewed = 0;
  try {
    for (const name of store ? await store.keys() : []) {
      if (!name.startsWith(`solidcraft-app ${editor} `)) continue;
      const kept = await store!.open(name);
      const key = (await kept.keys()).find((q) => new URL(q.url).pathname === `${editor}index.html`);
      const old = key && await kept.match(key);
      if (!key || !old?.headers.get('x-frame-options')) continue;
      const now = await get(`${editor}index.html`, { cache: 'no-store' });
      if (!now.ok || await now.clone().text() !== await old.text()) continue;
      await kept.put(key, now);
      renewed += 1;
    }
  } catch { /* no store, or no network: the editor starts as it did */ }
  return renewed;
}
