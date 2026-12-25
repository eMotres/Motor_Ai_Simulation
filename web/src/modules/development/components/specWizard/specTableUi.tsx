import type { ReactNode } from 'react';
import { Box, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';

/** The look of a specification read as ONE table: the head card, the sheet, a section's header row and a row that opens on a press.
 *  The motor specification (SpecTable) and every other kind of project (SpecSheet) are drawn from these, so they stay one page
 *  (owner 2026-12-25: "take the same interface and do everything on its basis"). */
export const cell = { py: 0.6, px: 1.25, fontSize: 13, borderColor: 'var(--line-soft)' } as const;
export const headCell = { ...cell, fontWeight: 600, color: 'var(--text-2)' } as const;

/** What makes a row open on a press or on Enter; a viewer who cannot edit gets a plain row. */
export const openRowProps = (id: string, title: string, onOpen: (() => void) | null) => onOpen ? {
  hover: true, role: 'button', tabIndex: 0, 'data-field': id, title,
  onClick: onOpen,
  onKeyDown: (e: React.KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen(); } },
  sx: { cursor: 'pointer', '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: -2 } },
} : { 'data-field': id };

/** The card over the table: the project in small, the name of the sheet, and what stands at its right. */
export function SpecHead({ project, projectTip = '', title, aside, children }: { project: string; projectTip?: string; title: string; aside?: ReactNode; children?: ReactNode }) {
  return <Stack direction={{ xs: 'column', md: 'row' }} spacing={{ xs: 1, md: 3 }} alignItems={{ md: 'center' }} sx={{ bgcolor: 'var(--panel)', border: '1px solid var(--line)', borderRadius: '14px', px: { xs: 2, md: 3 }, py: 1.5 }}>
    <Box sx={{ flex: 1, minWidth: 0 }}>
      <Tooltip title={projectTip}><Typography sx={{ fontSize: 12, color: 'var(--text-3)', overflowWrap: 'anywhere' }}>{project}</Typography></Tooltip>
      <Typography component="h1" sx={{ fontSize: 18, fontWeight: 600, color: 'var(--text-0)' }}>{title}{aside}</Typography>
    </Box>
    {children}
  </Stack>;
}

/** The sheet: one table on a card, with the columns Parameter | Value | Unit | state. */
export function SpecPaper({ label, head, columns = [undefined, undefined, 80, 150], sx, children }: { label: string; head: [string, string, string]; columns?: (number | string | undefined)[]; sx?: object; children: ReactNode }) {
  return <Paper elevation={0} sx={{ bgcolor: 'var(--panel)', border: '1px solid var(--line)', borderRadius: '14px', overflowX: 'auto' }}>
    <Table size="small" aria-label={label} sx={sx ?? { minWidth: 520 }}>
      <TableHead><TableRow>
        {head.map((h, i) => <TableCell key={h} sx={{ ...headCell, width: columns[i] }}>{h}</TableCell>)}
        <TableCell sx={{ ...cell, width: columns[3] }} />
      </TableRow></TableHead>
      <TableBody>{children}</TableBody>
    </Table>
  </Paper>;
}

/** The header row of a section, with its buttons at the right.  A plain function: the row stays in the caller's element tree. */
export const sectionRow = (id: string, title: string, actions: ReactNode) => <TableRow data-section={id}>
  <TableCell colSpan={4} sx={{ ...cell, bgcolor: 'var(--panel-2)', pt: 1.2 }}>
    <Stack direction="row" alignItems="center">
      <Typography component="h2" sx={{ flex: 1, fontSize: 14, fontWeight: 600, color: 'var(--text-0)' }}>{title}</Typography>
      {actions}
    </Stack>
  </TableCell>
</TableRow>;
export const sectionButton = { textTransform: 'none', minHeight: 0, py: 0.25 } as const;
