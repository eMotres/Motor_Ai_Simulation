// What a 3-D run of the motor in work would be: asked in one way by Electromagnetic 3D, which starts the run, and by Mesh > 3D, which shows and changes its mesh.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { activeDuty } from '../../lib/dutySettings';
import { oneOf } from '../../lib/viewMemory';
import { useRememberedView } from '../../lib/useRememberedView';
import { fetchDesignation } from '../common/MotorDesignation';
import { fetchPlan, mark2d } from './run3dApi';
import { RequestError } from './requestError';
import { choiceOf, clean3dSettings, editablePlan, heatingMode, keptSettings, presetIn, problemText, settingsOf, withChoice, type HeatingMode, type Plan, type Settings } from './run3dModel';

export const PRESETS = ['quick', 'final'] as const;
export const words = (e: unknown): string => (e instanceof Error ? e.message : String(e));
export const refusal = (t: Parameters<typeof problemText>[0], e: unknown): string => (e instanceof RequestError && e.problems.length ? e.problems.map((p) => problemText(t, p)).join('; ') : words(e));
/** The sizes are in millimetres and fit one motor: they are kept with its name. */
const motorNow = (): string => { const d = activeDuty(); return `${d?.die ?? ''}\n${d?.config ?? ''}`; };

export interface Run3DPlan {
  plan: Plan | null; error: string | null; reload: () => void; preset: 'quick' | 'final';
  /** the preset in work, whatever the sizes of the mesh; null when another number of angles was typed */
  choice: 'quick' | 'final' | null; settings: Settings | null; heating: HeatingMode;
  changeHeating: (mode: HeatingMode) => void;
  choose: (preset: 'quick' | 'final') => void; change: (s: Settings) => void; die: string; config: string;
  /** the motor by its standard designation, as in the header; the stored names when it has none */
  title: string;
}
export function useRun3DPlan(includeHeating = false): Run3DPlan {
  const { t } = useTranslation('field3d');
  const [preset, setPreset] = useRememberedView<'quick' | 'final'>('static3d.run.preset', 'quick', oneOf(PRESETS));
  const [heating, setHeating] = useRememberedView<HeatingMode>('static3d.run.heating', 'off', (raw) => typeof raw === 'string' && ['off', 'steady', 'continuous'].includes(raw) ? raw as HeatingMode : null);
  const [kept, setKept] = useRememberedView('static3d.run.settings', null, keptSettings), motor = motorNow(), settings = settingsOf(kept, motor);
  const [plan, setPlan] = useState<Plan | null>(null), [planError, setPlanError] = useState<string | null>(null);
  const planSeq = useRef(0), asked2d = useRef('');
  const reload = useCallback(() => {
    const n = ++planSeq.current; asked2d.current = mark2d();
    fetchPlan(preset, settings, includeHeating ? heating : 'off').then((p) => { if (n === planSeq.current) { setPlan(editablePlan(p, preset, settings, includeHeating ? heating : 'off')); setPlanError(null); } }).catch((e: unknown) => { if (n === planSeq.current) setPlanError(refusal(t, e)); });
  }, [preset, settings, heating, includeHeating, t]);
  useEffect(() => { reload(); }, [reload]);
  // the 2-D side changes under this page too: the point menu in the header, a run that writes its point back, another window
  useEffect(() => { const id = window.setInterval(() => { if (document.visibilityState === 'visible' && mark2d() !== asked2d.current) reload(); }, 1000); return () => window.clearInterval(id); }, [reload]);

  const die = plan?.inputs.die ?? '', config = plan?.inputs.config ?? '', [named, setNamed] = useState<{ of: string; is: string | null }>({ of: '', is: null });
  useEffect(() => { let live = true; if (die && config) void fetchDesignation(die, config).then((a) => { if (live) setNamed({ of: `${die}\n${config}`, is: a?.complete && a.designation ? (a.built?.designation ?? a.designation) : null }); }); return () => { live = false; }; }, [die, config]);
  const title = (named.of === `${die}\n${config}` ? named.is : null) ?? [die, config].filter(Boolean).join(' ');
  const change = useCallback((s: Settings) => { const clean = clean3dSettings(s) ?? {}; const p = plan && presetIn(plan, clean); if (p) { setKept(null); setPreset(p); } else setKept({ of: motorNow(), s: clean }); }, [plan, setKept, setPreset]);
  const changeHeating = useCallback((mode: HeatingMode) => setHeating(heatingMode(mode)), [setHeating]);
  const choose = useCallback((p: 'quick' | 'final') => { if (plan && settings) change(withChoice(plan, p)); else setPreset(p); }, [plan, settings, change, setPreset]);
  const choice = settings === null ? preset : plan ? choiceOf(plan) : null;
  return useMemo(() => ({ plan, error: planError, reload, preset, choice, settings, heating, changeHeating, choose, change, die, config, title }), [plan, planError, reload, preset, choice, settings, heating, changeHeating, choose, change, die, config, title]);
}
