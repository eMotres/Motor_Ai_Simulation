/** The project overview of the Development tab in its two viewers (owner 2026-10-28): cards (default) or a list in the style of the Production table. */
import React, { useState } from 'react';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import { Box, Chip, Paper, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import UnreadBadge from '../../../components/common/UnreadBadge';
import { useAuth } from '../../../contexts/AuthContext';
import CardMotorThumb, { CARD_THUMB_SIZE, useDieIndex } from '../../../components/common/CardMotorThumb';
import { projectCardMotor } from '../../../lib/cardMotor';
import { NARROW } from '../../../lib/narrowLayout';
import type { ProjectSummary } from '../types';
import { shownStatus } from '../projectStage';
import ProjectCover from './ProjectCover';
import type { ViewMode } from '../../../lib/viewMode';
import { filterByType, groupByType, projectTypeOf, TYPE_FILTERS, type ProjectType, type TypeFilter } from '../projectType';
import ProjectTypeIcon from './ProjectTypeIcon';
import { useRememberedView } from '../../../lib/useRememberedView';
import { oneOf } from '../../../lib/viewMemory';
import { developmentViewScope } from '../viewState';
import { groupRows, readCollapsedKeys, writeCollapsedKeys, type ListTreeEntry } from '../../../lib/listTree';

export interface ProjectOverviewProps {
  projects: ProjectSummary[];
  mode: ViewMode;
  unread: (p: ProjectSummary) => number;
  /** the signed-in account, to show its role in each project */
  email: string;
  language: string;
  onOpen: (p: ProjectSummary) => void;
  /** the page's translator (development namespace) */
  t: (key: string, opts?: Record<string, unknown>) => any;
  /** staff only: the Active / Parked / Archived control and badge of a row (nothing for a customer) */
  rowExtra?: (p: ProjectSummary) => React.ReactNode;
}

const numbers = (p: ProjectSummary) => {
  const c = p.completeness;
  // the ONE progress number (owner 2026-11-06): required fields ANSWERED; "Answer later" is not answered
  return { filled: c?.answered ?? c?.filled_required ?? c?.filled ?? 0, total: c?.total_required ?? c?.required ?? 0 };
};

/** Enter / Space open the item like a click (rows and cards are not links). */
const keyOpen = (open: () => void) => (e: React.KeyboardEvent) => {
  if (e.target !== e.currentTarget) return;
  if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); }
};

const memberRoleOf = (p: ProjectSummary, email: string) =>
  p.members?.find((m) => m.email.toLowerCase() === email.toLowerCase())?.role ?? '';

const dateOf = (iso: string | undefined, language: string) => {
  const d = iso ? new Date(iso) : null;
  return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString(language) : '';
};

const Bar: React.FC<{ filled: number; total: number }> = ({ filled, total }) => (
  <Box sx={{ flex: '1 1 auto', minWidth: 40, height: 5, bgcolor: 'var(--panel)', borderRadius: 2 }}>
    <Box sx={{ width: `${total ? Math.min(100, filled / total * 100) : 0}%`, height: '100%', bgcolor: 'primary.main', borderRadius: 2 }} />
  </Box>
);

/** The groups, Motors, Controllers, Propellers, Other (owner 2026-11-23: "split the projects into two categories ... and align everything, even
 *  tables"; 2026-12-13: four types): a heading with the type's icon each, an empty group shows nothing; in the list every group is the same
 *  fixed-column table, so the state switch and every other column sit at the same x in all rows of every group.  With more than one type in
 *  the list a filter row shows one type or all (remembered per account). */
