// The specification of a PROPELLER project (owner 2026-12-13; fields from US · propeller) or an OTHER project (the flexible one:
// requirement, interface, acceptance-test and open-question tables; worked example our thrust stand), drawn from the server's data-file schema
// (typed_spec.py): one tab per step, typed inputs with the schema's hard limits, tables whose rows are added, removed and reordered,
// the server's cross-field checks beside the step they concern, inches beside mm, a printable sheet and the change history.  The
// project owner and admins edit (`can_edit`), every other member reads.  No assistant, no submit flow: an internal form.
import { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Checkbox, CircularProgress, FormControlLabel, IconButton, InputAdornment, MenuItem, Paper, Stack, Tab, Tabs, TextField, Tooltip, Typography } from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward';
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward';
import PrintOutlinedIcon from '@mui/icons-material/PrintOutlined';
import HelpTip from '../../../components/common/HelpTip';
import { readView, writeView } from '../../../lib/viewMemory';
import {
  addRow, changeLines, checksFor, inches, localized, moveRow, outOfRange, parseNumber, printHtml, removeRow, rowsOf, shown, typedSpecApi, withValue,
  type TsCheck, type TsColumn, type TsField, type TsSpec, type TsValues,
} from '../typedSpec';

type T = (key: string, args?: Record<string, unknown>) => string;
interface Props { projectId: string; lang: string; ct: T; memoryScope: string | null }
const isConflict = (e: unknown) => (e as { status?: unknown } | null)?.status === 409;

