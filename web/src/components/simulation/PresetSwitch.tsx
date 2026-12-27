/** The two presets above Run (owner 2026-12-26): pick one, read the steps, the gap rows and the time it will take, press Run.
 *  The numbers are the server's (config/mesh_presets.yaml, resolved for the open machine); settings changed by hand read "Custom". */
import React, { useState } from 'react';
import { Box, Button, CircularProgress, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { applyPreset, type PresetName as Name, type ResolvedPreset } from '../../lib/meshPresets';
import { useMeshPresets } from '../../lib/useMeshPresets';
import { roughTime } from '../../lib/simPage';
import { presetNumbers } from '../mesh/MeshPresetSelect';

const tx = nsT('simulation');
const NAMES: Name[] = ['optimization', 'simulation'];

/** "48 steps · 1 gap row"; without a stored gap setting only the steps. */
export const stepsGapText = (steps: number, gap: number | null | undefined): string =>
  (gap == null ? tx('page.steps', { steps }) : tx('page.stepsGap', { steps, gap }));

/** The preset in force by name, or "Custom". */
export const PresetName: React.FC<{ steps: number; demag: boolean }> = ({ steps, demag }) => {
  useTranslation('simulation');
  const { choice } = useMeshPresets([steps, demag]);
  return <>{tx(`page.preset.${choice}`)}</>;
};

const PresetSwitch: React.FC<{ steps: number; demag: boolean; disabled: boolean; seconds: number; frames: number; detail: string; perPass?: boolean }> = ({ steps, demag, disabled, seconds, frames, detail, perPass }) => {
  useTranslation('simulation');
  const { set, failed, choice, current } = useMeshPresets([steps, demag]);
  const [busy, setBusy] = useState<Name | null>(null);
  // a coupled run repeats the frames until the temperatures settle: how often is not known before
  const time = perPass ? null : roughTime(seconds);
  const pick = async (p: ResolvedPreset | undefined) => {
    if (!p || busy) return;
    setBusy(p.name);
    try { await applyPreset(p); } finally { setBusy(null); }
  };
  return (
    <Box sx={{ mb: 1 }}>
      <Box role="group" aria-label={tx('meshPresetLabel')} sx={{ display: 'flex', mb: 0.75, '& > span:first-of-type button': { borderRadius: '6px 0 0 6px' }, '& > span:last-of-type button': { borderRadius: '0 6px 6px 0', ml: '-1px' } }}>
        {NAMES.map((name) => {
          const p = set?.presets.find((x) => x.name === name);
          const on = choice === name;
          return (
            <Tooltip key={name} placement="top" title={p ? presetNumbers(p) : failed ? `${tx('meshPresetUnavailable')}: ${failed}` : ''}>
              <span style={{ flex: 1, display: 'flex' }}>
                <Button fullWidth size="small" disableElevation variant={on ? 'contained' : 'outlined'} aria-pressed={on} data-testid={`sim-preset-${name}`}
                  disabled={disabled || !p?.values} onClick={() => void pick(p)}
                  startIcon={busy === name ? <CircularProgress size={12} color="inherit" /> : undefined}
                  sx={{ minHeight: 34, fontSize: 12.5, fontWeight: 700, textTransform: 'none', ...(on ? {} : { color: 'var(--text-2)', borderColor: 'var(--line)' }) }}>
                  {tx(`page.preset.${name}`)}
                </Button>
              </span>
            </Tooltip>
          );
        })}
      </Box>
      <Box data-testid="sim-run-will" sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 1 }}>
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>
          {choice === 'custom' && set ? `${tx('page.preset.custom')} · ` : ''}{stepsGapText(steps, current.gap_layers)}
        </Typography>
        <Tooltip title={detail}>
          <Typography sx={{ fontSize: 12, color: 'var(--text-2)', cursor: 'help' }}>
            {time ? tx(`page.about.${time.unit}`, { n: time.n }) : tx(perPass ? 'page.framesPerPass' : 'page.frames', { n: frames })}
          </Typography>
        </Tooltip>
      </Box>
    </Box>
  );
};

export default PresetSwitch;
