/**
 * BOM table with cost breakdown, pricing, and integrated part details.
 * Requirement F: The BOM tab is the single place for parts.
 * Clicking any BOM row opens a detail panel BESIDE the BOM table (below it in a narrow window) with full part information,
 * drawing previews + downloads, optional STEP, linked docs, discussions, and editor controls.
 * Deep link ?part=<id> is supported and preserved.
 */
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  InputAdornment,
  MenuItem,
  Paper,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import AddIcon from '@mui/icons-material/Add';
import AccountTreeIcon from '@mui/icons-material/AccountTree';
import ViewInArIcon from '@mui/icons-material/ViewInAr';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import PartName from './PartName';
import BomExcel from './BomExcel';
import BomInvoice from './BomInvoice';
import BomOrder from './BomOrder';
import { afterCreate, answerClear, panelOpen, pressClear, readSelection, selectionKey, withPicked, writeSelection, type OrderSelection } from '../orderMode';
import { CategoryBar, CoatingCell, categoryById, categoryOf, toggleCategory } from './BomCategories';
import { useContentLang } from './BilingualText';
import { ExtraDetailPanel, PartDetailPanel } from './PartCard';
import { AssemblyGraph } from './AssemblyGraph';
import FactoryParts from './FactoryParts';
import FactoryCosts from './FactoryCosts';
import { downloadBomXlsx, productionApi } from '../api';
import { applyRescaled, withoutHeld } from '../costRescale';
import OrderPriceLink from './OrderPriceLink';
import { eurBeside, eurText, rateText } from '../eurView';
import { useEurRates } from '../useEurRates';
import {
  buildAssemblyTree,
  calcCostSummary,
  canEditCosts,
  canEditPrices,
  canViewPrice,
  canViewCosts,
  currencyOptions,
  DEFAULT_CURRENCY,
  emptyBilingual,
  formatCurrencyAmounts,
  formatMoney,
  formatReceiptTime,
  formatShortDate,
  isServiceCategory,
  isServicePart,
  kindLabelKey,
  getStatusColor,
  bomRowNumbers,
  groupBomRows,
  orderTotal,
  partFamilies,
  scrollTargetTop,
  withPerOrder,
  withQty,
} from '../helpers';
import { shopOrderText } from '../shopOrders';
import type {
  Bilingual,
  BomRow,
  CategoriesData,
  CostRow,
  CostsData,
  CurrencyTotals,
  DocumentRec,
  ExtraCost,
  AssemblyCost,
  Part,
  ProcurementData,
  ProcurementLine,
  ProdCtx,
  Thread,
} from '../types';
import { NARROW } from '../../../lib/narrowLayout';
import { useViewportWidth } from '../../../components/common/useNarrow';
import { bomBeside } from '../bomBeside';

const PRESET_EXTRAS: Array<{ en: string; zh: string; defaultAmount: number }> = [
  { en: 'Packaging', zh: '包装', defaultAmount: 15 },
  { en: 'Shipping', zh: '运输', defaultAmount: 20 },
  { en: 'Labour', zh: '装配人工', defaultAmount: 30 },
  { en: 'Facility', zh: '厂房分摊', defaultAmount: 10 },
  { en: 'Scrap', zh: '工序损耗', defaultAmount: 10 },
  { en: 'Management', zh: '管理费', defaultAmount: 15 },
  { en: 'VAT', zh: '增值税', defaultAmount: 25 },
];

export const AddPart: React.FC<{ die: string; config: string; onDone: () => void; list?: 'tooling' }> = ({ die, config, onDone, list }) => {
  const { t } = useTranslation('production');
  const [open, setOpen] = useState(false);
  const [nameEn, setNameEn] = useState('');
  const [nameZh, setNameZh] = useState('');
  const [kind, setKind] = useState<Part['kind'] | 'tooling_setup'>('made');
  const [err, setErr] = useState<string | null>(null);
  if (!open) return <Button size="small" sx={{ textTransform: 'none', alignSelf: 'flex-start' }} onClick={() => setOpen(true)}>{t('parts.add')}</Button>;
  return (
    <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start', flexWrap: 'wrap', mb: 1.5 }}>
      <TextField size="small" label={`${t('parts.name')} (EN)`} value={nameEn} onChange={(e) => setNameEn(e.target.value)}
        sx={{ minWidth: 200, flex: 1 }} placeholder="e.g. Stator core" />
      <TextField size="small" label={`${t('parts.name')} (中文)`} value={nameZh} onChange={(e) => setNameZh(e.target.value)}
        sx={{ minWidth: 160, flex: 1 }} placeholder="例：定子铁芯" />
      <TextField select size="small" value={kind} onChange={(e) => setKind(e.target.value as Part['kind'])} sx={{ width: 140 }}>
        {(['made', 'purchased', 'consumable'] as const).map((k) => <MenuItem key={k} value={k}>{t(`parts.kindValue.${k}`)}</MenuItem>)}
        {list !== 'tooling' && <MenuItem value="tooling_setup">{t('bom.group.tooling_setup')}</MenuItem>}
      </TextField>
      <Button size="small" variant="contained" disabled={!nameEn.trim()} sx={{ textTransform: 'none' }}
        onClick={async () => {
          try {
            await productionApi.createPart(die, config, {
              name: {
                en: nameEn.trim(),
                zh: nameZh.trim(),
                src_lang: 'en',
                status: { en: 'confirmed', zh: nameZh.trim() ? 'confirmed' : 'pending' },
              },
              description: emptyBilingual('en'),
              ...(kind === 'tooling_setup' ? { kind: 'purchased' as const, category: kind } : { kind }),
              qty_per_motor: 1,
              material: '',
              spec: '',
              material_i18n: { zh: '', en: '' },
              spec_i18n: { zh: '', en: '' },
            }, list);
            setOpen(false); setNameEn(''); setNameZh(''); onDone();
          } catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); }
        }}>{t('add')}</Button>
      <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setOpen(false)}>{t('cancel')}</Button>
      {err && <Typography sx={{ fontSize: 11, color: '#f87171' }}>{err}</Typography>}
    </Box>
  );
};

interface BomTableProps {
  rows: BomRow[];
  parts: Part[];
  orderQuantity: number;
  ctx: ProdCtx;
  shareCostsWithOem?: boolean;
  documents?: DocumentRec[];
  threads?: Thread[];
  onPartChanged?: () => void;
  /** "Show in 3D": the page opens the 3D tab on this part (the motor BOM only) */
  onShowIn3D?: (partId: string) => void;
  /** after "Make order": open that order in the Orders tab */
  onOpenOrder?: (orderId: string) => void;
  /** 'table' = the BOM tab; 'graph' = the Assembly tab (graph + the same detail panel), owner 2026-10-17 */
  view?: 'table' | 'graph';
}

