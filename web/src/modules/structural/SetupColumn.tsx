/** The left column of the strength page: bodies and materials, what holds the part, what acts on it, the mesh.  While a run is open it shows the
 *  set-up of that run and nothing can be changed. */
import { useMemo, useState } from 'react';
import { Autocomplete, Box, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, IconButton, Menu, MenuItem, Paper, Switch, TextField, Tooltip, Typography } from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import VisibilityIcon from '@mui/icons-material/VisibilityOutlined';
import VisibilityOffIcon from '@mui/icons-material/VisibilityOffOutlined';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../components/common/HelpTip';
import { COLOUR, LOAD_KINDS, SUPPORT_KINDS, countHoles, equalFaces, excitationOf, fmt, holeSides, isSupport, needsFaces, hasExtraOrders, newExcitation, newForm, num, orderChips, toggleExtraOrders, toRow, toggleOrder, typed, type Draft, type Form, type FormKind } from './plain';
import { orderText } from './orders';
import { bodyColour } from './scene';
import type { Geometry, Load, Mass, Material, Support } from './types';

interface Props {
  geometry: Geometry; draft: Draft; readOnly: boolean; onChange: (d: Draft) => void; materials: Material[];
  picked: number[]; onPicked: (ids: number[]) => void; form: Form | null; onForm: (f: Form | null) => void;
  hidden: ReadonlySet<string>; onHidden: (body: number) => void; massOf?: number[];
  fileBodies: Array<{ id: number; name: string }> | null; onBodies: (ids: number[]) => void;
  /** the engine or drive may be changed although a run is open (a finished run with modes): `onApply` then makes its table again, with no new calculation */
  excitationEditable?: boolean; onApply?: () => void; applying?: boolean;
}

export const Card: React.FC<{ title: string; right?: React.ReactNode; tip?: string; children?: React.ReactNode; testId?: string }> = ({ title, right, tip, children, testId }) => (
  <Paper variant="outlined" data-testid={testId} sx={{ p: 1.5, borderRadius: 2, minWidth: 0 }}>
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minHeight: 28 }}>
      <Typography component="h3" sx={{ fontSize: 13.5, fontWeight: 700, color: 'var(--text-1)' }}>{title}</Typography>
      {tip && <HelpTip title={tip} />}
      <Box sx={{ flex: 1 }} />
      {right}
    </Box>
    {children}
  </Paper>
);

const Dot: React.FC<{ colour: string }> = ({ colour }) => <Box sx={{ width: 11, height: 11, borderRadius: '3px', bgcolor: colour, flexShrink: 0 }} />;

