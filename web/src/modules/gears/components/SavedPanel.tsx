// Save / open on the Gears page (/api/gears/boxes): a name, Save (new) / Save changes, the list of saved gearboxes
// (archived ones behind a toggle), Open, Archive / Restore, flag chips, and the loud "changed elsewhere" path.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Box, Button, Chip, Paper, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { useRememberedView } from '../../../lib/useRememberedView';
import { GearsApiError, boxesApi } from '../api';
import { ALL, WORKSPACE_SCOPE, apiScope, deepLink, isStaleVersion, saveScope, validateSavedRef, type SavedRef } from '../saved';
import type { BoxIndexItem, BoxRecord, RequestRecord } from '../types';
import BoxPicker, { useBoxIndex } from './BoxPicker';
import { Lbl } from './parts';

interface Props {
  name: string; onName: (name: string) => void;
  buildSave: () => Promise<{ request: RequestRecord; response: unknown | null }>;
  onOpen: (rec: BoxRecord) => void;
  /** the open record (id, scope, name), or null: the With motor tab can use it as its gearbox */
  onRef?: (ref: { id: string; project: string; name: string } | null) => void;
  /** a deep link /gears?box=&project= to open once */
  link?: { id: string; project: string } | null;
}

const remembered = { ref: null as SavedRef | null, project: '', name: '', showArchived: false, sel: ALL };

export default function SavedPanel({ name, onName, buildSave, onOpen, onRef, link }: Props) {
  const { t } = useTranslation('gears');
  const [mem, setMem] = useRememberedView('gears.saved', remembered, validateSavedRef);
  const [version, setVersion] = useState(0);
  const { index, error } = useBoxIndex(version);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [conflict, setConflict] = useState<{ id: string; project: string } | null>(null);   // the record that changed elsewhere
  const current0 = mem.ref;
  useEffect(() => { onRef?.(current0 ? { id: current0.id, project: current0.project, name: current0.name } : null); }, [current0?.id, current0?.name, current0?.project]);  // eslint-disable-line react-hooks/exhaustive-deps
  const refresh = useCallback(() => setVersion((n) => n + 1), []);
  // where a Save goes: the project chosen in the selector; with "All projects" the open record's own scope
  const target = saveScope(mem.sel, mem.ref);
  const project = target || null;

  const guard = async (id: { id: string; project: string } | null, fn: () => Promise<void>) => {
    setBusy(true); setMessage(null);
    try { await fn(); refresh(); }
    catch (e) {
      if (isStaleVersion(e)) setConflict(id);
      else setMessage(e instanceof GearsApiError && e.errors.length ? e.errors.map((x) => `${x.path || '/'}: ${x.message}`).join('; ') : e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  };
  const setRef = (rec: Pick<BoxRecord, 'id' | 'version' | 'name'>, scope: string) => setMem({ ...mem, ref: { id: rec.id, version: rec.version, project: scope, name: rec.name } });

  const save = (asNew: boolean) => guard(mem.ref ? { id: mem.ref.id, project: mem.ref.project } : null, async () => {
    const body = await buildSave();
    const clean = name.trim() || t('defaultName');
    // a Save changes the open record where it lives; a record is moved into another project only by saving it as new there
    if (asNew || !mem.ref) {
      const rec = await boxesApi.create(project, { name: clean, request: body.request, ...(body.response ? { response: body.response } : {}) });
      setRef(rec, target);
    } else {
      const where = mem.ref.project || null;
      const rec = await boxesApi.update(where, mem.ref.id, { version: mem.ref.version, name: clean, request: body.request, response: body.response ?? null });
      setRef(rec, mem.ref.project); setConflict(null);
    }
  });
  const openBox = (id: string, scope: string) => guard({ id, project: scope }, async () => {
    const rec = await boxesApi.get(apiScope(scope), id);
    onOpen(rec); setRef(rec, scope === WORKSPACE_SCOPE ? '' : scope); setConflict(null);
  });
  const open = (b: BoxIndexItem) => openBox(b.id, b.scope);
  const toggleState = (b: BoxIndexItem) => guard({ id: b.id, project: b.scope }, async () => {
    const rec = await (b.state === 'active' ? boxesApi.archive(apiScope(b.scope), b.id, b.version) : boxesApi.restore(apiScope(b.scope), b.id, b.version));
    if (mem.ref?.id === rec.id) setRef(rec, mem.ref.project);
  });
  // a deep link /gears?box=<id>&project=<scope> opens its record once (the page passes it in; an unknown record answers its own error)
  const linked = useRef<string | null>(null);
  useEffect(() => {
    if (!link || linked.current === `${link.project}/${link.id}`) return;
    linked.current = `${link.project}/${link.id}`;
    void openBox(link.id, link.project || WORKSPACE_SCOPE);
  }, [link?.id, link?.project]);                                                                        // eslint-disable-line react-hooks/exhaustive-deps

  const current = mem.ref;
  return (
    <Paper variant="outlined" data-testid="gears-saved" sx={{ p: 1, borderColor: 'var(--line)', display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <Typography sx={{ fontWeight: 600, fontSize: 14 }}><Lbl k="saved" /></Typography>
        <Tooltip title={t('tip.saveName')}>
          <TextField size="small" label={t('l.saveName')} value={name} onChange={(e) => onName(e.target.value)} sx={{ width: 170 }}
            slotProps={{ inputLabel: { shrink: true }, htmlInput: { maxLength: 120, 'data-testid': 'gears-save-name' } }} />
        </Tooltip>
        <Tooltip title={t('tip.saveNew')}><span><Button size="small" variant="outlined" disabled={busy} data-testid="gears-save-new" onClick={() => save(true)}>{t('l.saveNew')}</Button></span></Tooltip>
        <Tooltip title={t('tip.saveChanges')}><span><Button size="small" variant="contained" disabled={busy || !current} data-testid="gears-save-changes" onClick={() => save(false)}>{t('l.saveChanges')}</Button></span></Tooltip>
        {current && <Tooltip title={t('tip.currentRecord', { id: current.id, version: current.version })}><Chip size="small" variant="outlined" label={current.name} data-testid="gears-current" sx={{ height: 22 }} /></Tooltip>}
        {current && <Tooltip title={t('picker.linkTip')}><Button size="small" data-testid="gears-copy-link" onClick={() => { try { void navigator.clipboard?.writeText(`${window.location.origin}${deepLink(current.id, current.project)}`); } catch { /* the address is in the tooltip */ } }}>{t('picker.copyLink')}</Button></Tooltip>}
      </Box>
      {conflict && (
        <Box role="alert" data-testid="gears-conflict" sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
          <Typography sx={{ color: 'error.main', fontSize: 13, fontWeight: 600 }}>{t('changedElsewhere')}</Typography>
          <Button size="small" color="error" variant="outlined" data-testid="gears-reload" onClick={() => open({ id: conflict.id, scope: conflict.project || WORKSPACE_SCOPE } as BoxIndexItem)}>{t('l.reload')}</Button>
        </Box>
      )}
      {(message || error) && <Typography role="alert" data-testid="gears-save-error" sx={{ color: 'error.main', fontSize: 13 }}>{message ?? error}</Typography>}
      <BoxPicker index={index} sel={mem.sel} onSel={(v) => setMem({ ...mem, sel: v })} showArchived={mem.showArchived} onShowArchived={(v) => setMem({ ...mem, showArchived: v })}
        onOpen={open} onToggleState={toggleState} busy={busy} currentId={current?.id ?? null} />
    </Paper>
  );
}