const BomTable: React.FC<BomTableProps> = ({
  rows,
  parts,
  orderQuantity,
  ctx,
  shareCostsWithOem = false,
  documents = [],
  threads = [],
  view = 'table',
  onPartChanged,
  onShowIn3D,
  onOpenOrder,
}) => {
  const { t } = useTranslation('production');
  const ui = useContentLang();
  const byId = useMemo(() => new Map(parts.map((p) => [p.id, p])), [parts]);

  // the tooling / fixtures list (owner 2026-10-19): same table, quantities are totals, the price is per piece and the line costs price x quantity
  const tooling = ctx.list === 'tooling';
  // the factory's own list (FactoryParts): files in the row, the open part beside it; every other reader keeps the table below
  const factory = view === 'table' && ctx.role === 'oem';
  const hasCostAccess = (ctx.costView ? ctx.costView !== 'none' : canViewCosts(ctx.role, shareCostsWithOem, ctx.canOrder)) || rows.some((r) => r.unit_price !== undefined);   // the server's money view first: an engineer without the right still READS the purchase side
  const canEdit = ctx.canEdit && canEditCosts(ctx.role) && ctx.canOrder;          // costs, categories, ordering: the orders and prices right
  const canPrice = canEditPrices(ctx.role, ctx.canEdit, ctx.canOrder);   // the cost cells and their save: also the factory's named member with the orders and prices right (the server checks only that right)
  const canAssembly = ctx.canOrder && !tooling;             // the assembly cost: the right to change prices, so the factory's named member too (owner 2026-12-01)
  const canPick = ctx.canOrder && (ctx.canEdit || ctx.role === 'oem');           // ticking parts for an order: also the factory's named member (he edits nothing else here)
  // the margin and price rows: the factory sees the costs (when shared) but never our margin or selling price
  const eur = useEurRates(hasCostAccess);
  const showPrice = canViewPrice(ctx.role, ctx.costView);

  const [draftRows, setDraftRows] = useState<BomRow[]>(rows);
  const [costRows, setCostRows] = useState<CostRow[]>([]);
  const [extras, setExtras] = useState<ExtraCost[]>([]);
  // the ONE assembly cost per motor (owner 2026-12-01): its own entry, saved on its own (PUT /assembly-cost), motor list only
  const [asmAmount, setAsmAmount] = useState('');
  const [asmCurrency, setAsmCurrency] = useState(DEFAULT_CURRENCY);
  const [asmNote, setAsmNote] = useState('');
  const [asmSaved, setAsmSaved] = useState<AssemblyCost | null>(null);
  const [asmBusy, setAsmBusy] = useState(false);
  const [marginPct, setMarginPct] = useState<number>(0);
  const [initialCosts, setInitialCosts] = useState<CostsData | null>(null);

  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  // categories, the category filter and the Order mode (owner 2026-11-30): editors only, the server refuses the routes to anybody else
  const [cats, setCats] = useState<CategoriesData | null>(null);
  // The Order mode and its ticked rows are remembered for the session (modules/production/orderMode.ts): a sort, a part card or another production tab
  // does not lose them; a reload clears them.
  const selKey = selectionKey(ctx.die, ctx.config, ctx.list ?? 'motor');
  const [box, setBox] = useState<{ key: string; s: OrderSelection }>(() => ({ key: selKey, s: readSelection(selKey) }));
  const ord: OrderSelection = box.key === selKey ? box.s : readSelection(selKey);
  const update = (f: (s: OrderSelection) => OrderSelection) => setBox((b) => { const s = f(b.key === selKey ? b.s : readSelection(selKey)); writeSelection(selKey, s); return { key: selKey, s }; });
  const picked = ord.picked;
  const orderOpen = panelOpen(ord);                                                // the panel exists exactly while something is ticked
  const setPicked = (f: ReadonlySet<string> | ((s0: ReadonlySet<string>) => ReadonlySet<string>)) => update((o) => withPicked(o, typeof f === 'function' ? f(o.picked) : f));
  const [confirmClear, setConfirmClear] = useState<number | null>(null);          // "Clear the selection of N parts?"
  const pressClearButton = () => { const r = pressClear(ord); if (r.confirm !== null) setConfirmClear(r.confirm); else update(() => r.state); };
  const loadCats = useCallback(() => { if (canPickRef.current) void productionApi.categories(ctx.die, ctx.config).then(setCats).catch(() => setCats(null)); }, [ctx.die, ctx.config]);
  const canEditRef = useRef(false);
  const canPickRef = useRef(false);
  canEditRef.current = ctx.canEdit && canEditCosts(ctx.role) && ctx.canOrder;
  canPickRef.current = canPick;
  useEffect(() => { loadCats(); }, [loadCats, parts]);
  const catLang: 'en' | 'zh' = ui === 'zh' ? 'zh' : 'en';
  // grouped by the stored category of the part (a part without one reads as "other"); with no category chosen anywhere the list stays flat
  const bomGroups = useMemo(() => groupBomRows(draftRows, (id) => byId.get(id)?.category), [draftRows, byId]);
  const showGroups = bomGroups.some((g) => g.id !== 'other');
  // tooling and set-up (owner 2026-12-22): lines of the order that are no components; they stand in their own block with the works.  The tooling list has no such split
  const serviceIds = useMemo(() => new Set(tooling ? [] : parts.filter(isServicePart).map((p) => p.id)), [parts, tooling]);
  const componentGroups = tooling ? bomGroups : bomGroups.filter((g) => !isServiceCategory(g.id));
  const serviceGroups = tooling ? [] : bomGroups.filter((g) => isServiceCategory(g.id));
  const rowNumbers = useMemo(() => bomRowNumbers(draftRows, serviceIds), [draftRows, serviceIds]);
  const serviceCount = serviceGroups.reduce((n, g) => n + g.items.length, 0);
  const showAssembly = !tooling && hasCostAccess && (canAssembly || !!asmSaved);
  const catLabel = (id: string) => { const c = categoryById(cats, id); return c ? (catLang === 'zh' ? c.zh : c.en) : ''; };
  // the row's tint in the category colour: a light mix that keeps the text contrast in both themes (the left bar and the legend carry the name)
  const catTint = (partId: string) => { const c = cats ? categoryById(cats, categoryOf(cats, partId).id) : undefined; return c && c.id !== 'other' ? `color-mix(in srgb, ${c.colour} 9%, transparent)` : undefined; };

  // Selected part or extra for the detail panel + deep linking
  const [selectedPartId, setSelectedPartId] = useState<string | null>(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      return params.get('part');
    } catch {
      return null;
    }
  });
  const [selectedExtraId, setSelectedExtraId] = useState<string | null>(null);

  // The opened part stands to the RIGHT of the list (owner 2026-12-29); the list then keeps its main columns only.  In a narrow window it stays below.
  const layout = bomBeside(useViewportWidth(), view === 'table' && !factory);
  const tableRef = useRef<HTMLDivElement | null>(null);
  const rowAt = useRef<{ id: string; top: number } | null>(null);                              // where the clicked row stood: it stays there when the list changes its width
  // Below the table (a narrow window): the card is brought to the top of the visible area under
  // the sticky bar once it has mounted - also when the selection moves from one part to another; closing it (the X) brings the row it came from back into view.
  const cardRef = useRef<HTMLDivElement | null>(null);
  const shownCard = useRef<string | null>(null);
  const scrollInto = (el: Element | null, offset: number) => {
    if (!el) return;
    let box: HTMLElement | null = (el as HTMLElement).parentElement;
    while (box && !/(auto|scroll)/.test(getComputedStyle(box).overflowY)) box = box.parentElement;
    const top = (el as HTMLElement).getBoundingClientRect().top;
    if (box) box.scrollTo({ top: scrollTargetTop(top, box.getBoundingClientRect().top, box.scrollTop, offset) });
    else window.scrollTo({ top: Math.max(0, top + window.scrollY - offset) });
  };
  const cardPartId = selectedPartId && byId.has(selectedPartId) ? selectedPartId : null;
  useEffect(() => {
    const was = shownCard.current;
    shownCard.current = cardPartId;
    if (factory || layout.beside) return undefined;                                         // the card stands beside the list: nothing to scroll to
    if (cardPartId && cardPartId !== was) {
      const id = window.requestAnimationFrame(() => scrollInto(cardRef.current, 56));         // after the card has mounted
      return () => window.cancelAnimationFrame(id);
    }
    if (!cardPartId && was) {
      const row = document.querySelector(`[data-part-row="${CSS.escape(was)}"]`);
      const id = window.requestAnimationFrame(() => scrollInto(row, 96));                    // the X: back to the row that opened it
      return () => window.cancelAnimationFrame(id);
    }
    return undefined;
  }, [cardPartId]);

  const scroller = (el: Element | null): HTMLElement | null => {
    let box = el?.parentElement ?? null;
    while (box && !/(auto|scroll)/.test(getComputedStyle(box).overflowY)) box = box.parentElement;
    return box;
  };
  const partRow = (id: string) => tableRef.current?.querySelector(`[data-part-row="${CSS.escape(id)}"]`) ?? null;
  const keepRow = (id: string) => { const el = layout.beside ? partRow(id) : null; rowAt.current = el ? { id, top: el.getBoundingClientRect().top } : null; };
  useLayoutEffect(() => {
    const was = rowAt.current;
    rowAt.current = null;
    const el = was ? partRow(was.id) : null;
    const box = scroller(el);
    if (was && el && box) box.scrollTop += el.getBoundingClientRect().top - was.top;
  }, [selectedPartId, selectedExtraId]);
  // a link to a part (?part=, "open in BOM") brings its row into view once; a click never moves the list
  const linkedRow = useRef(selectedPartId);
  useEffect(() => { if (linkedRow.current && layout.beside) partRow(linkedRow.current)?.scrollIntoView({ block: 'center' }); }, []);

  const handleRowClick = (partId: string) => {
    keepRow(partId);
    const next = selectedPartId === partId ? null : partId;
    setSelectedPartId(next);
    setSelectedExtraId(null);
    try {
      const url = new URL(window.location.href);
      if (next) {
        url.searchParams.set('part', next);
      } else {
        url.searchParams.delete('part');
      }
      window.history.replaceState(window.history.state, '', url.toString());
    } catch {}
  };

  const handleExtraRowClick = (extraId: string) => {
    const next = selectedExtraId === extraId ? null : extraId;
    setSelectedExtraId(next);
    setSelectedPartId(null);
    try {
      const url = new URL(window.location.href);
      url.searchParams.delete('part');
      window.history.replaceState(window.history.state, '', url.toString());
    } catch {}
  };

  const handleGraphSelect = (nodeId: string) => {
    if (nodeId === 'motor') {
      setSelectedPartId(null);
      setSelectedExtraId(null);
      try {
        const url = new URL(window.location.href);
        url.searchParams.delete('part');
        window.history.replaceState(window.history.state, '', url.toString());
      } catch {}
      return;
    }
    const next = selectedPartId === nodeId ? null : nodeId;
    setSelectedPartId(next);
    setSelectedExtraId(null);
    try {
      const url = new URL(window.location.href);
      if (next) {
        url.searchParams.set('part', next);
      } else {
        url.searchParams.delete('part');
      }
      window.history.replaceState(window.history.state, '', url.toString());
    } catch {}
  };

  // Extra cost add dialog
  const [addExtraOpen, setAddExtraOpen] = useState(false);
  const [extraPreset, setExtraPreset] = useState<string>(PRESET_EXTRAS[0].en);
  const [customExtraEn, setCustomExtraEn] = useState('');
  const [customExtraZh, setCustomExtraZh] = useState('');
  const [extraAmount, setExtraAmount] = useState('15');
  const [extraCurrency, setExtraCurrency] = useState(DEFAULT_CURRENCY);

  useEffect(() => {
    setDraftRows(rows);
  }, [rows]);

  // Load costs if accessible
  useEffect(() => {
    if (!hasCostAccess) return;
    let live = true;
    productionApi.costs(ctx.die, ctx.config, ctx.list)
      .then((data) => {
        if (!live) return;
        setInitialCosts(data);
        setCostRows(data.rows || []);
        setExtras(data.extras || []);
        const ac = data.assembly_cost ?? null;
        setAsmSaved(ac); setAsmAmount(ac ? String(ac.amount) : ''); setAsmCurrency(ac?.currency || DEFAULT_CURRENCY); setAsmNote(ac?.note || '');
        setMarginPct(data.margin_pct || 0);
      })
      .catch(() => {
        if (!live) return;
        const initialCostRows: CostRow[] = rows.map((r) => ({
          part_id: r.part_id,
          unit_price: r.unit_price ?? null,
          currency: r.currency || DEFAULT_CURRENCY,
          note: r.note || null,
        }));
        setCostRows(initialCostRows);
      });
    return () => { live = false; };
  }, [ctx.die, ctx.config, ctx.list, hasCostAccess, rows]);

  const [procData, setProcData] = useState<ProcurementData | null>(null);

  const loadProcurement = useCallback(() => {
    let live = true;
    productionApi.procurement(ctx.die, ctx.config, ctx.list)
      .then((data) => {
        if (live) setProcData(data);
      })
      .catch(() => {});
    return () => { live = false; };
  }, [ctx.die, ctx.config, ctx.list]);

  useEffect(() => {
    return loadProcurement();
  }, [loadProcurement]);

  const procMap = useMemo(() => {
    const map = new Map<string, ProcurementLine>();
    if (procData?.rows) {
      for (const line of procData.rows) {
        map.set(line.part_id, line);
      }
    }
    return map;
  }, [procData]);

  // Merge cost info by part_id for fast lookup
  const costMap = useMemo(() => new Map(costRows.map((r) => [r.part_id, r])), [costRows]);

  // Tooling list: the line costs price x quantity (the summary adds up lines, the order quantity is 1)
  const priceRows = useMemo(() => {
    if (!tooling) return costRows;
    const qty = new Map(draftRows.map((r) => [r.part_id, r.qty_per_motor]));
    return costRows.map((c) => (c.unit_price !== null && c.unit_price !== undefined ? { ...c, unit_price: c.unit_price * (qty.get(c.part_id) ?? 1) } : c));
  }, [tooling, costRows, draftRows]);

  // Recalculate summary in real-time
  const summary = useMemo(() => {
    const a = asmAmount.trim() === '' || tooling ? null : Number(asmAmount);
    return calcCostSummary(draftRows, priceRows, extras, marginPct, orderQuantity, a !== null && Number.isFinite(a) ? { amount: a, currency: asmCurrency } : null, serviceIds);
  }, [serviceIds, draftRows, priceRows, extras, marginPct, orderQuantity, asmAmount, asmCurrency, tooling]);

  const asmDirty = (asmSaved ? String(asmSaved.amount) : '') !== asmAmount.trim() || (asmSaved?.currency || DEFAULT_CURRENCY) !== asmCurrency || (asmSaved?.note || '') !== asmNote.trim();
  const saveAssembly = async () => {
    const raw = asmAmount.trim();
    const amount = raw === '' ? null : Number(raw);
    if (amount !== null && (!Number.isFinite(amount) || amount < 0)) { setMsg(t('costs.assemblyBad')); return; }
    setAsmBusy(true); setMsg(null);
    try {
      const r = await productionApi.saveAssemblyCost(ctx.die, ctx.config, { amount, currency: asmCurrency, note: asmNote.trim() || null });
      const ac = r.assembly_cost ?? null;
      setAsmSaved(ac); setAsmAmount(ac ? String(ac.amount) : ''); setAsmCurrency(ac?.currency || asmCurrency); setAsmNote(ac?.note || '');
      setMsg(t('costs.assemblySaved')); setTimeout(() => setMsg(null), 3000);
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); } finally { setAsmBusy(false); }
  };

  // Totals per currency: "325.00 CNY", or "CNY 1 234.00 · EUR 56.00" when currencies are mixed (never one summed number)
  const totalsText = (pick: (c: CurrencyTotals) => number) =>
    formatCurrencyAmounts(summary.by_currency.map((c) => ({ currency: c.currency, amount: pick(c) })));
  // The euro of each amount of the cost block, under it (owner 2026-12-22): made here from the amounts this viewer already has, never stored.
  const withEur = (pick: Parameters<typeof totalsText>[0]) => {
    const e = eurBeside(Object.fromEntries(summary.by_currency.map((c) => [c.currency, pick(c)])), eur);
    return <>{totalsText(pick)}{e !== null && <Box component="span" data-testid="cost-eur" title={eur ? rateText(eur) : undefined} sx={{ display: 'block', whiteSpace: 'nowrap' }}>{eurText(e)}</Box>}</>;
  };
  const summaryCurrencies = summary.by_currency.map((c) => c.currency).join(', ');
  const mixedCurrencies = summary.by_currency.length > 1;

  // Check if anything has changed
  const dirty = useMemo(() => {
    const bomChanged = canEdit && draftRows.some((r, i) => {
      const orig = rows[i];
      return !orig || orig.qty_per_motor !== r.qty_per_motor || !!orig.per_order !== !!r.per_order || (orig.fixed_qty ?? 0) !== (r.fixed_qty ?? 0);
    });
    if (!hasCostAccess) return bomChanged;

    const initialMap = new Map((initialCosts?.rows || []).map((r) => [r.part_id, r]));
    const costsChanged = costRows.some((r) => {
      const init = initialMap.get(r.part_id);
      if (!init) return r.unit_price !== null || (r.note && r.note.trim() !== '');
      return init.unit_price !== r.unit_price || init.currency !== r.currency || (init.note || '') !== (r.note || '');
    });
    const marginChanged = initialCosts ? (initialCosts.margin_pct ?? 0) !== marginPct : marginPct !== 0;
    const extrasChanged = initialCosts ? JSON.stringify(initialCosts.extras) !== JSON.stringify(extras) : extras.length > 0;

    return bomChanged || costsChanged || marginChanged || extrasChanged;
  }, [draftRows, rows, hasCostAccess, initialCosts, costRows, marginPct, extras]);

  const handleUnitPriceChange = (partId: string, val: string) => {
    const num = val.trim() === '' ? null : Number(val);
    setCostRows((prev) => {
      const idx = prev.findIndex((r) => r.part_id === partId);
      if (idx >= 0) {
        const next = [...prev];
        next[idx] = { ...next[idx], unit_price: num !== null && !isNaN(num) ? num : null };
        return next;
      }
      return [...prev, { part_id: partId, unit_price: num !== null && !isNaN(num) ? num : null, currency: DEFAULT_CURRENCY, note: null }];
    });
  };

  const handleCurrencyChange = (partId: string, cur: string) => {
    setCostRows((prev) => {
      const idx = prev.findIndex((r) => r.part_id === partId);
      if (idx >= 0) {
        const next = [...prev];
        next[idx] = { ...next[idx], currency: cur };
        return next;
      }
      return [...prev, { part_id: partId, unit_price: null, currency: cur, note: null }];
    });
  };

  const handleNoteChange = (partId: string, noteStr: string) => {
    setCostRows((prev) => {
      const idx = prev.findIndex((r) => r.part_id === partId);
      if (idx >= 0) {
        const next = [...prev];
        next[idx] = { ...next[idx], note: noteStr };
        return next;
      }
      return [...prev, { part_id: partId, unit_price: null, currency: DEFAULT_CURRENCY, note: noteStr }];
    });
  };

  const handleAddExtra = () => {
    let name: Bilingual;
    if (extraPreset === 'custom') {
      name = {
        en: customExtraEn.trim() || 'Extra cost',
        zh: customExtraZh.trim() || customExtraEn.trim() || '额外费用',
        src_lang: 'en',
        status: { en: 'confirmed', zh: 'confirmed' },
      };
    } else {
      const p = PRESET_EXTRAS.find((x) => x.en === extraPreset) || PRESET_EXTRAS[0];
      name = {
        en: p.en,
        zh: p.zh,
        src_lang: 'en',
        status: { en: 'confirmed', zh: 'confirmed' },
      };
    }
    const amount = Math.max(0, Number(extraAmount) || 0);
    const newExtra: ExtraCost = {
      id: `extra_${Date.now()}_${Math.floor(Math.random() * 1000)}`,
      name,
      amount,
      currency: extraCurrency,
    };
    setExtras((prev) => [...prev, newExtra]);
    setAddExtraOpen(false);
    setCustomExtraEn('');
    setCustomExtraZh('');
    setExtraAmount('15');
    setExtraCurrency(DEFAULT_CURRENCY);
  };

  const handleDeleteExtra = (id: string) => {
    setExtras((prev) => prev.filter((x) => x.id !== id));
  };

  // Build assembly tree
  const assemblyTree = useMemo(() => {
    return buildAssemblyTree(parts, priceRows, orderQuantity, draftRows);
  }, [parts, priceRows, orderQuantity, draftRows]);

  const handleAddPresetExtra = (p: { en: string; zh: string; defaultAmount: number }) => {
    const newExtra: ExtraCost = {
      id: `extra_${Date.now()}_${Math.floor(Math.random() * 1000)}`,
      name: {
        en: p.en,
        zh: p.zh,
        src_lang: 'en',
        status: { en: 'confirmed', zh: 'confirmed' },
      },
      amount: p.defaultAmount,
      currency: DEFAULT_CURRENCY,
    };
    setExtras((prev) => [...prev, newExtra]);
  };

  const handleExtraNameChange = (extraId: string, val: string) => {
    setExtras((prev) =>
      prev.map((x) => {
        if (x.id !== extraId) return x;
        return {
          ...x,
          name: {
            ...x.name,
            [ui]: val,
            ...(ui === 'en' && !x.name.zh ? { zh: val } : {}),
            ...(ui === 'zh' && !x.name.en ? { en: val } : {}),
          },
        };
      })
    );
  };

  const handleExtraFieldChange = (extraId: string, patch: Partial<ExtraCost>) => {
    setExtras((prev) => prev.map((x) => (x.id === extraId ? { ...x, ...patch } : x)));
  };

  const handleExtraAmountChange = (extraId: string, val: string) => {
    const num = Math.max(0, Number(val) || 0);
    setExtras((prev) =>
      prev.map((x) => (x.id === extraId ? { ...x, amount: num } : x))
    );
  };

  const saveAll = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const bomChanged = canEdit && draftRows.some((r, i) => !rows[i] || rows[i].qty_per_motor !== r.qty_per_motor || !!rows[i].per_order !== !!r.per_order || (rows[i].fixed_qty ?? 0) !== (r.fixed_qty ?? 0));
      let rowsToSave = withoutHeld(costRows);
      let rescaledCount = 0;
      if (bomChanged) {
        const saved = await productionApi.saveBom(ctx.die, ctx.config, draftRows, ctx.list);
        // a changed quantity per motor kept the piece price and moved the price per motor on the server: never write the old line price back
        rescaledCount = saved?.rescaled?.length ?? 0;
        rowsToSave = withoutHeld(applyRescaled(costRows, saved?.rescaled), saved?.from_order?.map((x) => x.part_id));
      }
      if (hasCostAccess) {
        await productionApi.saveCosts(ctx.die, ctx.config, {
          rows: rowsToSave,
          extras,
          margin_pct: marginPct,
        }, ctx.list);
        const updatedCosts = await productionApi.costs(ctx.die, ctx.config, ctx.list);
        setInitialCosts(updatedCosts);
        setCostRows(updatedCosts.rows || []);
        setExtras(updatedCosts.extras || []);
        setMarginPct(updatedCosts.margin_pct || 0);
      }
      setMsg(rescaledCount ? t('savedRescaled', { count: rescaledCount }) : t('saved'));
      setTimeout(() => setMsg(null), rescaledCount ? 8000 : 3000);
      ctx.reload();
      onPartChanged?.();
    } catch (e) {
      setMsg(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
    } finally {
      setBusy(false);
    }
  };

  const selectedPart = selectedPartId ? byId.get(selectedPartId) : null;
  const partPanel = selectedPart ? (
    <PartDetailPanel
      key={factory ? selectedPart.id : undefined}
      side={factory ? rowNumbers[draftRows.findIndex((r) => r.part_id === selectedPart.id)] ?? '' : undefined}
      part={selectedPart}
      ctx={ctx}
      orderQuantity={orderQuantity}
      allParts={parts}
      costRow={costMap.get(selectedPart.id)}
      onOpenOrder={onOpenOrder}
      perOrder={serviceIds.has(selectedPart.id) || !!draftRows.find((r) => r.part_id === selectedPart.id)?.per_order}
      procurementLine={procMap.get(selectedPart.id)}
      categories={cats}
      onCategoryChanged={loadCats}
      documents={documents}
      threads={threads}
      onCostChange={(partId, price, cur, nt) => {
        handleUnitPriceChange(partId, price !== null ? String(price) : '');
        if (cur) handleCurrencyChange(partId, cur);
        if (nt !== undefined) handleNoteChange(partId, nt || '');
      }}
      onProcurementSaved={() => {
        loadProcurement();
        ctx.reload();
      }}
      onChanged={() => {
        onPartChanged?.();
        loadProcurement();
        ctx.reload();
      }}
      beside={layout.beside}
      onClose={() => handleRowClick(selectedPart.id)}
      onShowIn3D={tooling ? undefined : onShowIn3D}
    />
  ) : null;
  const selectedExtra = selectedExtraId ? extras.find((x) => x.id === selectedExtraId) : null;
  const compact = !factory && layout.beside && !!(selectedPart || selectedExtra);   // the list beside an opened card
  const headSpan = compact ? 5 : 9;                                                            // the cells before the prices
  const allSpan = compact ? (layout.money && hasCostAccess ? 7 : 5) : 11 + (hasCostAccess ? 4 : 0);
  const servicesHeader = !tooling && (serviceGroups.length > 0 || (hasCostAccess && (extras.length > 0 || canPrice || showAssembly))) ? (
    <TableRow key="services" data-testid="bom-services" sx={{ bgcolor: 'var(--panel)', '& td': { borderTop: '2px solid var(--line-soft)' } }}>
      <TableCell colSpan={allSpan} sx={{ fontWeight: 700 }}>{t('bom.servicesHeader')}</TableCell>
    </TableRow>
  ) : null;
  const card = (
    <>
      {selectedPart && !factory && (
        <Box ref={cardRef} data-testid="part-card" sx={{ mt: compact ? 0 : 1.5 }}>
          {partPanel}
        </Box>
      )}
      {selectedExtra && (
        <Box data-testid="extra-card" sx={{ mt: compact ? 0 : 1.5 }}>
          <ExtraDetailPanel
            extra={selectedExtra}
            currency={selectedExtra.currency || DEFAULT_CURRENCY}
            onClose={() => setSelectedExtraId(null)}
          />
        </Box>
      )}
    </>
  );

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {view === 'graph' && (
      <Box>
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <AccountTreeIcon sx={{ color: '#38bdf8', fontSize: 20 }} />
            <Typography sx={{ fontSize: 13.5, fontWeight: 700, color: 'var(--text-0)' }}>
              {t('assembly.graphTitle', 'Assembly Graph')}
            </Typography>
          </Box>
        </Box>
        {(
          <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'hidden' }}>
            <AssemblyGraph
              tree={assemblyTree}
              selectedPartId={selectedPartId}
              onSelectPart={handleGraphSelect}
              // the graph rolls prices up into one number per node: hidden while the lines use different currencies
              hasCostAccess={hasCostAccess && !mixedCurrencies}
              currency={summary.by_currency[0]?.currency}
              die={ctx.die}
              config={ctx.config}
            />
          </Paper>
        )}
      </Box>
      )}

      {view === 'table' && (
        <>
      {/* The factory's download: the rows it sees here, with the drawing and STEP file names, no prices (owner 2026-12-02) */}
      {!ctx.canEdit && (!factory || tooling) && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Button size="small" data-testid="bom-download-factory" sx={{ textTransform: 'none' }}
            onClick={() => { void downloadBomXlsx(ctx.die, ctx.config, ctx.list).catch((e) => setMsg(e instanceof Error ? e.message : String(e))); }}>
            {t('bomExcel.downloadFactory')}
          </Button>
        </Box>
      )}
      {/* Add Part bar for editors */}
      {canEdit && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <AddPart die={ctx.die} config={ctx.config} list={ctx.list} onDone={() => { onPartChanged?.(); ctx.reload(); }} />
          <BomExcel ctx={ctx} hasUnsavedEdits={dirty} onDone={() => { onPartChanged?.(); ctx.reload(); }} />
          <BomInvoice ctx={ctx} parts={parts} hasUnsavedEdits={dirty} onDone={() => { ctx.reload(); }} />
          {/* lines whose part was deleted (left by deletes made before the delete refused them, 2026-12-17): never ordered, removed here */}
          {draftRows.some((r) => !byId.has(r.part_id)) && (
            <Tooltip title={t('bom.removeMissingTip')}>
              <Button size="small" color="warning" data-testid="bom-remove-missing" sx={{ textTransform: 'none' }} disabled={dirty}
                onClick={() => { void productionApi.removeMissingBomLines(ctx.die, ctx.config).then(() => { onPartChanged?.(); ctx.reload(); })
                  .catch((e) => setMsg(e instanceof Error ? e.message : String(e))); }}>
                {t('bom.removeMissing', { count: draftRows.filter((r) => !byId.has(r.part_id)).length })}
              </Button>
            </Tooltip>
          )}
        </Box>
      )}

      {canPick && cats && (
        <>
          {!factory && <CategoryBar ctx={ctx} data={cats} partIds={draftRows.map((r) => r.part_id)} picked={picked} onToggleCategory={(id) => update((o) => withPicked(o, toggleCategory(o.picked, cats, draftRows.map((r) => r.part_id), id)))} names={Object.fromEntries(parts.map((x) => [x.id, x.name[catLang] || x.name.en || x.name.zh || x.id]))} lang={catLang} onChanged={() => { loadCats(); onPartChanged?.(); }}/>}
          <Dialog open={confirmClear !== null} onClose={() => setConfirmClear(null)} maxWidth="xs" data-testid="order-clear-confirm">
            <DialogTitle sx={{ fontSize: 15 }}>{t('order.clearConfirm', { count: confirmClear ?? 0 })}</DialogTitle>
            <DialogActions>
              <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setConfirmClear(null)}>{t('order.clearKeep')}</Button>
              <Button size="small" color="warning" variant="contained" sx={{ textTransform: 'none' }} data-testid="order-clear-yes"
                onClick={() => { update((o) => answerClear(o, true)); setConfirmClear(null); }}>{t('order.clearDo')}</Button>
            </DialogActions>
          </Dialog>
          {orderOpen && <BomOrder ctx={ctx} parts={parts} rows={draftRows} picked={new Set([...picked].filter((id) => byId.has(id)))} orderQuantity={orderQuantity} lang={catLang}
            onUnpick={(id) => setPicked((s0) => { const n = new Set(s0); n.delete(id); return n; })} onDone={() => { onPartChanged?.(); ctx.reload(); }} onOpenOrder={onOpenOrder}
            onClear={pressClearButton} onCreated={(orderId) => { update((o) => afterCreate(o).state); onOpenOrder?.(orderId); }} />}
        </>
      )}

      {factory && (
        <FactoryParts ctx={ctx} groups={[...componentGroups, ...serviceGroups]} byId={byId} numbers={rowNumbers} documents={documents} lang={catLang} tooling={tooling} orderQuantity={orderQuantity}
          money={hasCostAccess} canPrice={canPrice} costMap={costMap} procMap={procMap} onUnitPrice={handleUnitPriceChange} onOpenOrder={onOpenOrder}
          cats={canPick ? cats : null} picked={picked} onPick={(ids, on) => setPicked((s0) => { const n = new Set(s0); for (const id of ids) if (on) n.add(id); else n.delete(id); return n; })}
          selected={selectedPart ? selectedPart.id : null} onSelect={handleRowClick} panel={partPanel} />
      )}
      {factory && hasCostAccess && (
        <FactoryCosts orderQuantity={orderQuantity} canPrice={canPrice} lang={catLang}
          assembly={showAssembly ? { amount: asmAmount, currency: asmCurrency, note: asmNote, busy: asmBusy, canEdit: canAssembly, save: () => { if (asmDirty) void saveAssembly(); },
            set: (v) => { if (v.amount !== undefined) setAsmAmount(v.amount); if (v.currency !== undefined) setAsmCurrency(v.currency); if (v.note !== undefined) setAsmNote(v.note); } } : null}
          assemblySums={[totalsText((c) => c.assembly_subtotal ?? 0), totalsText((c) => c.order_assembly_total ?? 0)]}
          extras={extras} onExtra={handleExtraFieldChange} onExtraName={handleExtraNameChange} onRemove={handleDeleteExtra} onAdd={() => setAddExtraOpen(true)}
          presets={PRESET_EXTRAS.filter((p) => !extras.some((x) => x.name.en === p.en)).map((p) => ({ label: `${ui === 'zh' ? p.zh : p.en} (${formatMoney(p.defaultAmount, DEFAULT_CURRENCY)})`, add: () => handleAddPresetExtra(p) }))}
          sums={[
            { id: 'parts', label: `${t('costs.partsSubtotal')}${summary.missing_prices_count > 0 ? ` ${t('costs.incomplete')}` : ''}`, perMotor: withEur((c) => c.parts_subtotal), order: withEur((c) => c.order_parts_total) },
            ...(serviceIds.size > 0 ? [{ id: 'tooling', testId: 'tooling-subtotal', label: t('costs.toolingSubtotal'), perMotor: withEur((c) => c.tooling_subtotal ?? 0), order: withEur((c) => c.order_tooling_total ?? 0) }] : []),
            ...(extras.length > 0 || showAssembly ? [{ id: 'work', testId: 'work-subtotal', label: t('costs.extraSubtotal'), perMotor: withEur((c) => c.extra_subtotal + (c.assembly_subtotal ?? 0)), order: withEur((c) => c.order_extra_total + (c.order_assembly_total ?? 0)) }] : []),
            { id: 'all', strong: true, label: t('costs.costPerMotor'), tip: eur ? rateText(eur) : undefined, perMotor: withEur((c) => c.cost_per_motor), order: withEur((c) => c.order_cost_total) },
          ]} />
      )}

      {/* the list, and the opened part to the right of it */}
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5 }}>
      <Box ref={tableRef} data-testid="bom-list" sx={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0, ...(compact ? { flex: `0 0 ${layout.listWidth}px`, width: layout.listWidth } : { flex: 1 }) }}>
      {/* Main BOM Table */}
      {/* overflow 'clip' (not 'hidden'): keeps the rounded corners without becoming a scroll box, so the header can stick */}
      {/* Phone: the table keeps readable columns and the Paper scrolls sideways (the sticky header gives way there). */}
      {/* Desktop (audit 2026-11): with prices shown the table is wider than a 1440 px screen, and 'clip' cut its last columns off;
          sideways it now overflows into the page's own scroller (the header still sticks), up and down it is still clipped */}
      {!factory && <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflowY: 'clip', overflowX: 'visible', [NARROW]: { overflowX: 'auto' } }}>
        <Table size="small" sx={{ '& td, & th': { borderColor: 'var(--line-soft)', fontSize: 12.5, py: 0.6 },
          // the column header stays visible at the top while the page scrolls (owner 2026-10-17); the tab menu scrolls away
          '& thead th': { position: 'sticky', top: 0, zIndex: 15, bgcolor: 'var(--panel)' },
          // the part title keeps a readable width: it broke one letter per line ("Stat / or / cor / e") on every screen (audit 2026-11)
          '& th:nth-of-type(2), & td:nth-of-type(2)': { minWidth: 140 },
          // phone: the Paper is the sideways scroller, so a sticky header stuck 33 px into it and covered the first row; there it
          // stays in place (mobile audit 2026-11)
          [NARROW]: { minWidth: 720, '& thead th': { position: 'static' } },
          // beside an opened part only the main columns stay: number, name, quantities, status, and the prices where there is room
          ...(compact ? { '& th, & td': { px: 0.75 }, '& thead th, & tr[data-full-row] > td, & tr[data-part-row] > td': Object.fromEntries(layout.hidden(hasCostAccess).map((n) => [`&:nth-of-type(${n})`, { display: 'none' }])),
            '& .bom-tail': { display: 'none' }, ...(layout.money ? {} : { '& .bom-money': { display: 'none' } }) } : {}) }}>
          <TableHead>
            <TableRow sx={{ bgcolor: 'var(--panel)' }}>
              <TableCell sx={{ width: cats ? 62 : 40 }}>#</TableCell>
              <TableCell>{t('col.title')}</TableCell>
              <TableCell>{t('parts.kind')}</TableCell>
              <TableCell align="right">{t('parts.qty')}</TableCell>
              <TableCell align="right">{t('col.orderQty')}</TableCell>
              <TableCell sx={{ minWidth: 90 }}>{t('procurement.colStatus', 'Status')}</TableCell>
              <TableCell sx={{ minWidth: 70 }}>{t('procurement.colOrdered', 'Ordered')}</TableCell>
              <TableCell sx={{ minWidth: 70 }}>{t('procurement.colDue', 'Due')}</TableCell>
              <TableCell align="right" sx={{ minWidth: 75 }}>{t('procurement.colReceived', 'Received')}</TableCell>
              {hasCostAccess && (
                <>
                  <TableCell align="right">
                    <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                      {tooling ? t('bom.unitPriceTooling') : t('bom.unitPrice')}
                      <HelpTip title={tooling ? t('bom.unitPriceToolingTip') : t('costs.unitPriceTip')} />
                    </Box>
                  </TableCell>
                  <TableCell align="right">{tooling ? t('bom.lineTotalTooling') : t('bom.lineTotal', { count: orderQuantity })}</TableCell>
                  <TableCell>{t('bom.currency')}</TableCell>
                  <TableCell>{t('bom.note')}</TableCell>
                </>
              )}
              <TableCell>{t('bom.material')}</TableCell>
              <TableCell>{t('categories.coating')}</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {[...componentGroups, ...serviceGroups].flatMap((g) => [
              g === serviceGroups[0] ? servicesHeader : null,
              showGroups ? (
                <TableRow key={`group-${g.id}`} data-testid="bom-group" sx={{ bgcolor: 'var(--panel)' }}>
                  <TableCell colSpan={allSpan} sx={{ fontWeight: 600 }}>{t('bom.groupHeader', { label: t(`bom.group.${g.id}`), count: g.items.length })}{!tooling && isServiceCategory(g.id) && <HelpTip title={t('bom.servicePriceTip')} />}</TableCell>
                </TableRow>
              ) : null,
              ...g.items.map(({ row: r, index: i }) => {
              const p = byId.get(r.part_id);
              const crow = costMap.get(r.part_id);
              const proc = procMap.get(r.part_id) || r.procurement;
              const pStatus = proc?.status || 'not_ordered';
              const statusColors = getStatusColor(pStatus);
              const orderedDisplay = formatShortDate(proc?.ordered_on || proc?.shop?.ordered_on);
              const dueDisplay = formatShortDate(proc?.need_by || proc?.due_on);
              const receivedDisplay = proc?.received_on
                ? formatReceiptTime(proc.received_on)
                : '—';

              const unitPrice = crow?.unit_price !== undefined ? crow.unit_price : (r.unit_price ?? null);
              const currency = crow?.currency || r.currency || DEFAULT_CURRENCY;
              const note = crow?.note !== undefined ? crow.note : (r.note || '');
              const lineTotal = unitPrice !== null && !isNaN(unitPrice) ? unitPrice * (r.per_order ? 1 : tooling ? r.qty_per_motor : orderQuantity) : null;
              const isSelected = selectedPartId === r.part_id;

              const mat = p?.material_i18n ? (p.material_i18n[ui] || p.material_i18n.zh || p.material) : p?.material;

              const service = !tooling && isServicePart(p);
              // a service line is priced for the whole order: the price is typed in the order column, the per-motor column shows its share
              const perMotor = unitPrice === null ? null : orderQuantity > 0 ? unitPrice / orderQuantity : unitPrice;
              const priceCell = (
                <>
                  {canPrice ? (
                    <Tooltip title={costMap.get(r.part_id)?.price_source ? t('prices.source', { number: costMap.get(r.part_id)?.price_source?.number ?? t(`prices.kind.${costMap.get(r.part_id)?.price_source?.kind ?? 'order'}`), date: (costMap.get(r.part_id)?.price_source?.placed_on || costMap.get(r.part_id)?.price_source?.at || '').slice(0, 10) }) : ''}><span>
                    <TextField
                      size="small"
                      type="number"
                      value={unitPrice !== null ? unitPrice : ''}
                      placeholder={t('costs.missing')}
                      disabled={!!crow?.order_lock}
                      onChange={(e) => handleUnitPriceChange(r.part_id, e.target.value)}
                      InputProps={{
                        endAdornment: (
                          <InputAdornment position="end" sx={{ ml: 0.5 }}>
                            <span style={{ fontSize: 11, color: 'var(--text-3)' }}>{currency}</span>
                          </InputAdornment>
                        ),
                      }}
                      sx={{
                        width: compact ? 104 : 135,
                        '& .MuiInputBase-input': {
                          textAlign: 'right',
                          color: unitPrice === null ? '#f87171' : undefined,
                        },
                        '& .MuiInputBase-root': { pr: 0.75 },
                      }}
                    />
                    </span></Tooltip>
                  ) : unitPrice !== null ? (
                    <span style={{ whiteSpace: 'nowrap' }}>{formatMoney(unitPrice, currency)}</span>
                  ) : (
                    <span style={{ color: '#f87171' }}>{t('costs.missing')}</span>
                  )}
                  {crow?.order_lock && <Box><OrderPriceLink lock={crow.order_lock} onOpen={onOpenOrder} /></Box>}
                </>
              );

              return (
                <TableRow
                  key={r.part_id}
                  hover
                  data-category={categoryOf(cats, r.part_id).id}
                  data-part-row={r.part_id}
                  title={cats ? (catLabel(categoryOf(cats, r.part_id).id) || undefined) : undefined}
                  aria-label={cats ? catLabel(categoryOf(cats, r.part_id).id) || undefined : undefined}
                  onClick={() => handleRowClick(r.part_id)}
                  sx={{
                    bgcolor: isSelected ? 'rgba(59, 130, 246, 0.08)' : catTint(r.part_id),
                    cursor: 'pointer',
                    '&:hover': { bgcolor: isSelected ? 'rgba(59, 130, 246, 0.14) !important' : undefined },
                  }}
                >
                  {/* materials (parts) and works (extras) differ by colour only; the columns are the same (owner 2026-10-17); the marker takes the category's colour */}
                  <TableCell sx={{ color: 'var(--text-4)', borderLeft: `3px solid ${cats ? (categoryById(cats, categoryOf(cats, r.part_id).id)?.colour ?? '#3b82f6') : '#3b82f6'}` }}
                    onClick={cats ? (e) => e.stopPropagation() : undefined}>
                    {cats ? <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Checkbox size="small" sx={{ p: 0 }} disabled={!p || !!cats.parts[r.part_id]?.assembly} checked={!!p && picked.has(r.part_id)} data-testid="order-pick" inputProps={{ 'aria-label': t('order.pick') }}
                      onChange={(e) => setPicked((s0) => { const n = new Set(s0); if (e.target.checked) n.add(r.part_id); else n.delete(r.part_id); return n; })} /><span>{rowNumbers[i]}</span></Box> : rowNumbers[i]}
                  </TableCell>
                  <TableCell>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                      {p ? <PartName name={p.name} /> : <span style={{ color: 'var(--text-4)' }}>{t('bom.unknownPart')}</span>}
                      {p && onShowIn3D && !tooling && (ctx.productType ?? 'motor') === 'motor' && !service && partFamilies(p.name.en || '').length > 0 && (
                        <Tooltip title={t('tab3d.show')}>
                          <IconButton size="small" aria-label={t('tab3d.show')} data-testid="bom-show-in-3d" sx={{ p: 0.25 }}
                            onClick={(e) => { e.stopPropagation(); onShowIn3D(p.id); }}><ViewInArIcon sx={{ fontSize: 16 }} /></IconButton>
                        </Tooltip>
                      )}
                    </Box>
                  </TableCell>
                  <TableCell sx={{ color: 'var(--text-2)' }}>{p ? t(kindLabelKey(p.kind)) : ''}</TableCell>
                  <TableCell align="right" onClick={(e) => e.stopPropagation()}>
                    {service ? <span data-testid="bom-service-per-order">{t('bom.perOrder')}</span> : canEdit ? (
                      <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                        <Tooltip title={t('bom.perOrderTip')}>
                          <Checkbox size="small" sx={{ p: 0.25 }} checked={!!r.per_order} data-testid="bom-per-order" inputProps={{ 'aria-label': t('bom.perOrder') }}
                            onChange={(e) => setDraftRows((d) => withPerOrder(d, r.part_id, e.target.checked, orderQuantity))} />
                        </Tooltip>
                        <TextField
                          size="small"
                          value={r.per_order ? (r.fixed_qty ?? r.order_total) : r.qty_per_motor}
                          sx={{ width: 65, '& .MuiInputBase-input': { textAlign: 'right' } }}
                          onChange={(e) => setDraftRows((d) => withQty(d, r.part_id, Number(e.target.value) || 0, orderQuantity))}
                        />
                      </Box>
                    ) : (
                      r.per_order ? <span data-testid="bom-per-order-text">{t('bom.perOrder')}</span> : r.qty_per_motor
                    )}
                  </TableCell>
                  <TableCell align="right" onClick={service ? (e) => e.stopPropagation() : undefined}>{service && canEdit ? (
                    <TextField size="small" value={r.fixed_qty ?? r.order_total} sx={{ width: 65, '& .MuiInputBase-input': { textAlign: 'right' } }}
                      onChange={(e) => setDraftRows((d) => withQty(d, r.part_id, Number(e.target.value) || 0, orderQuantity))} />
                  ) : r.per_order ? (r.fixed_qty ?? r.order_total) : canEdit ? orderTotal(r.qty_per_motor, orderQuantity) : r.order_total}</TableCell>

                  {/* Procurement Columns */}
                  <TableCell>
                    <Tooltip title={proc?.shop ? proc.shop.orders.map((o, k) => <div key={k}>{shopOrderText(t, o)}</div>) : ''}>
                    <Box
                      component="span"
                      sx={{
                        display: 'inline-block',
                        px: 1,
                        py: 0.2,
                        borderRadius: 1,
                        fontSize: 10.5,
                        fontWeight: 600,
                        bgcolor: statusColors.bg,
                        color: statusColors.text,
                        border: `1px solid ${statusColors.border}`,
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {t(`procurement.status.${pStatus}`, pStatus.replace('_', ' '))}
                    </Box>
                    </Tooltip>
                    {proc?.shop && <Box sx={{ fontSize: 12, color: 'var(--text-2)', whiteSpace: 'nowrap' }} data-testid="bom-shop">
                      {[...proc.shop.orders.map((o) => o.number).filter(Boolean), t('procurement.pieces', { n: proc.shop.covered_qty, needed: proc.qty_needed ?? 0 })].join(' · ')}
                    </Box>}
                  </TableCell>
                  <TableCell sx={{ color: 'var(--text-2)', whiteSpace: 'nowrap', fontSize: 12 }}>
                    {orderedDisplay}
                  </TableCell>
                  <TableCell sx={{ color: 'var(--text-2)', whiteSpace: 'nowrap', fontSize: 12 }}>
                    {dueDisplay}
                  </TableCell>
                  <TableCell align="right" sx={{ color: proc?.received_on ? '#10b981' : 'var(--text-4)', whiteSpace: 'nowrap', fontSize: 12 }}>
                    {proc ? (
                      <Tooltip title={`${t('procurement.receivedSummary', 'Received')}: ${proc.received_qty ?? 0} / ${proc.qty_needed ?? ((p?.qty_per_motor ?? r.qty_per_motor ?? 1) * orderQuantity)}`}>
                        <span>{receivedDisplay}</span>
                      </Tooltip>
                    ) : (
                      receivedDisplay
                    )}
                  </TableCell>

                  {/* Cost Columns */}
                  {hasCostAccess && (
                    <>
                      <TableCell align="right" onClick={(e) => e.stopPropagation()}>
                        {service ? (perMotor === null ? '—' : formatMoney(perMotor, currency)) : priceCell}
                      </TableCell>
                      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }} onClick={service ? (e) => e.stopPropagation() : undefined}>
                        {service ? priceCell : formatMoney(lineTotal, currency)}
                      </TableCell>
                      <TableCell onClick={(e) => e.stopPropagation()}>
                        {canPrice ? (
                          <TextField
                            select
                            size="small"
                            value={currency}
                            disabled={!!crow?.order_lock}
                            onChange={(e) => handleCurrencyChange(r.part_id, e.target.value)}
                            sx={{ width: 85 }}
                          >
                            {currencyOptions(currency).map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
                          </TextField>
                        ) : (
                          currency
                        )}
                      </TableCell>
                      <TableCell sx={{ color: 'var(--text-2)' }} onClick={(e) => e.stopPropagation()}>
                        {canPrice ? (
                          <TextField
                            size="small"
                            value={note || ''}
                            placeholder="Optional note"
                            onChange={(e) => handleNoteChange(r.part_id, e.target.value)}
                            sx={{ width: 140 }}
                          />
                        ) : (
                          note || '—'
                        )}
                      </TableCell>
                    </>
                  )}

                  <TableCell sx={{ color: 'var(--text-2)' }}>{mat || '—'}</TableCell>
                  <TableCell sx={{ color: 'var(--text-2)' }}>{p ? <CoatingCell ctx={ctx} part={p} data={cats} lang={catLang} canEdit={canEdit && !!cats} onChanged={() => { loadCats(); onPartChanged?.(); }} onError={(e) => setMsg(e)} /> : '—'}</TableCell>
                </TableRow>
              );
            })])}

            {serviceGroups.length === 0 && servicesHeader}
            {/* Assembly cost: the production's ONE entry per motor, entered by the factory's named member (owner 2026-12-01) */}
            {showAssembly && (
              <TableRow className="bom-money" sx={{ bgcolor: 'rgba(245, 158, 11, 0.07)' }} data-testid="assembly-cost-row">
                <TableCell sx={{ color: 'var(--text-4)', borderLeft: '3px solid #f59e0b' }}>{`S${serviceCount + 1}`}</TableCell>
                <TableCell colSpan={compact ? 4 : 8}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flexWrap: 'wrap' }}>
                    <span>{t('costs.assemblyCost')}</span>
                    <HelpTip title={t('costs.assemblyCostTip')} />
                    {canAssembly ? (
                      <>
                        <TextField size="small" type="number" value={asmAmount} onChange={(e) => setAsmAmount(e.target.value)} onBlur={() => { if (asmDirty) void saveAssembly(); }}
                          onKeyDown={(e) => { if (e.key === 'Enter' && asmDirty) void saveAssembly(); }} disabled={asmBusy}
                          inputProps={{ min: 0, step: 'any', 'aria-label': t('costs.assemblyCost'), 'data-testid': 'assembly-amount' }} sx={{ width: 110, ml: 1, '& .MuiInputBase-input': { textAlign: 'right' } }} />
                        <Select size="small" value={asmCurrency} onChange={(e) => setAsmCurrency(String(e.target.value))} disabled={asmBusy} sx={{ width: 84 }}>
                          {currencyOptions(asmCurrency).map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
                        </Select>
                        <TextField size="small" value={asmNote} onChange={(e) => setAsmNote(e.target.value)} onBlur={() => { if (asmDirty) void saveAssembly(); }} disabled={asmBusy}
                          placeholder={t('costs.assemblyNote')} inputProps={{ maxLength: 300, 'aria-label': t('costs.assemblyNote') }} sx={{ minWidth: 160, flex: 1 }} />
                      </>
                    ) : asmSaved?.note ? <HelpTip title={asmSaved.note} /> : null}
                  </Box>
                </TableCell>
                <TableCell align="right" sx={{ whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                  {totalsText((c) => c.assembly_subtotal ?? 0)}
                </TableCell>
                <TableCell align="right" sx={{ whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                  {totalsText((c) => c.order_assembly_total ?? 0)}
                </TableCell>
                <TableCell className="bom-tail" sx={{ color: 'var(--text-2)' }}>{asmAmount.trim() === '' ? '' : asmCurrency}</TableCell>
                <TableCell className="bom-tail" colSpan={2} sx={{ color: 'var(--text-4)' }}>—</TableCell>
              </TableRow>
            )}

            {/* Extras Rows (Works, packaging, shipping, labour, etc. in same style) */}
            {hasCostAccess && extras.map((extra, extraIdx) => {
              const isSelected = selectedExtraId === extra.id;
              const extraName = ui === 'zh' ? (extra.name.zh || extra.name.en) : (extra.name.en || extra.name.zh);
              const extraOrderTotal = (extra.amount || 0) * orderQuantity;
              const extraCur = extra.currency || DEFAULT_CURRENCY;

              return (
                <TableRow
                  key={extra.id}
                  data-full-row
                  hover
                  onClick={() => handleExtraRowClick(extra.id)}
                  sx={{
                    bgcolor: isSelected ? 'rgba(59, 130, 246, 0.08)' : 'rgba(245, 158, 11, 0.07)',
                    cursor: 'pointer',
                    '&:hover': { bgcolor: isSelected ? 'rgba(59, 130, 246, 0.14) !important' : 'rgba(245, 158, 11, 0.12) !important' },
                  }}
                >
                  <TableCell sx={{ color: 'var(--text-4)', borderLeft: '3px solid #f59e0b' }}>{tooling ? draftRows.length + extraIdx + 1 : `S${serviceCount + (showAssembly ? 1 : 0) + extraIdx + 1}`}</TableCell>
                  <TableCell onClick={(e) => canPrice && e.stopPropagation()}>
                    {/* the same look as a part name (editable in place, no underline) */}
                    {canPrice ? (
                      <TextField
                        size="small"
                        value={extraName}
                        onChange={(e) => handleExtraNameChange(extra.id, e.target.value)}
                        fullWidth
                        sx={{ minWidth: 140, '& .MuiInputBase-input': { fontWeight: 600, color: 'var(--text-1)' } }}
                      />
                    ) : (
                      <Typography sx={{ fontSize: 13, fontWeight: 600, color: 'var(--text-1)' }}>
                        {extraName}
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell sx={{ color: '#b45309', whiteSpace: 'nowrap' }}>{t('extras.kind', 'Work')}</TableCell>
                  <TableCell align="right">
                    {!tooling ? <span data-testid="bom-extra-per-motor">{t('bom.perMotor')}</span> : canPrice ? (
                      <TextField size="small" value={1} disabled
                        sx={{ width: 65, '& .MuiInputBase-input': { textAlign: 'right' } }} />
                    ) : 1}
                  </TableCell>
                  <TableCell align="right">{orderQuantity}</TableCell>
                  <TableCell sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  <TableCell sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  <TableCell sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  <TableCell align="right" sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  <TableCell align="right" onClick={(e) => e.stopPropagation()}>
                    {canPrice ? (
                      <TextField
                        size="small"
                        type="number"
                        value={extra.amount}
                        onChange={(e) => handleExtraAmountChange(extra.id, e.target.value)}
                        InputProps={{
                          endAdornment: (
                            <InputAdornment position="end" sx={{ ml: 0.5 }}>
                              <span style={{ fontSize: 11, color: 'var(--text-3)' }}>{extraCur}</span>
                            </InputAdornment>
                          ),
                        }}
                        sx={{ width: compact ? 104 : 135, '& .MuiInputBase-input': { textAlign: 'right' }, '& .MuiInputBase-root': { pr: 0.75 } }}
                      />
                    ) : (
                      <span style={{ whiteSpace: 'nowrap' }}>{formatMoney(extra.amount, extraCur)}</span>
                    )}
                  </TableCell>
                  <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                    {formatMoney(extraOrderTotal, extraCur)}
                  </TableCell>
                  <TableCell onClick={(e) => e.stopPropagation()}>
                    {canPrice ? (
                      <TextField
                        select
                        size="small"
                        value={extraCur}
                        onChange={(e) => handleExtraFieldChange(extra.id, { currency: e.target.value })}
                        sx={{ width: 85 }}
                      >
                        {currencyOptions(extraCur).map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
                      </TextField>
                    ) : (
                      extraCur
                    )}
                  </TableCell>
                  <TableCell sx={{ color: 'var(--text-2)' }} onClick={(e) => e.stopPropagation()}>
                    {canPrice ? (
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                        <TextField
                          size="small"
                          value={extra.note || ''}
                          placeholder="Optional note"
                          onChange={(e) => handleExtraFieldChange(extra.id, { note: e.target.value })}
                          sx={{ width: 140 }}
                        />
                        <IconButton size="small" sx={{ p: 0.25, color: '#f87171' }}
                          onClick={() => handleDeleteExtra(extra.id)} title={t('remove')}>
                          <DeleteOutlineIcon fontSize="small" />
                        </IconButton>
                      </Box>
                    ) : (
                      extra.note || '—'
                    )}
                  </TableCell>
                  <TableCell sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  <TableCell sx={{ color: 'var(--text-4)' }}>—</TableCell>
                </TableRow>
              );
            })}

            {/* Inline Add Extra Row for editors */}
            {canPrice && hasCostAccess && (
              <TableRow className="bom-money" sx={{ bgcolor: 'rgba(56, 189, 248, 0.03)' }}>
                <TableCell sx={{ color: 'var(--text-4)' }}>+</TableCell>
                <TableCell colSpan={compact ? 6 : 13}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                    <Button
                      size="small"
                      startIcon={<AddIcon fontSize="small" />}
                      onClick={() => setAddExtraOpen(true)}
                      sx={{ textTransform: 'none', fontSize: 12, py: 0.2 }}
                    >
                      {t('costs.addExtra')}
                    </Button>
                    {PRESET_EXTRAS.map((p) => {
                      const alreadyHas = extras.some((x) => x.name.en === p.en);
                      if (alreadyHas) return null;
                      return (
                        <Button
                          key={p.en}
                          size="small"
                          variant="outlined"
                          onClick={() => handleAddPresetExtra(p)}
                          sx={{
                            textTransform: 'none',
                            fontSize: 11,
                            py: 0.1,
                            px: 1,
                            borderColor: 'var(--line-soft)',
                            color: 'var(--text-2)',
                          }}
                        >
                          + {ui === 'zh' ? p.zh : p.en} ({formatMoney(p.defaultAmount, DEFAULT_CURRENCY)})
                        </Button>
                      );
                    })}
                  </Box>
                </TableCell>
              </TableRow>
            )}

            {/* In-table Summary Rows replacing separate cost summary card */}
            {hasCostAccess && (
              <>
                {/* Parts Subtotal */}
                <TableRow className="bom-money" sx={{ bgcolor: 'var(--panel)', borderTop: '2px solid var(--line-soft)' }}>
                  <TableCell colSpan={headSpan} sx={{ fontWeight: 600, color: 'var(--text-1)', pl: 2 }}>
                    {t('costs.partsSubtotal')}
                  </TableCell>
                  <TableCell align="right" sx={{ fontWeight: 600, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                    {withEur((c) => c.parts_subtotal)}
                    {summary.missing_prices_count > 0 && <Box component="span" sx={{ fontWeight: 400, color: 'var(--text-2)', ml: 0.5 }} data-testid="parts-subtotal-incomplete">{t('costs.incomplete')}</Box>}
                  </TableCell>
                  <TableCell align="right" sx={{ fontWeight: 600, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                    {withEur((c) => c.order_parts_total)}
                  </TableCell>
                  <TableCell className="bom-tail" sx={{ color: 'var(--text-2)' }}>{summaryCurrencies}</TableCell>
                  <TableCell className="bom-tail" colSpan={2} sx={{ color: 'var(--text-4)' }}>—</TableCell>
                </TableRow>

                {/* Tooling and set-up (if there is such a line) */}
                {serviceIds.size > 0 && (
                  <TableRow className="bom-money" sx={{ bgcolor: 'var(--panel)' }} data-testid="tooling-subtotal">
                    <TableCell colSpan={headSpan} sx={{ fontWeight: 600, color: 'var(--text-1)', pl: 2 }}>
                      {t('costs.toolingSubtotal')}
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 600, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                      {withEur((c) => c.tooling_subtotal ?? 0)}
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 600, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                      {withEur((c) => c.order_tooling_total ?? 0)}
                    </TableCell>
                    <TableCell className="bom-tail" sx={{ color: 'var(--text-2)' }}>{summaryCurrencies}</TableCell>
                    <TableCell className="bom-tail" colSpan={2} sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  </TableRow>
                )}

                {/* Work and other: the extras and the assembly cost of the block above */}
                {(extras.length > 0 || showAssembly) && (
                  <TableRow className="bom-money" sx={{ bgcolor: 'var(--panel)' }} data-testid="work-subtotal">
                    <TableCell colSpan={headSpan} sx={{ fontWeight: 600, color: 'var(--text-1)', pl: 2 }}>
                      {t('costs.extraSubtotal')}
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 600, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                      {withEur((c) => c.extra_subtotal + (c.assembly_subtotal ?? 0))}
                    </TableCell>
                    <TableCell align="right" sx={{ fontWeight: 600, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                      {withEur((c) => c.order_extra_total + (c.order_assembly_total ?? 0))}
                    </TableCell>
                    <TableCell className="bom-tail" sx={{ color: 'var(--text-2)' }}>{summaryCurrencies}</TableCell>
                    <TableCell className="bom-tail" colSpan={2} sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  </TableRow>
                )}

                {/* Total Cost Per Motor */}
                <TableRow className="bom-money" sx={{ bgcolor: 'var(--panel)', borderTop: '1px solid var(--line-soft)' }}>
                  <TableCell colSpan={headSpan} sx={{ fontWeight: 700, color: 'var(--text-0)', pl: 2 }}>
                    {t('costs.costPerMotor')}
                    {eur && <HelpTip title={rateText(eur)} />}
                  </TableCell>
                  <TableCell align="right" sx={{ fontWeight: 700, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                    {withEur((c) => c.cost_per_motor)}
                  </TableCell>
                  <TableCell align="right" sx={{ fontWeight: 700, color: 'var(--text-0)', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                    {withEur((c) => c.order_cost_total)}
                  </TableCell>
                  <TableCell className="bom-tail" sx={{ color: 'var(--text-2)' }}>{summaryCurrencies}</TableCell>
                  <TableCell className="bom-tail" colSpan={2} sx={{ color: 'var(--text-4)' }}>—</TableCell>
                </TableRow>

                {/* Margin % */}
                {showPrice && <TableRow className="bom-money" sx={{ bgcolor: 'var(--panel)' }}>
                  <TableCell colSpan={headSpan} sx={{ color: 'var(--text-2)', pl: 2 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                      <span>{t('costs.marginPct')}</span>
                      <HelpTip title={t('costs.marginTip')} />
                    </Box>
                  </TableCell>
                  <TableCell align="right">
                    {canPrice ? (
                      <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, justifyContent: 'flex-end' }}>
                        <TextField
                          size="small"
                          type="number"
                          value={marginPct}
                          onChange={(e) => setMarginPct(Math.max(0, Math.min(99.9, Number(e.target.value) || 0)))}
                          sx={{ width: 75, '& .MuiInputBase-input': { textAlign: 'right' } }}
                        />
                        <span>%</span>
                      </Box>
                    ) : (
                      `${marginPct.toFixed(1)} %`
                    )}
                  </TableCell>
                  <TableCell align="right" sx={{ color: 'var(--text-4)' }}>—</TableCell>
                  <TableCell className="bom-tail" colSpan={3} sx={{ color: 'var(--text-4)' }}>—</TableCell>
                </TableRow>}

                {/* Price Per Motor */}
                {showPrice && <TableRow className="bom-money" sx={{ bgcolor: 'rgba(52, 211, 153, 0.08)' }}>
                  <TableCell colSpan={headSpan} sx={{ fontWeight: 800, fontSize: 13.5, color: '#34d399', pl: 2 }}>
                    {t('costs.pricePerMotor')}
                  </TableCell>
                  <TableCell align="right" sx={{ fontWeight: 800, fontSize: 13.5, color: '#34d399', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                    {withEur((c) => c.price_per_motor)}
                  </TableCell>
                  <TableCell align="right" sx={{ fontWeight: 800, fontSize: 13.5, color: '#34d399', whiteSpace: mixedCurrencies ? 'normal' : 'nowrap' }}>
                    {withEur((c) => c.order_price_total)}
                  </TableCell>
                  <TableCell className="bom-tail" sx={{ fontWeight: 700, color: '#34d399' }}>{summaryCurrencies}</TableCell>
                  <TableCell className="bom-tail" colSpan={2} sx={{ color: 'var(--text-4)' }}>—</TableCell>
                </TableRow>}
              </>
            )}
          </TableBody>
        </Table>
      </Paper>}

      {/* Editor Save Controls */}
      {canPrice && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
          <Button
            size="small"
            variant="contained"
            disabled={!dirty || busy}
            sx={{ textTransform: 'none', px: 2 }}
            onClick={() => void saveAll()}
          >
            {t('save')}
          </Button>
          {msg && (
            <Typography
              sx={{
                fontSize: 12,
                color: msg === t('saved') ? '#34d399' : '#f87171',
                fontWeight: 600,
              }}
            >
              {msg}
            </Typography>
          )}
        </Box>
      )}
      </Box>
      {compact && <Box data-testid="bom-beside" sx={{ flex: 1, minWidth: 0, position: 'sticky', top: 0, maxHeight: 'calc(100vh - 120px)', overflowY: 'auto' }}>{card}</Box>}
      </Box>
        </>
      )}

      {/* the opened part or extra: below the table in a narrow window, under the graph in the Assembly tab */}
      {!compact && card}

      {/* Add Extra Cost Dialog */}
      <Dialog open={addExtraOpen} onClose={() => setAddExtraOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontSize: 15, fontWeight: 700 }}>{t('costs.addExtra')}</DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, pt: '10px !important' }}>
          <TextField
            select
            size="small"
            label={t('costs.extraName')}
            value={extraPreset}
            onChange={(e) => setExtraPreset(e.target.value)}
          >
            {PRESET_EXTRAS.map((p) => (
              <MenuItem key={p.en} value={p.en}>
                {ui === 'zh' ? `${p.zh} (${p.en})` : `${p.en} (${p.zh})`}
              </MenuItem>
            ))}
            <MenuItem value="custom">Custom…</MenuItem>
          </TextField>

          {extraPreset === 'custom' && (
            <>
              <TextField
                size="small"
                label="Name (EN)"
                value={customExtraEn}
                onChange={(e) => setCustomExtraEn(e.target.value)}
                placeholder="e.g. Export crate"
              />
              <TextField
                size="small"
                label="Name (中文)"
                value={customExtraZh}
                onChange={(e) => setCustomExtraZh(e.target.value)}
                placeholder="例：出口木箱"
              />
            </>
          )}

          <TextField
            size="small"
            type="number"
            label={`${t('costs.amount')} (${extraCurrency})`}
            value={extraAmount}
            onChange={(e) => setExtraAmount(e.target.value)}
          />
          <TextField
            select
            size="small"
            label={t('bom.currency')}
            value={extraCurrency}
            onChange={(e) => setExtraCurrency(e.target.value)}
          >
            {currencyOptions(extraCurrency).map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
          </TextField>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button size="small" onClick={() => setAddExtraOpen(false)} sx={{ textTransform: 'none' }}>
            {t('cancel')}
          </Button>
          <Button size="small" variant="contained" onClick={handleAddExtra} sx={{ textTransform: 'none' }}>
            {t('add')}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default BomTable;
