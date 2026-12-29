/** Serial navigation from the chat. Each accepted request is answered with the page actually shown. */
export function framedNavigator(steps: {
  current: () => string;
  report: () => string;
  active: () => boolean;
  question: () => string | null;
  ask: (text: string) => Promise<boolean>;
  accept: () => void;
  release: () => Promise<boolean>;
  open: (path: string) => void;
  send: (message: { aerostatorAsks: true } | { aerostatorPage: string; opens?: true }) => void;
}) {
  let latest = 0;
  let chain = Promise.resolve();
  return (path: string): Promise<void> => {
    const request = ++latest;
    const run = async () => {
      const old = steps.current();
      let asked = false;
      const answer = () => steps.send({ aerostatorPage: steps.report(), ...(!asked ? { opens: true as const } : {}) });
      if (!steps.active()) return;
      if (request !== latest || path === old) { answer(); return; }
      const question = steps.question();
      let accepted = false;
      if (question) {
        asked = true;
        steps.send({ aerostatorAsks: true });
        let agreed = false;
        try { agreed = await steps.ask(question); } catch { /* a closed dialog is a refusal */ }
        if (!agreed || request !== latest || !steps.active()) { if (steps.active()) answer(); return; }
        accepted = true;
      }
      if (request !== latest) { if (steps.active()) answer(); return; }
      let released = false;
      try { released = await steps.release(); } catch { /* keep the old page */ }
      if (!released || request !== latest || !steps.active()) {
        if (steps.active()) answer();
        return;
      }
      try { steps.open(path); } catch { answer(); return; }
      if (accepted) steps.accept();
      answer();
    };
    const pending = chain.then(run, run);
    chain = pending.catch(() => { /* unexpected failure cannot block later requests */ });
    return pending;
  };
}
