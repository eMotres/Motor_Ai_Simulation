// The take report as the owner reads it: class, changed lines, the headline numbers of every changed stored result (before -> after), approval state.
// Shared by the holder's TakeChip and Admin -> Motor takes.
import React from 'react';
import { Alert, Box, Table, TableBody, TableCell, TableHead, TableRow, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { APPROVER_NUMBERS, headlineKey, type TakeReport } from '../../lib/takes';

const fmt = (v: number | undefined): string => (v == null ? '—' : Number.isInteger(v) ? String(v) : String(Math.round(v * 1000) / 1000));

const TakeReportView: React.FC<{ rep: TakeReport }> = ({ rep }) => {
  const { t } = useTranslation('common');
  const rows = rep.results ?? [];
  return (
    <Box sx={{ fontSize: 13 }} data-testid="take-report">
      <Typography sx={{ fontWeight: 600, mb: 1 }}>
        {rep.class === 'design' ? t('take.classDesign', { defaultValue: 'Design change: needs an approval' }) : t('take.classRecompute', { defaultValue: 'Recompute only' })}
        {rep.approved ? ` - ${t('take.approved', { defaultValue: 'approved' })}` : ''}
      </Typography>
      {rep.approved && rep.approval && (
        <Typography data-testid="take-approved-by" sx={{ mb: 1 }}>{t('take.approvedBy', { defaultValue: 'approved by {who}, {at}', who: rep.approval.by, at: rep.approval.at.replace('T', ' ').replace('Z', '') })}</Typography>
      )}
      {rep.lines.length === 0 && <Typography>{t('take.nothingChanged', { defaultValue: 'Nothing has changed yet.' })}</Typography>}
      {rep.lines.filter((l) => !l.startsWith('result ')).map((l, i) => <Typography key={i} sx={{ fontFamily: 'monospace', fontSize: 12 }}>{l}</Typography>)}
      {rows.length > 0 && (
        <Table size="small" sx={{ mt: 1 }} data-testid="take-results">
          <TableHead><TableRow>
            <TableCell>{t('take.resultCol', { defaultValue: 'Result' })}</TableCell>
            {APPROVER_NUMBERS.map((n) => <TableCell key={n.id}>{t(`take.num.${n.id}`, { defaultValue: n.id })}</TableCell>)}
          </TableRow></TableHead>
          <TableBody>
            {rows.map((r, i) => (
              <TableRow key={i}>
                <TableCell>{r.config} / {r.duty} / {r.kind} ({r.status})</TableCell>
                {APPROVER_NUMBERS.map((n) => {
                  const kb = headlineKey(r.before, n.words), ka = headlineKey(r.after, n.words);
                  return <TableCell key={n.id}>{kb || ka ? `${fmt(kb ? r.before[kb] : undefined)} → ${fmt(ka ? r.after[ka] : undefined)}` : '—'}</TableCell>;
                })}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {rep.older_sheet_after_save && <Alert severity="warning" sx={{ mt: 1 }}>{t('take.olderSheet', { defaultValue: 'Saving changes the sheet: every other result of this die is marked "older sheet" until it is recomputed.' })}</Alert>}
    </Box>
  );
};

export default TakeReportView;