export default function TypedSpecForm({ projectId, lang, ct, memoryScope }: Props) {
  const [spec, setSpec] = useState<TsSpec | null>(null);
  const [values, setValues] = useState<TsValues>({});
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState(false);
  const [step, setStep] = useState(0);
  const [openRev, setOpenRev] = useState<number | null>(null);   // the history entry whose changes are shown in full
  const edits = useRef(0);                               // an edit typed while a save is in flight is not lost

  useEffect(() => {
    let live = true;
    setSpec(null); setError(''); setDirty(false); setConflict(false);
    typedSpecApi.get(projectId).then((s) => {
      if (!live) return;
      setSpec(s); setValues(s.fields ?? {});
      const n = s.schema.sections.length;
      const remembered = memoryScope ? readView<number>(memoryScope, (raw) => (typeof raw === 'number' && raw >= 0 && raw < n ? raw : null)) : null;
      setStep(remembered ?? 0);
    }).catch((e) => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [projectId, memoryScope]);

  if (error && !spec) return <Alert severity="error">{error}</Alert>;
  if (!spec) return <CircularProgress size={18} />;
  const schema = spec.schema;
  const canEdit = spec.can_edit;
  const section = schema.sections[Math.min(step, schema.sections.length - 1)];
  const yesNo: [string, string] = [ct('typedSpec.yes'), ct('typedSpec.no')];
  const set = (id: string, v: unknown) => { edits.current += 1; setValues((f) => withValue(f, id, v)); setDirty(true); };
  const chooseStep = (i: number) => { setStep(i); if (memoryScope) writeView(memoryScope, i); };
  const save = async () => {
    setBusy(true); setError(''); setConflict(false);
    const startedAt = edits.current;
    try {
      const saved = await typedSpecApi.save(projectId, values, spec.revision);
      const typedMeanwhile = edits.current !== startedAt;
      setSpec((s) => (s ? { ...s, revision: saved.revision, updated_at: saved.updated_at, updated_by: saved.updated_by, checks: saved.checks, completeness: saved.completeness } : s));
      if (!typedMeanwhile) setValues(saved.fields ?? {});
      setDirty(typedMeanwhile);
      typedSpecApi.get(projectId).then((fresh) => setSpec((s) => (s ? { ...s, history: fresh.history } : s))).catch(() => { /* the list waits for the next open */ });
    } catch (e) {
      setConflict(isConflict(e));
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  };
  const reload = async () => {
    setBusy(true);
    try { const fresh = await typedSpecApi.get(projectId); setSpec(fresh); setValues(fresh.fields ?? {}); setDirty(false); setConflict(false); setError(''); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const print = () => {
    const w = window.open('', '_blank');
    if (!w) return;
    w.document.write(printHtml({ ...spec, fields: values }, localized(schema.title, lang), lang, yesNo, ct('spec.revision', { n: spec.revision })));
    w.document.close();
    w.focus();
    w.print();
  };
  const fieldOf = (id: string) => schema.sections.flatMap((s) => s.fields).find((x) => x.id === id);
  const labelOf = (id: string) => { const f = fieldOf(id); return f ? localized(f.label, lang) : id; };
  const stepChecks = section.fields.flatMap((f) => spec.checks.filter((c) => c.field === f.id));
  const missing = new Set(spec.completeness.missing);

  return <Box sx={{ minWidth: 0 }} data-testid="typed-spec">
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1, flexWrap: 'wrap' }}>
      <Typography sx={{ fontSize: 15, fontWeight: 800, color: 'var(--text-0)' }}>{localized(schema.title, lang)}</Typography>
      <HelpTip title={ct(canEdit ? 'typedSpec.tipEdit' : 'typedSpec.tipRead')} />
      <Tooltip title={ct('typedSpec.requiredTip')}><Typography data-testid="typed-spec-required" sx={{ fontSize: 12, color: 'var(--text-2)' }}>{ct('typedSpec.required', { answered: spec.completeness.answered, total: spec.completeness.total })}</Typography></Tooltip>
      <Box sx={{ flex: 1 }} />
      {spec.revision > 0 && <Tooltip title={ct('spec.revisionTip', { by: spec.updated_by ?? '', at: spec.updated_at ? new Date(spec.updated_at).toLocaleString() : '' })}><Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{ct('spec.revision', { n: spec.revision })}</Typography></Tooltip>}
      <Tooltip title={ct('typedSpec.print')}><IconButton size="small" aria-label={ct('typedSpec.print')} data-testid="typed-spec-print" onClick={print}><PrintOutlinedIcon fontSize="small" /></IconButton></Tooltip>
      {canEdit && <Button size="small" variant="contained" disabled={busy || !dirty} data-testid="typed-spec-save" onClick={() => void save()}>{busy ? <CircularProgress size={14} /> : ct('spec.save')}</Button>}
    </Box>
    {error && <Alert severity="error" sx={{ mb: 1 }} action={conflict ? <Button color="inherit" size="small" disabled={busy} onClick={() => void reload()}>{ct('spec.reload')}</Button> : undefined}>{conflict ? ct('typedSpec.conflict') : error}</Alert>}
    <Tabs value={step} onChange={(_e, v: number) => chooseStep(v)} variant="scrollable" scrollButtons="auto" sx={{ mb: 1, minHeight: 32 }}>
      {schema.sections.map((s, i) => <Tab key={s.id} value={i} label={localized(s.title, lang)} sx={{ minHeight: 32, py: 0.5, fontSize: 12 }} />)}
    </Tabs>
    {stepChecks.length > 0 && <Stack spacing={0.5} sx={{ mb: 1 }} data-testid="typed-spec-checks">{stepChecks.map((c, i) => <Alert key={i} severity={c.level === 'info' ? 'info' : c.level === 'error' ? 'error' : 'warning'}
      action={canEdit && c.level === 'info' && typeof c.hover_thrust_N === 'number' ? <Button color="inherit" size="small" onClick={() => set(c.field, [...rowsOf(values[c.field]), { name: 'hover', thrust_N: c.hover_thrust_N, airspeed_ms: 0, priority: 'main' }])}>{ct('typedSpec.addHover')}</Button> : undefined}>
      {checkText(c, labelOf, ct)}</Alert>)}</Stack>}
    <Paper variant="outlined" sx={{ p: 1.5 }}>
      <Stack spacing={1.4}>
        {section.fields.filter((f) => shown(f, values)).map((field) => <Box key={field.id} data-field={field.id}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.5 }}>
            <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{localized(field.label, lang)}{field.unit && field.kind !== 'rows' ? `, ${field.unit}` : ''}{field.required ? ' *' : ''}</Typography>
            {field.tip && <HelpTip title={localized(field.tip, lang)} />}
            {field.required && missing.has(field.id) && spec.revision > 0 && <Typography sx={{ fontSize: 12, color: 'error.main' }}>{ct('typedSpec.missing')}</Typography>}
          </Box>
          <FieldInput field={field} value={values[field.id]} lang={lang} ct={ct} disabled={!canEdit} checks={spec.checks} onChange={(v) => set(field.id, v)} />
        </Box>)}
      </Stack>
    </Paper>
    {spec.history.length > 0 && <Paper variant="outlined" sx={{ p: 1.5, mt: 1.5 }} data-testid="typed-spec-history">
      <Typography sx={{ fontSize: 13, fontWeight: 700, mb: 0.5 }}>{ct('spec.history')}</Typography>
      {spec.history.slice(0, 20).map((h) => <Box key={h.revision} sx={{ py: 0.4, borderBottom: '1px solid var(--line-soft)' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Typography sx={{ fontSize: 12, flex: 1 }}>{ct('spec.revision', { n: h.revision })} · {new Date(h.at).toLocaleString()} · {h.by}</Typography>
          <Button size="small" data-testid={`typed-spec-history-${h.revision}`} onClick={() => setOpenRev(openRev === h.revision ? null : h.revision)}>{ct(openRev === h.revision ? 'typedSpec.hideChanges' : 'typedSpec.showChanges')}</Button>
        </Box>
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{h.changes.map((c) => labelOf(c.field) + (c.rows ? ` (${rowsText(c.rows, ct)})` : '')).join('; ')}</Typography>
        {openRev === h.revision && <Box sx={{ pl: 1.5, py: 0.5 }}>{h.changes.map((c) => <Box key={c.field} sx={{ mb: 0.5 }}>
          <Typography sx={{ fontSize: 12, fontWeight: 700 }}>{labelOf(c.field)}</Typography>
          {changeLines(c, fieldOf(c.field), lang, yesNo).map((line, i) => <Typography key={i} sx={{ fontSize: 12, fontFamily: 'monospace', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{line}</Typography>)}
        </Box>)}</Box>}
      </Box>)}
    </Paper>}
  </Box>;
}

const rowsText = (r: { added: number; removed: number; edited: number }, ct: T) =>
  (['added', 'removed', 'edited'] as const).filter((k) => r[k] > 0).map((k) => ct(`typedSpec.rows.${k}`, { n: r[k] })).join(', ');

/** A check as the user reads it: the field (and the row of a table) it concerns, then the server's message. */
function checkText(c: TsCheck, labelOf: (id: string) => string, ct: T): string {
  return `${labelOf(c.field)}${typeof c.row === 'number' ? ` · ${ct('typedSpec.row', { n: c.row + 1 })}` : ''}: ${c.message}`;
}

const numText = (v: unknown): string => (typeof v === 'number' ? String(v) : '');

interface InputProps { field: TsField; value: unknown; lang: string; ct: T; disabled: boolean; checks: TsCheck[]; onChange: (v: unknown) => void }

/** One field of the schema: the input of its kind. */
function FieldInput({ field, value: v, lang, ct, disabled, checks, onChange: put }: InputProps) {
  const opts = field.options ?? [];
  const name = localized(field.label, lang);
  const placeholder = field.default !== undefined && field.default !== null ? ct('typedSpec.default', { v: field.kind === 'bool' ? (field.default ? ct('typedSpec.yes') : ct('typedSpec.no')) : localized(opts.find((o) => o.value === field.default)?.label, lang) || String(field.default) }) : undefined;
  switch (field.kind) {
    case 'text': case 'longtext':
      return <TextField size="small" fullWidth disabled={disabled} multiline={field.kind === 'longtext'} minRows={field.kind === 'longtext' ? 2 : undefined} value={typeof v === 'string' ? v : ''} placeholder={placeholder} onChange={(e) => put(e.target.value)} inputProps={{ maxLength: field.kind === 'text' ? 200 : 4000, 'aria-label': name }} />;
    case 'number':
      return <NumberBox spec={field} value={v} unit={field.unit} inch={field.inch} placeholder={placeholder} disabled={disabled} ct={ct} label={name} onChange={put} width={220} />;
    case 'range': {
      const r = (v && typeof v === 'object' ? v : {}) as Record<string, unknown>;
      return <Box sx={{ display: 'flex', gap: 0.5, maxWidth: 360 }}>{(['min', 'max'] as const).map((k) => <NumberBox key={k} spec={field} value={r[k]} unit={field.unit} disabled={disabled} ct={ct} label={ct(`spec.${k}`)} onChange={(n) => put({ min: null, max: null, ...r, [k]: n })} />)}</Box>;
    }
    case 'choice':
      return <TextField select size="small" sx={{ minWidth: 240 }} disabled={disabled} value={typeof v === 'string' ? v : ''} onChange={(e) => put(e.target.value || null)} SelectProps={{ displayEmpty: true }} inputProps={{ 'aria-label': name }}>
        <MenuItem value=""><Typography sx={{ fontSize: 13, color: 'var(--text-3)' }}>{placeholder ?? ct('spec.notSet')}</Typography></MenuItem>{opts.map((o) => <MenuItem key={o.value} value={o.value}>{localized(o.label, lang)}</MenuItem>)}</TextField>;
    case 'bool':
      return <TextField select size="small" sx={{ minWidth: 140 }} disabled={disabled} value={v === true ? 'yes' : v === false ? 'no' : ''} onChange={(e) => put(e.target.value === 'yes' ? true : e.target.value === 'no' ? false : null)} SelectProps={{ displayEmpty: true }} inputProps={{ 'aria-label': name }}>
        <MenuItem value=""><Typography sx={{ fontSize: 13, color: 'var(--text-3)' }}>{placeholder ?? ct('spec.notSet')}</Typography></MenuItem><MenuItem value="yes">{ct('typedSpec.yes')}</MenuItem><MenuItem value="no">{ct('typedSpec.no')}</MenuItem></TextField>;
    case 'multi': {
      const on = new Set(Array.isArray(v) ? v as string[] : []);
      return <Box sx={{ display: 'flex', flexWrap: 'wrap' }}>{opts.map((o) => <FormControlLabel key={o.value} control={<Checkbox size="small" disabled={disabled} checked={on.has(o.value)} onChange={(e) => { const next = new Set(on); if (e.target.checked) next.add(o.value); else next.delete(o.value); put(opts.map((x) => x.value).filter((x) => next.has(x))); }} />} label={<Typography sx={{ fontSize: 13 }}>{localized(o.label, lang)}</Typography>} />)}</Box>;
    }
    case 'list':
      return <ListBox value={Array.isArray(v) ? (v as string[]) : []} disabled={disabled} label={name} onChange={put} />;
    case 'rows':
      return <RowsTable field={field} value={v} lang={lang} ct={ct} disabled={disabled} checks={checks} onChange={put} />;
    default:
      return null;
  }
}

/** A table answer: one line per row, typed cells, add / remove / move up / move down; a row with a check is marked. */
function RowsTable({ field, value, lang, ct, disabled, checks, onChange }: Omit<InputProps, 'field'> & { field: TsField }) {
  const rows = rowsOf(value);
  const cols = field.columns ?? [];
  const full = field.max_rows !== undefined && rows.length >= field.max_rows;
  const cell = (c: TsColumn, row: Record<string, unknown>, i: number) => {
    const put = (x: unknown) => onChange(rows.map((r, j) => (j === i ? { ...r, [c.id]: x } : r)));
    const label = localized(c.label, lang);
    if (c.kind === 'number') return <NumberBox spec={c} value={row[c.id]} unit={c.unit} disabled={disabled} ct={ct} label={label} onChange={put} width={c.unit ? 120 : 90} />;
    if (c.kind === 'choice') return <TextField select size="small" sx={{ minWidth: 130 }} disabled={disabled} label={label} value={typeof row[c.id] === 'string' ? row[c.id] : ''} onChange={(e) => put(e.target.value || null)}>
      <MenuItem value="">{ct('spec.notSet')}</MenuItem>{(c.options ?? []).map((o) => <MenuItem key={o.value} value={o.value}>{localized(o.label, lang)}</MenuItem>)}</TextField>;
    return <TextField size="small" sx={{ minWidth: c.kind === 'longtext' ? 260 : 150 }} multiline={c.kind === 'longtext'} disabled={disabled} label={label} value={typeof row[c.id] === 'string' ? row[c.id] as string : ''} onChange={(e) => put(e.target.value)} inputProps={{ maxLength: c.kind === 'longtext' ? 4000 : 200 }} />;
  };
  return <Stack spacing={0.8} data-testid={`typed-spec-rows-${field.id}`}>
    {rows.map((row, i) => { const flagged = checksFor(checks, field.id, i).length > 0;
      return <Box key={i} data-row={i} sx={{ display: 'flex', gap: 0.8, alignItems: 'flex-start', flexWrap: 'wrap', p: 0.75, borderRadius: 1, border: '1px solid', borderColor: flagged ? 'warning.main' : 'var(--line-soft)' }}>
        <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-2)', pt: 1, minWidth: 18 }}>{i + 1}</Typography>
        {cols.map((c) => <Box key={c.id}>{cell(c, row, i)}</Box>)}
        {!disabled && <Box sx={{ display: 'flex', ml: 'auto' }}>
          <Tooltip title={ct('typedSpec.moveUp')}><span><IconButton size="small" disabled={i === 0} aria-label={ct('typedSpec.moveUp')} onClick={() => onChange(moveRow(rows, i, -1))}><ArrowUpwardIcon fontSize="small" /></IconButton></span></Tooltip>
          <Tooltip title={ct('typedSpec.moveDown')}><span><IconButton size="small" disabled={i === rows.length - 1} aria-label={ct('typedSpec.moveDown')} onClick={() => onChange(moveRow(rows, i, 1))}><ArrowDownwardIcon fontSize="small" /></IconButton></span></Tooltip>
          <Tooltip title={ct('spec.removeRow')}><IconButton size="small" aria-label={ct('spec.removeRow')} onClick={() => onChange(removeRow(rows, i))}><DeleteOutlineIcon fontSize="small" /></IconButton></Tooltip>
        </Box>}
      </Box>; })}
    {!disabled && <Box><Button size="small" startIcon={<AddIcon />} disabled={full} data-testid={`typed-spec-add-${field.id}`} onClick={() => onChange(addRow(rows, cols))}>{ct('spec.addRow')}</Button></Box>}
  </Stack>;
}

/** A comma-separated list, taken when the box is left or Enter is pressed. */
function ListBox({ value, disabled, label, onChange }: { value: string[]; disabled: boolean; label: string; onChange: (v: string[]) => void }) {
  const [text, setText] = useState(value.join(', '));
  useEffect(() => { setText(value.join(', ')); }, [value.join('\u0001')]); // eslint-disable-line react-hooks/exhaustive-deps
  const commit = () => { const next = text.split(',').map((x) => x.trim()).filter((x, i, all) => x && all.indexOf(x) === i); if (next.join('\u0001') !== value.join('\u0001')) onChange(next); };
  return <TextField size="small" fullWidth disabled={disabled} value={text} onChange={(e) => setText(e.target.value)} onBlur={commit}
    onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); commit(); } }} inputProps={{ 'aria-label': label }} />;
}

