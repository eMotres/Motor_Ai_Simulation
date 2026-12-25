// The specification of a PROPELLER project (owner 2026-12-13; fields from US · propeller) or an OTHER project (the flexible one:
// requirement, interface, acceptance-test and open-question tables; worked example our thrust stand), drawn from the server's
// data-file schema (typed_spec.py) as ONE table on the same page as a motor's specification (owner 2026-12-25: "take the same
// interface", "the table view, no wizard here").  A press on a line opens that line, Edit opens a section's answers, Add row a new
// row; Save in that window writes the specification, Cancel leaves it as it was.  The server's cross-field checks stand under the
// section they concern; inches beside mm, a printable sheet and the change history stay.  The project owner and admins edit
// (`can_edit`), every other member reads.  No assistant, no submit flow: an internal form.
import { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Checkbox, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, IconButton, InputAdornment, MenuItem, Paper, Stack, TextField, Tooltip, Typography } from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward';
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward';
import PrintOutlinedIcon from '@mui/icons-material/PrintOutlined';
import HelpTip from '../../../components/common/HelpTip';
import { NARROW } from '../../../lib/narrowLayout';
import SpecSheet, { sheetTexts } from './SpecSheet';
import { SpecHead } from './specWizard/specTableUi';
import { editorLayout, nextNo, rolesOf, typedSheet } from '../specSheet';
import {
  addRow, changeLines, inches, localized, moveRow, outOfRange, parseNumber, printHtml, removeRow, rowsOf, shown, typedSpecApi, withValue,
  type TsCheck, type TsColumn, type TsField, type TsRow, type TsSpec, type TsValues,
} from '../typedSpec';

type T = (key: string, args?: Record<string, unknown>) => string;
interface Props { projectId: string; projectTitle: string; lang: string; ct: T }
/** What the edit window shows: one row of a table, one answer, or all answers of a section outside its tables. */
type Editing = { kind: 'row'; field: string; row: number; added: boolean } | { kind: 'field'; field: string } | { kind: 'section'; section: string };
const isConflict = (e: unknown) => (e as { status?: unknown } | null)?.status === 409;

