import { Fragment, type ReactNode } from 'react';
import { Box, Button, Chip, MenuItem, Select, Tooltip } from '@mui/material';
import CheckIcon from '@mui/icons-material/Check';
import CloseIcon from '@mui/icons-material/Close';
import ScheduleIcon from '@mui/icons-material/Schedule';
import { useNarrow } from '../../../components/common/useNarrow';
import { variantKey } from '../motorGroups';
import type { ActivityRow } from '../projectActivity';
import { GROUPS, awaited, awaitedCount, cellFigure, cellTip, deltaText, motorSize, requiredText, requirementLabel, verdict } from '../requirementCheck';
import type { ProjectRequirements, RequirementCell, RequirementRow } from '../requirementCheck';
import type { ProjectMotor } from '../types';

type T = (key: string, o?: Record<string, unknown>) => string;
const GOOD = '#16a34a', BAD = '#dc2626';
const TONE = { good: { color: GOOD, bgcolor: 'rgba(22,163,74,0.12)' }, bad: { color: BAD, bgcolor: 'rgba(220,38,38,0.10)' }, open: { color: 'var(--text-1)', bgcolor: 'rgba(120,120,120,0.14)' } } as const;
const LINE = '1px solid var(--line-soft)';

/** One figure against its requirement: the mark, the value, and by how much. */
function Cell({ cell, row, due, narrow, t }: { cell: RequirementCell | undefined; row: RequirementRow; due: string | null; narrow: boolean; t: T }) {
  const state = cell?.state ?? 'not_computed';
  const waiting = state === 'not_computed' && due !== null;
  const bad = state === 'not_met';
  const tip = cell ? cellTip(cell, t) : '';
  const shown = cell ? cellFigure(cell, row.unit) : null, pair = !!cell && 'value2' in cell;
  const icon = state === 'met' ? <CheckIcon titleAccess={t('requirements.met')} sx={{ fontSize: 16, color: GOOD }} />
    : bad ? <CloseIcon titleAccess={t('requirements.notMetOne')} sx={{ fontSize: 16, color: BAD }} />
      : waiting ? <ScheduleIcon sx={{ fontSize: 15, color: 'var(--text-3)' }} /> : null;
  const body = <Box sx={{ display: 'grid', gridTemplateColumns: narrow ? '18px 1fr' : pair ? '20px auto 1fr' : '20px 78px 1fr', alignItems: 'center', columnGap: 0.75, fontVariantNumeric: 'tabular-nums' }}>
    <Box sx={{ display: 'flex' }}>{icon}</Box>
    {cell && shown !== null
      ? <><Box sx={{ textAlign: narrow ? 'left' : 'right', whiteSpace: 'nowrap', fontWeight: state === 'open' ? 400 : 600, color: state === 'open' ? 'var(--text-2)' : 'var(--text-0)' }}>{shown}</Box>
        <Box sx={{ pl: narrow ? 0 : 1, gridColumn: narrow ? 2 : undefined, fontSize: 12, whiteSpace: 'nowrap', color: bad ? BAD : 'var(--text-3)', fontWeight: bad ? 600 : 400 }}>{cell.note === 'active_part_only' || cell.note === 'active_part' ? t('requirements.activeOnly') : deltaText(cell)}</Box></>
      : <Box sx={{ gridColumn: narrow ? 2 : '2 / 4', fontSize: 12, color: 'var(--text-3)' }}>{waiting ? (due ? t('requirements.ready', { time: due }) : t('requirements.computing')) : t('requirements.notComputed')}</Box>}
  </Box>;
  return <Box component="td" data-state={state} sx={{ px: 1.25, py: 0.6, borderLeft: LINE, borderBottom: LINE, bgcolor: bad ? 'rgba(220,38,38,0.05)' : undefined }}>
    {tip ? <Tooltip title={tip} placement="top-start">{body}</Tooltip> : body}
  </Box>;
}

/** Every requirement of the specification beside the computed value of every motor of the project (staff only: the server sends the
 *  check to nobody else).  `motors` come best first; on a phone one motor at a time, chosen in the head. */
