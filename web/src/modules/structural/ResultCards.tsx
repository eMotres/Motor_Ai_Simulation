/** The numbers of a run: the tiles on top, the check on two meshes, the natural modes, what the supports carry, mass and checks. */
import { Box, Paper, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { fmt, modeMoves, pct } from './plain';
import { Card } from './SetupColumn';
import type { Result, Setup } from './types';

const AMBER = '#b45309';
const cell = { fontSize: 12.5, py: 0.5, px: 0.75, borderColor: 'var(--line-soft)', whiteSpace: 'nowrap' } as const;
const H: React.FC<{ children?: React.ReactNode; right?: boolean }> = ({ children, right }) => <TableCell align={right ? 'right' : 'left'} sx={{ ...cell, color: 'var(--text-2)', fontWeight: 600 }}>{children}</TableCell>;
const C: React.FC<{ children?: React.ReactNode; right?: boolean; amber?: boolean; wrap?: boolean }> = ({ children, right, amber, wrap }) => <TableCell align={right ? 'right' : 'left'} sx={{ ...cell, ...(wrap ? { whiteSpace: 'normal' } : {}), ...(amber ? { color: AMBER } : {}) }}>{children}</TableCell>;
const Scroll: React.FC<{ children: React.ReactNode }> = ({ children }) => <Box sx={{ overflowX: 'auto', mt: 0.5 }}><Table size="small">{children}</Table></Box>;

const Tile: React.FC<{ label: string; value: string; tip?: string; colour?: string; testId?: string }> = ({ label, value, tip, colour, testId }) => (
  <Tooltip title={tip ?? ''}>
    <Paper variant="outlined" data-testid={testId} sx={{ px: 1.5, py: 1, borderRadius: 2, minWidth: 0 }}>
      <Typography noWrap sx={{ fontSize: 12.5, color: colour ?? 'var(--text-2)' }}>{label}</Typography>
      <Typography noWrap sx={{ fontSize: 19, fontWeight: 700, color: colour }}>{value}</Typography>
    </Paper>
  </Tooltip>
);

export function ResultTiles({ result: r, caseIndex, names }: { result: Result; caseIndex: number; names: string[] }) {
  const { t } = useTranslation('structural');
  const c = r.fine.cases[Math.min(caseIndex, r.fine.cases.length - 1)], hz = r.fine.modes[0]?.hz;
  const bound = r.upper_bound.length > 0, of = r.fine.cases.length > 1 && c ? ` · ${c.case}` : '';
  return (
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(5, minmax(0, 1fr))' }, gap: 1.25 }} data-testid="strength-tiles">
      {hz !== undefined && <Tile label={t(bound ? 'tile.hzRigid' : 'tile.hz')} value={`${bound ? '≤ ' : ''}${fmt(hz)} Hz`} tip={bound ? t('tile.boundTip', { list: r.upper_bound.join(', ') }) : undefined} testId="tile-hz" />}
      {c && <>
        <Tile label={t('tile.safety') + of} value={c.safety === null ? '–' : fmt(c.safety, 2)} colour={c.safety !== null && c.safety < 1 ? '#dc2626' : undefined} tip={c.safety_body !== null ? t('tile.safetyTip', { body: names[c.safety_body] ?? '' }) : t('tile.noYield')} testId="tile-safety" />
        <Tile label={t('tile.stress') + of} value={`${fmt(c.stress)} MPa`} tip={t('tile.stressTip', { volume: fmt(r.fine.hot_mm3, 2), clear: fmt(r.fine.clear_mm, 2) })} testId="tile-stress" />
        <Tile label={t('tile.peak') + of} value={`${fmt(c.peak)} MPa`} colour={AMBER} tip={t('tile.peakTip')} testId="tile-peak" />
        <Tile label={t('tile.u') + of} value={`${fmt(c.u)} mm`} testId="tile-u" />
      </>}
    </Box>
  );
}

export function TwoMeshes({ result: r }: { result: Result }) {
  const { t } = useTranslation('structural');
  const many = r.fine.cases.length > 1;
  return (
    <Card title={t('twoMeshes')} tip={t('twoMeshesTip')} testId="strength-two-meshes">
      <Scroll>
        <TableHead><TableRow><H /><H right>{t('coarse')}</H><H right>{t('fine')}</H><H right>{t('change')}</H></TableRow></TableHead>
        <TableBody>
          {r.two_meshes.map((q, i) => (
            <TableRow key={i}>
              <C amber={q.what === 'peak'}>{t(`row.${q.what}`)}{many && q.case ? ` · ${q.case}` : ''}</C><C right>{fmt(q.coarse)}</C><C right>{fmt(q.fine)}</C>
              <C right amber={q.mark}>{pct(q.change)}{q.mark ? ` · ${t('dependsOnMesh')}` : ''}</C>
            </TableRow>
          ))}
          <TableRow><C>{t('row.points')}</C><C right>{fmt(r.coarse.nodes)}</C><C right>{fmt(r.fine.nodes)}</C><C /></TableRow>
        </TableBody>
      </Scroll>
    </Card>
  );
}

export function Modes({ result: r }: { result: Result }) {
  const { t } = useTranslation('structural');
  if (!r.fine.modes.length) return null;
  return (
    <Card title={t('modes')} testId="strength-modes" tip={r.upper_bound.length ? t('tile.boundTip', { list: r.upper_bound.join(', ') }) : undefined}>
      <Scroll>
        <TableHead><TableRow><H>{t('mode')}</H><H right>Hz</H><H right>{t('moves')}</H></TableRow></TableHead>
        <TableBody>{r.fine.modes.map((m, i) => { const q = modeMoves(m.share); return <TableRow key={i}><C>{i + 1}</C><C right>{r.upper_bound.length ? '≤ ' : ''}{fmt(m.hz)}</C><C right>{t(`moves_${q.key}`, { axis: q.axis })}</C></TableRow>; })}</TableBody>
      </Scroll>
    </Card>
  );
}

export function Reactions({ result: r, caseIndex }: { result: Result; caseIndex: number }) {
  const { t } = useTranslation('structural');
  const c = r.fine.cases[Math.min(caseIndex, r.fine.cases.length - 1)];
  if (!c) return null;
  const size = (v: readonly number[]) => Math.hypot(...v);
  const rows = [...c.reactions.map((q) => ({ name: q.support, q, holes: q.holes })), ...c.joints.map((q) => ({ name: q.joint, q, holes: undefined }))];
  return (
    <Card title={t('reactions')} tip={t('reactionsTip')} testId="strength-reactions">
      <Scroll>
        <TableHead><TableRow><H /><H right>X, N</H><H right>Y, N</H><H right>Z, N</H><H right>{t('momentColumn')}</H><H right>{t('largestBolt')}</H></TableRow></TableHead>
        <TableBody>{rows.map((x, i) => (
          <TableRow key={i}><C>{x.name}</C>{x.q.force.map((v, k) => <C key={k} right>{fmt(v)}</C>)}<C right>{fmt(size(x.q.moment))}</C>
            <C right>{x.holes?.length ? `${fmt(Math.max(...x.holes.map((h) => size(h.force))))} N` : '–'}</C></TableRow>
        ))}</TableBody>
      </Scroll>
    </Card>
  );
}

export function RunChecks({ result: r, setup }: { result: Result; setup: Setup }) {
  const { t } = useTranslation('structural');
  const J = r.mass.inertia_kgm2;
  const rows: Array<[string, string, boolean?]> = [
    [t('check.balance'), `${(100 * r.balance).toFixed(2)} %`, r.balance > 0.01],
    [t('check.mass'), `${fmt(r.mass.kg, 4)} kg`],
    [t('check.centre'), `${r.mass.centre.map((x) => fmt(x)).join(' / ')} mm`],
    [t('check.inertia'), `${[0, 1, 2].map((i) => fmt(J[i]?.[i])).join(' / ')} kg·m²`],
    ...(r.power_per_mass ? [[t('check.power'), `${fmt(r.power_per_mass / 1000)} kW/kg`] as [string, string]] : []),
    [t('check.unknowns'), `${fmt(r.coarse.unknowns)} / ${fmt(r.fine.unknowns)}`],
    ...(r.seconds ? [[t('check.time'), r.seconds < 90 ? `${Math.round(r.seconds)} s` : `${Math.floor(r.seconds / 60)} min ${Math.round(r.seconds % 60)} s`] as [string, string]] : []),
  ];
  return (
    <Card title={t('check.title')} testId="strength-checks" tip={setup.masses.length ? t('check.massTip') : undefined}>
      <Scroll><TableBody>{rows.map(([a, b, amber]) => <TableRow key={a}><C wrap>{a}</C><C right amber={amber}>{b}</C></TableRow>)}</TableBody></Scroll>
    </Card>
  );
}
