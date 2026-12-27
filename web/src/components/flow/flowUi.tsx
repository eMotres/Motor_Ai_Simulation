// Small shared pieces of the page "Flow and heat (CFD)".
import React from 'react';
import { Box, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import HelpTip from '../common/HelpTip';

export const smallInput = { '& .MuiInputBase-input': { fontSize: 13, py: 0.5, px: 1 }, '& .MuiSelect-select': { py: 0.5 } } as const;
export const Card: React.FC<{ title: string; tip?: string; right?: React.ReactNode; testId?: string; children: React.ReactNode }> = ({ title, tip, right, testId, children }) => (
  <Box data-testid={testId} sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, p: 1.25, minWidth: 0 }}>
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mb: 0.5, minHeight: 28 }}>
      <Typography component="h3" sx={{ fontSize: 14, fontWeight: 700 }}>{title}</Typography>{tip && <HelpTip title={tip} />}<Box sx={{ flex: 1 }} />{right}
    </Box>
    {children}
  </Box>
);
export const Line: React.FC<{ label: string; tip?: string; children: React.ReactNode }> = ({ label, tip, children }) => (
  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.25, minHeight: 32 }}>
    <Tooltip title={tip ?? ''} placement="top" arrow enterTouchDelay={0}><Typography sx={{ fontSize: 13, flex: 1, minWidth: 0, cursor: tip ? 'help' : 'default' }}>{label}</Typography></Tooltip>
    {children}
  </Box>
);
const cell = { fontSize: 13, py: 0.5, px: 0.5, verticalAlign: 'top' } as const;
export interface Col { label: React.ReactNode; right?: boolean }
/** One table look for the whole page: the first column is text, numbers stand to the right; a wide one scrolls inside its card. */
export const Grid: React.FC<{ cols: Col[]; rows: React.ReactNode[][]; testId?: string; label?: string; tips?: (string | undefined)[] }> = ({ cols, rows, testId, label, tips }) => (
  <Box sx={{ overflowX: 'auto' }}>
    <Table size="small" data-testid={testId} aria-label={label}>
      {cols.some((c) => c.label !== '') && <TableHead><TableRow>{cols.map((c, i) => <TableCell key={i} align={c.right ? 'right' : 'left'} sx={{ ...cell, color: 'text.secondary', lineHeight: 1.25 }}>{c.label}</TableCell>)}</TableRow></TableHead>}
      <TableBody>{rows.map((r, k) => <TableRow key={k} sx={{ '&:last-child td': { borderBottom: 0 } }}>{r.map((x, i) => <TableCell key={i} align={cols[i]?.right ? 'right' : 'left'} sx={{ ...cell, fontVariantNumeric: 'tabular-nums' }}>
        {i === 0 && tips?.[k] ? <Tooltip title={tips[k]} arrow placement="top" enterTouchDelay={0}><Box component="span" sx={{ cursor: 'help', textDecoration: 'underline dotted', textUnderlineOffset: 3 }}>{x}</Box></Tooltip> : x}</TableCell>)}</TableRow>)}</TableBody>
    </Table>
  </Box>
);
