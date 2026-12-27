// Right column of "Flow and heat (CFD)": may the numbers be used, what came out, temperatures beside today's estimate, losses by part, the rounds of the coupling, heat paths, inputs.
import React from 'react';
import { Alert, Box, Chip, Link, Tooltip } from '@mui/material';
import { getI18n, useTranslation } from 'react-i18next';
import { CartesianGrid, Legend, Line as Curve, LineChart, ReferenceLine, ResponsiveContainer, Tooltip as ChartTip, XAxis, YAxis } from 'recharts';
import { byFormulas, day, fixed, fmt, lossRows, meshStep, meshTables, passColumns, sentence, settling, slug, temperatureRows, unitText, type Basis, type MeshRow, type NotCompared, type Num, type Pass, type Plan, type PointChange, type Result, type Series } from './flowModel';
import { Card, Grid } from './flowUi';

type T = ReturnType<typeof useTranslation>['t'];
/** A name the solver writes in English, in the language of the page when it is a known one; one with numbers in it is looked up as a line, two names in one (`fieldsOf`) one by one. */
export const named = (t: T, text: string): string => {
  const has = (x: string): boolean => !!getI18n()?.exists(`name.${slug(x)}`, { ns: 'flow' }), both = text.split(' / ');
  return both.length > 1 && !has(text) && both.every(has) ? both.map((x) => t(`name.${slug(x)}`)).join(' / ') : has(text) ? t(`name.${slug(text)}`) : said(t, text);
};
/** A line of the solver in the language of the page: the words are looked up, the numbers stay as the solver wrote them. */
export const said = (t: T, text: string | null | undefined): string => {
  const has = (key: string): boolean => !!getI18n()?.exists(key, { ns: 'flow' });
  return !text ? '' : sentence(text, {
    line: (key, [a, b, c, d, e, f]) => (has(`line.${key}`) ? t(`line.${key}`, { a, b, c, d, e, f }) : undefined),
    name: (part) => (has(`name.${slug(part)}`) ? t(`name.${slug(part)}`) : undefined),
  }) ?? text;
};
/** What stands between a run and its numbers, in words: checks that failed, checks that nobody made. */
export const reasons = (t: T, r: Pick<Result, 'verdict'>): { failed: string; missing: string } => {
  const words = (l: string[]): string => l.map((x) => t(`need.${x}`, { defaultValue: named(t, x) })).join('; ');
  return { failed: words(r.verdict.failed), missing: words(r.verdict.missing) };
};
/** What of the motor nobody has compared before, in words. */
export const shapeText = (t: T, parts: readonly NotCompared[]): string => parts.map((p) => (p.key === 'words' ? p.text ?? '' : p.key === 'pattern'
  ? t(p.flow === p.poles ? 'shape.pattern' : 'shape.patternAs', { slots: p.slots, poles: p.poles, flow: p.flow, checked: (p.checked ?? []).map((c) => c.join('/')).join(', ') })
  : t(`shape.${p.key}`, { value: p.shown ?? fmt(p.value), low: p.low, high: p.high }))).join('; ');
const partName = (t: T, part: string): string => t(`part.${slug(part)}`, { defaultValue: part });
const signed = (v: number, digits = 3): string => `${v > 0 ? '+' : ''}${fmt(v, digits)}`;
const BasisTag: React.FC<{ basis: Basis }> = ({ basis }) => { const { t } = useTranslation('flow'); return <Tooltip title={t(`basisTip.${basis}`, { defaultValue: '' })} arrow><Chip size="small" variant="outlined" label={t(`basisName.${basis}`, { defaultValue: basis })} color={basis === 'assumed' ? 'warning' : 'default'} sx={{ height: 20, fontSize: 12 }} /></Tooltip>; };

export const RoundsTable: React.FC<{ passes: Pass[]; testId?: string }> = ({ passes, testId }) => {
  const { t } = useTranslation('flow'), keys = passColumns(passes);
  return <Grid testId={testId} cols={keys.map((k) => ({ label: t(`round.${k}`, { defaultValue: k }), right: k !== 'n' }))} rows={passes.map((p) => keys.map((k) => (k === 'change_k' && typeof p[k] === 'number' ? signed(p[k]!, 2) : typeof p[k] === 'number' && (k === 'loss_w' || k.endsWith('_c')) ? fixed(p[k]!, 1) : fmt(p[k]))))} />;
};