export default function SetupColumn(p: Props) {
  const { t } = useTranslation('structural');
  const { draft: d, geometry: g, readOnly } = p;
  const [choosing, setChoosing] = useState(false);
  const change = (part: Partial<Draft>) => p.onChange({ ...d, ...part });
  const open = (kind: FormKind) => p.onForm(newForm(kind, g, needsFaces(kind) ? p.picked : []));
  const total = p.massOf?.reduce((a, b) => a + b, 0) ?? (d.bodies.every((b) => b) ? g.bodies.reduce((a, b, i) => a + b.volume * d.bodies[i]!.rho * 1e-9, 0) : null);

  const row = (key: string, colour: string, name: string, what: string, remove: () => void) => (
    <Box key={key} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.6, borderTop: '1px solid var(--line-soft)', '&:first-of-type': { borderTop: 0 }, minWidth: 0 }}>
      <Dot colour={colour} />
      <Tooltip title={name}><Typography noWrap sx={{ fontSize: 13, flex: 1, minWidth: 0 }}>{name}</Typography></Tooltip>
      <Tooltip title={what}><Typography noWrap sx={{ fontSize: 12.5, color: 'var(--text-2)', maxWidth: '55%' }}>{what}</Typography></Tooltip>
      {!readOnly && <IconButton size="small" aria-label={t('remove', { name })} onClick={remove} sx={{ p: 0.25 }}><CloseIcon sx={{ fontSize: 16 }} /></IconButton>}
    </Box>
  );
  const formCard = p.form && <AddForm key={p.form.kind} form={p.form} onForm={p.onForm} picked={p.picked} onPicked={p.onPicked} geometry={g} draft={d}
    onAdd={(next) => { p.onChange(next); p.onForm(null); p.onPicked([]); }} />;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, minWidth: 0 }}>
      <Card title={t('bodies')} testId="strength-bodies" right={<>
        {total !== null && <Typography sx={{ fontSize: 12.5, color: 'var(--text-2)' }}>{fmt(total)} kg</Typography>}
        {!readOnly && (p.fileBodies?.length ?? 0) > 1 && <Button size="small" onClick={() => setChoosing(true)} sx={{ textTransform: 'none', minWidth: 0 }}>{t('chooseBodies')}</Button>}
      </>}>
        <Tooltip title={t('partSizeTip')}><Typography sx={{ fontSize: 12.5, color: 'var(--text-2)' }} data-testid="strength-part-size">{[0, 1, 2].map((k) => fmt(g.box[k + 3] - g.box[k])).join(' × ')} mm</Typography></Tooltip>
        <Box sx={{ maxHeight: 260, overflowY: 'auto' }}>
          {g.bodies.map((b, i) => (
            <Box key={b.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.4, minWidth: 0 }}>
              {g.bodies.length > 1 ? (
                <Tooltip title={p.hidden.has(`body_${i}`) ? t('show') : t('hide')}>
                  <IconButton size="small" aria-label={`${p.hidden.has(`body_${i}`) ? t('show') : t('hide')} ${b.name}`} onClick={() => p.onHidden(i)} sx={{ p: 0.25, color: p.hidden.has(`body_${i}`) ? 'var(--text-4)' : bodyColour(i) }}>
                    {p.hidden.has(`body_${i}`) ? <VisibilityOffIcon sx={{ fontSize: 17 }} /> : <VisibilityIcon sx={{ fontSize: 17 }} />}
                  </IconButton>
                </Tooltip>
              ) : <Dot colour={bodyColour(i)} />}
              <Tooltip title={b.name}><Typography noWrap sx={{ fontSize: 13, flex: 1, minWidth: 0 }}>{b.name}</Typography></Tooltip>
              {readOnly ? <Typography noWrap sx={{ fontSize: 12.5, color: 'var(--text-2)', maxWidth: '55%' }}>{d.bodies[i]?.name ?? '–'}</Typography>
                : <MaterialPick value={d.bodies[i]} options={p.materials} label={t('material')}
                    onChange={(m) => change({ bodies: d.bodies.map((x, k) => (k === i || (m && !x) ? m : x)) })} />}
            </Box>
          ))}
        </Box>
      </Card>

      <Card title={t('supports')} testId="strength-supports" right={!readOnly && <AddMenu label={t('add')} items={SUPPORT_KINDS} name={(k) => t(`kind.${k}`)} onPick={open} testId="add-support" />}>
        {d.supports.map((s, i) => row(`s${i}`, COLOUR[s.kind], s.name, supportText(s, g, t), () => change({ supports: d.supports.filter((_, k) => k !== i) })))}
        {p.form && isSupport(p.form.kind) && formCard}
      </Card>

      <Card title={t('loads')} testId="strength-loads" right={!readOnly && <AddMenu label={t('add')} items={[...LOAD_KINDS, 'mass'] as FormKind[]} name={(k) => t(`kind.${k}`)} onPick={open} testId="add-load" />}>
        {d.masses.map((m, i) => row(`m${i}`, COLOUR.mass, m.name, massText(m, t), () => change({ masses: d.masses.filter((_, k) => k !== i) })))}
        {d.loads.map((l, i) => row(`l${i}`, COLOUR[l.kind], l.name, loadText(l), () => change({ loads: d.loads.filter((_, k) => k !== i) })))}
        {p.form && !isSupport(p.form.kind) && p.form.kind !== 'joint' && formCard}
      </Card>

      {g.bodies.length > 1 && (!readOnly || d.joints.length > 0) && (
        <Card title={t('joints')} tip={t('jointsTip')} testId="strength-joints" right={!readOnly && <Button size="small" onClick={() => open('joint')} data-testid="add-joint" sx={{ textTransform: 'none', minWidth: 0 }}>+ {t('add')}</Button>}>
          {d.joints.map((j, i) => row(`j${i}`, COLOUR.joint, j.name, `${g.bodies[j.a]?.name} / ${g.bodies[j.b]?.name} · ${j.k.some((k) => k > 0) ? `${j.k.map((k) => typed(k / 1000)).join(' / ')} kN/mm` : t('open')}`,
            () => change({ joints: d.joints.filter((_, k) => k !== i) })))}
          {p.form?.kind === 'joint' && formCard}
        </Card>
      )}

      <EngineCard draft={d} editable={!readOnly || !!p.excitationEditable} onChange={p.onChange} onApply={readOnly ? p.onApply : undefined} applying={p.applying} />

      <Card title={t('meshAndModes')}>
        <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 1, mt: 1 }}>
          <Field label={t('meshSize')} unit="mm" value={d.size} disabled={readOnly} bad={num(d.size) === null} tip={t('meshSizeTip', { size: fmt(g.size) })} onChange={(size) => change({ size })} />
          <Field label={t('modesCount')} value={d.modes} disabled={readOnly} bad={num(d.modes) === null} onChange={(modes) => change({ modes })} />
          <Field label={t('power')} unit="kW" value={d.power} disabled={readOnly} bad={!!d.power.trim() && num(d.power) === null} tip={t('powerTip')} onChange={(power) => change({ power })} />
        </Box>
      </Card>
      {choosing && p.fileBodies && <BodiesDialog bodies={p.fileBodies} chosen={new Set(g.bodies.map((b) => b.name))} onClose={() => setChoosing(false)} onDone={(ids) => { setChoosing(false); p.onBodies(ids); }} />}
    </Box>
  );
}

