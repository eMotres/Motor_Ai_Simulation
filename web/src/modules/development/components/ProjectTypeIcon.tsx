/** The icon of a project type (owner 2026-12-13): the same one in the project list, the filter and the project header. */
import React from 'react';
import SettingsSuggestIcon from '@mui/icons-material/SettingsSuggest';
import MemoryIcon from '@mui/icons-material/Memory';
import ToysIcon from '@mui/icons-material/Toys';
import ConstructionIcon from '@mui/icons-material/Construction';
import type { ProjectType } from '../projectType';

const ICONS: Record<ProjectType, typeof MemoryIcon> = { motor: SettingsSuggestIcon, controller: MemoryIcon, propeller: ToysIcon, other: ConstructionIcon };

const ProjectTypeIcon: React.FC<{ type: ProjectType; size?: number }> = ({ type, size = 16 }) => {
  const Icon = ICONS[type] ?? ICONS.motor;
  return <Icon data-testid={`project-type-icon-${type}`} sx={{ fontSize: size, color: 'var(--text-2)' }} />;
};

export default ProjectTypeIcon;