/** What the numbers are worth, in one sentence, before the numbers. */
export const Trust: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), v = r.verdict;
  return <Card title={t('trust.title')} tip={t('trust.tip')} testId="flow-trust">
    <Alert severity={v.status === 'passed' ? 'info' : v.usable ? 'warning' : 'error'} data-testid="flow-verdict" sx={{ py: 0, fontSize: 13 }}>{t(v.status === 'passed' && r.kind === 'open_motor' ? 'verdict.passedMotor' : `verdict.${v.status}`, { ...reasons(t, r), judged: v.judged, steps: v.preview, parts: shapeText(t, v.not_compared) })}
      {v.status === 'preview' && v.not_compared.length > 0 && <Box sx={{ mt: 0.5 }}>{t('verdict.alsoShape', { parts: shapeText(t, v.not_compared) })}</Box>}</Alert>
  </Card>;
};

/** The checks one by one: a long list, so it stands in the wide column and behind the numbers on a phone. */
export const Checks: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), m = r.mesh_study;
  return <Card title={t('trust.checks')} testId="flow-every-check">
    <Grid testId="flow-checks" cols={[{ label: t('trust.check') }, { label: t('trust.value'), right: true }, { label: t('trust.limit'), right: true }, { label: '' }]} tips={r.checks.map((c) => said(t, c.note) || undefined)}
      rows={r.checks.map((c) => [named(t, c.name), <Box key="v" component="span" sx={{ whiteSpace: 'nowrap' }}>{fmt(c.value)} {unitText(c.unit)}</Box>, c.limit === null ? '–' : `${c.at_least ? '≥\u00a0' : ''}${fmt(c.limit)}`, <Box key="ok" component="span" sx={{ fontWeight: 700, color: c.ok === false ? 'error.main' : c.ok ? 'success.dark' : 'text.secondary', whiteSpace: 'nowrap' }}>{t(c.ok === false ? 'check.failed' : c.ok ? 'check.passed' : 'check.info')}</Box>])} />
    {m && <Box sx={{ fontSize: 13, mt: 0.75 }}>{t('trust.mesh', { levels: m.levels.length, from: Math.min(...m.levels.map((l) => l.cells)).toLocaleString(), to: Math.max(...m.levels.map((l) => l.cells)).toLocaleString(), step: fmt(meshStep(m), 2), pct: fmt(m.unc_pct, 2) })}</Box>}
  </Card>;
};

export const Headline: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow');
  if (!r.headline.length) return null;
  return <Card title={t(r.verdict.preview ? 'headline.preview' : 'headline.title')} testId="flow-headline">
    {!r.temperatures.length && <Worth r={r} />}
    {r.headline.map((h) => {
      const note = said(t, h.note);
      return <Box key={h.name} sx={{ py: 0.5, fontSize: 13, fontVariantNumeric: 'tabular-nums', '& + &': { borderTop: '1px solid', borderColor: 'divider' } }}>
        <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}>
          <Box sx={{ flex: 1, minWidth: 0 }}>{note ? <Tooltip title={note} arrow placement="top" enterTouchDelay={0}><Box component="span" sx={{ cursor: 'help', textDecoration: 'underline dotted', textUnderlineOffset: 3 }}>{named(t, h.name)}</Box></Tooltip> : named(t, h.name)}</Box>
          <Box data-testid="flow-answer" sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>{fmt(h.value)} {unitText(h.unit)}{h.unc ? <Box component="span" sx={{ fontWeight: 400 }}> ± {fmt(h.unc, 2)}</Box> : null}</Box>
        </Box>
        {typeof h.low === 'number' && typeof h.high === 'number' && <Box data-testid="flow-range" sx={{ fontSize: 12, textAlign: 'right' }}>{t(r.coupling && h.unit === 'C' ? 'headline.rangeLoop' : 'headline.range', { low: fmt(h.low), high: fmt(h.high) })}</Box>}
      </Box>;
    })}
    {!r.temperatures.length && <Conditions r={r} />}
  </Card>;
};