type T = (key: string, o?: Record<string, unknown>) => string;

const supportText = (s: Support, g: Geometry, t: T): string => [
  s.kind === 'bolts' ? t('boltsCount', { n: countHoles(g, s.faces) }) + (s.seat_d ? `, Ø${typed(s.seat_d)}` : '') : `${t(`short.${s.kind}`)}, ${t('facesCount', { n: s.faces.length })}`,
  s.k ? `${s.k.map((k) => typed(k / 1000)).join(' / ')} kN/mm` : '',
  s.k_soft ? `${t('orders.soft')} ${s.k_soft.map((k) => typed(k / 1000)).join(' / ')} kN/mm` : '',
].filter(Boolean).join(' · ');
const massText = (m: Mass, t: T): string => `${typed(m.kg)} kg, ${t(`link.${m.link}`)}`;
const UNIT = { force: 'N', torque: 'N·m', g: 'g' } as const;
const loadText = (l: Load): string => {
  const v = l.kind === 'pressure' ? `${typed(l.mpa)} MPa` : l.kind === 'temperature' ? `${(l.dT ?? 0) > 0 ? '+' : ''}${typed(l.dT)} K` : `${(l.vector ?? []).map(typed).join(' / ')} ${UNIT[l.kind]}`;
  return l.case ? `${v} · ${l.case}` : v;
};

