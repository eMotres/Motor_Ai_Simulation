/**
 * The part's OWN 3-D view inside the opened BOM row (owner 2026-11-30): its STEP, converted once by the production part viewer (the same
 * `files/<id>/model.glb` route and cache as the Tooling tab, so the same access rules), orbit / zoom and the section tool, no parts tree.  The
 * panel exists only for the opened row, so the viewer (and its one WebGL context) is created when a row is opened and disposed when it closes or
 * another row opens.
 */
import React from 'react';
import { Box, Paper, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { UnifiedViewer } from '../../viewer3d';
import { stepViewUrl } from '../api';
import type { ProdCtx } from '../types';

const PartStepView: React.FC<{ ctx: ProdCtx; fileId: string; title: string }> = ({ ctx, fileId, title }) => {
  const { t } = useTranslation('production');
  return (
    <Paper variant="outlined" data-testid="part-step-view" sx={{ bgcolor: 'var(--panel-2)', borderRadius: 1.5, overflow: 'hidden', minWidth: 0 }}>
      <Box sx={{ px: 1.25, py: 0.6, borderBottom: '1px solid var(--line-soft)' }}>
        <Typography sx={{ fontSize: 12.5, fontWeight: 700, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t('toolingFiles.model3d')} · {title}</Typography>
      </Box>
      <Box sx={{ height: { xs: 320, lg: 460 }, position: 'relative' }}>
        <UnifiedViewer sourceKey={`production-part-step:${ctx.die}:${ctx.config}:${fileId}`} resetKey={`production-part-step:${ctx.die}:${ctx.config}:${fileId}`}
          glbUrl={stepViewUrl(ctx.die, ctx.config, fileId)} toolbarSpec="full" tree={null}
          contextLostText={t('toolingFiles.model3dLost')} noViewText="" />
      </Box>
    </Paper>
  );
};

export default PartStepView;