/** Large, where the numbers stand (the temperatures; without them the answer of the flow): a preview, or a motor that nobody has compared before. */
const Worth: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), v = r.verdict, big = (id: string, title: string, text: string): React.ReactNode => <Alert key={id} severity="warning" data-testid={`flow-${id}`} sx={{ py: 0.25, mb: 0.75, '& .MuiAlert-message': { minWidth: 0 } }}><Box sx={{ fontSize: 17, fontWeight: 700, lineHeight: 1.25 }}>{title}</Box><Box sx={{ fontSize: 13, mt: 0.25 }}>{text}</Box></Alert>;
  if (!v.usable) return null;
  return <>{v.preview ? big('preview', t('preview.title', { steps: v.preview }), t('preview.text')) : null}{v.not_compared.length > 0 ? big('not-compared', t('shapeNew.title'), shapeText(t, v.not_compared)) : null}</>;
};
/** Under which conditions the numbers hold: beside them, not behind a tooltip. */
const Conditions: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow');
  if (!r.conditions?.length) return null;
  return <Box data-testid="flow-conditions" sx={{ fontSize: 13, mt: 1, pt: 0.75, borderTop: '1px solid', borderColor: 'divider' }}><b>{t('condition.title')}</b><Box component="ul" sx={{ m: 0, pl: 2.25 }}>
    {r.conditions.map((c) => <li key={c.id}>{t(`condition.${c.id}`, { value: fmt(c.value), poles: r.scope?.poles ?? '', defaultValue: `${c.text}${c.value === null ? '' : ` ${fmt(c.value)} ${unitText(c.unit)}`}` })}</li>)}</Box></Box>;
};

export const Temperatures: React.FC<{ r: Result | null; plan: Plan | null; changes: PointChange[] }> = ({ r, plan, changes }) => {
  const { t, i18n } = useTranslation('flow'), today = r ? r.today : plan?.today ?? null, same = changes.length === 0 && r?.outdated !== true, rows = temperatureRows(r?.temperatures ?? [], byFormulas(r?.compare ?? null).at, today), any = !!r?.temperatures.length;
  const beside = rows.some((x) => x.formulas !== null), stored = rows.some((x) => x.stored !== null), on = day(today?.computed_at, i18n.language);      // a column stands there when it has a number
  return <Card title={t('temps.title')} tip={t('temps.tip')} testId="flow-temperatures">
    {r && any && <Worth r={r} />}
    {rows.length > 0 && <Grid cols={[{ label: '' }, ...(any ? [{ label: t('temps.flow'), right: true }] : []), ...(beside ? [{ label: t('temps.formulas'), right: true }, { label: t('temps.diff'), right: true }] : []), ...(stored ? [{ label: on ? t('temps.storedOn', { when: on }) : t('temps.stored'), right: true }] : [])]}
      rows={rows.map((x) => [t('temps.row', { part: partName(t, x.part), is: t(`temps.${x.is}`) }),
        ...(any ? [x.less !== null && x.more !== null ? <Tooltip key="v" title={t('temps.rangeTip')} arrow><span>{fmt(x.flow)}<Box component="span" sx={{ display: 'block', color: 'text.secondary', whiteSpace: 'nowrap' }}>{`−${fmt(x.less, 2)} +${fmt(x.more, 2)}`}</Box></span></Tooltip> : fmt(x.flow)] : []),
        ...(beside ? [fmt(x.formulas), x.diff === null ? '–' : signed(x.diff)] : []), ...(stored ? [fmt(x.stored)] : [])])} />}
    {r && !any && <Box data-testid="flow-no-temperatures" sx={{ fontSize: 13, mt: rows.length ? 0.75 : 0 }}>{t(r.verdict.usable ? 'temps.notCalculated' : 'temps.withheld')}</Box>}
    {r && any && !same && stored && <Box sx={{ fontSize: 13, mt: 0.75 }}>{t('temps.otherPoint')}</Box>}
    {!rows.length && !r && plan && <Box sx={{ fontSize: 13 }}>{t('temps.none')}</Box>}
    {r && any && <Conditions r={r} />}
  </Card>;
};

export const Losses: React.FC<{ r: Result | null; plan: Plan | null }> = ({ r, plan }) => {
  const { t } = useTranslation('flow'), today = r ? r.today : plan?.today ?? null, rows = lossRows(r?.losses ?? [], today), sum = rows.reduce((n, x) => n + (x.counted ? x.watts ?? 0 : 0), 0), beside = rows.filter((x) => !x.counted), line = (x: (typeof rows)[number]): React.ReactNode[] => [x.label ? named(t, x.label) : partName(t, x.part), fmt(x.watts), t(`lossSource.${x.source}`)];
  if (!rows.length) return null;
  return <Card title={t('losses.title')} tip={t('losses.tip')} testId="flow-losses">
    <Grid cols={[{ label: '' }, { label: 'W', right: true }, { label: t('losses.source') }]} tips={[...rows.filter((x) => x.counted).map((x) => said(t, x.note) || undefined), undefined, ...beside.map((x) => said(t, x.note) || undefined)]}
      rows={[...rows.filter((x) => x.counted).map(line), [<b key="s">{t('losses.sum')}</b>, <b key="w">{fmt(sum)}</b>, ''], ...beside.map((x) => { const [name, w, from] = line(x); return [<>{name} <Box component="span" sx={{ color: 'text.secondary' }}>({t('losses.beside')})</Box></>, w, from]; })]} />
  </Card>;
};