/** The engine or drive: orders, speeds and margin.  Off = nothing of it goes into the set-up.  Beside a finished run it changes the table only (`onApply`). */
export const EngineCard: React.FC<{ draft: Draft; editable: boolean; onChange: (d: Draft) => void; onApply?: () => void; applying?: boolean }> = ({ draft: d, editable, onChange, onApply, applying }) => {
  const { t } = useTranslation('structural');
  const e = d.excitation;
  if (!e && !editable) return null;
  const set = (part: Partial<NonNullable<Draft['excitation']>>) => onChange({ ...d, excitation: { ...(e ?? newExcitation()), ...part } });
  const wrong = e ? excitationOf(e) : null, bad = wrong && 'missing' in wrong ? wrong.missing : null;
  return (
    <Card title={t('orders.card')} tip={t('orders.cardTip')} testId="strength-engine" right={
      <FormControlLabel sx={{ mr: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{t('orders.on')}</Typography>} disabled={!editable}
        control={<Switch size="small" checked={!!e} disabled={!editable || (!!onApply && !!e)} onChange={(_ev, on) => onChange({ ...d, excitation: on ? newExcitation() : null })} inputProps={{ 'aria-label': t('orders.on') }} data-testid="engine-switch" />} />}>
      {e && <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', sm: 'repeat(2, minmax(0, 1fr))' }, gap: 1, mt: 1 }}>
        <Field label={t('orders.name')} value={e.name} disabled={!editable} onChange={(name) => set({ name })} testId="engine-name" />
        <Field label={t('orders.orders')} value={e.orders} disabled={!editable} bad={bad === 'excOrders' || bad === 'excOff'} tip={t('orders.ordersTip')} onChange={(orders) => set({ orders })} testId="engine-orders" />
        <Box sx={{ gridColumn: { sm: '1 / -1' }, display: 'flex', flexWrap: 'wrap', gap: 0.5 }} data-testid="engine-chips">
          {orderChips(e).map((c) => (
            <Tooltip key={c.order} title={t(c.on ? 'orders.chipOn' : 'orders.chipOff', { n: orderText(c.order) })}>
              <span><Chip size="small" label={orderText(c.order)} clickable={editable} disabled={!editable} variant={c.on ? 'filled' : 'outlined'} color={c.on ? 'primary' : 'default'} aria-pressed={c.on}
                onClick={() => set(toggleOrder(e, c.order))} data-testid={`engine-chip-${orderText(c.order)}`} sx={c.on ? undefined : { borderStyle: 'dashed', textDecoration: 'line-through' }} /></span>
            </Tooltip>
          ))}
        </Box>
        <FormControlLabel sx={{ gridColumn: { sm: '1 / -1' }, mr: 0 }} label={<Typography sx={{ fontSize: 13 }}>{t('orders.extra')}</Typography>} disabled={!editable || bad === 'excOrders'}
          control={<Checkbox size="small" checked={hasExtraOrders(e)} onChange={() => set(toggleExtraOrders(e))} data-testid="engine-extra" />} />
        <Field label={t('orders.rpmMin')} unit="rpm" value={e.rpmMin} disabled={!editable} bad={bad === 'excRange'} onChange={(rpmMin) => set({ rpmMin })} testId="engine-rpm-min" />
        <Field label={t('orders.rpmMax')} unit="rpm" value={e.rpmMax} disabled={!editable} bad={bad === 'excRange'} onChange={(rpmMax) => set({ rpmMax })} testId="engine-rpm-max" />
        <Field label={t('orders.working')} unit="rpm" value={e.working} disabled={!editable} bad={bad === 'excWorking'} tip={t('orders.workingTip')} onChange={(working) => set({ working })} testId="engine-working" />
        <Field label={t('orders.margin')} unit="%" value={e.margin} disabled={!editable} bad={bad === 'excMargin'} tip={t('orders.marginTip')} onChange={(margin) => set({ margin })} testId="engine-margin" />
      </Box>}
      {e && onApply && editable && <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 1 }}>
        <Tooltip title={t('orders.applyTip')}><span><Button size="small" variant="contained" disabled={!!bad || applying} onClick={onApply} data-testid="engine-apply" sx={{ textTransform: 'none' }}>{t('orders.apply')}</Button></span></Tooltip>
      </Box>}
    </Card>
  );
};

