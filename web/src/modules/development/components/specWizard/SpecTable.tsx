import { Fragment } from 'react';
import { Box, Button, Chip, Stack, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import ChatBubbleOutlineIcon from '@mui/icons-material/ChatBubbleOutline';
import type { Completeness, ProjectSummary, ProjectThreadMessage } from '../../types';
import type { StepEnv } from './env';
import { specTable, type RowState, type TableRow as SpecRow } from './specTableModel';
import { overallProgress } from './steps';
import { cell, openRowProps, sectionButton, sectionRow, SpecHead, SpecPaper } from './specTableUi';

const STATE_COLOR: Record<RowState, 'default' | 'warning' | 'error'> = { answered: 'default', unknown: 'default', missing: 'warning', invalid: 'error' };

/** The Specification as ONE compact read table (owner 2026-11-18): a header row per wizard step (with Edit), then one line per
 *  value - label, value, unit, and its state when it is open; the key operating points as their own small table.  A row click
 *  (or Edit) opens the Wizard at that field / step; a viewer who cannot edit the specification gets no edit control and the rows
 *  do not react to a click. */
export default function SpecTable({ env, project, completeness, messages, onOpenField, onOpenStep }: {
  env: Pick<StepEnv, 'tr' | 'lang' | 'draft' | 'steps' | 'profile' | 'canEditSpec'>;
  project: ProjectSummary; completeness?: Completeness; messages: ProjectThreadMessage[];
  onOpenField: (fieldId: string) => void; onOpenStep: (index: number) => void;
}) {
  const { tr, lang, draft, steps, profile, canEditSpec } = env;
  const sections = specTable(steps, draft, { lang, t: tr, profile, messages });
  const progress = overallProgress(completeness);
  const rowProps = (fieldId: string) => openRowProps(fieldId, tr('wizard.table.openField'), canEditSpec ? () => onOpenField(fieldId) : null);
  const stateCell = (r: SpecRow) => <TableCell sx={{ ...cell, width: 150, whiteSpace: 'nowrap' }}>
    <Stack direction="row" spacing={0.75} alignItems="center" justifyContent="flex-end">
      {r.state !== 'answered' && <Chip size="small" variant="outlined" color={STATE_COLOR[r.state]} data-state={r.state} label={tr(`wizard.review.state.${r.state}`)} sx={{ height: 20, fontSize: 11 }} />}
      {r.comments > 0 && <Tooltip title={tr('wizard.table.comments', { count: r.comments })}><Box component="span" data-testid="row-comments" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.3, color: 'primary.main', fontSize: 12 }}><ChatBubbleOutlineIcon sx={{ fontSize: 14 }} />{r.comments}</Box></Tooltip>}
    </Stack>
  </TableCell>;

  return <Stack spacing={2} data-testid="spec-table" sx={{ minWidth: 0, maxWidth: 1100 }}>
    <SpecHead project={tr('wizard.projectLabel', { title: project.title })} projectTip={project.customer_org || ''} title={tr('wizard.title')}
      aside={!canEditSpec && <Tooltip title={tr('specReadOnlyTip')}><Typography component="span" sx={{ ml: 1.5, fontSize: 12, fontWeight: 400, color: 'var(--text-3)' }}>{tr('specReadOnly')}</Typography></Tooltip>}>
      <Typography role="status" sx={{ fontSize: 12.5, color: 'var(--text-2)', whiteSpace: 'nowrap' }}>{tr('wizard.progress', { answered: progress.answered, total: progress.total })}</Typography>
    </SpecHead>
    <SpecPaper label={tr('wizard.title')} head={[tr('wizard.table.parameter'), tr('wizard.table.value'), tr('wizard.table.unit')]}>
      {sections.map((s) => <Fragment key={s.stepId}>
        {sectionRow(s.stepId, tr(s.title), canEditSpec && <Button size="small" data-testid="section-edit" onClick={() => onOpenStep(s.index)} aria-label={`${tr('wizard.review.edit')}: ${tr(s.title)}`} sx={sectionButton}>{tr('wizard.review.edit')}</Button>)}
        {s.points.length > 0 && <TableRow {...rowProps('key_points')}>
          <TableCell colSpan={4} sx={{ ...cell, py: 1 }}>
            <Table size="small" aria-label={tr('wizard.op.pointsTitle')} data-testid="spec-table-points">
              <TableHead><TableRow>
                {[tr('keyPoints.name'), `${tr('keyPoints.torque')}, N·m`, `${tr('keyPoints.speed')}, rpm`, tr('keyPoints.duration'), tr('wizard.op.power'), tr('wizard.table.role')].map((h) =>
                  <TableCell key={h} sx={{ ...cell, fontWeight: 600, color: 'var(--text-3)', fontSize: 12 }}>{h}</TableCell>)}
              </TableRow></TableHead>
              <TableBody>{s.points.map((p) => <TableRow key={p.id}>
                {[p.name, p.torque, p.speed, p.duration, p.power, p.role].map((v, i) => <TableCell key={i} sx={{ ...cell, fontVariantNumeric: 'tabular-nums', fontWeight: i === 0 ? 500 : 400 }}>{v}</TableCell>)}
              </TableRow>)}</TableBody>
            </Table>
          </TableCell>
        </TableRow>}
        {s.rows.map((r) => <TableRow key={r.id} {...rowProps(r.fieldId)}>
          <TableCell sx={{ ...cell, color: 'var(--text-2)', width: '38%' }}>{r.label}</TableCell>
          <TableCell sx={{ ...cell, color: r.state === 'answered' ? 'var(--text-0)' : 'var(--text-3)', fontWeight: 500, fontVariantNumeric: 'tabular-nums', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 0 }}>
            {r.title || r.value.length > 40
              ? <Tooltip title={r.title ? <span style={{ whiteSpace: 'pre-line' }}>{r.title}</span> : r.value}><span>{r.value}</span></Tooltip>
              : r.value || '—'}
          </TableCell>
          <TableCell sx={{ ...cell, color: 'var(--text-3)' }}>{r.unit}</TableCell>
          {stateCell(r)}
        </TableRow>)}
      </Fragment>)}
    </SpecPaper>
  </Stack>;
}
