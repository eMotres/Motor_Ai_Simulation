/** One page in the app that holds changes nobody has saved: whoever is about to take it away asks first.  A page sets its question with
 *  `holdUnsaved` and takes it back with the function it gets. */
let question: string | null = null;

const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };

export function holdUnsaved(text: string): () => void {
  question = text;
  window.addEventListener('beforeunload', warn);
  return () => { if (question === text) question = null; window.removeEventListener('beforeunload', warn); };
}

/** true = nothing is lost, or the person agreed to lose it */
export function mayLeave(ask: (text: string) => boolean = (text) => window.confirm(text)): boolean {
  if (question === null) return true;
  if (!ask(question)) return false;
  question = null;
  return true;
}