const AddMenu: React.FC<{ label: string; items: readonly FormKind[]; name: (k: FormKind) => string; onPick: (k: FormKind) => void; testId: string }> = ({ label, items, name, onPick, testId }) => {
  const [at, setAt] = useState<HTMLElement | null>(null);
  return <>
    <Button size="small" onClick={(e) => setAt(e.currentTarget)} data-testid={testId} sx={{ textTransform: 'none', minWidth: 0 }}>+ {label}</Button>
    <Menu anchorEl={at} open={!!at} onClose={() => setAt(null)}>
      {items.map((k) => <MenuItem key={k} dense data-testid={`${testId}-${k}`} onClick={() => { setAt(null); onPick(k); }}><Box sx={{ mr: 1, display: 'flex' }}><Dot colour={COLOUR[k]} /></Box>{name(k)}</MenuItem>)}
    </Menu>
  </>;
};

const MaterialPick: React.FC<{ value: Material | null; options: Material[]; label: string; onChange: (m: Material | null) => void }> = ({ value, options, label, onChange }) => (
  <Autocomplete<Material> size="small" options={options} value={value} onChange={(_e, m) => onChange(m)} getOptionLabel={(m) => m.name} isOptionEqualToValue={(a, b) => a.name === b.name}
    sx={{ width: '58%', flexShrink: 0 }} slotProps={{ popper: { style: { width: 280 } } }}
    renderOption={(props, m) => { const { key, ...rest } = props as { key: string } & React.HTMLAttributes<HTMLLIElement>; return <li key={key} {...rest}><Box sx={{ display: 'flex', width: '100%', gap: 1, fontSize: 13 }}><span style={{ flex: 1 }}>{m.name}</span><span style={{ color: 'var(--text-3)' }}>{fmt(m.E / 1000)} GPa</span></Box></li>; }}
    renderInput={(params) => <TextField {...params} placeholder={label} error={!value} inputProps={{ ...params.inputProps, 'aria-label': label }} />} />
);

export const Field: React.FC<{ label: string; unit?: string; value: string; onChange: (v: string) => void; bad?: boolean; tip?: string; disabled?: boolean; testId?: string }> = ({ label, unit, value, onChange, bad, tip, disabled, testId }) => (
  <TextField size="small" label={unit ? `${label}, ${unit}` : label} value={value} onChange={(e) => onChange(e.target.value)} error={bad} disabled={disabled} InputLabelProps={{ shrink: true }}
    InputProps={{ endAdornment: tip ? <HelpTip title={tip} /> : undefined }} inputProps={{ 'aria-label': label, 'aria-invalid': bad || undefined, 'data-testid': testId, inputMode: 'text' }} sx={{ minWidth: 0 }} />
);

