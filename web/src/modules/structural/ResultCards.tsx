/** The numbers of a run: the tiles on top, the check on two meshes, the natural modes, what the supports carry, mass and checks. */
import { useEffect, useRef, useState } from 'react';
import { Alert, Box, Paper, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { bondNames, computedBefore, fmt, modeMoves, opened, pct } from './plain';
import OrdersDiagram, { useStateColour } from './OrdersDiagram';
import { orderText, outside, rpmText, speedText, type PlotSize } from './orders';
import { Card } from './SetupColumn';
import type { Result, Setup, SpeedState } from './types';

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
  const rigid = [...r.upper_bound, ...bondNames(r, names)], bound = rigid.length > 0, of = r.fine.cases.length > 1 && c ? ` · ${c.case}` : '';
  const edge = c?.edge ? t('tile.edgeTip', { at: (c.at ?? []).map((x) => fmt(x)).join(' / '), volume: fmt(r.fine.hot_mm3, 2) }) : null;
  return (
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(5, minmax(0, 1fr))' }, gap: 1.25 }} data-testid="strength-tiles">
      {hz !== undefined && <Tile label={t(bound ? 'tile.hzRigid' : 'tile.hz')} value={`${bound ? '≤ ' : ''}${fmt(hz)} Hz`} tip={bound ? t('tile.boundTip', { list: rigid.join(', ') }) : undefined} testId="tile-hz" />}
      {c && <>
        <Tile label={t('tile.safety') + of} value={c.safety === null ? '–' : fmt(c.safety, 2)} colour={c.safety !== null && c.safety < 1 ? '#dc2626' : edge ? AMBER : undefined} tip={c.safety_body !== null ? `${t('tile.safetyTip', { body: names[c.safety_body] ?? '' })} ${t('note.linear', { clear: fmt(r.fine.clear_mm, 2) })}${edge ? ` ${edge}` : ''}` : t('tile.noYield')} testId="tile-safety" />
        <Tile label={t(edge ? 'tile.stressEdge' : 'tile.stress') + of} value={`${fmt(c.stress)} MPa`} colour={edge ? AMBER : undefined} tip={edge ?? t('tile.stressTip', { clear: fmt(r.fine.clear_mm, 2) })} testId="tile-stress" />
        <Tile label={t('tile.peak') + of} value={`${fmt(c.peak)} MPa`} colour={AMBER} tip={t('tile.peakTip')} testId="tile-peak" />
        <Tile label={t('tile.u') + of} value={`${fmt(c.u)} mm`} testId="tile-u" />
      </>}
    </Box>
  );
}

/** What the numbers above do not say by themselves: a joint that would open, bodies that do not touch, a card without yield strength, an old run. */
export function ResultNotes({ result: r, caseIndex, names }: { result: Result; caseIndex: number; names: string[] }) {
  const { t } = useTranslation('structural');
  const c = r.fine.cases[Math.min(caseIndex, r.fine.cases.length - 1)], name = (i: number) => names[i] ?? '';
  const open = opened(c), notes: string[] = [];
  if (computedBefore(r)) notes.push(t('note.old'));
  for (const q of open.slice(0, 3)) notes.push(t('note.pulls', { a: name(q.a), b: name(q.b), force: fmt(q.pull_n), mpa: fmt(q.pull_mpa, 2), share: Math.round(100 * q.pull_area) }));
  if (open.length > 3) notes.push(t('note.pullsMore', { n: open.length - 3 }));
  if (r.apart?.length) notes.push(t('note.apart', { list: r.apart.map((g) => g.map(name).join(' + ')).join(' | ') }));
  if (c && r.no_yield?.length && r.no_yield.length < names.length) notes.push(t('note.noYield', { list: r.no_yield.map(name).join(', ') }));
  if (r.same_mesh) notes.push(t('note.sameMesh'));
  return <>{notes.map((x) => <Alert key={x} severity="warning" sx={{ py: 0 }} data-testid="strength-note">{x}</Alert>)}</>;
}

