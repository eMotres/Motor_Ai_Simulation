/** The project diagram over the whole screen (opened from the Documents tab). */
import { useRef } from 'react';
import { Dialog } from '@mui/material';
import ProjectDiagramView from './ProjectDiagramView';
import type { ProjectDiagramProps } from './ProjectDiagramView';

export default function ProjectDiagramDialog(props: ProjectDiagramProps & { onClose: () => void }) {
  const escape = useRef(() => {});
  return <Dialog open fullScreen onClose={() => escape.current()}><ProjectDiagramView {...props} escape={escape} /></Dialog>;
}