export function RequirementTable({ requirements, motors, picked, onPick, onOpen, actions, activity, t }: {
  requirements: ProjectRequirements; motors: ProjectMotor[]; picked: ProjectMotor; onPick: (m: ProjectMotor) => void; onOpen: (m: ProjectMotor) => void;
  actions: (m: ProjectMotor) => ReactNode; activity: ActivityRow[]; t: T;
}) {
  const narrow = useNarrow();
  const shown = narrow ? [picked] : motors;
  const now = Date.now();
  const name = (m: ProjectMotor) => `${m.die} / ${m.config}`;
  const sticky = narrow ? {} : { position: 'sticky', left: 0, zIndex: 1 } as const;
  const head = (m: ProjectMotor) => {
    const v = verdict(m.requirements, awaitedCount(activity, m, requirements.rows), t);
    return <Box component="th" key={variantKey(m)} data-testid="requirement-motor" sx={{ p: 1.25, textAlign: 'left', verticalAlign: 'top', borderLeft: LINE, borderBottom: LINE, fontWeight: 400 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
        {narrow && motors.length > 1
          ? <Select size="small" value={variantKey(m)} onChange={(e) => { const next = motors.find((x) => variantKey(x) === e.target.value); if (next) onPick(next); }} inputProps={{ 'aria-label': t('requirements.motor') }} sx={{ fontWeight: 700, maxWidth: '100%' }}>
            {motors.map((x) => <MenuItem key={variantKey(x)} value={variantKey(x)}>{name(x)}</MenuItem>)}
          </Select>
          : <Box sx={{ fontSize: 13, fontWeight: 700, color: 'var(--text-0)', overflowWrap: 'anywhere' }}>{name(m)}</Box>}
        <Chip size="small" label={v.text} data-testid="requirement-verdict" sx={{ height: 20, fontSize: 11, fontWeight: 600, ...TONE[v.tone] }} />
      </Box>
      <Box sx={{ mt: 0.4, fontSize: 12, color: 'var(--text-2)' }}>{motorSize(m, t)}</Box>
      <Box sx={{ mt: 0.75, display: 'flex', alignItems: 'center', gap: 0.5, flexWrap: 'wrap' }}>{actions(m)}<Button size="small" disabled={m.can_open_configure === false && !m.can_open_points} onClick={() => onOpen(m)}>{t('requirements.openMotor')}</Button></Box>
    </Box>;
  };
  return <Box data-testid="requirement-table" sx={{ mb: 2, fontSize: 13, border: LINE, borderRadius: 1.5, bgcolor: 'var(--panel)', overflowX: 'auto' }}>
    <Box component="table" sx={{ width: '100%', borderCollapse: 'separate', borderSpacing: 0, fontSize: 13, color: 'var(--text-1)', '& tbody tr:last-of-type td': { borderBottom: 'none' } }}>
      <thead>
        {narrow && <tr><Box component="th" colSpan={3} sx={{ p: 0, '& > *': { width: '100%' } }}>{<Box component="table" sx={{ width: '100%', borderSpacing: 0 }}><tbody><tr>{head(picked)}</tr></tbody></Box>}</Box></tr>}
        <tr>
          <Box component="th" sx={{ ...sticky, bgcolor: 'var(--panel)', p: 1.25, textAlign: 'left', verticalAlign: 'bottom', borderBottom: LINE, fontSize: 12, color: 'var(--text-2)', minWidth: narrow ? 0 : 230 }}>
            <Tooltip title={t('requirements.tip', { source: requirements.source })}><span>{t('requirements.requirement')}</span></Tooltip></Box>
          <Box component="th" sx={{ p: 1.25, textAlign: 'right', verticalAlign: 'bottom', borderBottom: LINE, fontSize: 12, color: 'var(--text-2)', minWidth: narrow ? 0 : 110 }}>{t('requirements.required')}</Box>
          {narrow ? <Box component="th" sx={{ p: 1.25, textAlign: 'left', borderLeft: LINE, borderBottom: LINE, fontSize: 12, color: 'var(--text-2)' }}>{t('requirements.computed')}</Box> : shown.map(head)}
        </tr>
      </thead>
      <tbody>
        {GROUPS.map((group) => {
          const rows = requirements.rows.filter((r) => r.group === group);
          return rows.length > 0 && <Fragment key={group}>
            <tr><Box component="td" colSpan={2 + shown.length} sx={{ px: 1.25, py: 0.6, fontSize: 11.5, fontWeight: 700, color: 'var(--text-2)', bgcolor: 'var(--panel-2)', borderBottom: LINE }}>{t(`requirements.group.${group}`)}</Box></tr>
            {rows.map((row) => <tr key={row.id} data-testid="requirement-row">
              <Box component="td" sx={{ ...sticky, bgcolor: 'var(--panel)', px: 1.25, py: 0.6, borderBottom: LINE }}>{requirementLabel(row, t)}</Box>
              <Box component="td" sx={{ px: 1.25, py: 0.6, borderBottom: LINE, textAlign: 'right', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums', fontWeight: row.required === null ? 400 : 600, color: row.required === null ? 'var(--text-3)' : 'var(--text-0)' }}>{requiredText(row, t)}</Box>
              {shown.map((m) => <Cell key={variantKey(m)} cell={m.requirements?.cells[row.id]} row={row} due={awaited(activity, m, row, now)} narrow={narrow} t={t} />)}
            </tr>)}
          </Fragment>;
        })}
      </tbody>
    </Box>
  </Box>;
}