export function TwoMeshes({ result: r, setup }: { result: Result; setup: Setup }) {
  const { t } = useTranslation('structural');
  const many = r.fine.cases.length > 1, used = r.meshes?.fine?.size, coarse = r.meshes?.coarse?.size, asked = setup.mesh.size;
  return (
    <Card title={t('twoMeshes')} tip={t('twoMeshesTip')} testId="strength-two-meshes">
      <Scroll>
        <TableHead><TableRow><H /><H right>{t('coarse')}</H><H right>{t('fine')}</H><H right>{t('change')}</H></TableRow></TableHead>
        <TableBody>
          {r.two_meshes.map((q, i) => (
            <TableRow key={i}>
              <C amber={q.what === 'peak'}>{t(`row.${q.what}`)}{many && q.case ? ` · ${q.case}` : ''}</C><C right>{fmt(q.coarse)}</C><C right>{fmt(q.fine)}</C>
              <C right amber={q.mark}>{pct(q.change)}{q.edge ? ` · ${t('sharpEdge')}` : q.mark ? ` · ${t('dependsOnMesh')}` : ''}</C>
            </TableRow>
          ))}
          {used && coarse ? <TableRow data-testid="strength-mesh-size"><C>{t('row.size')}</C><C right>{fmt(coarse)}</C><C right>{fmt(used)}</C>
            <C right>{Math.abs(used / asked - 1) > 1e-6 && <Tooltip title={t('meshAskedTip')}><span>{t('meshAsked', { size: fmt(asked) })}</span></Tooltip>}</C></TableRow> : null}
          <TableRow><C>{t('row.points')}</C><C right>{fmt(r.coarse.nodes)}</C><C right>{fmt(r.fine.nodes)}</C><C /></TableRow>
        </TableBody>
      </Scroll>
    </Card>
  );
}