const ProjectOverview: React.FC<ProjectOverviewProps> = (props) => {
  const [filter, setFilter] = useRememberedView<TypeFilter>(`${developmentViewScope(props.email || 'anon')}.typeFilter`, 'all', oneOf(TYPE_FILTERS));
  const all = groupByType(props.projects);
  const shown = all.length > 1 ? filter : 'all';            // one type only: no filter row, everything shown
  const groups = groupByType(filterByType(props.projects, shown));
  const tp = (key: string, opts?: Record<string, unknown>) => props.t(key, { ns: 'controllerProject', ...opts });
  return <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
    {all.length > 1 && <Box data-testid="project-type-filter" sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap', alignItems: 'center' }}>
      {TYPE_FILTERS.filter((f) => f === 'all' || all.some((g) => g.type === f)).map((f) => {
        const n = f === 'all' ? props.projects.length : (all.find((g) => g.type === f)?.projects.length ?? 0);
        return <Chip key={f} size="small" data-testid={`project-type-filter-${f}`} clickable color={shown === f ? 'primary' : 'default'} variant={shown === f ? 'filled' : 'outlined'}
          icon={f === 'all' ? undefined : <ProjectTypeIcon type={f} size={15} />} label={`${tp(f === 'all' ? 'filter.all' : `group.${f}`)} ${n}`} onClick={() => setFilter(f)} />;
      })}
    </Box>}
    {groups.map((g) => <Box key={g.type} data-testid={`project-group-${g.type}`}>
      <Typography component="h2" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, fontSize: 13, fontWeight: 800, color: 'var(--text-1)', mb: 0.75 }}><ProjectTypeIcon type={g.type} size={17} />{tp(`group.${g.type}`)}</Typography>
      <ProjectGroup {...props} projects={g.projects} type={g.type} />
    </Box>)}
  </Box>;
};

/** The list on a phone: the fixed columns alone (720 px) were the whole table, so the project and the customer column got no width at all and
 *  the names stood one letter per line.  A row is two lines there, the name first, then what the other columns say; nothing scrolls sideways. */
const PHONE_ROWS = {
  display: 'block',
  '& colgroup, & thead': { display: 'none' },
  '& tbody': { display: 'block' },
  '& tbody tr': { display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 1.25, rowGap: 0.5, px: 1.5, py: 1, borderBottom: '1px solid var(--panel)' },
  '& tbody td': { display: 'block', width: 'auto', p: 0, border: 0, textAlign: 'left' },
  '& tbody td:empty, & tbody td[data-col="role"]': { display: 'none' },
  '& tbody td[data-col="title"]': { flex: '1 1 0', minWidth: 0, fontSize: 14 },
  '& tbody td[data-col="customer"]': { order: 1, flex: '1 0 100%', overflowWrap: 'anywhere' },
  '& tbody td[data-col="stage"], & tbody td[data-col="required"], & tbody td[data-col="updated"]': { order: 2 },
  '& tbody td[data-col="required"]': { flex: '1 1 90px', maxWidth: 160 },
  '& tbody td[data-col="updated"]': { ml: 'auto' },
  '& tbody td[colspan]': { flex: '1 1 100%' },
} as const;

