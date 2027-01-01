import { toolFields } from '../machineRoutes';
import { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Checkbox, CircularProgress, Dialog, DialogContent, DialogTitle, MenuItem, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Tooltip } from '@mui/material';
import { developmentApi } from '../api';
import { readView, writeView } from '../../../lib/viewMemory';

type Tool = { id: string; name: string; article: string; maker?: string | null; kind: string; enabled: boolean; diameter_mm?: number | null; source_url?: string | null; [key: string]: string | number | boolean | null | undefined };
type Catalogue = { tools: Tool[]; machine: Record<string, unknown>; [key: string]: unknown };
type Reply = { catalogue: Catalogue; revision: string; can_edit: boolean; can_see_money: boolean };
type Props = { projectId: string; open: boolean; onClose: () => void; onSaved: () => void; canEdit: boolean; t: (key: string, vars?: Record<string, unknown>) => string };
const kinds = ['square','long_reach','bull_nose','ball_nose','chamfer','drill','reamer','tap','thread_mill','turning_insert','turning_holder','boring_bar','grooving','thread_turning','collet','nut','holder'];
const numbers = ['diameter_mm','corner_radius_mm','flute_length_mm','neck_diameter_mm','reach_mm','shank_mm','overall_length_mm','teeth','vc_m_min','fz_mm','point_angle_deg','clamp_min_mm','clamp_max_mm','groove_width_mm','groove_depth_mm','min_bore_mm','pitch_mm','pitch_min_mm','pitch_max_mm','shank_width_mm','shank_height_mm'];
const safeSource = (url: unknown): string | undefined => {
  if (typeof url !== 'string') return undefined;
  try { const parsed = new URL(url); return parsed.protocol === 'https:' ? parsed.href : undefined; } catch { return undefined; }
};
export default function MachiningTools({ projectId, open, onClose, onSaved, canEdit, t }: Props) {
  const requestId = useRef(0);
  const formRef = useRef<HTMLFormElement>(null);
  const memory = `machining.tools.${projectId}`;
  const [reply, setReply] = useState<Reply | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [kind, setKind] = useState('');
  const [diameter, setDiameter] = useState('');
  const [draft, setDraft] = useState<Tool | null>(null);
  useEffect(() => { if (draft) formRef.current?.scrollIntoView({block:'start',behavior:'smooth'}); }, [draft?.id]);
  const [machineDraft, setMachineDraft] = useState<Record<string, unknown> | null>(null);
  const editable = canEdit && reply?.can_edit === true;
  const load = async () => {
    const request = ++requestId.current;
    setBusy(true);
    try { const data = await developmentApi.machiningTools(projectId) as Reply; if (request === requestId.current) { setReply(data); setMachineDraft({rapid_fraction:.15,tool_change_min:.4,tap_rpm:300,...data.catalogue.machine}); setError(''); } }
    catch { if (request === requestId.current) setError(t('machining.toolLoadFailed')); }
    finally { if (request === requestId.current) setBusy(false); }
  };
  useEffect(() => {
    setReply(null); setDraft(null);
    const saved = readView(memory, raw => {
      if (!raw || typeof raw !== 'object') return null;
      const v = raw as Record<string, unknown>;
      return typeof v.search === 'string' && typeof v.kind === 'string' && typeof v.diameter === 'string'
        ? { search: v.search.slice(0,200), kind: kinds.includes(v.kind) ? v.kind : '', diameter: /^\d*\.?\d*$/.test(v.diameter) ? v.diameter : '' } : null;
    });
    setSearch(saved?.search ?? ''); setKind(saved?.kind ?? ''); setDiameter(saved?.diameter ?? '');
    if (open) void load();
    return () => { requestId.current++; };
  }, [open, projectId]);
  const remember = (next: {search: string; kind: string; diameter: string}) => {
    setSearch(next.search); setKind(next.kind); setDiameter(next.diameter); writeView(memory, next);
  };
  const save = async (catalogue: Catalogue) => {
    if (!reply || !editable || busy) return;
    const request = ++requestId.current;
    setBusy(true); setError('');
    try {
      const data = await developmentApi.saveMachiningTools(projectId, catalogue, reply.revision) as Reply;
      if (request === requestId.current) { setReply(data); setMachineDraft({rapid_fraction:.15,tool_change_min:.4,tap_rpm:300,...data.catalogue.machine}); setDraft(null); onSaved(); }
    } catch { if (request === requestId.current) setError(t('machining.toolSaveFailed')); }
    finally { if (request === requestId.current) setBusy(false); }
  };
  const shown = (reply?.catalogue.tools ?? []).filter(row =>
    (!kind || row.kind === kind) && (!diameter || row.diameter_mm === Number(diameter)) &&
    `${row.maker ?? ''} ${row.article} ${row.name}`.toLowerCase().includes(search.toLowerCase()));
  const submit = () => {
    if (!draft || !reply) return;
    if (!String(draft.article ?? '').trim() || !String(draft.name ?? '').trim() || numbers.some(k => typeof draft[k] === 'number' && (!Number.isFinite(draft[k]) || Number(draft[k]) < 0))) {
      setError(t('machining.toolInvalid')); return;
    }
    const exists = reply.catalogue.tools.some(row => row.id === draft.id);
    void save({ ...reply.catalogue, tools: exists ? reply.catalogue.tools.map(row => row.id === draft.id ? draft : row) : [...reply.catalogue.tools, draft] });
  };
  return <Dialog open={open} onClose={onClose} fullWidth maxWidth="lg">
    <DialogTitle><Stack direction="row" justifyContent="space-between"><span>{t('machining.toolCatalogue')}</span><Button onClick={onClose}>{t('machining.toolClose')}</Button></Stack></DialogTitle>
    <DialogContent>
      {error && <Alert severity="error">{error}<Button onClick={() => void load()}>{t('machining.toolReload')}</Button></Alert>}
      {busy && <CircularProgress size={20} />}
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} sx={{ my: 1 }}>
        <TextField size="small" label={t('machining.toolSearch')} value={search} onChange={e => remember({search:e.target.value,kind,diameter})} />
        <TextField size="small" select label={t('machining.toolKind')} value={kind} onChange={e => remember({search,kind:e.target.value,diameter})} sx={{ minWidth: 160 }}><MenuItem value="">{t('machining.toolAll')}</MenuItem>{kinds.map(k => <MenuItem key={k} value={k}>{t(`machining.toolKind_${k}`)}</MenuItem>)}</TextField>
        <TextField size="small" type="number" label={t('machining.toolField_diameter_mm')} value={diameter} onChange={e => remember({search,kind,diameter:e.target.value})} />
        {editable && <Button disabled={busy} onClick={() => setDraft({id:`own-${crypto.randomUUID()}`,article:'',name:'',kind:'square',material_group:'both',enabled:true,provenance:'company supplied'})}>{t('machining.toolAdd')}</Button>}
      </Stack>
      {reply && <Tooltip title={String(reply.catalogue.machine.source ?? '')}><Box>{t('machining.toolMachine', {power:reply.catalogue.machine.spindle_power_kw,rpm:reply.catalogue.machine.rpm_max,collet:reply.catalogue.machine.collet_size})}</Box></Tooltip>}
      {reply && machineDraft && <Box component="form" onSubmit={e => {e.preventDefault(); void save({...reply.catalogue,machine:machineDraft});}} sx={{my:2}}>
        <Stack direction={{xs:'column',sm:'row'}} spacing={1}>
          {['spindle_power_kw','rpm_max','rapid_fraction','tool_change_min','tap_rpm'].map(key => <TextField key={key} size="small" type="number" disabled={!editable || busy} label={t(`machining.toolMachine_${key}`)} value={String(machineDraft[key] ?? '')} inputProps={{min:0,step:'any'}} onChange={e => setMachineDraft({...machineDraft,[key]:Number(e.target.value)})} />)}
          <Tooltip title={t('machining.toolRpmMinimum',{rpm:machineDraft.rpm_min})}><Box>{t('machining.toolAssumed')}</Box></Tooltip>
          {editable && <Button type="submit" disabled={busy}>{t('machining.toolSaveMachine')}</Button>}
        </Stack>
      </Box>}
      {draft && <Box ref={formRef} component="form" onSubmit={e => {e.preventDefault();submit();}} sx={{ my:2 }}>
        <Box sx={{ display:'grid',gridTemplateColumns:{xs:'1fr',sm:'1fr 1fr',md:'1fr 1fr 1fr'},gap:1 }}>
          <TextField disabled={!editable} select size="small" label={t('machining.toolKind')} value={draft.kind} onChange={e => setDraft({...draft,kind:e.target.value})}>{kinds.map(k => <MenuItem key={k} value={k}>{t(`machining.toolKind_${k}`)}</MenuItem>)}</TextField>
          {!['collet','nut','holder','turning_holder'].includes(draft.kind) && <TextField disabled={!editable} select size="small" label={t('machining.toolMaterial')} value={draft.material_group ?? ''} onChange={e => setDraft({...draft,material_group:e.target.value || null})}>{['','aluminium','steel','both'].map(k => <MenuItem key={k} value={k}>{t(`machining.toolMaterial_${k || 'unknown'}`)}</MenuItem>)}</TextField>}
          {[...toolFields(draft.kind),...(reply?.can_see_money ? ['price'] : [])].map(key => <TextField disabled={!editable} key={key} size="small" label={t(`machining.toolField_${key}`)} type={numbers.includes(key) || key === 'price' ? 'number' : 'text'} value={draft[key] ?? ''} inputProps={{step:'any'}} onChange={e => setDraft({...draft,[key]:e.target.value === '' ? null : numbers.includes(key) || key === 'price' ? Number(e.target.value) : e.target.value})} />)}
        </Box>
        <Button type="submit" disabled={!editable || busy}>{t('machining.toolSave')}</Button><Button onClick={() => setDraft(null)}>{t('machining.toolCancel')}</Button>
      </Box>}
      <Box sx={{ overflowX:'auto',maxHeight:500 }}><Table size="small" stickyHeader><TableHead><TableRow>{['toolEnabled','toolField_maker','toolField_article','toolField_name','toolKind','toolField_diameter_mm','toolField_corner_radius_mm','toolField_flute_length_mm','toolField_reach_mm','toolField_shank_mm','toolField_overall_length_mm','toolSource'].map(k => <TableCell key={k}>{t(`machining.${k}`)}</TableCell>)}</TableRow></TableHead>
        <TableBody>{shown.map(row => <TableRow key={row.id}>
          <TableCell><Checkbox checked={row.enabled} disabled={!editable || busy} inputProps={{'aria-label':`${t('machining.toolEnabled')} ${row.article}`}} onChange={e => reply && void save({...reply.catalogue,tools:reply.catalogue.tools.map(r => r.id === row.id ? {...r,enabled:e.target.checked} : r)})} /></TableCell>
          <TableCell>{row.maker ?? '—'}</TableCell><TableCell><Button disabled={busy} onClick={() => {setDraft({...row});formRef.current?.scrollIntoView({block:'start',behavior:'smooth'});}}>{row.article}</Button></TableCell><TableCell><Tooltip title={String(row.dimension_note || row.name)}><span>{row.name}</span></Tooltip></TableCell><TableCell>{t(`machining.toolKind_${row.kind}`)}</TableCell>
          {['diameter_mm','corner_radius_mm','flute_length_mm','reach_mm','shank_mm','overall_length_mm'].map(k => <TableCell key={k}>{row[k] ?? '—'}</TableCell>)}
          <TableCell>{safeSource(row.source_url) && <Button component="a" href={safeSource(row.source_url)} target="_blank" rel="noopener noreferrer">{t('machining.toolSource')}</Button>}</TableCell>
        </TableRow>)}</TableBody></Table></Box>
    </DialogContent>
  </Dialog>;
}
