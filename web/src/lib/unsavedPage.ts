/** Each unsaved owner keeps its own claim; the latest claim supplies the leave question. */
const claims = new Map<number, string>();
let nextClaim = 0;

const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };

export function holdUnsaved(text: string): () => void {
  const token = ++nextClaim;
  if (claims.size === 0) window.addEventListener('beforeunload', warn);
  claims.set(token, text);
  return () => {
    if (!claims.delete(token)) return;
    if (claims.size === 0) window.removeEventListener('beforeunload', warn);
  };
}

/** true = nothing is lost, or the person agreed to lose it */
export function mayLeave(ask: (text: string) => boolean = (text) => window.confirm(text)): boolean {
  if (claims.size === 0) return true;
  const question = Array.from(claims.values()).at(-1)!;
  if (!ask(question)) return false;
  claims.clear();
  window.removeEventListener('beforeunload', warn);
  return true;
}
