// The day's ECB rates for the EUR column of the orders (see eurView.ts), asked once per page load.
import { useEffect, useState } from 'react';
import { productionApi } from './api';
import { inChina, type EurRates } from './eurView';

let cached: Promise<EurRates | null> | null = null;
/** The rates, or null: money is not shown to this viewer, he is in China, or no rate is known (then no EUR column at all). */
export function useEurRates(money: boolean): EurRates | null {
  const [fx, setFx] = useState<EurRates | null>(null);
  const want = money && !inChina(Intl.DateTimeFormat().resolvedOptions().timeZone);
  useEffect(() => {
    if (!want) return undefined;
    let active = true;
    cached ??= productionApi.eurRates().then((r) => (r.date && r.rates ? { date: r.date, rates: r.rates } : null)).catch(() => null)
      .then((r) => { if (!r) cached = null; return r; });                      // a failure is asked again the next time
    void cached.then((r) => { if (active) setFx(r); });
    return () => { active = false; };
  }, [want]);
  return want ? fx : null;
}
