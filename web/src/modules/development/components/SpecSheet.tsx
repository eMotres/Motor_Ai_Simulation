import { Fragment, type ReactNode } from 'react';
import { Box, Button, Chip, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import type { SheetBlock, SheetLine, SheetSection, SheetTexts } from '../specSheet';
import { cell, openRowProps, sectionButton, sectionRow, SpecPaper } from './specWizard/specTableUi';

type T = (key: string, args?: Record<string, unknown>) => string;
/** The few words the lines themselves need, in the page's language. */
export const sheetTexts = (ct: T): SheetTexts => ({ yes: ct('typedSpec.yes'), no: ct('typedSpec.no'), source: (v) => ct('typedSpec.sourceIs', { v }), nominal: (v) => ct('typedSpec.nominalIs', { v }) });

interface Props {
  label: string; sections: SheetSection[]; ct: T;
  /** null: this viewer only reads */
  onOpen: ((field: string, row?: number) => void) | null;
  onEditSection: (sectionId: string) => void; onAddRow: (field: string) => void;
  /** what stands under a section's header: the checks of the last save */
  notices?: (sectionId: string) => ReactNode;
}

/** A sheet narrower than this puts the value under its name: long sentences beside each other are not readable there. */
const STACK = '@container (max-width: 640px)';
const small = { fontSize: 12, lineHeight: 1.45, color: 'var(--text-3)', mt: 0.25, overflowWrap: 'anywhere' } as const;
const sheetSx = {
  tableLayout: 'fixed', '& .spec-unit-inline': { display: 'none' },
  [STACK]: {
    // a table row cannot be a grid inside a table: the whole sheet becomes blocks (the small number tables inside keep their own)
    '&, & > tbody, & > tbody > tr, & > tbody > tr > td': { display: 'block', width: 'auto' },
    '& > thead, & > tbody > tr.spec-heads, & > tbody > tr.spec-line > td.spec-unit': { display: 'none' },
    '& .spec-unit-inline': { display: 'inline' },
    '& > tbody > tr.spec-line': { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', alignItems: 'start', py: 0.6, borderBottom: '1px solid var(--line-soft)' },
    '& > tbody > tr.spec-line > td': { border: 0, py: 0.1 },
    '& > tbody > tr.spec-numbered > td.spec-value': { pl: '44px' },      // under its name, not under the number
    '& .spec-name': { gridColumn: 1, gridRow: 1 }, '& .spec-state': { gridColumn: 2, gridRow: 1 }, '& .spec-value': { gridColumn: '1 / -1', gridRow: 2 },
  },
} as const;

/** The specification of a project that is not a motor, on the motor's own page (specTableUi): one table, a header row per section
 *  (Edit / Add row), one line per answer or requirement with its value, unit and state, and the notes in small under it.  Texts
 *  are never cut.  A press on a line opens that line to edit; a viewer who only reads gets no button and no pressable line. */
export default function SpecSheet({ label, sections, ct, onOpen, onEditSection, onAddRow, notices }: Props) {
  const lineRow = (l: SheetLine) => <TableRow key={l.id} {...openRowProps(l.id, ct('typedSpec.openRow'), onOpen && (() => onOpen(l.field, l.row)))} className={l.no ? 'spec-line spec-numbered' : 'spec-line'}>
    <TableCell className="spec-name" colSpan={l.wide ? 3 : 1} sx={{ ...cell, color: l.wide ? 'var(--text-0)' : 'var(--text-2)', verticalAlign: 'top', overflowWrap: 'anywhere' }}>
      <Stack direction="row" spacing={1}>
        {l.no && <Box component="span" sx={{ minWidth: 26, flexShrink: 0, color: 'var(--text-3)', fontVariantNumeric: 'tabular-nums' }}>{l.no}</Box>}
        <Box sx={{ minWidth: 0 }}><Box component="span" sx={{ whiteSpace: 'pre-line' }}>{l.label || '—'}</Box>{l.detail && <Typography component="div" sx={small}>{l.detail}</Typography>}{l.wide && l.note && <Typography component="div" sx={small}>{l.note}</Typography>}</Box>
      </Stack>
    </TableCell>
    {!l.wide && <TableCell className="spec-value" sx={{ ...cell, verticalAlign: 'top', overflowWrap: 'anywhere' }}>
      <Box component="span" sx={{ color: l.value ? 'var(--text-0)' : 'var(--text-3)', fontWeight: l.value.length > 90 ? 400 : 500, whiteSpace: 'pre-line', fontVariantNumeric: 'tabular-nums' }}>{l.value || '—'}</Box>
      {l.unit && <Box component="span" className="spec-unit-inline" sx={{ color: 'var(--text-3)' }}> {l.unit}</Box>}
      {l.note && <Typography component="div" sx={{ ...small, whiteSpace: 'pre-line' }}>{l.note}</Typography>}
    </TableCell>}
    {!l.wide && <TableCell className="spec-unit" sx={{ ...cell, color: 'var(--text-3)', verticalAlign: 'top' }}>{l.unit}</TableCell>}
    <TableCell className="spec-state" sx={{ ...cell, verticalAlign: 'top', textAlign: 'right' }}>
      {l.state !== 'answered' && <Chip size="small" variant="outlined" color="warning" data-state={l.state} label={l.state === 'missing' ? ct('typedSpec.missing') : l.stateText} sx={{ height: 20, fontSize: 11 }} />}
    </TableCell>
  </TableRow>;

  const block = (b: SheetBlock) => {
    if (b.kind === 'line') return lineRow(b.line);
    if (b.kind === 'grid') return <TableRow key={b.field}><TableCell colSpan={4} sx={{ ...cell, py: 1 }}><Box sx={{ overflowX: 'auto' }}>
      <Table size="small" aria-label={b.title} data-testid={`spec-grid-${b.field}`}>
        <TableHead><TableRow>{b.grid.heads.map((h) => <TableCell key={h} sx={{ ...cell, fontWeight: 600, color: 'var(--text-3)', fontSize: 12 }}>{h}</TableCell>)}</TableRow></TableHead>
        <TableBody>{b.grid.rows.map((r) => <TableRow key={r.row} {...openRowProps(`${b.field}.${r.row}`, ct('typedSpec.openRow'), onOpen && (() => onOpen(b.field, r.row)))}>
          {r.cells.map((v, i) => <TableCell key={i} sx={{ ...cell, fontVariantNumeric: 'tabular-nums', fontWeight: i === 0 ? 500 : 400 }}>{v || '—'}</TableCell>)}
        </TableRow>)}</TableBody>
      </Table>
    </Box></TableCell></TableRow>;
    return <Fragment key={b.field}>
      {b.heads && <TableRow className="spec-heads">
        <TableCell colSpan={b.heads[1] ? 1 : 3} sx={{ ...cell, fontWeight: 600, color: 'var(--text-3)', fontSize: 12 }}>{b.heads[0]}</TableCell>
        {b.heads[1] && <TableCell colSpan={2} sx={{ ...cell, fontWeight: 600, color: 'var(--text-3)', fontSize: 12 }}>{b.heads[1]}</TableCell>}
        <TableCell sx={cell} />
      </TableRow>}
      {b.groups.map((g, i) => <Fragment key={g.title || i}>
        {g.title && <TableRow data-group={g.title}><TableCell colSpan={4} sx={{ ...cell, pt: 1.2, pb: 0.4, fontSize: 12, fontWeight: 600, color: 'var(--text-1)' }}>{g.title}</TableCell></TableRow>}
        {g.lines.map(lineRow)}
      </Fragment>)}
    </Fragment>;
  };

  const actions = (s: SheetSection) => onOpen && <Stack direction="row" spacing={0.5} sx={{ flexShrink: 0 }}>
    {s.tables.map((t) => <Button key={t.field} size="small" startIcon={<AddIcon />} disabled={t.full} data-testid={`typed-spec-add-${t.field}`} aria-label={`${ct('spec.addRow')}: ${t.label}`} onClick={() => onAddRow(t.field)} sx={sectionButton}>{ct('spec.addRow')}</Button>)}
    {s.plain && <Button size="small" data-testid="section-edit" aria-label={`${ct('typedSpec.edit')}: ${s.title}`} onClick={() => onEditSection(s.id)} sx={sectionButton}>{ct('typedSpec.edit')}</Button>}
  </Stack>;

  return <Box sx={{ containerType: 'inline-size' }}><SpecPaper label={label} head={[ct('typedSpec.parameter'), ct('typedSpec.value'), ct('spec.unit')]} columns={['36%', undefined, 76, 104]} sx={sheetSx}>
    {sections.map((s) => {
      const notice = notices?.(s.id);
      if (!onOpen && !s.blocks.length && !notice) return null;            // nothing to read: no empty header for a reader
      return <Fragment key={s.id}>
        {sectionRow(s.id, s.title, actions(s))}
        {notice && <TableRow><TableCell colSpan={4} sx={{ ...cell, py: 1 }}>{notice}</TableCell></TableRow>}
        {s.blocks.map(block)}
      </Fragment>;
    })}
  </SpecPaper></Box>;
}
