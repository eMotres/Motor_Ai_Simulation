/**
 * BOM categories, coating and the Order mode (owner 2026-11-30).  Everything here is for the production's editors; the server refuses the routes to
 * anybody else.  A category is shown with a colour marker AND its label (colour is never the only cue); a part without a chosen category shows the
 * server's PROPOSAL, marked as one, and nothing is written until an editor chooses it.
 */
import React from 'react';
import { Box, Button, Chip, MenuItem, Select, TextField, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import type { CategoriesData, Part, PartCategory, ProdCtx } from '../types';

export const OTHER = 'other';
export const categoryOf = (data: CategoriesData | null, partId: string): { id: string; info: CategoriesData['parts'][string] | undefined } => {
  const info = data?.parts[partId];
  return { id: info?.effective ?? OTHER, info };
};
export const categoryById = (data: CategoriesData | null, id: string): PartCategory | undefined => data?.categories.find((c) => c.id === id);
const labelOf = (c: PartCategory | undefined, lang: 'en' | 'zh'): string => (c ? (lang === 'zh' ? c.zh : c.en) : '');

/** The parts of one category (for "select by category"), among the rows shown. */
export const partsInCategory = (data: CategoriesData | null, partIds: readonly string[], id: string): string[] =>
  partIds.filter((pid) => categoryOf(data, pid).id === id && !data?.parts[pid]?.assembly);

/** The legend: one chip per category (colour dot + label + count); a click filters the table to it, a second click clears the filter. */
export const CategoryBar: React.FC<{ ctx: ProdCtx; data: CategoriesData; partIds: string[]; names: Record<string, string>; filter: string | null; onFilter: (id: string | null) => void;
  orderOn: boolean; onOrder: (on: boolean) => void; onPickCategory: (id: string) => void; onChanged: () => void; lang: 'en' | 'zh' }> =
  ({ ctx, data, partIds, names, filter, onFilter, orderOn, onOrder, onPickCategory, onChanged, lang }) => {
    const { t } = useTranslation('production');
    const counts = new Map<string, number>();
    for (const pid of partIds) counts.set(categoryOf(data, pid).id, (counts.get(categoryOf(data, pid).id) ?? 0) + 1);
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
          <Chip key={c.id} size="small" clickable data-testid={`category-chip-${c.id}`} variant={filter === c.id ? 'filled' : 'outlined'} onClick={() => onFilter(filter === c.id ? null : c.id)}
            icon={<span aria-hidden="true" style={{ width: 9, height: 9, borderRadius: 2, background: c.colour, display: 'inline-block', marginLeft: 8 }} />}
            label={`${labelOf(c, lang)} · ${counts.get(c.id) ?? 0}`} sx={{ height: 22, fontSize: 11.5 }} />
        ))}
        {proposals.length > 0 && (
          <Tooltip title={t('categories.acceptTip')}>
            <Button size="small" sx={{ textTransform: 'none', fontSize: 11.5 }} data-testid="category-accept" onClick={() => void accept()}>{t('categories.accept', { count: proposals.length })}</Button>
          </Tooltip>
        )}
        <Box sx={{ flex: 1 }} />
        <Button size="small" variant={orderOn ? 'contained' : 'outlined'} sx={{ textTransform: 'none', fontSize: 12 }} data-testid="order-mode" onClick={() => onOrder(!orderOn)}>{t('order.mode')}</Button>
        {orderOn && <TextField select size="small" value="" label={t('order.selectCategory')} sx={{ minWidth: 190, '& .MuiInputBase-input': { fontSize: 12 } }} data-testid="order-by-category"
          SelectProps={{ displayEmpty: true }} InputLabelProps={{ shrink: true }} onChange={(e) => e.target.value && onPickCategory(String(e.target.value))}>
          <MenuItem value="">—</MenuItem>
          {data.categories.filter((c) => (counts.get(c.id) ?? 0) > 0).map((c) => <MenuItem key={c.id} value={c.id}>{labelOf(c, lang)} ({counts.get(c.id)})</MenuItem>)}
        </TextField>}
        <HelpTip title={t('categories.tip')} />
      </Box>
    );
  };

/** The category of one row: marker + label; an editor can change it (the proposal is shown as such and is only a suggestion). */
export const CategoryCell: React.FC<{ ctx: ProdCtx; part: Part; data: CategoriesData; lang: 'en' | 'zh'; onChanged: () => void; onError: (e: string) => void }> = ({ ctx, part, data, lang, onChanged, onError }) => {
  const { t } = useTranslation('production');
  const { id, info } = categoryOf(data, part.id);
  const cat = categoryById(data, id);
  const proposal = !!info && !info.category;
  const set = (value: string) => void productionApi.updatePart(ctx.die, ctx.config, part.id, { category: value || null }).then(onChanged).catch((e) => onError(String(e)));
  return (
    <Box onClick={(e) => e.stopPropagation()} sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }} data-testid="category-cell">
      <span aria-hidden="true" style={{ width: 9, height: 9, borderRadius: 2, background: cat?.colour ?? '#9ca3af', flex: '0 0 auto' }} />
      <Select size="small" variant="standard" value={info?.category ?? ''} displayEmpty disableUnderline inputProps={{ 'aria-label': t('categories.label') }}
        renderValue={() => (<span style={{ fontStyle: proposal ? 'italic' : 'normal' }} title={proposal && info?.reason ? `${t('categories.proposal')}: ${info.reason}` : undefined}>
          {labelOf(cat, lang)}{proposal && info?.reason ? ` (${t('categories.proposal')})` : ''}</span>)}
        sx={{ fontSize: 11.5, '& .MuiSelect-select': { py: 0 } }} onChange={(e) => set(String(e.target.value))}>
        <MenuItem value="">{t('categories.auto', { label: labelOf(categoryById(data, info?.proposed ?? OTHER), lang) })}</MenuItem>
        {data.categories.map((c) => <MenuItem key={c.id} value={c.id}>{labelOf(c, lang)}</MenuItem>)}
      </Select>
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
        <TextField size="small" variant="standard" value={draft} placeholder={proposed ? `${proposed[lang]} (${t('categories.proposal')})` : ''} inputProps={{ 'aria-label': t('categories.coating') }}
          onChange={(e) => setDraft(e.target.value)} sx={{ '& input': { fontSize: 12, fontStyle: draft ? 'normal' : 'italic' } }}
          onBlur={() => { if (draft.trim() !== own) save(draft.trim() ? { ...coating, [lang]: draft.trim() } : null); }} />
        {!own && proposed && (
          <Button size="small" sx={{ textTransform: 'none', fontSize: 10.5, py: 0, minHeight: 0 }} data-testid="coating-use" onClick={() => save(proposed)}>{t('categories.useCoating')}</Button>
        )}
      </Box>
    );
  };
