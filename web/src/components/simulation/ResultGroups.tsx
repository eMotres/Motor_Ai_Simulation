/** The figures of the Electromagnetic page: eight that decide, the others by group, one click away (owner 2026-12-26).
 *  The figures, their decimals, levels and tooltips are the tiles every results panel shows (lib/emResultTiles.ts): nothing is computed here. */
import React from 'react';
import { Box, Button, Typography } from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { emTempLimits, emTileRows, emWarning, tileTooltip, type EmMech, type EmTileSpec, type EmTileSummary } from '../../lib/emResultTiles';
import { GROUP_KEYS, lossBars, splitTiles, type GroupKey } from '../../lib/simPage';
import { useRememberedView } from '../../lib/useRememberedView';
import { oneOf } from '../../lib/viewMemory';
import { fmt, LeadCableTile, MetricTile, Tip, TileRow } from '../common/ResultTiles';
import LossBarList from '../common/LossBarList';
import PlotCard from './PlotCard';

const tx = nsT('simulation');
const tc = nsT('controller');   // the tiles' own labels and tooltips

interface Props {
  summary: EmTileSummary;
  rf?: number;
  k3dBasis?: '3-D' | '3-D link' | '3-D flux' | null;
  mech?: EmMech | null;
  /** the ripple of this run is not a final value (fewer than 96 steps) */
  rippleOpen?: boolean;
  /** controls that belong to one group only (the resistance temperature, a note on KV) */
  extras?: Partial<Record<GroupKey, React.ReactNode>>;
}

const levelColor = (level: EmTileSpec['level']) => (level === 'bad' ? 'error.main' : level === 'warn' ? 'warning.main' : 'var(--text-0)');

const HeadTile: React.FC<{ t: EmTileSpec; open?: boolean }> = ({ t, open }) => (
  <Tip title={[tileTooltip(t, tc), t.value == null && t.blankTipKey ? tc(t.blankTipKey) : ''].filter(Boolean).join('\n')}>
    <Box data-testid={`sim-head-${t.id}`} sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, px: 1.25, py: 1, minWidth: 0 }}>
      <Typography sx={{ fontSize: 12, color: 'var(--text-2)', lineHeight: 1.3 }}>{tx(`page.heads.${t.id}`)}</Typography>
      <Typography component="div" sx={{ fontSize: 21, fontWeight: 800, lineHeight: 1.35, whiteSpace: 'nowrap', color: open ? 'warning.main' : levelColor(t.level) }}>
        {t.value == null && t.display == null ? '—' : (t.display ?? fmt(t.value as number, t.d))}
        {(t.value != null || t.display != null) && <Box component="span" sx={{ fontSize: 12, fontWeight: 500, color: 'var(--text-3)', ml: 0.5 }}>{t.unit}</Box>}
      </Typography>
    </Box>
  </Tip>
);

const SmallTile: React.FC<{ t: EmTileSpec }> = ({ t }) => (t.kind === 'leadCable' ? <LeadCableTile section_mm2={t.value as number} /> : (
  <MetricTile label={t.label ?? tc(t.labelKey as string)} value={t.value} display={t.display} unit={t.unit} d={t.d} base={t.value ?? 0} plain absLevel={t.level}
    width={t.width} labelColor={t.labelColor} valueColor={t.valueColor} tip={tileTooltip(t, tc) || undefined} blankTip={t.blankTipKey ? tc(t.blankTipKey) : undefined} />
));

export const ResultGroups: React.FC<Props> = ({ summary: s, rf, k3dBasis, mech, rippleOpen, extras }) => {
  useTranslation(['simulation', 'controller']);
  const [open, setOpen] = useRememberedView<GroupKey | 'none'>('simulation.group', 'none', oneOf([...GROUP_KEYS, 'none'] as const));
  const { heads, groups } = splitTiles(emTileRows(s, { rf, k3dBasis, mech }));
  const warn = emWarning(s), lim = emTempLimits(s);
  const shown = groups.find((g) => g.key === open);
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
      {warn && (
        <Typography sx={{ fontSize: 12.5, fontWeight: 700, color: 'error.main' }}>
          ⚠ {[warn.windingOver ? tc('configurePropeller.overWinding', { limit: lim.winding_C, basis: lim.windingBasis }) : '',
            warn.magnetOver ? tc('configurePropeller.overMagnet', { limit: lim.magnet_C }) : ''].filter(Boolean).join(' ') || tc('configurePropeller.overheat')}
        </Typography>
      )}
      <Box data-testid="sim-heads" sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(118px, 1fr))', gap: 1 }}>
        {heads.map((t) => <HeadTile key={t.id} t={t} open={t.id === 'tRipple' && rippleOpen} />)}
      </Box>
      <Box data-testid="sim-groups" sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
        {groups.map((g) => (
          <Button key={g.key} size="small" variant="outlined" aria-expanded={open === g.key} onClick={() => setOpen(open === g.key ? 'none' : g.key)}
            endIcon={<ExpandMoreIcon sx={{ fontSize: 16, transform: open === g.key ? 'rotate(180deg)' : 'none' }} />}
            sx={{ borderRadius: 4, minHeight: 30, py: 0.25, px: 1.5, fontSize: 12.5, fontWeight: 600, textTransform: 'none', color: 'var(--text-1)', borderColor: open === g.key ? 'primary.main' : 'var(--line)',
              ...(g.tiles.some((t) => t.level === 'bad') ? { color: 'error.main', borderColor: 'error.main' } : {}) }}>
            {tx(`page.groups.${g.key}`)}&nbsp;{g.tiles.length}
          </Button>
        ))}
      </Box>
      {shown && (
        <Box data-testid={`sim-group-${shown.key}`} sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, p: 1.25 }}>
          {extras?.[shown.key] && <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>{extras[shown.key]}</Box>}
          <TileRow>{shown.tiles.map((t) => <SmallTile key={t.id} t={t} />)}</TileRow>
        </Box>
      )}
    </Box>
  );
};

/** Where the watts go: the loss figures of the same tiles as bars, the largest first. */
export const LossBars: React.FC<Pick<Props, 'summary' | 'mech' | 'k3dBasis' | 'rf'> & { dim?: boolean; off?: boolean; plotRef?: (el: HTMLElement | null) => void }> = ({ summary, mech, k3dBasis, rf, dim, off, plotRef }) => {
  useTranslation(['simulation', 'controller']);
  const bars = lossBars(emTileRows(summary, { rf, k3dBasis, mech }).flat());
  if (!bars.length) return null;
  return (
    <PlotCard area="loss" title={tx('page.lossesW')} note="W" height={null} dim={dim} off={off}>
      <LossBarList bars={bars.map((b) => ({ key: b.key, label: tx(`page.loss.${b.key}`), tip: tileTooltip(b.tile, tc), w: b.w, warn: b.tile.level === 'warn' }))} />
      {/* the losses over the period, drawn by the charts of the run */}
      <Box ref={plotRef} data-testid="sim-loss-curve" sx={{ height: 190, mt: 1.5, '&:empty': { display: 'none' } }} />
    </PlotCard>
  );
};
