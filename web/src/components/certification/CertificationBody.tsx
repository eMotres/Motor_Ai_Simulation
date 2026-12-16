// The presentational half of the project's "Certification" section: the form (or the read-only summary), the files, the history.
// State and server calls live in ProjectCertification; this part only renders what it is given (so it renders on the server in tests).
import React from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, FormControlLabel, IconButton, Paper, Radio, RadioGroup, Table, TableBody, TableCell,
  TableHead, TableRow, TextField, Tooltip, Typography,
} from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import UploadIcon from '@mui/icons-material/Upload';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import StandardsEditor from './StandardsEditor';
import {
  MARKETS, changedFields, localized, pickedStandards, valueText,
  type CertFile, type CertForm, type CertStandard, type CertView, type Market,
} from './certificationModel';

const size = (n: number) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} kB`);

export interface CertificationBodyProps {
  view: CertView; draft: CertForm; busy: boolean; err: string | null; saved: boolean; note: string; isAdmin: boolean; editorOpen: boolean;
  onPatch: (p: Partial<CertForm>) => void; onSave: () => void; onDiscard: () => void; onErrClose: () => void; onNote: (v: string) => void;
  onUpload: (f: File) => void; onRemove: (f: CertFile) => void; onDownload: (f: CertFile) => void;
  onEditor: (open: boolean) => void; onStandards: (list: CertStandard[]) => void;
}

const CertificationBody: React.FC<CertificationBodyProps> = ({ view, draft, busy, err, saved, note, isAdmin, editorOpen, onPatch, onSave, onDiscard, onErrClose, onNote, onUpload, onRemove, onDownload, onEditor, onStandards }) => {
  const { t, i18n } = useTranslation('certification');
  const lang = i18n.language || 'en';
  const edit = view.can_edit;
  const dirty = changedFields(view.form, draft).length > 0;
  const head = { fontSize: 14, fontWeight: 800, color: 'var(--text-0)' } as const;
  const label = { fontSize: 12.5, color: 'var(--text-2)', fontWeight: 700 } as const;
  const date = (iso: string) => { try { return new Date(iso).toLocaleString(lang); } catch { return iso.slice(0, 16); } };
  const patch = onPatch;
  const toggle = <K extends 'markets' | 'standards'>(key: K, value: string) => {
    const cur = draft[key] as string[];
    patch({ [key]: cur.includes(value) ? cur.filter((x) => x !== value) : [...cur, value] } as Partial<CertForm>);
  };
  const std = (s: CertStandard) => localized(s, lang);
  const word = (key: string, v: string) => (v ? t(`${key}.${v}`) : '—');
  const picked = pickedStandards(draft, view.standards);

  const marketsEditor = (
    <Box data-testid="cert-markets" sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 2 }}>
      {MARKETS.map((m: Market) => (
        <FormControlLabel key={m} label={t(`markets.${m}`)} control={<Checkbox size="small" checked={draft.markets.includes(m)} onChange={() => toggle('markets', m)} data-testid={`cert-market-${m}`} />} />
      ))}
    </Box>
  );
  const standardsEditor = (
    <Box data-testid="cert-standards" sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, columnGap: 2 }}>
      {view.standards.map((s) => (
        <Box key={s.id} sx={{ display: 'flex', alignItems: 'center' }}>
          <FormControlLabel sx={{ mr: 0.5 }} label={<Typography sx={{ fontSize: 13 }}>{std(s).code}</Typography>}
            control={<Checkbox size="small" checked={draft.standards.includes(s.id)} onChange={() => toggle('standards', s.id)} data-testid={`cert-standard-${s.id}`} />} />
          <HelpTip title={`${std(s).title}. ${std(s).description}`} />
        </Box>
      ))}
      {picked.filter((p) => !p.standard).map((p) => (
        <FormControlLabel key={p.id} label={<Typography sx={{ fontSize: 13 }}>{p.id}</Typography>}
          control={<Checkbox size="small" checked onChange={() => toggle('standards', p.id)} data-testid={`cert-standard-${p.id}`} />} />
      ))}
    </Box>
  );
  const row = (title: string, body: React.ReactNode, tip?: string) => (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Typography sx={label}>{title}</Typography>{tip && <HelpTip title={tip} />}</Box>
      {body}
    </Box>
  );
  const listText = (items: string[], other: string) => [...items, ...(other ? [other] : [])].join(', ') || '—';

  const fileLine = (f: CertFile) => (
    <Box key={f.id} data-testid="cert-file" sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
      <Tooltip title={`sha256 ${f.sha256}`}><Typography sx={{ fontSize: 13 }}>{f.name}</Typography></Tooltip>
      <Typography sx={{ fontSize: 12.5, color: 'var(--text-2)' }}>{date(f.uploaded_at)} · {f.uploader_email} · {size(f.size)}{f.note ? ` · ${f.note}` : ''}</Typography>
      <Tooltip title={t('files.download')}><IconButton size="small" aria-label={t('files.download')} disabled={busy} onClick={() => onDownload(f)}><DownloadIcon sx={{ fontSize: 17 }} /></IconButton></Tooltip>
      {edit && <Tooltip title={t('files.remove')}><IconButton size="small" aria-label={t('files.remove')} disabled={busy} onClick={() => onRemove(f)}><DeleteOutlineIcon sx={{ fontSize: 17 }} /></IconButton></Tooltip>}
    </Box>
  );

  return (
    <Box data-testid="project-certification" sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, maxWidth: 980 }}>
      {err && <Alert severity="error" onClose={onErrClose} data-testid="cert-error">{err}</Alert>}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Typography sx={head}>{t('title')}</Typography>
        <HelpTip title={t('tip')} />
        <Box sx={{ flex: 1 }} />
        {!edit && <Chip size="small" label={t('readOnly')} data-testid="cert-readonly" sx={{ height: 20, fontSize: 11 }} />}
        {isAdmin && <Button size="small" onClick={() => onEditor(true)} sx={{ textTransform: 'none', fontSize: 12.5 }} data-testid="cert-edit-standards">{t('standardsEditor.open')}</Button>}
      </Box>

      <Paper variant="outlined" sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        {row(t('markets.label'), edit ? marketsEditor : <Typography data-testid="cert-markets-text" sx={{ fontSize: 13 }}>{listText(draft.markets.map((m) => t(`markets.${m}`)), '')}</Typography>)}
        {row(t('marketsOtherText'), edit
          ? <TextField size="small" value={draft.markets_other} onChange={(e) => patch({ markets_other: e.target.value })} inputProps={{ maxLength: 300, 'data-testid': 'cert-markets-other' }} />
          : <Typography sx={{ fontSize: 13 }}>{draft.markets_other || '—'}</Typography>)}
        {row(t('standards.label'), edit ? standardsEditor
          : <Typography data-testid="cert-standards-text" sx={{ fontSize: 13 }}>{listText(picked.map((p) => (p.standard ? std(p.standard).code : p.id)), '')}</Typography>, t('standards.tip'))}
        {row(t('standardsOtherText'), edit
          ? <TextField size="small" value={draft.standards_other} onChange={(e) => patch({ standards_other: e.target.value })} inputProps={{ maxLength: 300, 'data-testid': 'cert-standards-other' }} />
          : <Typography sx={{ fontSize: 13 }}>{draft.standards_other || '—'}</Typography>)}
        {row(t('scope.label'), edit
          ? (
            <RadioGroup row value={draft.scope} onChange={(e) => patch({ scope: e.target.value as CertForm['scope'] })} data-testid="cert-scope">
              <FormControlLabel value="machine_only" control={<Radio size="small" />} label={t('scope.machine_only')} />
              <FormControlLabel value="complete_product" control={<Radio size="small" />} label={t('scope.complete_product')} />
            </RadioGroup>)
          : <Typography data-testid="cert-scope-text" sx={{ fontSize: 13 }}>{word('scope', draft.scope)}</Typography>, t('scope.tip'))}
        {draft.scope === 'complete_product' && row(t('certifier.label'), edit
          ? (
            <RadioGroup row value={draft.certifier} onChange={(e) => patch({ certifier: e.target.value as CertForm['certifier'] })} data-testid="cert-certifier">
              <FormControlLabel value="customer" control={<Radio size="small" />} label={t('certifier.customer')} />
              <FormControlLabel value="help_needed" control={<Radio size="small" />} label={t('certifier.help_needed')} />
            </RadioGroup>)
          : <Typography sx={{ fontSize: 13 }}>{word('certifier', draft.certifier)}</Typography>)}
        {row(t('wantedDate'), edit
          ? <TextField size="small" type="date" value={draft.wanted_date} onChange={(e) => patch({ wanted_date: e.target.value })} sx={{ maxWidth: 200 }} inputProps={{ 'data-testid': 'cert-date' }} />
          : <Typography sx={{ fontSize: 13 }}>{draft.wanted_date || '—'}</Typography>)}
        {row(t('notes'), edit
          ? <TextField size="small" multiline minRows={3} value={draft.notes} onChange={(e) => patch({ notes: e.target.value })} inputProps={{ maxLength: 4000, 'data-testid': 'cert-notes' }} />
          : <Typography sx={{ fontSize: 13, whiteSpace: 'pre-wrap' }}>{draft.notes || '—'}</Typography>)}
        {edit && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Button size="small" variant="contained" disabled={busy || !dirty} onClick={onSave} data-testid="cert-save" sx={{ textTransform: 'none' }}>{t('save')}</Button>
            {dirty && <Button size="small" disabled={busy} onClick={onDiscard} sx={{ textTransform: 'none' }}>{t('discard')}</Button>}
            {saved && !dirty && <Typography data-testid="cert-saved" sx={{ fontSize: 12.5, color: 'var(--text-2)' }}>{t('saved')}</Typography>}
          </Box>
        )}
      </Paper>

      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography sx={head}>{t('files.title')}</Typography>
        <HelpTip title={t('files.tip', { mb: view.max_file_mb })} />
      </Box>
      <Paper variant="outlined" sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 0.75 }}>
        {view.files.length === 0 && <Typography sx={{ fontSize: 13, color: 'var(--text-2)' }}>{t('files.none')}</Typography>}
        {view.files.map(fileLine)}
        {edit && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
            <TextField size="small" label={t('files.note')} value={note} onChange={(e) => onNote(e.target.value)} inputProps={{ maxLength: 300 }} sx={{ minWidth: 220 }} />
            <Button size="small" component="label" disabled={busy} startIcon={<UploadIcon sx={{ fontSize: 16 }} />} sx={{ textTransform: 'none', fontSize: 12.5 }} data-testid="cert-upload">
              {t('files.upload')}
              <input hidden type="file" accept=".pdf,.docx,.png,.jpg,.jpeg" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = '';
                if (f) onUpload(f); }} />
            </Button>
          </Box>
        )}
      </Paper>

      <Typography sx={head}>{t('history.title')}</Typography>
      <Paper variant="outlined" sx={{ p: 0.5, overflowX: 'auto' }}>
        {view.history.length === 0 ? <Typography sx={{ fontSize: 13, color: 'var(--text-2)', p: 1 }}>{t('history.none')}</Typography> : (
          <Table size="small" data-testid="cert-history">
            <TableHead><TableRow><TableCell>{t('history.when')}</TableCell><TableCell>{t('history.who')}</TableCell><TableCell>{t('history.what')}</TableCell></TableRow></TableHead>
            <TableBody>
              {view.history.map((h) => (
                <TableRow key={h.version}>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>{date(h.at)}</TableCell>
                  <TableCell>{h.by}</TableCell>
                  <TableCell>
                    {h.changes.map((c) => (
                      <Box key={c.field} sx={{ fontSize: 12.5 }}>
                        <b>{t(`fields.${c.field}`)}</b>: {valueText(c.field, c.from, view.standards)} → {valueText(c.field, c.to, view.standards)}
                      </Box>
                    ))}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Paper>
      {isAdmin && <StandardsEditor open={editorOpen} standards={view.standards} onClose={() => onEditor(false)} onSaved={onStandards} />}
    </Box>
  );
};

export default CertificationBody;