export function Modes({ result: r, names }: { result: Result; names: string[] }) {
  const { t } = useTranslation('structural');
  if (!r.fine.modes.length) return null;
  const rigid = [...r.upper_bound, ...bondNames(r, names)];
  return (
    <Card title={t('modes')} testId="strength-modes" tip={rigid.length ? t('tile.boundTip', { list: rigid.join(', ') }) : undefined}>
      <Scroll>
        <TableHead><TableRow><H>{t('mode')}</H><H right>Hz</H><H right>{t('change')}</H><H right>{t('moves')}</H></TableRow></TableHead>
        <TableBody>{r.fine.modes.map((m, i) => { const q = modeMoves(m.share); return <TableRow key={i}><C>{i + 1}</C><C right>{rigid.length ? '≤ ' : ''}{fmt(m.hz)}</C><C right amber={m.mark}>{typeof m.change === 'number' ? pct(m.change) : '–'}</C><C right>{t(`moves_${q.key}`, { axis: q.axis })}</C></TableRow>; })}</TableBody>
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

const STATE_WORD = { blocked: 'orders.stateBlocked', support: 'orders.stateSupport', close: 'orders.stateClose', unknown: 'orders.stateUnknown', clear: 'orders.stateClear' } as const;
const NARROW = 480;                                     // below this card width the two tables become lines, so nothing scrolls sideways

/** Engine orders: the speed diagram, the working speeds with their state and nearest crossing, the ranges of every order, the clear speeds. */
export function OrdersCard({ result: r, setup, size }: { result: Result; setup: Setup; size?: PlotSize }) {
  const { t } = useTranslation('structural');
  const colour = useStateColour();
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(1000);
  useEffect(() => {
    const el = box.current;
    if (!el || size || typeof ResizeObserver === 'undefined') return undefined;
    const look = () => setWidth(el.clientWidth);
    look();
    const watch = new ResizeObserver(look);
    watch.observe(el);
    return () => watch.disconnect();
  }, [size]);
  const o = r.orders;
  if (!o) return null;
  const narrow = size ? size === 'compact' : width < NARROW;
  const moves = (k: number): string => { const q = modeMoves((r.fine.modes[k - 1] ?? r.soft?.modes[k - 1])?.share); return t(`moves_${q.key}`, { axis: q.axis }); };
  const hz = r.fine.modes.map((m) => m.hz), soft = (r.soft?.modes ?? []).map((m) => m.hz);
  const assumed = setup.supports.some((x) => x.k || x.k_soft);
  const list = (v: number[]) => v.map(orderText).join(', ');
  const word = (s: SpeedState) => t(STATE_WORD[s]);
  const span = (q: { mode: number; from: number; to: number }) => `${outside(q.from, q.to)} (${t('orders.modeShort', { mode: q.mode, moves: moves(q.mode) })})`;
  const ranges = (v: Array<{ mode: number; from: number; to: number }>) => (v.length ? v.map((q) => <Box key={`${q.mode}-${q.from}`} component="div">{span(q)}</Box>) : '–');
  const crossing = (w: (typeof o.working)[number]) => (w.nearest ? t('orders.crossing', { mode: w.nearest.mode, order: orderText(w.nearest.order), rpm: rpmText(w.nearest.rpm) }) : '–');
  const distance = (w: (typeof o.working)[number]) => (w.nearest ? (w.nearest.between ? t('orders.between') : `${fmt(w.nearest.distance_pct, 3)} %`) : '–');
  const which = (w: (typeof o.working)[number]) => (w.nearest ? t(w.nearest.support === 'soft' ? 'orders.softSupport' : 'orders.stiff') : '–');
  const stateWord = (s: SpeedState) => <Box component="span" data-state={s} sx={{ color: colour[s], fontWeight: 700 }}>{word(s)}</Box>;
  const seen = new Set(o.by_order.flatMap((q) => [...q.blocked, ...q.support, ...q.close].map((x) => x.mode)));
  const meshes = o.margins.filter((m) => (m.mesh_pct ?? 0) > o.margin_pct + 1e-9 && seen.has(m.mode)).slice(0, 8);
  const free = o.clear.flatMap((c) => (c.rpm ? [c.rpm] : []));
  const added = setup.masses.reduce((sum, m) => sum + (m.kg || 0), 0);
  const lacks = o.missing.map((q) => (q.what === 'modes'
    ? [t('orders.missModes', { known: fmt(q.known_hz, 4), needed: fmt(q.needed_hz, 4) }), o.verified_rpm > 0 && o.verified_rpm < o.rpm_max ? t('orders.missAbove', { rpm: Math.floor(o.verified_rpm) }) : '', q.limit ? t('orders.missLimit') : ''].filter(Boolean).join(' ')
    : q.what === 'apart' ? t('orders.missApart', { pct: fmt(q.mesh_pct, 3) }) : t(q.what === 'no_modes' ? 'orders.missNone' : q.what === 'support' ? 'orders.missSupport' : q.what === 'mesh' ? 'orders.missMesh' : 'orders.missSame')));
  const rows = (['blocked', 'support', 'close'] as const);
  return (
    <Card title={t('orders.title')} testId="strength-orders">
      <Box ref={box} sx={{ display: 'flex', flexDirection: 'column', gap: 1, mt: 0.5 }} data-narrow={narrow}>
        <OrdersDiagram table={o} hz={hz} soft={o.two_supports ? soft : []} size={size}
          labels={{ rpm: t('orders.rpm'), hz: t('orders.hz'), title: t('orders.diagram'), ray: (n, off) => t(off ? 'orders.rayOff' : 'orders.ray', { n: orderText(n) }), mode: (k) => t('orders.modeLabel', { n: k, moves: moves(k) }) }} />
        <Typography sx={{ fontSize: 13, color: 'var(--text-2)' }} data-testid="orders-counted">{o.off.length ? t('orders.counted', { on: list(o.orders), off: list(o.off) }) : t('orders.countedAll', { on: list(o.orders) })}</Typography>
        <Box sx={{ fontSize: 13, color: 'var(--text-2)' }} data-testid="orders-margins">
          <div>{t('orders.blockedLine', { margin: orderText(o.margin_pct) })}</div>
          {meshes.map((m) => <div key={`${m.support}-${m.mode}`}>{t('orders.meshLine', { mode: m.mode, support: t(m.support === 'soft' ? 'orders.softSupport' : 'orders.stiff'), pct: orderText(m.margin_pct) })}</div>)}
          {o.margins.some((m) => m.margin_pct < o.close_pct) && <div>{t('orders.closeLine', { close: orderText(o.close_pct) })}</div>}
        </Box>
        <Alert severity="info" sx={{ py: 0 }} data-testid="orders-assumption">{t(assumed ? 'orders.assumeStiff' : 'orders.assumeRigid')}</Alert>
        {lacks.length > 0 && <Alert severity="warning" sx={{ py: 0 }} data-testid="orders-not-enough"><b>{t('orders.missTitle')}</b> {lacks.join(' ')}</Alert>}
        <Box sx={{ fontSize: 13, color: 'var(--text-2)' }} data-testid="orders-screen">
          <div>{t('orders.screen')}{o.not_entered.length ? ` ${t('orders.notEntered', { list: list(o.not_entered) })}` : ''}</div>
          <div data-testid="orders-mass">{t('orders.mass', { kg: fmt(r.mass.kg, 4) })}{added ? ` ${t('orders.massAdded', { kg: fmt(added, 3) })}` : ''} {t('orders.massLess')}</div>
        </Box>
        {narrow ? (
          <Box sx={{ display: 'flex', flexDirection: 'column' }} data-testid="orders-working-lines">
            {o.working.map((w) => (
              <Box key={w.rpm} data-testid="orders-working-row" sx={{ py: 0.75, borderTop: '1px solid var(--line-soft)', overflowWrap: 'anywhere' }}>
                <Box sx={{ fontSize: 14 }}><b>{speedText(w.rpm)} rpm</b> · {stateWord(w.state)}</Box>
                <Box sx={{ fontSize: 13, color: 'var(--text-2)' }}>{crossing(w)} · {distance(w)} · {which(w)}</Box>
              </Box>
            ))}
          </Box>
        ) : (
          <Scroll>
            <TableHead><TableRow><H>{t('orders.speed')}</H><H>{t('orders.state')}</H><H>{t('orders.nearest')}</H><H right>{t('orders.distance')}</H><H>{t('orders.support')}</H></TableRow></TableHead>
            <TableBody>
              {o.working.map((w) => (
                <TableRow key={w.rpm} data-testid="orders-working-row">
                  <C>{speedText(w.rpm)}</C><C>{stateWord(w.state)}</C><C>{crossing(w)}</C><C right>{distance(w)}</C><C>{which(w)}</C>
                </TableRow>
              ))}
            </TableBody>
          </Scroll>
        )}
        {narrow ? (
          <Box sx={{ display: 'flex', flexDirection: 'column' }} data-testid="orders-order-lines">
            {o.by_order.map((q) => {
              const any = rows.some((k) => q[k].length);
              return (
                <Box key={q.order} data-testid="orders-order-row" sx={{ py: 0.75, borderTop: '1px solid var(--line-soft)', overflowWrap: 'anywhere' }}>
                  <Box sx={{ fontSize: 14, fontWeight: 700 }}>{t('orders.ray', { n: orderText(q.order) })}</Box>
                  {rows.map((k) => q[k].map((x) => <Box key={`${k}-${x.mode}-${x.from}`} sx={{ fontSize: 13 }}><Box component="span" sx={{ color: colour[k], fontWeight: 700 }}>{word(k)}</Box> {span(x)}</Box>))}
                  {!any && <Box sx={{ fontSize: 13, color: 'var(--text-2)' }}>–</Box>}
                </Box>
              );
            })}
          </Box>
        ) : (
          <Scroll>
            <TableHead><TableRow><H>{t('orders.order')}</H>{rows.map((k) => <H key={k}><Box component="span" sx={{ color: colour[k] }}>{word(k)}</Box>, rpm</H>)}</TableRow></TableHead>
            <TableBody>
              {o.by_order.map((q) => (
                <TableRow key={q.order} data-testid="orders-order-row">
                  <C>{t('orders.ray', { n: orderText(q.order) })}</C>{rows.map((k) => <C key={k}>{ranges(q[k])}</C>)}
                </TableRow>
              ))}
            </TableBody>
          </Scroll>
        )}
        <Typography sx={{ fontSize: 13, color: free.length ? colour.clear : 'var(--text-2)', fontWeight: 600 }} data-testid="orders-clear">
          {free.length ? t('orders.clearSpeeds', { list: free.map(([from, to]) => t('orders.fromTo', { from, to })).join(', ') }) : t('orders.noClear')}
        </Typography>
      </Box>
    </Card>
  );
}
