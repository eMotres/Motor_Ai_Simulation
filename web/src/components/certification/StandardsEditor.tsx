// The admin's editor of the list the Certification form chooses from (owner 2026-12-05): one row per standard, EN text and the ZH mirror.
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, TextField, Tooltip } from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import AddIcon from '@mui/icons-material/Add';
import { useTranslation } from 'react-i18next';
import { certificationApi, newStandardId, type CertStandard } from './certificationModel';

const StandardsEditor: React.FC<{ open: boolean; standards: CertStandard[]; onClose: () => void; onSaved: (list: CertStandard[]) => void }> = ({ open, standards, onClose, onSaved }) => {
  const { t } = useTranslation('certification');
  const [rows, setRows] = useState<CertStandard[]>(standards);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (open) { setRows(standards.map((s) => ({ ...s, zh: { ...(s.zh ?? {}) } }))); setErr(null); } }, [open, standards]);
  const set = (i: number, patch: Partial<CertStandard>) => setRows((all) => all.map((r, k) => (k === i ? { ...r, ...patch } : r)));
  const setZh = (i: number, key: 'title' | 'description', v: string) => setRows((all) => all.map((r, k) => (k === i ? { ...r, zh: { ...(r.zh ?? {}), [key]: v } } : r)));
  const add = () => setRows((all) => [...all, { id: newStandardId('new', all.map((r) => r.id)), code: '', title: '', description: '', zh: {} }]);
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const out = rows.map((r) => ({ ...r, id: r.id, zh: r.zh && (r.zh.title || r.zh.description) ? r.zh : undefined }));
      const done = await certificationApi.putStandards(out);
      onSaved(done.standards); onClose();
    } catch (e: any) { setErr(e?.message ?? String(e)); } finally { setBusy(false); }
  };
  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="md" fullWidth>
      <DialogTitle sx={{ fontSize: 16 }}>{t('standardsEditor.title')}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, pt: '8px !important' }}>
        {err && <Alert severity="error" data-testid="cert-standards-error">{err}</Alert>}
        {rows.map((r, i) => (
          <Box key={r.id} data-testid="cert-standard-row" sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr 40px' }, gap: 1, borderTop: '1px solid var(--panel)', pt: 1 }}>
            <TextField size="small" label={t('standardsEditor.code')} value={r.code} onChange={(e) => set(i, { code: e.target.value })} inputProps={{ maxLength: 120 }} />
            <TextField size="small" label={t('standardsEditor.titleField')} value={r.title} onChange={(e) => set(i, { title: e.target.value })} inputProps={{ maxLength: 160 }} />
            <Tooltip title={t('standardsEditor.remove')}><span><IconButton aria-label={t('standardsEditor.remove')} onClick={() => setRows((all) => all.filter((_x, k) => k !== i))}><DeleteOutlineIcon fontSize="small" /></IconButton></span></Tooltip>
            <TextField size="small" label={t('standardsEditor.description')} value={r.description} multiline minRows={2} onChange={(e) => set(i, { description: e.target.value })} inputProps={{ maxLength: 400 }} />
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
              <TextField size="small" label={t('standardsEditor.zhTitle')} value={r.zh?.title ?? ''} onChange={(e) => setZh(i, 'title', e.target.value)} inputProps={{ maxLength: 160 }} />
              <TextField size="small" label={t('standardsEditor.zhDescription')} value={r.zh?.description ?? ''} onChange={(e) => setZh(i, 'description', e.target.value)} inputProps={{ maxLength: 400 }} />
            </Box>
          </Box>
        ))}
        <Box><Button size="small" startIcon={<AddIcon />} onClick={add} sx={{ textTransform: 'none' }} data-testid="cert-standard-add">{t('standardsEditor.add')}</Button></Box>
      </DialogContent>
      <DialogActions>
        <Button size="small" onClick={onClose} disabled={busy}>{t('cancel')}</Button>
        <Button size="small" variant="contained" disabled={busy || rows.length === 0} startIcon={busy ? <CircularProgress size={14} /> : undefined} onClick={() => void save()} data-testid="cert-standards-save">{t('save')}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default StandardsEditor;
