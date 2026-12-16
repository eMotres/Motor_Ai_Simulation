/** The Production view of a project (owner 2026-11-02): one block per linked motor that has a production, and one per board /
 *  assembly production linked by hand (owner 2026-12-14: the thrust stand's control unit, meters and stand).  "Open in
 *  Production" opens that die/config in the Production module, where the server shows what the caller may see. */
import { useEffect, useState } from 'react';
import { Box, Button, Chip, Dialog, DialogContent, DialogTitle, IconButton, MenuItem, Paper, Stack, TextField, Tooltip, Typography, useMediaQuery } from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import HelpTip from '../../../components/common/HelpTip';
import { openProduction } from '../../../lib/openProduction';
import { useHistoryLevel } from '../../../lib/historyLevels';
import TestsPanel from '../../tests/components/TestsPanel';
import { developmentApi } from '../api';
import { productionBlocks, type LinkableProduction, type ProductionBlock, type ProjectProductionEntry } from '../projectProductions';

interface Props {
  projectId: string;
  entries: ProjectProductionEntry[];
  language: string;
  t: (key: string, opts?: Record<string, unknown>) => string;
  /** may link / unlink board and assembly productions (the server checks again: admin or the production's owner / engineer) */
  canLink?: boolean;
  /** called after a link or an unlink, to read the productions again */
  onChanged?: () => void;
}