/** One support, load, mass or joint being written; the faces are picked in the view meanwhile. */
const AddForm: React.FC<{ form: Form; onForm: (f: Form | null) => void; picked: number[]; onPicked: (ids: number[]) => void; geometry: Geometry; draft: Draft; onAdd: (d: Draft) => void }> = ({ form, onForm, picked, onPicked, geometry: g, draft, onAdd }) => {
  const { t } = useTranslation('structural');
  const [bad, setBad] = useState<string[]>([]);
  const kind = form.kind, v = form.v;
  const set = (k: string, x: string) => { setBad([]); onForm({ ...form, v: { ...v, [k]: x } }); };
  const f = (k: string, label: string, unit?: string, tip?: string) => <Field key={k} label={label} unit={unit} tip={tip} value={v[k] ?? ''} bad={bad.includes(k)} onChange={(x) => set(k, x)} testId={`form-${k}`} />;
  const pick = (k: string, label: string, options: Array<[string, string]>) => (
    <TextField key={k} select size="small" label={label} value={v[k] ?? ''} error={bad.includes(k)} onChange={(e) => set(k, e.target.value)} InputLabelProps={{ shrink: true }} sx={{ minWidth: 0 }}>
      {options.map(([id, name]) => <MenuItem key={id} value={id} dense>{name}</MenuItem>)}
    </TextField>
  );
  const sides = useMemo(() => (kind === 'bolts' ? holeSides(g, picked) : null), [kind, g, picked]);
  const add = () => {
    const count = [...draft.supports, ...draft.loads, ...draft.masses, ...draft.joints].filter((r) => ('kind' in r ? r.kind : 'kg' in r ? 'mass' : 'joint') === kind).length;
    const r = toRow(form, picked, g, `${t(`kind.${kind}`)} ${count + 1}`);
    if ('bad' in r) { setBad(r.bad); return; }
    onAdd({ ...draft, [r.into]: [...draft[r.into], r.row] } as Draft);
  };
  const three = { display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 1 } as const;
  const two = { display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 1 } as const;
  const body = (k: string, label: string) => pick(k, label, g.bodies.map((b, i) => [String(i), b.name]));
  return (
    <Box data-testid="strength-form" sx={{ mt: 1, p: 1.25, borderRadius: 1.5, border: '1px solid var(--line)', display: 'flex', flexDirection: 'column', gap: 1.25 }}>
      <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{t(`kind.${kind}`)}</Typography>
      <Box sx={two}>{f('name', t('name'))}{isLoadKind(kind) && f('case', t('case'), undefined, t('caseTip'))}
        {(kind === 'fixed' || kind === 'bolts') && pick('stiff', t('behind'), [['rigid', t('rigid')], ['spring', t('spring')]])}
        {kind === 'mass' && pick('link', t('linkLabel'), [['rigid', t('link.rigid')], ['spread', t('link.spread')]])}</Box>
      {kind === 'bolts' && <Box sx={two}>{pick('hold', t('hold'), [['seat', t('holdSeat')], ['wall', t('holdWall')], ['both', t('holdBoth')]])}
        {v.hold !== 'wall' && f('seat', t('seatDiameter'), 'mm', t('seatTip'))}
        {v.hold !== 'wall' && pick('end', t('sideLabel'), [['both', t('bothSides')], ['0', sides?.[0] ?? t('sideA')], ['1', sides?.[1] ?? t('sideB')]])}</Box>}
      {v.stiff === 'spring' && <Box sx={three}>{f('kx', 'X', 'kN/mm')}{f('ky', 'Y', 'kN/mm')}{f('kz', 'Z', 'kN/mm')}</Box>}
      {draft.excitation && (kind === 'fixed' || kind === 'bolts') && <Box sx={three}>{f('sx', `${t('orders.soft')} X`, 'kN/mm', t('orders.softTip'))}{f('sy', `${t('orders.soft')} Y`, 'kN/mm')}{f('sz', `${t('orders.soft')} Z`, 'kN/mm')}</Box>}
      {kind === 'joint' && <><Box sx={two}>{body('a', t('bodyA'))}{body('b', t('bodyB'))}</Box><Box sx={three}>{f('kx', 'X', 'kN/mm')}{f('ky', 'Y', 'kN/mm')}{f('kz', 'Z', 'kN/mm', t('jointZeroTip'))}</Box></>}
      {kind === 'slide' && <Box sx={three}>{f('x', t('freeAlong', { axis: 'X' }))}{f('y', t('freeAlong', { axis: 'Y' }))}{f('z', t('freeAlong', { axis: 'Z' }))}</Box>}
      {(kind === 'force' || kind === 'torque' || kind === 'g') && <Box sx={three}>{f('x', 'X', UNIT[kind])}{f('y', 'Y', UNIT[kind])}{f('z', 'Z', UNIT[kind], kind === 'g' ? t('gTip') : undefined)}</Box>}
      {kind === 'pressure' && f('mpa', t('kind.pressure'), 'MPa', t('pressureTip'))}
      {kind === 'temperature' && f('dT', t('kind.temperature'), 'K', t('temperatureTip'))}
      {kind === 'mass' && <>{f('kg', t('massValue'), 'kg')}<Box sx={three}>{f('x', t('centreAxis', { axis: 'X' }), 'mm')}{f('y', t('centreAxis', { axis: 'Y' }), 'mm')}{f('z', t('centreAxis', { axis: 'Z' }), 'mm')}</Box>
        <Box sx={three}>{f('ix', 'Ixx', 'kg·m²')}{f('iy', 'Iyy', 'kg·m²')}{f('iz', 'Izz', 'kg·m²')}</Box></>}
      {needsFaces(kind) && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
          <Typography role={bad.includes('faces') ? 'alert' : undefined} data-testid="picked-count" sx={{ fontSize: 13, flex: 1, minWidth: 110, color: bad.includes('faces') ? 'error.main' : undefined, fontWeight: picked.length ? 700 : 400 }}>
            {picked.length ? (kind === 'bolts' ? t('boltsCount', { n: countHoles(g, picked) }) : t('facesCount', { n: picked.length })) : t(kind === 'bolts' ? 'pickHoles' : 'pickFaces')}</Typography>
          <Tooltip title={t('allEqualTip')}><span><Button size="small" variant="outlined" disabled={!picked.length} onClick={() => onPicked(equalFaces(g, picked))} data-testid="all-equal" sx={{ textTransform: 'none' }}>{t('allEqual')}</Button></span></Tooltip>
          <Button size="small" variant="outlined" disabled={!picked.length} onClick={() => onPicked([])} sx={{ textTransform: 'none' }}>{t('clear')}</Button>
        </Box>
      )}
      <Box sx={{ display: 'flex', gap: 1, justifyContent: 'flex-end' }}>
        <Button size="small" onClick={() => onForm(null)} sx={{ textTransform: 'none' }}>{t('cancel')}</Button>
        <Button size="small" variant="contained" onClick={add} data-testid="form-add" sx={{ textTransform: 'none' }}>{t('addThis')}</Button>
      </Box>
    </Box>
  );
};
const isLoadKind = (k: FormKind) => (LOAD_KINDS as readonly string[]).includes(k);