/** A number with its unit (and inches beside mm) in the box; a value outside the schema's limits is red, with the limit in the tooltip. */
function NumberBox({ spec, value, unit, inch = false, placeholder, disabled, ct, label, onChange, width }: { spec: { min?: number; max?: number; integer?: boolean }; value: unknown; unit?: string; inch?: boolean; placeholder?: string; disabled: boolean; ct: T; label?: string; onChange: (n: number | null) => void; width?: number }) {
  const [text, setText] = useState(numText(value));
  useEffect(() => { setText((t) => (parseNumber(t) === (typeof value === 'number' ? value : null) ? t : numText(value))); }, [value]);
  const n = parseNumber(text);
  const range = typeof n === 'number' ? outOfRange(spec, n) : null;
  const bad = n === undefined || !!range;
  const adorn = [unit, inch ? inches(typeof n === 'number' ? n : value) : ''].filter(Boolean).join(' · ');
  const box = <TextField size="small" sx={{ width: width ?? '100%', minWidth: 64 }} disabled={disabled} value={text} error={bad} label={label} placeholder={placeholder}
    onChange={(e) => { setText(e.target.value); const x = parseNumber(e.target.value); if (x !== undefined) onChange(x); }}
    inputProps={{ inputMode: 'decimal' }} InputProps={adorn ? { endAdornment: <InputAdornment position="end"><Typography sx={{ fontSize: 11, color: 'var(--text-3)', whiteSpace: 'nowrap' }}>{adorn}</Typography></InputAdornment> } : undefined} />;
  return range ? <Tooltip title={ct(`typedSpec.${range.key}`, { limit: range.limit })}>{box}</Tooltip> : box;
}

