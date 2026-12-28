/**
 * TabContextStrip — the line under the tabs on the tabs that do NOT work on the live machine (owner 2026-10-26):
 * Production shows the motor
 * of the production being viewed, and a click on a chip opens that motor in Configure like the Motors tab does.  It never changes the
 * live machine; lib/stripContext.ts decides which context applies.  One line, labels + tooltips only.
 */
import React from 'react';
import { useTranslation } from 'react-i18next';
import { Box, Chip, Tooltip, Typography } from '@mui/material';
import { RevisionLabel } from './MotorRevisionText';
import { openProjectMotorByRef } from '../../lib/openProjectMotor';
import { motorLabel, visibleChips, type StripContext } from '../../lib/stripContext';

type ProjectContext = Extract<StripContext, { kind: 'project' }>;

const BAR_SX = {
  display: 'flex', alignItems: 'center', gap: 1, px: 1.5, py: 0.35, bgcolor: 'var(--panel-2)',
  borderBottom: '1px solid var(--line-soft)', flexShrink: 0, minHeight: 28, overflow: 'hidden', whiteSpace: 'nowrap',
} as const;

/** The motors of the open project as chips, one line of the project page itself: its name stands beside the sub-tabs, a bar of its own above them
 *  only repeated it (owner 2026-12-28: "no empty rows, join the titles with the menu").  Nothing for a project without motors. */
export const ProjectMotorChips: React.FC<{ ctx: ProjectContext }> = ({ ctx }) => {
  const { t } = useTranslation('common');
  const { shown, hidden } = visibleChips(ctx.motors, ctx.selected);
  if (shown.length === 0 && hidden.length === 0) return null;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.75, minWidth: 0 }} data-testid="project-motor-chips">
      {shown.map((m) => {
        const selected = ctx.selected !== null && ctx.selected.die === m.die && ctx.selected.config === m.config;
        const blocked = m.pointsReady === false;
        const chip = (
          <Chip size="small" component="span" label={motorLabel(m)}
            color={selected ? 'primary' : 'default'} variant={selected ? 'filled' : 'outlined'}
            disabled={blocked}
            onClick={blocked ? undefined : () => { void openProjectMotorByRef({ id: ctx.projectId, title: ctx.title }, m).catch(() => undefined); }}
            sx={{ height: 20, fontSize: 11, fontWeight: selected ? 700 : 400 }} />
        );
        return (
          <Tooltip key={`${m.die}/${m.config}`} title={blocked ? t('strip.noPointsTip') : t('strip.chipTip')}>
            <span>{chip}</span>
          </Tooltip>
        );
      })}
      {hidden.length > 0 && (
        <Tooltip title={`${t('strip.moreTip')}: ${hidden.map(motorLabel).join(', ')}`}>
          <Chip size="small" variant="outlined" label={`+${hidden.length}`} sx={{ height: 20, fontSize: 11 }} />
        </Tooltip>
      )}
    </Box>
  );
};

// The production's motor, drawn exactly like the Configure strip (ActiveFamilyStrip): the same bar, the same
// "<b>die</b> / <b>configuration</b>" line, tabular figures.  The bar sits in the app column ABOVE the page scroller, so it
// stays in view while a long tab (BOM, Assembly process) scrolls under the sticky production sub-menu, never covers content
// and has the panel background in both themes.
const ProductionStrip: React.FC<{ die: string; config: string; title?: string; rev?: string }> = ({ die, config, title, rev }) => {
  const { t } = useTranslation('common');
  return (
    <Box sx={BAR_SX} data-testid="strip-production">
      <Tooltip title={t('strip.productionTip')}>
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)', cursor: 'help', fontVariantNumeric: 'tabular-nums', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>
          <b style={{ color: 'var(--text-1)' }}>{die}</b>{' / '}<b style={{ color: 'var(--text-1)' }}>{config}</b><RevisionLabel rev={rev} />
          {title ? <>{' · '}<span>{title}</span></> : null}
        </Typography>
      </Tooltip>
    </Box>
  );
};

/** Renders nothing for a project (its page shows name and motors itself), for kind 'none' (and for 'live', which the machine strip draws itself). */
const TabContextStrip: React.FC<{ ctx: StripContext }> = ({ ctx }) => {
  if (ctx.kind === 'production') return <ProductionStrip die={ctx.die} config={ctx.config} title={ctx.title} rev={ctx.rev} />;
  return null;
};

export default TabContextStrip;