export const Rounds: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), c = r.coupling, passes = c?.passes ?? [], starts = c?.starts ?? [], last = passes.at(-1)?.change_k;
  return <Card title={t('rounds.title')} tip={t('rounds.tip')} testId="flow-rounds">
    {passes.length > 0 ? <><RoundsTable passes={passes} />
      <Box sx={{ fontSize: 13, mt: 0.75, fontWeight: 700, color: c?.settled ? 'success.dark' : 'error.main' }}>{t(c?.settled ? 'rounds.settled' : 'rounds.open', { change: fmt(typeof last === 'number' ? Math.abs(last) : null, 2), limit: fmt(c?.limit_k, 2) })}</Box></>
      : <Box sx={{ fontSize: 13 }}>{t(r.verdict.usable ? 'rounds.none' : 'rounds.withheld')}</Box>}
    {starts.length > 1 && <Box data-testid="flow-starts" sx={{ mt: 1.25 }}><Box sx={{ fontSize: 13, fontWeight: 700 }}>{t('starts.title')}</Box>
      <Grid cols={[{ label: t('starts.begun') }, ...(['rounds', 'winding_c', 'magnet_c', 'bearing_c', 'loss_w', 'out_w', 'balance_pct', 'change_k'] as const).map((k) => ({ label: t(`starts.${k}`), right: true }))]}
        rows={starts.map((s) => [t(`starts.${s.start}`, { defaultValue: s.start }), fmt(s.rounds), fixed(s.winding_c, 1), fixed(s.magnet_c, 1), fixed(s.bearing_c, 1), fixed(s.in_w, 1), fixed(s.out_w, 1), fmt(s.balance_pct, 2), fmt(s.change_k, 2)])} /></Box>}
  </Card>;
};

export const HeatPaths: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), h = r.heat_paths;
  if (!h) return null;
  const node = (id: string): string => named(t, h.nodes.find((n) => n.id === id)?.label ?? id), at = (id: string): string => { const v = h.nodes.find((n) => n.id === id)?.temperature_c?.mean; return typeof v === 'number' ? ` (${fmt(v)} °C)` : ''; };
  const beside = h.links.some((l) => typeof l.app_watts === 'number');           // what today's formulas give at the same temperatures, where they have such a path
  return <Card title={t('paths.title')} tip={t('paths.tip')} testId="flow-paths">
    <Grid cols={[{ label: t('paths.from') }, { label: t('paths.to') }, { label: 'W', right: true }, ...(beside ? [{ label: t('paths.today'), right: true }] : [])]} rows={h.links.map((l) => [node(l.from) + at(l.from), node(l.to), <b key="w">{fmt(l.watts)}</b>, ...(beside ? [fmt(l.app_watts)] : [])])} />
    <Box sx={{ fontSize: 13, mt: 0.75 }}>{t('paths.balance', { in: fmt(h.balance.in_w), out: fmt(h.balance.out_w), open: fmt(h.balance.open_pct, 2) })}</Box>
  </Card>;
};

export const Compare: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), rows = byFormulas(r.compare).rest;
  if (!rows.length) return null;
  const measured = rows.some((x) => typeof x.measured === 'number');
  return <Card title={t('compare.title')} tip={t('compare.tip')} testId="flow-compare">
    <Grid cols={[{ label: '' }, { label: '' }, { label: t('compare.flow'), right: true }, { label: t('compare.today'), right: true }, ...(measured ? [{ label: t('compare.measured'), right: true }] : [])]} tips={rows.map((x) => said(t, x.note) || undefined)}
      rows={rows.map((x) => [named(t, x.name), unitText(x.unit), <b key="c">{fmt(x.calculated)}</b>, fmt(x.app_estimate), ...(measured ? [fmt(x.measured)] : [])])} />
  </Card>;
};