const ProjectGroup: React.FC<ProjectOverviewProps & { type: ProjectType }> = ({ projects, mode, unread, email, language, onOpen, t, rowExtra, type }) => {
  const dieIndex = useDieIndex(mode === 'cards');   // the catalog's dies, for the motor picture of each card
  const { isAdmin, role } = useAuth();
  // a customer never reads the name of the commercial stage (no price talk while designing)
  const statusLabel = (status: string, sub?: ProjectSummary['spec_submitted']) => !(isAdmin || role === 'engineer') && status === 'quote' ? t('statusCustomerQuote') : t(`status.${shownStatus(status, sub)}`);
  // the tree (owner 2026-12-17): the projects of one customer organisation under one collapsible parent; a customer's own list (one
  // organisation) stays flat; nothing stored
  const tree: ListTreeEntry<ProjectSummary>[] = groupRows(projects, (p) => p.customer_org || '', unread);
  const scope = `${developmentViewScope(email || 'anon')}.orgCollapsed.${type}`;
  const [collapsed, setCollapsed] = useState<Set<string>>(() => readCollapsedKeys(scope));
  const toggle = (k: string) => setCollapsed((s0) => { const s1 = new Set(s0); if (s1.has(k)) s1.delete(k); else s1.add(k); writeCollapsedKeys(scope, s1); return s1; });
  const icon = (k: string) => (collapsed.has(k) ? <ChevronRightIcon sx={{ fontSize: 18 }} /> : <ExpandMoreIcon sx={{ fontSize: 18 }} />);
  const summary = (g: Extract<ListTreeEntry<ProjectSummary>, { kind: 'group' }>) => <>
    <Chip size="small" variant="outlined" label={t('orgTree.count', { count: g.rows.length })} sx={{ ml: 1, height: 18, fontSize: 10.5 }} />
    <UnreadBadge count={g.unread} />
    {g.statuses.map((st) => <Chip key={st.status} size="small" label={g.statuses.length > 1 ? `${st.count} ${statusLabel(st.status)}` : statusLabel(st.status)}
      sx={{ ml: 0.75, height: 18, fontSize: 10.5, bgcolor: 'var(--panel)', color: 'var(--text-2)' }} />)}
  </>;
  const renderRow = (p: ProjectSummary, child: boolean) => {
    const c = numbers(p), n = unread(p), role = memberRoleOf(p, email);
    return (
      <TableRow key={p.id} hover tabIndex={0} sx={{ cursor: 'pointer' }} onClick={() => onOpen(p)} onKeyDown={keyOpen(() => onOpen(p))}>
        <TableCell data-col="title" sx={{ color: 'var(--text-0)', fontWeight: 600, overflowWrap: 'anywhere', pl: child ? 5 : undefined }}>{p.title}<UnreadBadge count={n} /></TableCell>
        {rowExtra && <TableCell data-col="state" onClick={(e) => e.stopPropagation()}>{rowExtra(p)}</TableCell>}
        <TableCell data-col="customer" sx={{ color: 'var(--text-2)' }}>{p.customer_org}</TableCell>
        <TableCell data-col="stage" align="center"><Chip size="small" label={statusLabel(p.status, p.spec_submitted)} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, bgcolor: 'var(--panel)', color: 'var(--text-2)' }} /></TableCell>
        <TableCell data-col="required">
          {type === 'motor' && <Tooltip title={t('completeness', { filled: c.filled, total: c.total })}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{c.filled}/{c.total}</Typography><Bar filled={c.filled} total={c.total} />
            </Box>
          </Tooltip>}
        </TableCell>
        <TableCell data-col="role" align="center" sx={{ color: 'var(--text-2)' }}>{role ? t(`memberRole.${role}`) : ''}</TableCell>
        <TableCell data-col="updated" align="right" sx={{ color: 'var(--text-3)', whiteSpace: 'nowrap' }}>{dateOf(p.updated_at, language)}</TableCell>
      </TableRow>
    );
  };
  const renderCard = (p: ProjectSummary) => {
    const c = numbers(p), n = unread(p), motor = projectCardMotor(p.linked_motors, dieIndex);
    // one picture per card, always the small one in the bottom-right corner (owner 2026-11-02): the cover the project
    // chose (a board's top view, a render) wins over the linked motor's section
    const corner = Boolean(p.cover_version || motor);
    return (
      <Paper key={p.id} tabIndex={0} onClick={() => onOpen(p)} onKeyDown={keyOpen(() => onOpen(p))}
        sx={{ position: 'relative', p: 1.8, minHeight: corner ? 108 : undefined, cursor: 'pointer', bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', '&:hover': { borderColor: 'primary.main' } }}>
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'start' }}>
          <Typography sx={{ flex: 1, fontWeight: 700, color: 'var(--text-0)' }}>{p.title}<UnreadBadge count={n} /></Typography>
          <Chip size="small" label={statusLabel(p.status, p.spec_submitted)} />
        </Box>
        <Box sx={{ pr: corner ? 9 : 0 }}>   {/* keeps the text clear of the picture in the corner */}
          <Typography sx={{ color: 'var(--text-3)', fontSize: 12, mt: 0.5 }}>{p.customer_org}</Typography>
          {rowExtra && <Box sx={{ mt: 0.75 }}>{rowExtra(p)}</Box>}
          {/* with a picture in the corner the label and the bar stack (owner 2026-10-28: side by side the bar shrank to a stub) */}
          {projectTypeOf(p) === 'motor' && <Box sx={{ mt: 1.2, display: 'flex', flexDirection: corner ? 'column' : 'row', alignItems: corner ? 'stretch' : 'center', gap: corner ? 0.5 : 1 }}>
            <Typography sx={{ fontSize: 11, color: 'var(--text-2)', whiteSpace: 'nowrap' }}>{t('completeness', { filled: c.filled, total: c.total })}</Typography>
            <Bar filled={c.filled} total={c.total} />
          </Box>}
        </Box>
        {p.cover_version && <ProjectCover projectId={p.id} version={p.cover_version} height={CARD_THUMB_SIZE} alt={p.title}
          sx={{ position: 'absolute', right: 10, bottom: 8, width: CARD_THUMB_SIZE, bgcolor: 'transparent', borderRadius: 0 }} />}
        {!p.cover_version && motor && <CardMotorThumb motor={motor} />}
      </Paper>
    );
  };
  if (mode === 'list') {
    return (
      <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'auto' }}>
        <Table size="small" sx={{
          tableLayout: 'fixed',                         /* the same column widths in every group, whatever the titles */
          minWidth: 1000,                               /* the fixed columns take 720 px: below this the Paper scrolls, the names keep 160 px */
          '& td, & th': { borderColor: 'var(--panel)', fontSize: 12.5 },
          '& th': { color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', fontSize: 10, letterSpacing: '0.04em' },
          [NARROW]: { minWidth: 0, ...PHONE_ROWS },
        }}>
          <colgroup>
            <col style={{ width: '24%' }} />{rowExtra && <col style={{ width: 230 }} />}<col style={{ width: '16%' }} />
            <col style={{ width: 120 }} /><col style={{ width: 170 }} /><col style={{ width: 100 }} /><col style={{ width: 100 }} />
          </colgroup>
          <TableHead>
            <TableRow>
              <TableCell>{t('col.project')}</TableCell>{rowExtra && <TableCell>{t('col.state', { ns: 'controllerProject' })}</TableCell>}<TableCell>{t('col.customer')}</TableCell>
              <TableCell align="center">{t('col.stage')}</TableCell><TableCell sx={{ minWidth: 150 }}>{t('col.required')}</TableCell>
              <TableCell align="center">{t('col.role')}</TableCell><TableCell align="right">{t('col.updated')}</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {tree.map((e) => (e.kind === 'single' ? renderRow(e.row, false) : (
              <React.Fragment key={`g:${e.key}`}>
                <TableRow data-testid="project-tree-group" hover tabIndex={0} aria-expanded={!collapsed.has(e.key)} sx={{ cursor: 'pointer' }}
                  onClick={() => toggle(e.key)} onKeyDown={keyOpen(() => toggle(e.key))}>
                  <TableCell colSpan={(rowExtra ? 7 : 6)} sx={{ color: 'var(--text-0)', fontWeight: 700 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap' }}>{icon(e.key)}{e.label}{summary(e)}</Box>
                  </TableCell>
                </TableRow>
                {!collapsed.has(e.key) && e.rows.map((p) => renderRow(p, true))}
              </React.Fragment>
            )))}
          </TableBody>
        </Table>
      </Paper>
    );
  }
  return (
    <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill,minmax(260px,1fr))', gap: 1.5 }}>
      {tree.map((e) => (e.kind === 'single' ? renderCard(e.row) : (
        <React.Fragment key={`g:${e.key}`}>
          <Box data-testid="project-tree-group" role="button" tabIndex={0} aria-expanded={!collapsed.has(e.key)} onClick={() => toggle(e.key)} onKeyDown={keyOpen(() => toggle(e.key))}
            sx={{ gridColumn: '1 / -1', display: 'flex', alignItems: 'center', flexWrap: 'wrap', cursor: 'pointer', mt: 0.5, px: 0.5, py: 0.5,
              borderBottom: '1px solid var(--line-soft)', color: 'var(--text-0)' }}>
            {icon(e.key)}<Typography sx={{ fontWeight: 700, fontSize: 13.5 }}>{e.label}</Typography>{summary(e)}
          </Box>
          {!collapsed.has(e.key) && e.rows.map((p) => renderCard(p))}
        </React.Fragment>
      )))}
    </Box>
  );
};

export default ProjectOverview;