/** Which bodies of the file are computed: a whole machine has more than a strength run needs. */
export const BodiesDialog: React.FC<{ bodies: Array<{ id: number; name: string }>; chosen: ReadonlySet<string>; onClose: () => void; onDone: (ids: number[]) => void }> = ({ bodies, chosen, onClose, onDone }) => {
  const { t } = useTranslation('structural');
  const [ids, setIds] = useState<ReadonlySet<number>>(() => new Set(bodies.filter((b) => chosen.has(b.name)).map((b) => b.id)));
  const [find, setFind] = useState('');
  const shown = bodies.filter((b) => b.name.toLowerCase().includes(find.trim().toLowerCase()));
  const flip = (id: number) => setIds((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const allShown = shown.length > 0 && shown.every((b) => ids.has(b.id));
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle sx={{ fontSize: 16 }}>{t('chooseBodies')} · {ids.size} / {bodies.length}</DialogTitle>
      <DialogContent>
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', mt: 0.5, mb: 1 }}>
          <TextField size="small" fullWidth value={find} onChange={(e) => setFind(e.target.value)} placeholder={t('find')} inputProps={{ 'aria-label': t('find') }} />
          <Button size="small" onClick={() => setIds((s) => { const n = new Set(s); for (const b of shown) if (allShown) n.delete(b.id); else n.add(b.id); return n; })} sx={{ textTransform: 'none', whiteSpace: 'nowrap' }}>{allShown ? t('noneOfThem') : t('allOfThem')}</Button>
        </Box>
        <Box sx={{ maxHeight: '50vh', overflowY: 'auto' }}>
          {shown.map((b) => (
            <Box key={b.id} component="label" sx={{ display: 'flex', alignItems: 'center', cursor: 'pointer' }}>
              <Checkbox size="small" checked={ids.has(b.id)} onChange={() => flip(b.id)} /><Typography noWrap sx={{ fontSize: 13 }}>{b.name}</Typography>
            </Box>
          ))}
        </Box>
      </DialogContent>
      <DialogActions><Button onClick={onClose}>{t('cancel')}</Button><Button variant="contained" disabled={!ids.size} onClick={() => onDone([...ids].sort((a, b) => a - b))}>{t('take')}</Button></DialogActions>
    </Dialog>
  );
};
