/**
 * "Add position" of a DRAFT order (owner 2026-11-30): the BOM parts of this order's list that are not in the order yet.  Category chips add all their missing parts at
 * once, a search narrows by name, ticked rows are added together; every row shows its category colour (and name), the quantity per motor and the total it would get.
 * Assemblies are not offered.  Nothing is saved here: the parts join the working copy of the order, the order's *Save changes* sends them.
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Alert, Box, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { categoryById } from './BomCategories';
import { categoryOf } from '../categoryPick';
import { addCategory, addParts, missingParts, totalOf, type Candidate, type EditState } from '../orderEdit';
import type { CategoriesData, OrderDetail, Part } from '../types';

export interface AddData { bom: Candidate[]; parts: Record<string, Part>; cats: CategoriesData }

const OrderAddPicker: React.FC<{ open: boolean; onClose: () => void; data: AddData | null; error: string; order: OrderDetail; edit: EditState;
  setEdit: (s: EditState) => void; lang: 'en' | 'zh' }> = ({ open, onClose, data, error: err, order, edit, setEdit, lang }) => {
  const { t } = useTranslation('production');
  const [q, setQ] = useState('');
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const tooling = !!order.list;
  const bom = data?.bom ?? null, parts = data?.parts ?? {}, cats = data?.cats ?? null;
  useEffect(() => { if (open) { setTicked(new Set()); setQ(''); } }, [open]);
  const missing = useMemo(() => (bom ? missingParts(bom, cats, order, edit) : []), [bom, cats, order, edit]);
  const nameOf = (id: string) => { const n = parts[id]?.name; return (n && (n[lang] || n.en || n.zh)) || id; };
  const shown = missing.filter((c) => {
    const needle = q.trim().toLowerCase();
    return !needle || nameOf(c.part_id).toLowerCase().includes(needle) || (parts[c.part_id]?.name?.en ?? '').toLowerCase().includes(needle) || (parts[c.part_id]?.name?.zh ?? '').toLowerCase().includes(needle) || c.part_id.toLowerCase().includes(needle);
  });
  const motors = Number(edit.motors) > 0 ? Number(edit.motors) : order.motors;
  const catLabel = (id: string) => { const c = categoryById(cats, id); return c ? (lang === 'zh' ? c.zh : c.en) : id; };
  const counts = new Map<string, number>();
  for (const c of missing) counts.set(categoryOf(cats, c.part_id).id, (counts.get(categoryOf(cats, c.part_id).id) ?? 0) + 1);
  const addTicked = () => { setEdit(addParts(edit, shown.filter((c) => ticked.has(c.part_id)).map((c) => c.part_id))); setTicked(new Set()); };
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="md" data-testid="order-add-picker">
      <DialogTitle>{t('orders.add.title', { number: order.number })}</DialogTitle>
      <DialogContent>
        {err && <Alert severity="error" sx={{ mb: 1 }}>{err}</Alert>}
        {bom && missing.length === 0 && <Typography sx={{ fontSize: 13, color: 'var(--text-3)' }} data-testid="order-add-none">{t('orders.add.none')}</Typography>}
        {bom && missing.length > 0 && (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
            <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
              {(cats?.categories ?? []).filter((c) => (counts.get(c.id) ?? 0) > 0).map((c) => (
                <Chip key={c.id} size="small" clickable data-testid={`order-add-chip-${c.id}`} onClick={() => setEdit(addCategory(edit, cats, missing, c.id))}
                  icon={<span aria-hidden="true" style={{ width: 9, height: 9, borderRadius: 2, background: c.colour, display: 'inline-block', marginLeft: 8 }} />}
                  label={t('orders.add.chip', { category: lang === 'zh' ? c.zh : c.en, count: counts.get(c.id) ?? 0 })} sx={{ height: 24, fontSize: 11.5 }} />
              ))}
            </Box>
            <TextField size="small" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t('orders.add.search')} inputProps={{ 'aria-label': t('orders.add.search'), 'data-testid': 'order-add-search' }} />
            <Box sx={{ maxHeight: 360, overflow: 'auto' }} data-testid="order-add-rows">
              {shown.map((c) => {
                const cat = categoryById(cats, categoryOf(cats, c.part_id).id);
                return (
                  <Box key={c.part_id} data-testid="order-add-row" sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.25, borderBottom: '1px solid var(--line-soft)', fontSize: 12.5 }}>
                    <Checkbox size="small" checked={ticked.has(c.part_id)} inputProps={{ 'aria-label': nameOf(c.part_id) }}
                      onChange={(e) => { const n = new Set(ticked); if (e.target.checked) n.add(c.part_id); else n.delete(c.part_id); setTicked(n); }} />
                    <span aria-hidden="true" style={{ width: 9, height: 9, borderRadius: 2, background: cat?.colour ?? 'var(--line)', display: 'inline-block' }} />
                    <Box sx={{ width: 130, color: 'var(--text-3)' }}>{catLabel(categoryOf(cats, c.part_id).id)}</Box>
                    <Box sx={{ flex: 1 }}>{nameOf(c.part_id)}</Box>
                    <Box sx={{ width: 110 }}>{c.per_order ? t('bom.perOrder') : t('orders.add.perMotor', { n: c.qty_per_motor })}</Box>
                    <Box sx={{ width: 110, fontWeight: 600 }}>{t('orders.add.total', { n: totalOf(c, motors, 0, tooling) })}</Box>
                    <Button size="small" sx={{ textTransform: 'none' }} data-testid="order-add-one" onClick={() => setEdit(addParts(edit, [c.part_id]))}>{t('orders.add.one')}</Button>
                  </Box>
                );
              })}
              {shown.length === 0 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)', py: 1 }}>{t('orders.add.nothingFound')}</Typography>}
            </Box>
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <Button disabled={ticked.size === 0} data-testid="order-add-selected" onClick={addTicked} sx={{ textTransform: 'none' }}>{t('orders.add.selected', { count: ticked.size })}</Button>
        <Button variant="contained" onClick={onClose} sx={{ textTransform: 'none' }}>{t('orders.add.done')}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default OrderAddPicker;