export default function ProjectProductions({ projectId, entries, language, t, canLink = false, onChanged }: Props) {
  const blocks = productionBlocks(entries, language);
  const narrow = useMediaQuery('(max-width:599.95px)');
  const [tests, setTests] = useState<ProductionBlock | null>(null);
  // the tests window closes with the phone's / browser's Back, like its close button (lib/historyLevels)
  useHistoryLevel(!!tests, () => setTests(null));
  const linked = (b: ProductionBlock) => entries.find((e) => e.die === b.die && e.config === b.config);
  const [linkable, setLinkable] = useState<LinkableProduction[]>([]);
  const [pick, setPick] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!canLink) { setLinkable([]); return; }
    let live = true;
    void developmentApi.linkableProductions(projectId).then((rows) => { if (live) setLinkable(rows); }).catch(() => { if (live) setLinkable([]); });
    return () => { live = false; };
  }, [canLink, projectId, entries]);
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await fn(); setPick(''); onChanged?.(); } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const pickKey = (x: { die: string; config: string }) => `${x.die}\u0000${x.config}`;
  const picked = linkable.find((x) => pickKey(x) === pick);
  const titleOf = (x: LinkableProduction) => (language.startsWith('zh') ? (x.title.zh || x.title.en) : (x.title.en || x.title.zh));
  const linkRow = canLink && (linkable.length > 0 || err) ? <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap sx={{ mt: 1 }}>
    <Tooltip title={t('productionView.linkTip')}>
      <TextField select size="small" label={t('productionView.linkLabel')} value={pick} onChange={(e) => setPick(e.target.value)}
        sx={{ minWidth: 260 }} data-testid="link-production-pick">
        {linkable.map((x) => <MenuItem key={pickKey(x)} value={pickKey(x)}>{x.die} / {x.config}{titleOf(x) ? ` · ${titleOf(x)}` : ''}</MenuItem>)}
      </TextField>
    </Tooltip>
    <Button size="small" variant="outlined" disabled={!picked || busy} data-testid="link-production"
      onClick={() => picked && void act(() => developmentApi.linkProduction(projectId, picked.die, picked.config))}>{t('productionView.link')}</Button>
    {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
  </Stack> : null;
  if (blocks.length === 0) return <Box>
    <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('productionView.none')}</Typography>
    {linkRow}
  </Box>;
  return <Box>
    <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}><HelpTip title={t('productionView.tip')} /></Box>
    <Stack spacing={1}>
      {blocks.map((b) => <Paper key={b.key} data-testid="production-block" sx={{ p: 1.2, bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)' }}>
        <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap>
          <Typography sx={{ fontSize: 13, fontWeight: 700, color: 'var(--text-0)', overflowWrap: 'anywhere' }}>{b.die} / {b.config}{b.productRevision ? ` · ${b.productRevision}` : ''}</Typography>
          <Typography sx={{ fontSize: 12.5, color: 'var(--text-1)', flex: '1 1 200px', minWidth: 0, overflowWrap: 'anywhere' }}>{b.title}</Typography>
          {b.specConfig && <Tooltip title={t('productionView.specTip', { spec: b.specConfig, built: b.config })}>
            <Chip size="small" color="info" variant="outlined" label={t('productionView.spec', { spec: b.specConfig })} sx={{ height: 18, fontSize: 10.5 }} />
          </Tooltip>}
          <Chip size="small" label={t('productionView.revision', { rev: b.revision })} sx={{ height: 18, fontSize: 10.5 }} />
          <Chip size="small" label={t(`productionView.status.${b.status}`, { defaultValue: b.status })} sx={{ height: 18, fontSize: 10.5 }} />
          {b.canOpen && <Tooltip title={t('productionView.openTip')}><Button size="small" onClick={() => openProduction(b.die, b.config, 'development')}>{t('productionView.open')}</Button></Tooltip>}
          {canLink && linked(b)?.linked_via === 'production' && <Tooltip title={t('productionView.unlinkTip')}>
            <Button size="small" color="error" disabled={busy} data-testid="unlink-production"
              onClick={() => { if (window.confirm(t('productionView.unlinkConfirm', { name: `${b.die} / ${b.config}` }))) void act(() => developmentApi.unlinkProduction(projectId, b.die, b.config)); }}>
              {t('productionView.unlink')}</Button>
          </Tooltip>}
        </Stack>
        {(b.counts.length > 0 || b.readiness) && <Stack direction="row" alignItems="center" spacing={0.6} flexWrap="wrap" useFlexGap sx={{ mt: 0.6 }}>
          {b.counts.map((c) => <Tooltip key={c.key} title={t(`productionView.count.${c.key}Tip`)}>
            <Chip size="small" variant="outlined" label={`${t(`productionView.count.${c.key}`)} ${c.value}`} sx={{ height: 18, fontSize: 10.5 }}
              {...(c.key === 'tests' && c.value > 0 ? { clickable: true, onClick: () => setTests(b) } : {})} />
          </Tooltip>)}
          {b.testKinds.length > 0 && <Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>{b.testKinds.map((k) => `${t(`productionView.testKind.${k.kind}`, { defaultValue: k.kind })} ${k.count}`).join(' · ')}</Typography>}
          {b.readiness && <Tooltip title={t('productionView.readinessTip')}><Typography sx={{ fontSize: 11, color: b.readiness.ready ? '#10b981' : 'var(--text-3)' }}>
            {t('productionView.readiness', { received: b.readiness.received, total: b.readiness.total, pct: b.readiness.pct, late: b.readiness.late })}
          </Typography></Tooltip>}
        </Stack>}
      </Paper>)}
    </Stack>
    {linkRow}
    <Dialog open={!!tests} onClose={() => setTests(null)} fullWidth maxWidth="lg" fullScreen={narrow}>
      <DialogTitle sx={{ fontSize: 15, display: 'flex', alignItems: 'center' }}>
        <span style={{ flex: 1 }}>{t('productionView.count.tests')} · {tests?.die} / {tests?.config}</span>
        <IconButton size="small" aria-label={t('close', { defaultValue: 'Close' })} onClick={() => setTests(null)}><CloseIcon sx={{ fontSize: 18 }} /></IconButton>
      </DialogTitle>
      <DialogContent>
        {tests && <TestsPanel die={linked(tests)?.linked_die || tests.die} config={linked(tests)?.linked_config || tests.config}
          source={{ kind: 'project', projectId, showAll: true }} />}
      </DialogContent>
    </Dialog>
  </Box>;
}
