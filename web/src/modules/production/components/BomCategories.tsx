/**
 * BOM categories, coating and the Order mode (owner 2026-11-30).  Everything here is for the production's editors; the server refuses the routes to
 * anybody else.  A category is shown with a colour marker AND its label (colour is never the only cue); a part without a chosen category shows the
 * server's PROPOSAL, marked as one, and nothing is written until an editor chooses it.
 */
import React from 'react';
import { Box, Button, Chip, MenuItem, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import type { CategoriesData, Part, PartCategory, ProdCtx } from '../types';

export { OTHER, categoryOf, partsInCategory, toggleCategory } from '../categoryPick';
import { OTHER, categoryOf, partsInCategory } from '../categoryPick';
export const categoryById = (data: CategoriesData | null, id: string): PartCategory | undefined => data?.categories.find((c) => c.id === id);
const labelOf = (c: PartCategory | undefined, lang: 'en' | 'zh'): string => (c ? (lang === 'zh' ? c.zh : c.en) : '');

/** The legend: one chip per category (colour dot + name + count).  A click TICKS the rows of that category (the full list stays; a second click
 *  unticks them; several categories add up); the ticked rows are what the Order uses. */
export const CategoryBar: React.FC<{ ctx: ProdCtx; data: CategoriesData; partIds: string[]; names: Record<string, string>; picked: ReadonlySet<string>; onToggleCategory: (id: string) => void;
  orderOn: boolean; onOrder: () => void; onClose: () => void; onChanged: () => void; lang: 'en' | 'zh' }> =
  ({ ctx, data, partIds, names, picked, onToggleCategory, orderOn, onOrder, onClose, onChanged, lang }) => {
    const { t } = useTranslation('production');
    const counts = new Map<string, number>();
    for (const pid of partIds) counts.set(categoryOf(data, pid).id, (counts.get(categoryOf(data, pid).id) ?? 0) + 1);
    const allPicked = (id: string) => { const ids = partsInCategory(data, partIds, id); return ids.length > 0 && ids.every((p) => picked.has(p)); };
    const proposals = partIds.filter((pid) => { const i = data.parts[pid]; return i && !i.assembly && !i.category && i.proposed !== OTHER; });
    const accept = async () => {
      // it writes many parts at once: the list of what will be written is shown and asked ONCE
      const label = (id: string) => labelOf(categoryById(data, id), lang);
      const list = proposals.map((pid) => `${names[pid] ?? pid} → ${label(data.parts[pid].proposed)}`).join('\n');
      if (typeof window !== 'undefined' && !window.confirm(`${t('categories.confirm', { count: proposals.length })}\n\n${list}`)) return;
      for (const pid of proposals) await productionApi.updatePart(ctx.die, ctx.config, pid, { category: data.parts[pid].proposed });
      onChanged();
    };
    return (
      <Box data-testid="category-bar" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
        {data.categories.map((c) => (
          <Chip key={c.id} size="small" clickable data-testid={`category-chip-${c.id}`} variant={allPicked(c.id) ? 'filled' : 'outlined'} onClick={() => onToggleCategory(c.id)}
            icon={<span aria-hidden="true" style={{ width: 9, height: 9, borderRadius: 2, background: c.colour, display: 'inline-block', marginLeft: 8 }} />}
            label={`${labelOf(c, lang)} · ${counts.get(c.id) ?? 0}`} sx={{ height: 22, fontSize: 11.5 }} />
        ))}
        {proposals.length > 0 && (
          <Tooltip title={t('categories.acceptTip')}>
            <Button size="small" sx={{ textTransform: 'none', fontSize: 11.5 }} data-testid="category-accept" onClick={() => void accept()}>{t('categories.accept', { count: proposals.length })}</Button>
          </Tooltip>
        )}
        <Box sx={{ flex: 1 }} />
        {/* never a button whose effect is to discard the selection: "Order" opens the mode or goes ON with the ticked parts; leaving it is the quiet "Close" */}
        <Button size="small" variant={orderOn ? 'contained' : 'outlined'} sx={{ textTransform: 'none', fontSize: 12 }} data-testid="order-mode" onClick={onOrder}>{t('order.mode')}</Button>
        {orderOn && <Button size="small" sx={{ textTransform: 'none', fontSize: 12, color: 'var(--text-3)' }} data-testid="order-close" onClick={onClose}>{t('order.close')}</Button>}
        <HelpTip title={t('categories.tip')} />
      </Box>
    );
  };

/** The category of one part, in the part card (editors): the stored category is a select; a part with none shows the PROPOSAL, named as one, with
 *  "Use proposal".  A stored category is never labelled as a proposal. */
export const CategoryField: React.FC<{ ctx: ProdCtx; part: Part; data: CategoriesData; lang: 'en' | 'zh'; onChanged: () => void; onError: (e: string) => void }> = ({ ctx, part, data, lang, onChanged, onError }) => {
  const { t } = useTranslation('production');
  const info = data.parts[part.id];
  if (!info) return null;
  const stored = info.category;
  const set = (value: string | null) => void productionApi.updatePart(ctx.die, ctx.config, part.id, { category: value }).then(onChanged).catch((e) => onError(String(e)));
  const proposed = categoryById(data, info.proposed);
  return (
    <Box data-testid="category-field" sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', my: 0.75 }}>
      <TextField select size="small" label={t('categories.label')} value={stored ?? ''} sx={{ minWidth: 220 }} InputLabelProps={{ shrink: true }}
        SelectProps={{ displayEmpty: true }} disabled={info.assembly} onChange={(e) => set(String(e.target.value) || null)}>
        <MenuItem value="">—</MenuItem>
        {data.categories.map((c) => <MenuItem key={c.id} value={c.id}>{labelOf(c, lang)}</MenuItem>)}
      </TextField>
      {!info.assembly && ['copper_plate', 'fr4_insulation'].includes(info.effective) && (
        <TextField size="small" label={t('categories.thickness')} defaultValue={part.thickness_mm ?? ''} key={`${part.id}:${part.thickness_mm ?? ''}`} sx={{ width: 130 }} InputLabelProps={{ shrink: true }}
          inputProps={{ 'data-testid': 'part-thickness', inputMode: 'decimal' }}
          onBlur={(e) => { const v = e.target.value.trim().replace(',', '.'); if (v !== String(part.thickness_mm ?? '')) void productionApi.updatePart(ctx.die, ctx.config, part.id, { thickness_mm: v === '' ? null : Number(v) }).then(onChanged).catch((er) => onError(String(er))); }} />
      )}
      {!stored && !info.assembly && info.reason && proposed && (
        <>
          <Typography sx={{ fontSize: 12, fontStyle: 'italic', color: 'var(--text-3)' }} title={info.reason}>{t('categories.proposal')}: {labelOf(proposed, lang)}</Typography>
          <Button size="small" sx={{ textTransform: 'none', fontSize: 11.5 }} data-testid="category-use" onClick={() => set(info.proposed)}>{t('categories.useProposal')}</Button>
        </>
      )}
    </Box>
  );
};

/** The coating of one row: its own text (the language of the page); empty shows the proposal of the category, which one click makes the real value. */
export const CoatingCell: React.FC<{ ctx: ProdCtx; part: Part; data: CategoriesData | null; lang: 'en' | 'zh'; canEdit: boolean; onChanged: () => void; onError: (e: string) => void }> =
  ({ ctx, part, data, lang, canEdit, onChanged, onError }) => {
    const { t } = useTranslation('production');
    const coating = (part.coating && typeof part.coating === 'object' ? part.coating : { en: String(part.coating ?? ''), zh: '' }) as { en: string; zh: string };
    const own = coating[lang] || coating[lang === 'zh' ? 'en' : 'zh'] || '';
    const proposed = data?.parts[part.id]?.coating_proposed ?? null;
    const [draft, setDraft] = React.useState(own);
    React.useEffect(() => setDraft(own), [own]);
    const save = (value: { en: string; zh: string } | null) => void productionApi.updatePart(ctx.die, ctx.config, part.id, { coating: value ?? '' }).then(onChanged).catch((e) => onError(String(e)));
    if (!canEdit) return <span>{own || '—'}</span>;
    return (
      <Box onClick={(e) => e.stopPropagation()} sx={{ minWidth: 130 }} data-testid="coating-cell">
        <TextField size="small" value={draft} placeholder={proposed ? `${proposed[lang]} (${t('categories.proposal')})` : ''} inputProps={{ 'aria-label': t('categories.coating') }}
          onChange={(e) => setDraft(e.target.value)} sx={{ '& input': { fontStyle: draft ? 'normal' : 'italic' } }}
          onBlur={() => { if (draft.trim() !== own) save(draft.trim() ? { ...coating, [lang]: draft.trim() } : null); }} />
        {!own && proposed && (
          <Button size="small" sx={{ textTransform: 'none', fontSize: 10.5, py: 0, minHeight: 0 }} data-testid="coating-use" onClick={() => save(proposed)}>{t('categories.useCoating')}</Button>
        )}
      </Box>
    );
  };
