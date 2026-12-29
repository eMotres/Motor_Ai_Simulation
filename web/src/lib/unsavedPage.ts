/** Each unsaved owner keeps its own claim; the latest claim supplies the leave question. */
const claims = new Map<number, string>();
/** Who holds the browser's own question: a page keeps it until it takes its claim back, also after the person agreed to leave. */
const holders = new Set<number>();
let nextClaim = 0;

const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };

export function holdUnsaved(text: string): () => void {
  const token = ++nextClaim;
  if (holders.size === 0) window.addEventListener('beforeunload', warn);
  holders.add(token); claims.set(token, text);
  return () => {
    claims.delete(token);
    if (holders.delete(token) && holders.size === 0) window.removeEventListener('beforeunload', warn);
  };
}

/** true = nothing is lost, or the person agreed to lose it */
export function mayLeave(ask: (text: string) => boolean = (text) => window.confirm(text)): boolean {
  if (claims.size === 0) return true;
  const question = Array.from(claims.values()).at(-1)!;
  if (!ask(question)) return false;
  claims.clear();
  return true;
}

/** The current question without answering it; framed navigation uses its own dialog. */
export function unsavedQuestion(): string | null {
  return Array.from(claims.values()).at(-1) ?? null;
}