export default function TypedSpecForm({ projectId, projectTitle, lang, ct }: Props) {
  const [spec, setSpec] = useState<TsSpec | null>(null);
  const [values, setValues] = useState<TsValues>({});
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState(false);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [asked, setAsked] = useState(false);                     // "Remove row" was pressed once: the second press removes
  const [history, setHistory] = useState(false);
  const [openRev, setOpenRev] = useState<number | null>(null);   // the history entry whose changes are shown in full
  const before = useRef<TsValues>({});                           // the answers as they were when the edit window opened
  const edits = useRef(0);                                       // counts edits, so one typed while a save is in flight is not lost

  useEffect(() => {
    let live = true;
    setSpec(null); setError(''); setDirty(false); setConflict(false); setEditing(null);
    typedSpecApi.get(projectId).then((s) => { if (live) { setSpec(s); setValues(s.fields ?? {}); } })
      .catch((e) => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [projectId]);

  if (error && !spec) return <Alert severity="error">{error}</Alert>;
  if (!spec) return <CircularProgress size={18} />;
  const schema = spec.schema;
  const yesNo: [string, string] = [ct('typedSpec.yes'), ct('typedSpec.no')];
  // the table shows what is saved: an edit in the open window appears in it only after Save
  const sheet = typedSheet(schema, spec.fields, lang, sheetTexts(ct));
  const canEdit = spec.can_edit;
  const allFields = schema.sections.flatMap((s) => s.fields);
  const fieldOf = (id: string) => allFields.find((x) => x.id === id);
  const labelOf = (id: string) => { const f = fieldOf(id); return f ? localized(f.label, lang) : id; };

  const open = (e: Editing, next: TsValues = values) => { before.current = values; setValues(next); setDirty(false); setError(''); setConflict(false); setAsked(false); setEditing(e); };
  const close = () => { setValues(before.current); setDirty(false); setError(''); setConflict(false); setEditing(null); };
  const set = (id: string, v: unknown) => { edits.current += 1; setValues((f) => withValue(f, id, v)); setDirty(true); };
  const openLine = (field: string, row?: number) => open(row === undefined ? { kind: 'field', field } : { kind: 'row', field, row, added: false });
  const openNew = (id: string, seed: TsRow = {}) => {
    const f = fieldOf(id); if (!f) return;
    const rows = rowsOf(values[id]), cols = f.columns ?? [], last = rows[rows.length - 1];
    const next = addRow(rows, cols);
    const fresh: TsRow = { ...next[rows.length], ...(rolesOf(cols).no ? { no: nextNo(rows) || null } : {}), ...(rolesOf(cols).group && last?.group ? { group: last.group } : {}), ...seed };
    open({ kind: 'row', field: id, row: rows.length, added: true }, withValue(values, id, [...rows, fresh]));
    if (Object.keys(seed).length) setDirty(true);                // a proposed row can be saved as it stands
  };
  const save = async (next: TsValues = values) => {
    setBusy(true); setError(''); setConflict(false);
    const startedAt = edits.current;
    try {
      const saved = await typedSpecApi.save(projectId, next, spec.revision);
      setSpec((s) => (s ? { ...s, fields: saved.fields ?? {}, revision: saved.revision, updated_at: saved.updated_at, updated_by: saved.updated_by, checks: saved.checks, completeness: saved.completeness } : s));
      before.current = saved.fields ?? {};
      const more = next === values && edits.current !== startedAt;   // typed meanwhile: it stays in the window, unsaved; Cancel goes back to what was saved
      setDirty(more);
      if (!more) { setValues(before.current); setEditing(null); }
      typedSpecApi.get(projectId).then((fresh) => setSpec((s) => (s && s.revision === fresh.revision ? { ...s, history: fresh.history } : s))).catch(() => { /* the list waits for the next open */ });
    } catch (e) {
      setConflict(isConflict(e));                                // somebody saved in between: the typed values stay in the window
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  };
  const reload = async () => {
    setBusy(true);
    try { const fresh = await typedSpecApi.get(projectId); setSpec(fresh); setValues(fresh.fields ?? {}); setDirty(false); setConflict(false); setError(''); setEditing(null); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const print = () => {
    const w = window.open('', '_blank');
    if (!w) return;
    w.document.write(printHtml(spec, localized(schema.title, lang), lang, yesNo, ct('spec.revision', { n: spec.revision })));
    w.document.close();
    w.focus();
    w.print();
  };
  const notices = (sectionId: string) => {
    const ids = schema.sections.find((s) => s.id === sectionId)?.fields.map((f) => f.id) ?? [];
    const checks = spec.checks.filter((c) => ids.includes(c.field));
    return checks.length ? <Stack spacing={0.5} data-testid="typed-spec-checks">{checks.map((c, i) => <Alert key={i} severity={c.level === 'info' ? 'info' : c.level === 'error' ? 'error' : 'warning'} sx={{ py: 0 }}
      action={canEdit && c.level === 'info' && typeof c.hover_thrust_N === 'number' ? <Button color="inherit" size="small" onClick={() => openNew(c.field, { name: 'hover', thrust_N: c.hover_thrust_N, airspeed_ms: 0, priority: 'main' })}>{ct('typedSpec.addHover')}</Button> : undefined}>
      {checkText(c, labelOf, ct)}</Alert>)}</Stack> : null;
  };

  const problem = error && <Alert severity="error" sx={{ mb: 1.5 }} action={conflict ? <Button color="inherit" size="small" disabled={busy} data-testid="typed-spec-reload" onClick={() => void reload()}>{ct('spec.reload')}</Button> : undefined}>{conflict ? ct('typedSpec.conflict') : error}</Alert>;
  const editRow = editing?.kind === 'row' ? { field: fieldOf(editing.field), rows: rowsOf(values[editing.field]), at: editing.row, added: editing.added } : null;
  const editFields = editing?.kind === 'field' ? [fieldOf(editing.field)].filter((f): f is TsField => !!f)
    : editing?.kind === 'section' ? (schema.sections.find((s) => s.id === editing.section)?.fields ?? []).filter((f) => f.kind !== 'rows' && shown(f, values)) : [];
  const editTitle = editRow ? [labelOf(editing?.kind === 'row' ? editing.field : ''), String(editRow.rows[editRow.at]?.no ?? '') || ct('typedSpec.row', { n: editRow.at + 1 })].join(' · ')
    : editing?.kind === 'section' ? localized(schema.sections.find((s) => s.id === editing.section)?.title, lang) : editing?.kind === 'field' ? labelOf(editing.field) : '';
  const move = (by: -1 | 1) => { if (editing?.kind !== 'row' || !editRow) return; set(editing.field, moveRow(editRow.rows, editRow.at, by)); setEditing({ ...editing, row: editRow.at + by }); };

  return <Stack spacing={2} data-testid="typed-spec" sx={{ minWidth: 0, maxWidth: 1100 }}>
    <SpecHead project={ct('typedSpec.project', { title: projectTitle })} title={localized(schema.title, lang)} aside={<Box component="span" sx={{ ml: 0.75, verticalAlign: 'middle' }}><HelpTip title={ct(canEdit ? 'typedSpec.tipEdit' : 'typedSpec.tipRead')} /></Box>}>
      <Stack direction="row" spacing={2} alignItems="center" sx={{ flexWrap: 'wrap' }}>
        <Tooltip title={ct('typedSpec.requiredTip')}><Typography role="status" data-testid="typed-spec-required" sx={{ fontSize: 12.5, color: 'var(--text-2)', whiteSpace: 'nowrap' }}>{ct('typedSpec.required', { answered: spec.completeness.answered, total: spec.completeness.total })}</Typography></Tooltip>
        {spec.revision > 0 && <Tooltip title={ct('spec.revisionTip', { by: spec.updated_by ?? '', at: spec.updated_at ? new Date(spec.updated_at).toLocaleString() : '' })}><Typography sx={{ fontSize: 12.5, color: 'var(--text-2)', whiteSpace: 'nowrap' }}>{ct('spec.revision', { n: spec.revision })}</Typography></Tooltip>}
        <Tooltip title={ct('typedSpec.print')}><IconButton size="small" aria-label={ct('typedSpec.print')} data-testid="typed-spec-print" onClick={print}><PrintOutlinedIcon fontSize="small" /></IconButton></Tooltip>
      </Stack>
    </SpecHead>
    {!editing && problem}
    <SpecSheet label={localized(schema.title, lang)} sections={sheet} ct={ct} onOpen={canEdit ? openLine : null} onEditSection={(section) => open({ kind: 'section', section })} onAddRow={(id) => openNew(id)} notices={notices} />
    {spec.history.length > 0 && <Paper elevation={0} sx={{ bgcolor: 'var(--panel)', border: '1px solid var(--line)', borderRadius: '14px', px: { xs: 2, md: 3 }, py: 1 }} data-testid="typed-spec-history">
      <Box sx={{ display: 'flex', alignItems: 'center' }}>
        <Typography component="h2" sx={{ flex: 1, fontSize: 14, fontWeight: 600 }}>{ct('spec.history')}</Typography>
        <Button size="small" data-testid="typed-spec-history-toggle" onClick={() => setHistory(!history)} sx={{ textTransform: 'none' }}>{ct(history ? 'typedSpec.hideChanges' : 'typedSpec.showChanges')}</Button>
      </Box>
      {history && spec.history.slice(0, 20).map((h) => <Box key={h.revision} sx={{ py: 0.4, borderTop: '1px solid var(--line-soft)' }}>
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

    <Dialog open={!!editing} fullWidth maxWidth="md" data-testid="typed-spec-edit" onClose={() => { if (!dirty && !busy) close(); }}>
      <DialogTitle sx={{ fontSize: 16, fontWeight: 600 }}>{editTitle}</DialogTitle>
      <DialogContent onInput={() => setDirty(true)}>
        {problem}
        {editRow?.field && editing?.kind === 'row' && editRow.rows[editRow.at] && <RowEditor cols={editRow.field.columns ?? []} row={editRow.rows[editRow.at]} lang={lang} ct={ct}
          onChange={(row) => set(editing.field, editRow.rows.map((r, j) => (j === editRow.at ? row : r)))} />}
        <Stack spacing={1.6}>{editFields.map((field) => <Box key={field.id} data-field={field.id}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 0.5 }}>
            <Typography sx={{ fontSize: 13, fontWeight: 600 }}>{localized(field.label, lang)}{field.unit ? `, ${field.unit}` : ''}{field.required ? ' *' : ''}</Typography>
            {field.tip && <HelpTip title={localized(field.tip, lang)} />}
          </Box>
          <FieldInput field={field} value={values[field.id]} lang={lang} ct={ct} disabled={!canEdit} onChange={(v) => set(field.id, v)} />
        </Box>)}</Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2, flexWrap: 'wrap', gap: 0.5 }}>
        {editRow && !editRow.added && editing?.kind === 'row' && <>
          <Tooltip title={ct('typedSpec.moveUp')}><span><IconButton size="small" disabled={busy || editRow.at === 0} aria-label={ct('typedSpec.moveUp')} onClick={() => move(-1)}><ArrowUpwardIcon fontSize="small" /></IconButton></span></Tooltip>
          <Tooltip title={ct('typedSpec.moveDown')}><span><IconButton size="small" disabled={busy || editRow.at >= editRow.rows.length - 1} aria-label={ct('typedSpec.moveDown')} onClick={() => move(1)}><ArrowDownwardIcon fontSize="small" /></IconButton></span></Tooltip>
          <Button size="small" color="error" variant={asked ? 'contained' : 'text'} startIcon={<DeleteOutlineIcon />} disabled={busy} data-testid="typed-spec-remove"
            onClick={() => { if (!asked) { setAsked(true); return; } void save(withValue(before.current, editing.field, removeRow(rowsOf(before.current[editing.field]), editing.row))); }} sx={{ textTransform: 'none' }}>{ct(asked ? 'typedSpec.removeSure' : 'spec.removeRow')}</Button>
        </>}
        <Box sx={{ flex: 1 }} />
        <Button disabled={busy} data-testid="typed-spec-cancel" onClick={close}>{ct('type.cancel')}</Button>
        <Button variant="contained" disabled={busy || !dirty} data-testid="typed-spec-save" onClick={() => void save()}>{busy ? <CircularProgress size={16} /> : ct('spec.save')}</Button>
      </DialogActions>
    </Dialog>
  </Stack>;
}

/** One row of a table to edit: every column as a named box, laid out in reading order; long text is shown whole. */
function RowEditor({ cols, row, lang, ct, onChange }: { cols: readonly TsColumn[]; row: TsRow; lang: string; ct: T; onChange: (row: TsRow) => void }) {
  return <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(6, minmax(0, 1fr))', columnGap: 1.5, rowGap: 2, pt: 1, '& .MuiInputBase-root': { minHeight: 38 }, [NARROW]: { gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' } }} data-testid="typed-spec-row">
    {editorLayout(cols).map(({ col, span }) => { const label = localized(col.label, lang), v = row[col.id], put = (x: unknown) => onChange({ ...row, [col.id]: x });
      return <Box key={col.id} sx={{ gridColumn: `span ${span}`, minWidth: 0, [NARROW]: { gridColumn: span > 2 ? 'span 2' : 'span 1' } }}>
        {col.kind === 'number' ? <NumberBox spec={col} value={v} unit={col.unit} disabled={false} ct={ct} label={label} onChange={put} />
          : col.kind === 'choice' ? <TextField select size="small" fullWidth label={label} value={typeof v === 'string' ? v : ''} onChange={(e) => put(e.target.value || null)}>
            <MenuItem value="">{ct('spec.notSet')}</MenuItem>{(col.options ?? []).map((o) => <MenuItem key={o.value} value={o.value}>{localized(o.label, lang)}</MenuItem>)}</TextField>
          : <TextField size="small" fullWidth multiline minRows={col.kind === 'longtext' ? 2 : 1} label={label} value={typeof v === 'string' ? v : ''}
            onChange={(e) => put(col.kind === 'longtext' ? e.target.value : e.target.value.replace(/\s*\n\s*/g, ' '))} inputProps={{ maxLength: col.kind === 'longtext' ? 4000 : 200 }} />}
      </Box>; })}
  </Box>;
}

const rowsText = (r: { added: number; removed: number; edited: number }, ct: T) =>
  (['added', 'removed', 'edited'] as const).filter((k) => r[k] > 0).map((k) => ct(`typedSpec.rows.${k}`, { n: r[k] })).join(', ');

/** A check as the user reads it: the field (and the row of a table) it concerns, then the server's message. */
function checkText(c: TsCheck, labelOf: (id: string) => string, ct: T): string {
  return `${labelOf(c.field)}${typeof c.row === 'number' ? ` · ${ct('typedSpec.row', { n: c.row + 1 })}` : ''}: ${c.message}`;
}

const numText = (v: unknown): string => (typeof v === 'number' ? String(v) : '');

interface InputProps { field: TsField; value: unknown; lang: string; ct: T; disabled: boolean; onChange: (v: unknown) => void }

/** One field of the schema: the input of its kind (a table has its own window, one row at a time). */
function FieldInput({ field, value: v, lang, ct, disabled, onChange: put }: InputProps) {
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
    default:
      return null;
  }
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