export const Inputs: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), out = r.method?.left_out ?? [];
  return <Card title={t('inputs.title')} tip={t('inputs.tip')} testId="flow-inputs">
    <Grid cols={[{ label: '' }, { label: '', right: true }, { label: '', right: true }]} rows={r.inputs.map((i) => [named(t, i.name), <Box key="v" component="span" sx={{ whiteSpace: 'nowrap' }}>{typeof i.value === 'string' ? named(t, i.value) : fmt(i.value, 4)} {unitText(i.unit)}</Box>, <BasisTag key="b" basis={i.basis} />])} />
    {out.length > 0 && <Box data-testid="flow-left-out" sx={{ fontSize: 13, mt: 1 }}><b>{t('inputs.leftOut')}</b><Box component="ul" sx={{ m: 0, pl: 2.25 }}>{out.map((x) => <li key={x}>{named(t, x)}</li>)}</Box></Box>}
  </Card>;
};

const LINE = ['#2563eb', '#ea580c', '#0f766e', '#9333ea', '#475569', '#be123c'];
const Chart: React.FC<{ s: Series }> = ({ s }) => {
  const { t } = useTranslation('flow'), xs = [...new Set(s.lines.flatMap((l) => l.x))].sort((a, b) => a - b), rows = xs.map((x) => ({ x, ...Object.fromEntries(s.lines.map((l, i) => { const k = l.x.indexOf(x); return [`y${i}`, k < 0 ? null : l.y[k]]; })) }));
  const axis = (a: Series['x']): string => `${named(t, a.label)}${a.unit ? `, ${unitText(a.unit)}` : ''}`;
  return <Box sx={{ minWidth: 0 }}>
    <Box sx={{ fontSize: 13, fontWeight: 700 }}>{named(t, s.title)}</Box><Box sx={{ fontSize: 12, color: 'text.secondary' }}>{axis(s.y)}</Box>
    <ResponsiveContainer width="100%" height={230}>
      <LineChart data={rows} margin={{ top: 8, right: 16, bottom: 18, left: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="var(--border-1, #cbd5e1)" />
        <XAxis dataKey="x" type="number" domain={['auto', 'auto']} scale={s.x.log ? 'log' : 'linear'} tick={{ fontSize: 12 }} tickFormatter={(v: number) => fmt(v)} label={{ value: axis(s.x), position: 'insideBottom', offset: -10, fontSize: 12 }} />
        <YAxis width={50} tick={{ fontSize: 12 }} scale={s.y.log ? 'log' : 'linear'} domain={s.y.log ? ['auto', 'auto'] : [0, 'auto']} tickFormatter={(v: number) => fmt(v)} />
        <ChartTip formatter={(v, n) => [`${fmt(Number(v))} ${unitText(s.y.unit)}`, String(n)]} labelFormatter={(v) => `${axis(s.x)}: ${fmt(Number(v))}`} contentStyle={{ fontSize: 12, background: 'var(--panel, #fff)', color: 'inherit' }} />
        <Legend verticalAlign="top" height={24} wrapperStyle={{ fontSize: 12 }} />
        {(s.refs ?? []).map((f) => <ReferenceLine key={`${f.axis}${f.value}`} {...(f.axis === 'x' ? { x: f.value } : { y: f.value })} stroke="#94a3b8" strokeDasharray="4 4" />)}
        {s.lines.map((l, i) => <Curve key={l.label} dataKey={`y${i}`} name={named(t, l.label)} connectNulls isAnimationActive={false} stroke={l.basis === 'app_estimate' ? LINE[1] : LINE[i === 1 ? 4 : i % LINE.length]} strokeWidth={l.mark === 'points' ? 0 : 2} dot={{ r: 3 }} />)}
      </LineChart>
    </ResponsiveContainer>
  </Box>;
};
type MeshCol = [string, (m: MeshRow) => Num | undefined];
/** The cases behind the answer, each with its own wall distance and balances; those of a whole motor in two tables, because its gap is calculated apart. */
const Meshes: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), { around, inside } = meshTables(r.meshes ?? []), open = inside.some((m) => m.mass_balance_pct !== null);
  if (!around.length && !inside.length) return null;
  const table = (rows: MeshRow[], cols: MeshCol[], testId: string): React.ReactNode => <Grid testId={testId} cols={[{ label: t('meshes.cells') }, { label: unitText(rows[0].unit), right: true }, ...cols.map(([label]) => ({ label, right: true }))]}
    rows={rows.map((m) => [m.role === 'half_head' ? t('meshes.half', { cells: m.cells.toLocaleString() }) : m.cells.toLocaleString(), fmt(m.value), ...cols.map(([, of]) => fmt(of(m) ?? null, 2))])} />;
  const head = (id: 'around' | 'inside'): React.ReactNode => around.length > 0 && <Box sx={{ fontSize: 13, fontWeight: 700, mt: id === 'inside' ? 1 : 0 }}>{t(`meshes.${id}`)}</Box>;
  const blades: MeshCol[] = around.some((m) => typeof m.thrust_pct === 'number') ? [[t('meshes.thrust'), (m) => m.thrust_pct]] : [], stream: MeshCol[] = around.length ? [[t('meshes.stream'), (m) => m.stream_pct]] : [];
  return <Card title={t('meshes.title')} tip={t('meshes.tip')} testId="flow-meshes">
    {head('around')}
    {around.length > 0 && table(around, [[t('meshes.slots'), (m) => m.slots_g_s], [t('meshes.heat'), (m) => m.heat_balance_pct], [t('meshes.part'), (m) => m.part_balance_pct], [t('meshes.walls'), (m) => m.y_plus], [t('meshes.layers'), (m) => m.layers_pct], [t('meshes.swing'), (m) => m.swing_pct], ...blades], 'flow-meshes-around')}
    {inside.length > 0 && head('inside')}
    {inside.length > 0 && table(inside, [...stream, [t('meshes.gap'), (m) => m.y_plus], [t('meshes.sides'), (m) => m.y_plus_sides], [t('meshes.heat'), (m) => m.heat_balance_pct],
      [t(open ? 'meshes.air' : 'meshes.torque'), (m) => (open ? m.mass_balance_pct : m.torque_pct)], [t('meshes.halves'), (m) => m.heat_halves_pct], [t('meshes.step'), (m) => m.viscous_number]], 'flow-meshes-inside')}
  </Card>;
};
/** Everything else the solver wrote: every mesh for itself, curves and tables, under the picture. */
export const More: React.FC<{ r: Result; narrow: boolean }> = ({ r, narrow }) => {
  const { t } = useTranslation('flow'), own = settling(r), curves = own ? [...r.series, own] : r.series;
  if (!curves.length && !r.tables.length && !r.meshes?.length) return null;
  return <>
    <Meshes r={r} />
    {curves.length > 0 && <Card title={t('more.curves')} testId="flow-curves"><Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: narrow || curves.length === 1 ? 'minmax(0,1fr)' : 'repeat(2, minmax(0,1fr))' }}>{curves.map((s) => <Chart key={s.id} s={s} />)}</Box></Card>}
    {r.tables.map((b) => <Card key={b.id} title={named(t, b.title)} tip={said(t, b.note) || undefined} testId={`flow-table-${b.id}`}>
      <Grid cols={b.columns.map((c) => ({ label: `${named(t, c.label)}${c.unit ? `, ${unitText(c.unit)}` : ''}`, right: c.align ? c.align !== 'left' : !b.rows.some((row) => typeof row[c.key] === 'string' && !/^(yes|no)$/.test(row[c.key] as string)) }))} rows={b.rows.map((row) => b.columns.map((c) => { const v = row[c.key]; return typeof v === 'string' ? named(t, v) : fixed(v, c.digits); }))} tips={b.rows.map((row) => (typeof row._note === 'string' && said(t, row._note)) || undefined)} />
    </Card>)}
  </>;
};
export const Sources: React.FC<{ r: Result }> = ({ r }) => {
  const { t } = useTranslation('flow'), m = r.method ?? {}, s = r.solver ?? {}, programs = Object.values(s.programs ?? {}).map((x) => [x].flat().join(', '));
  const rows: [string, React.ReactNode][] = (['mesh', 'turbulence', 'time_step', 'averaging', 'equations'] as const).filter((k) => m[k]).map((k) => [t(`method.${k}`), said(t, m[k])]);
  if (s.name) rows.push([t('method.solver'), [s.name, s.version].filter(Boolean).join(' ')]);
  if (programs.length) rows.push([t('method.programs'), programs.map((x) => <div key={x}>{x}</div>)]);
  if (typeof s.hours === 'number') rows.push([t('method.time'), t('method.took', { hours: fmt(s.hours, 2), cpus: s.cpus ?? 0 })]);
  return <Card title={t('method.title')} testId="flow-method">
    <Grid cols={[{ label: '' }, { label: '' }]} rows={rows} />
    {r.sources.length > 0 && <Box component="ol" sx={{ fontSize: 13, pl: 2.25, mb: 0 }}>{r.sources.map((x) => <li key={x.id}>{x.url && /^https?:\/\//.test(x.url) ? <Link href={x.url} target="_blank" rel="noreferrer">{x.text}</Link> : said(t, x.text)}</li>)}</Box>}
  </Card>;
};
