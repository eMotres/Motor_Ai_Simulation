/** The two downloads of the factory at the head of a production: the parts list (Excel, no prices) and every current drawing and document (ZIP). */
import React, { useState } from 'react';
import { Box, Button, CircularProgress, Tooltip, Typography } from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import { useTranslation } from 'react-i18next';
import { useNarrow } from '../../../components/common/useNarrow';
import { downloadBomXlsx, downloadDocumentsZip, ProductionApiError } from '../api';
import { productionZipErrorKey } from '../helpers';
import type { ProdCtx } from '../types';

const FactoryDownloads: React.FC<{ ctx: ProdCtx }> = ({ ctx }) => {
  const { t } = useTranslation('production');
  const narrow = useNarrow();
  const [busy, setBusy] = useState<'bom' | 'zip' | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = async (what: 'bom' | 'zip') => {
    setBusy(what); setErr(null);
    try { if (what === 'bom') await downloadBomXlsx(ctx.die, ctx.config, ctx.list); else await downloadDocumentsZip(ctx.die, ctx.config, ctx.uiLang); }
    catch (e) { setErr(what === 'zip' ? t(`docs.zipErrors.${productionZipErrorKey(e instanceof ProductionApiError ? e.status : null)}`) : e instanceof Error ? e.message : String(e)); }
    finally { setBusy(null); }
  };
  const icon = (what: 'bom' | 'zip') => (busy === what ? <CircularProgress size={14} color="inherit" /> : <DownloadIcon sx={{ fontSize: 16 }} />);
  const sx = { textTransform: 'none', whiteSpace: 'nowrap', ...(narrow ? { minHeight: 40 } : {}) } as const;
  return (
    <Box sx={{ ml: narrow ? 0 : 'auto', display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
      {err && <Typography role="alert" sx={{ fontSize: 12.5, color: '#dc2626' }}>{err}</Typography>}
      <Button size="small" variant="outlined" disabled={busy !== null} startIcon={icon('bom')} sx={sx} data-testid="bom-download-factory" onClick={() => void run('bom')}>{t('factory.bom')}</Button>
      <Tooltip title={t('factory.allDrawingsTip')}><span>
        <Button size="small" variant="contained" disabled={busy !== null} startIcon={icon('zip')} sx={sx} data-testid="factory-all-drawings" onClick={() => void run('zip')}>{t('factory.allDrawings')}</Button>
      </span></Tooltip>
    </Box>
  );
};

export default FactoryDownloads;
