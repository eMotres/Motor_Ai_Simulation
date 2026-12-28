// The rows of the 3-D settings: the calculation page and Mesh > 3D each show their own of them, made in one way.
import React, { useEffect, useState } from 'react';
import { MenuItem, Select, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { Row } from './run3dUi';
import { idle, problemText, shown, typed, type Plan, type Settings } from './run3dModel';

export const NumberBox: React.FC<{ value: string | number; error?: string; disabled?: boolean; label: string; width?: number; onCommit: (v: number | string) => void }> = ({ value, error, disabled, label, width = 78, onCommit }) => {
  const [text, setText] = useState(String(value));
  useEffect(() => { setText(String(value)); }, [value]);
  const commit = (): void => { if (text !== String(value)) onCommit(typed(text)); };
  return <TextField size="small" value={text} error={!!error} disabled={disabled} title={error} onChange={(e) => setText(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
    slotProps={{ htmlInput: { 'aria-label': label, inputMode: 'decimal', style: { textAlign: 'right' } } }} sx={{ width }} />;
};

type Unit = string;
export interface SettingRows {
  choice: (k: string, all: readonly (string | number)[], have: readonly (string | number)[]) => React.ReactNode;
  box: (k: string, unit?: Unit) => React.ReactNode;
  several: (label: string, all: string[], unit?: Unit) => React.ReactNode;
  say: (field: string) => string | undefined;
  set: (k: string, v: string | number) => void;
}
export function useSettingRows(plan: Plan | null, onChange: (s: Settings) => void, effectiveSolve?: string): SettingRows | null {
  const { t } = useTranslation('field3d');
  if (!plan) return null;
  const s = plan.settings, caps = plan.capabilities, solve = effectiveSolve ?? String(s.solve_type), of = (f: string) => plan.problems.find((p) => p.field === f);
  const say = (f: string): string | undefined => { const p = of(f); return p && problemText(t, p); };
  const why = (f: string): string | undefined => { const w = idle(f, solve, caps); return w ? t(`idle.${w}`) : undefined; };
  const set = (k: string, v: string | number): void => onChange({ ...s, [k]: v });
  const choice = (k: string, all: readonly (string | number)[], have: readonly (string | number)[]): React.ReactNode => (
    <Row label={t(`set.${k}`)} tip={why(k) ?? t(`tip.${k}`)} muted={!!why(k)}>
      <Select size="small" value={String(s[k] ?? '')} disabled={!!why(k)} error={!!of(k)} onChange={(e) => set(k, k === 'element_order' ? Number(e.target.value) : e.target.value)}
        inputProps={{ 'aria-label': t(`set.${k}`) }} sx={{ maxWidth: 178 }}>
        {all.map((v) => <MenuItem key={v} value={String(v)} disabled={!have.includes(v)}>{t(`choice.${k}.${v}`, { deg: plan.machine.sector_deg })}{have.includes(v) ? '' : ` (${t('notYet')})`}</MenuItem>)}
      </Select>
    </Row>);
  const box = (k: string, unit = ''): React.ReactNode => (
    <Row label={t(`set.${k}`)} tip={why(k) ?? t(`tip.${k}`)} muted={!!why(k)}><NumberBox label={t(`set.${k}`)} value={s[k] as number} disabled={!!why(k)} error={say(k)} onCommit={(v) => set(k, v)} /><Typography sx={{ fontSize: 13, width: 24 }}>{unit}</Typography></Row>);
  const several = (label: string, all: string[], unit = ''): React.ReactNode => { const keys = all.filter((k) => shown(k, caps)); return keys.length > 0 && (
    <Row label={t(`set.${label}`)} tip={`${t(`tip.${label}`)}${keys.some(why) ? ` ${t('idle.some', { fields: keys.filter(why).map((k) => t(`set.${k}`)).join(', ') })}` : ''}`}>
      {keys.map((k) => <NumberBox key={k} width={keys.length > 2 ? 46 : 56} label={t(`set.${k}`)} value={s[k] as number} disabled={!!why(k)} error={say(k)} onCommit={(v) => set(k, v)} />)}<Typography sx={{ fontSize: 13, width: 24 }}>{unit}</Typography>
    </Row>); };
  return { choice, box, several, say, set };
}
