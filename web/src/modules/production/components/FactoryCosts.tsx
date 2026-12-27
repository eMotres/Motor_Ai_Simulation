/** The money of a production below the factory's parts list: the assembly cost, the extra works and the sums, per motor and for the whole order.
 *  The amounts, their rights and the save are BomTable's; our margin and selling price are never here. */
import React from 'react';
import { Box, Button, IconButton, MenuItem, Paper, TextField, Typography } from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import AddIcon from '@mui/icons-material/Add';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { currencyOptions, DEFAULT_CURRENCY, formatMoney } from '../helpers';
import type { ExtraCost } from '../types';

export interface AssemblyEntry {
  amount: string; currency: string; note: string; busy: boolean; canEdit: boolean;
  set: (v: { amount?: string; currency?: string; note?: string }) => void; save: () => void;
}
interface Props {
  orderQuantity: number; canPrice: boolean; lang: 'en' | 'zh'; assembly: AssemblyEntry | null; assemblySums: [React.ReactNode, React.ReactNode];
  extras: ExtraCost[]; onExtra: (id: string, patch: Partial<ExtraCost>) => void; onExtraName: (id: string, name: string) => void; onRemove: (id: string) => void;
  onAdd: () => void; presets: Array<{ label: string; add: () => void }>;
  sums: Array<{ id: string; label: string; perMotor: React.ReactNode; order: React.ReactNode; strong?: boolean; tip?: string; testId?: string }>;
}

const FactoryCosts: React.FC<Props> = ({ orderQuantity, canPrice, lang, assembly, assemblySums, extras, onExtra, onExtraName, onRemove, onAdd, presets, sums }) => {
  const { t } = useTranslation('production');
  const row = { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(92px, 130px) minmax(100px, 150px)', gap: 1, alignItems: 'center', px: 1.25, py: 0.6, borderBottom: '1px solid var(--line-soft)', fontSize: 12.5 } as const;
  const right = { textAlign: 'right' } as const;
  return (
    <Paper data-testid="factory-costs" sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, maxWidth: 760 }}>
      <Box sx={{ ...row, bgcolor: 'var(--panel)', fontWeight: 600 }}><span>{t('costs.summaryTitle')}</span><Box sx={right}>{t('costs.perMotor')}</Box><Box sx={right}>{t('costs.orderTotals', { count: orderQuantity })}</Box></Box>
      {assembly && (
        <Box sx={row} data-testid="assembly-cost-row">
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
            <span>{t('costs.assemblyCost')}</span><HelpTip title={assembly.canEdit || !assembly.note ? t('costs.assemblyCostTip') : assembly.note} />
            {assembly.canEdit && (
              <>
                <TextField size="small" type="number" value={assembly.amount} disabled={assembly.busy} onChange={(e) => assembly.set({ amount: e.target.value })} onBlur={assembly.save}
                  onKeyDown={(e) => { if (e.key === 'Enter') assembly.save(); }} inputProps={{ min: 0, step: 'any', 'aria-label': t('costs.assemblyCost'), 'data-testid': 'assembly-amount' }} sx={{ width: 96 }} />
                <TextField select size="small" value={assembly.currency} disabled={assembly.busy} onChange={(e) => assembly.set({ currency: e.target.value })} onBlur={assembly.save} sx={{ width: 82 }}>
                  {currencyOptions(assembly.currency).map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}</TextField>
                <TextField size="small" value={assembly.note} disabled={assembly.busy} placeholder={t('costs.assemblyNote')} onChange={(e) => assembly.set({ note: e.target.value })} onBlur={assembly.save}
                  inputProps={{ maxLength: 300, 'aria-label': t('costs.assemblyNote') }} sx={{ flex: 1, minWidth: 120 }} />
              </>
            )}
          </Box>
          <Box sx={right}>{assemblySums[0]}</Box><Box sx={right}>{assemblySums[1]}</Box>
        </Box>
      )}
      {extras.map((x) => {
        const cur = x.currency || DEFAULT_CURRENCY;
        const name = lang === 'zh' ? (x.name.zh || x.name.en) : (x.name.en || x.name.zh);
        return (
          <Box key={x.id} sx={row} data-testid="factory-extra">
            {canPrice ? (
              <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap', alignItems: 'center' }}>
                <TextField size="small" value={name} onChange={(e) => onExtraName(x.id, e.target.value)} inputProps={{ 'aria-label': t('costs.extraName') }} sx={{ flex: 1, minWidth: 110 }} />
                <TextField size="small" type="number" value={x.amount} onChange={(e) => onExtra(x.id, { amount: Math.max(0, Number(e.target.value) || 0) })} inputProps={{ 'aria-label': t('costs.amount'), min: 0, step: 'any' }} sx={{ width: 96 }} />
                <TextField select size="small" value={cur} onChange={(e) => onExtra(x.id, { currency: e.target.value })} sx={{ width: 82 }}>{currencyOptions(cur).map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}</TextField>
                <TextField size="small" value={x.note || ''} placeholder={t('bom.note')} onChange={(e) => onExtra(x.id, { note: e.target.value })} inputProps={{ 'aria-label': t('bom.note') }} sx={{ flex: 1, minWidth: 100 }} />
                <IconButton size="small" aria-label={t('remove')} title={t('remove')} sx={{ color: '#dc2626' }} onClick={() => onRemove(x.id)}><DeleteOutlineIcon fontSize="small" /></IconButton>
              </Box>
            ) : <span>{name}{x.note ? ` · ${x.note}` : ''}</span>}
            <Box sx={right}>{formatMoney(x.amount, cur)}</Box><Box sx={right}>{formatMoney((x.amount || 0) * orderQuantity, cur)}</Box>
          </Box>
        );
      })}
      {canPrice && (
        <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap', px: 1.25, py: 0.75, borderBottom: '1px solid var(--line-soft)' }}>
          <Button size="small" startIcon={<AddIcon fontSize="small" />} sx={{ textTransform: 'none' }} onClick={onAdd}>{t('costs.addExtra')}</Button>
          {presets.map((p) => <Button key={p.label} size="small" variant="outlined" sx={{ textTransform: 'none', fontSize: 11.5, py: 0.1 }} onClick={p.add}>+ {p.label}</Button>)}
        </Box>
      )}
      {sums.map((s) => (
        <Box key={s.id} sx={{ ...row, fontWeight: s.strong ? 700 : 500, '&:last-of-type': { borderBottom: 0 } }} data-testid={s.testId}>
          <Typography component="span" sx={{ fontSize: 12.5, fontWeight: 'inherit' }}>{s.label}{s.tip && <HelpTip title={s.tip} />}</Typography>
          <Box sx={right}>{s.perMotor}</Box><Box sx={right}>{s.order}</Box>
        </Box>
      ))}
    </Paper>
  );
};

export default FactoryCosts;
