/** The place of an open project in the tree (owner 2026-12-24): its subprojects, and for staff the choice of the project it is a part of.
 *  The path to the main project stands before the project's name in the header row (ProjectPath). */
import React from 'react';
import { Box, Chip, Link, MenuItem, Select, Typography } from '@mui/material';
import HelpTip from '../../../components/common/HelpTip';
import type { ProjectSummary } from '../types';
import { ancestorsOf, parentIdOf, possibleParents } from '../projectTree';
import { projectTypeOf } from '../projectType';
import ProjectTypeIcon from './ProjectTypeIcon';
import { NARROW } from '../../../lib/narrowLayout';

/** "Main project › " before the name of the open project; a phone shows the nearest one. */
export const ProjectPath: React.FC<{ project: ProjectSummary; projects: ProjectSummary[]; onOpen: (p: ProjectSummary) => void }> = ({ project, projects, onOpen }) => <>
  {ancestorsOf(projects, project).map((p, i, all) => <Box key={p.id} component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, minWidth: 0, [NARROW]: { display: i === all.length - 1 ? 'inline-flex' : 'none', maxWidth: '45%' } }}>
    <Link component="button" type="button" underline="hover" onClick={() => onOpen(p)} sx={{ fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{p.title}</Link>
    <Box component="span" aria-hidden sx={{ color: 'var(--text-3)' }}>›</Box>
  </Box>)}
</>;

const ProjectFamily: React.FC<{
  project: ProjectSummary; projects: ProjectSummary[]; staff: boolean; busy: boolean;
  onOpen: (p: ProjectSummary) => void; onParent: (id: string) => void; ct: (key: string) => string;
}> = ({ project, projects, staff, busy, onOpen, onParent, ct }) => {
  const parts = projects.filter((p) => p.id !== project.id && parentIdOf(p) === project.id);
  if (!staff && !parts.length) return null;
  const choices = staff ? possibleParents(projects, project.id) : [];
  const parent = choices.some((p) => p.id === parentIdOf(project)) ? parentIdOf(project) : '';
  return <Box data-testid="project-family" sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 1, rowGap: 0.5, fontSize: 12.5, color: 'var(--text-2)' }}>
    {parts.length > 0 && <><Typography component="span" sx={{ fontSize: 12, color: 'var(--text-3)' }}>{ct('tree.parts')}</Typography>
      {parts.map((p) => <Chip key={p.id} size="small" variant="outlined" clickable icon={<ProjectTypeIcon type={projectTypeOf(p)} size={14} />} label={p.title} onClick={() => onOpen(p)} />)}</>}
    {staff && <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, ml: 'auto', maxWidth: '100%', minWidth: 0 }}>
      <Typography component="span" sx={{ fontSize: 12, color: 'var(--text-3)', whiteSpace: 'nowrap' }}>{ct('tree.partOf')}</Typography>
      <Select size="small" displayEmpty value={parent} disabled={busy} data-testid="project-parent-select" inputProps={{ 'aria-label': ct('tree.partOf') }}
        onChange={(e) => { if (e.target.value !== parent) onParent(e.target.value); }} sx={{ minWidth: 0, maxWidth: 260 }}>
        <MenuItem value="">{ct('tree.main')}</MenuItem>
        {choices.map((p) => <MenuItem key={p.id} value={p.id}>{[...ancestorsOf(projects, p), p].map((x) => x.title).join(' › ')}</MenuItem>)}
      </Select><HelpTip title={ct('tree.tip')} />
    </Box>}
  </Box>;
};

export default ProjectFamily;
