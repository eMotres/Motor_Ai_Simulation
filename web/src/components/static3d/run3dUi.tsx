// Small shared pieces of the 3-D Simulation page.
import React from 'react';
import { Box, Tooltip, Typography } from '@mui/material';
import HelpTip from '../common/HelpTip';

export const Card: React.FC<{ title: string; tip?: string; right?: React.ReactNode; testId?: string; children: React.ReactNode }> = ({ title, tip, right, testId, children }) => (
  <Box data-testid={testId} sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, p: 1.25, minWidth: 0 }}>
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mb: 0.75, minHeight: 30 }}>
      <Typography component="h3" sx={{ fontSize: 14, fontWeight: 700 }}>{title}</Typography>{tip && <HelpTip title={tip} />}<Box sx={{ flex: 1 }} />{right}
    </Box>
    {children}
  </Box>
);
export const Row: React.FC<{ label: string; tip?: string; muted?: boolean; children: React.ReactNode }> = ({ label, tip, muted, children }) => (
  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.25, minHeight: 32 }}>
    <Tooltip title={tip ?? ''} placement="top" arrow enterTouchDelay={0}><Typography sx={{ fontSize: 13, flex: 1, minWidth: 0, color: muted ? 'text.disabled' : 'text.primary', cursor: tip ? 'help' : 'default' }}>{label}</Typography></Tooltip>
    {children}
  </Box>
);
