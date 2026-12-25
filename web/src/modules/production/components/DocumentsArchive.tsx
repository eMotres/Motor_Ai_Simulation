/**
 * The Archive of the Documents tab (owner 2026-12-02): only the CURRENT files are listed everywhere; what is replaced or archived lives here, for editors only
 * (the factory never gets it).  A file can be brought back, unless the retention rule removed it (only the current one and the two before it are kept).  The clean-up button moves the internal files that a current file of the same
 * part replaces; it lists them first and does nothing until it is confirmed.
 */
import React, { useState } from 'react';
import { Box, Button, Chip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { productionApi } from '../api';
import type { DocumentRec, ProdCtx } from '../types';

const DocumentsArchive: React.FC<{ ctx: ProdCtx }> = ({ ctx }) => {
  const { t } = useTranslation('production');
  const [rows, setRows] = useState<DocumentRec[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fail = (e: unknown) => setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
  const load = () => productionApi.documentsArchive(ctx.die, ctx.config).then(setRows).catch(fail);

  const cleanUp = async () => {
    setBusy(true); setErr(null);
    try {
      const plan = await productionApi.archiveReplaced(ctx.die, ctx.config, false);
      if (plan.count === 0) { setErr(t('docs.archiveNothing')); return; }
      const list = plan.documents.map((d) => `${d.name} → ${d.replaced_by}`).join('\n');
      if (!window.confirm(`${t('docs.archiveReplacedConfirm', { count: plan.count })}\n\n${list}`)) return;
      await productionApi.archiveReplaced(ctx.die, ctx.config, true);
      ctx.reload();
      if (rows) await load();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };

  return (
    <Box data-testid="docs-archive" sx={{ mb: 1.25 }}>
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <Button size="small" sx={{ textTransform: 'none', fontSize: 11 }} data-testid="docs-archive-toggle" onClick={() => (rows ? setRows(null) : void load())}>
          {rows ? t('docs.archiveHide') : t('docs.archiveShow')}
        </Button>
        <Button size="small" disabled={busy} sx={{ textTransform: 'none', fontSize: 11 }} data-testid="docs-archive-replaced" onClick={() => void cleanUp()}>
          {t('docs.archiveReplaced')}
        </Button>
        {err && <Typography role="alert" sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
      </Box>
      {rows && (rows.length === 0 ? <Typography sx={{ fontSize: 12.5, color: 'var(--text-4)', mt: 0.5 }}>{t('docs.archiveEmpty')}</Typography> : (
        <Box sx={{ mt: 0.5 }}>
          {rows.map((d) => (
            <Box key={d.id} data-testid="docs-archive-row" sx={{ display: 'flex', gap: 1, alignItems: 'center', fontSize: 12.5, color: 'var(--text-3)' }}>
              <span>{d.name}</span>
              <span>{d.archive_reason || (d.status === 'superseded' ? t('docs.superseded') : '')}</span>
              {d.file_deleted && (
                <Chip size="small" data-testid="docs-file-removed" label={t('docs.fileRemoved')} title={t('docs.fileRemovedTip')} sx={{ height: 18, fontSize: 10 }} />
              )}
              {d.archived && !d.file_deleted && (
                <Button size="small" sx={{ textTransform: 'none', fontSize: 11 }} data-testid="docs-archive-restore"
                  onClick={() => void productionApi.archiveDocument(ctx.die, ctx.config, d.id, { restore: true }).then(() => { ctx.reload(); return load(); }).catch(fail)}>
                  {t('docs.archiveRestore')}
                </Button>
              )}
            </Box>
          ))}
        </Box>
      ))}
    </Box>
  );
};

export default DocumentsArchive;
