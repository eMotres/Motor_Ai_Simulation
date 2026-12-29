/**
 * Part Detail Panel (rendered below the BOM table when a row is clicked).
 * Requirement F: Detailed view of a part including drawing preview + download,
 * optional STEP, description, material, spec, quantity per motor/order, revision,
 * linked documents, discussion thread, and (for editors) price + edit controls.
 */
import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  Divider,
  IconButton,
  MenuItem,
  Paper,
  TextField,
  Typography,
} from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import ViewInArIcon from '@mui/icons-material/ViewInAr';
import { useTranslation } from 'react-i18next';
import BilingualText, { BilingualInput, useContentLang } from './BilingualText';
import PartName from './PartName';
import { downloadFile, fileObjectUrl, openFileInNewWindow, ProductionApiError, productionApi } from '../api';
import OrderPriceLink from './OrderPriceLink';
import { DocPreview } from './FilePreview';
import BoardSet from './BoardSet';
import PartStepView from './PartStepView';
import { CategoryField } from './BomCategories';
import FactoryPartHead, { FactoryPartTalk } from './FactoryPartHead';
import { canEditPrices, canEditProcurement, currentPartStepId, fileKindLabelKey, currentPdfDrawings, partFileWarnings, partOrderQty, quantityPatch, viewFileTitle, DEFAULT_CURRENCY, displayText, formatMoney, formatReceiptTime, formatShortDate, getStatusColor, isServicePart, kindLabelKey, makeBilingual, partFamilies } from '../helpers';
import { shopOrderText } from '../shopOrders';
import type {
  CategoriesData,
  CostRow,
  DocumentRec,
  DrawingFile,
  ExtraCost,
  Lang,
  Part,
  ProcurementLine,
  ProdCtx,
  Receipt,
  Thread,
} from '../types';

const PANEL = { bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5 } as const;
const CHIP = { height: 18, fontSize: 10.5, fontWeight: 700, bgcolor: 'var(--panel)', color: 'var(--text-2)' } as const;

export const InlineDrawing: React.FC<{ ctx: ProdCtx; d: DrawingFile; pdf?: DrawingFile }> = ({ ctx, d, pdf }) => {
  const { t } = useTranslation('production');
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (d.kind !== 'png') return;
    let live = true;
    let made: string | null = null;
    fileObjectUrl(ctx.die, ctx.config, d.file_id)
      .then((u) => {
        made = u;
        if (live) setUrl(u);
        else URL.revokeObjectURL(u);
      })
      .catch(() => {});
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [ctx.die, ctx.config, d.file_id, d.kind]);

  return (
    <Box sx={{ width: '100%', display: 'flex', flexDirection: 'column', gap: 0.75, my: 1 }}>
      {url && (
        <Box
          component="img"
          src={url}
          alt={d.name}
          title={t('parts.openFull', 'Open full screen')}
          onClick={() => { const f = pdf ?? d; void openFileInNewWindow(ctx.die, ctx.config, f.file_id, f.kind); }}
          sx={{
            cursor: 'zoom-in',
            width: '100%',
            maxHeight: 520,
            objectFit: 'contain',
            bgcolor: '#ffffff',
            borderRadius: 1.5,
            border: '1px solid var(--line-soft)',
            boxShadow: '0 2px 8px rgba(0,0,0,0.2)',
          }}
        />
      )}
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', px: 0.5 }}>
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{d.name}</Typography>
        <Button
          size="small"
          variant="outlined"
          sx={{ textTransform: 'none', fontSize: 11, py: 0.2 }}
          onClick={() => void downloadFile(ctx.die, ctx.config, d.file_id, d.name)}
        >
          {t('parts.download')} PNG
        </Button>
      </Box>
    </Box>
  );
};

export const DrawingPreview: React.FC<{ ctx: ProdCtx; d: DrawingFile }> = InlineDrawing;

export interface PartDetailPanelProps {
  part: Part;
  ctx: ProdCtx;
  orderQuantity: number;
  allParts?: Part[];
  costRow?: CostRow;
  procurementLine?: ProcurementLine;
  documents?: DocumentRec[];
  threads?: Thread[];
  /** the BOM line is of the whole order: its price is the order's, not one motor's */
  perOrder?: boolean;
  onCostChange?: (partId: string, unitPrice: number | null, currency: string, note: string | null) => void;
  onProcurementSaved?: () => void;
  onChanged: () => void;
  onClose?: () => void;
  /** "Show in 3D": the page opens the 3D tab on this part */
  onShowIn3D?: (partId: string) => void;
  /** BOM categories (editors only, from the server): the category of this part is set here, not in the table */
  categories?: CategoriesData | null;
  onCategoryChanged?: () => void;
  /** the order that holds this part's price */
  onOpenOrder?: (orderId: string) => void;
  /** the factory's panel beside the list: the part's number there; the drawing, its files and the facts come first (FactoryPartHead) */
  side?: string;
  /** the card stands to the right of the list: the drawing and the 3-D view stand side by side only when the card itself is wide enough */
  beside?: boolean;
}

/** A collapsed section of the part panel: one line with the title and a short state, opened on click. */
const PartSection: React.FC<{ title: string; summary: string; testId: string; children: React.ReactNode }> = ({ title, summary, testId, children }) => {
  const [open, setOpen] = useState(false);
  return (
    <Box data-testid={testId} sx={{ borderTop: '1px solid var(--line-soft)', mt: 1.5, pt: 0.75 }}>
      <Box component="button" type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        sx={{ all: 'unset', boxSizing: 'border-box', width: '100%', display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', cursor: 'pointer', py: 0.5 }}>
        <Box component="span" aria-hidden="true" sx={{ width: 12, color: 'var(--text-3)' }}>{open ? '▾' : '▸'}</Box>
        <Typography component="span" sx={{ fontSize: 12.5, fontWeight: 700, color: 'var(--text-1)' }}>{title}</Typography>
        {!open && <Typography component="span" sx={{ fontSize: 11.5, color: 'var(--text-3)' }}>{summary}</Typography>}
      </Box>
      {open && <Box sx={{ mt: 0.75 }}>{children}</Box>}
    </Box>
  );
};

export const PartDetailPanel: React.FC<PartDetailPanelProps> = ({
  part,
  ctx,
  orderQuantity,
  allParts = [],
  costRow,
  perOrder: perOrderLine = false,
  procurementLine,
  documents = [],
  threads = [],
  onCostChange,
  onProcurementSaved,
  onChanged,
  onClose,
  onShowIn3D,
  categories = null,
  onCategoryChanged,
  onOpenOrder,
  side,
  beside = false,
}) => {
  const { t } = useTranslation('production');
  const ui = useContentLang();
  const perOrder = perOrderLine || !!part.per_order;
  const [editing, setEditing] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const pdfDrawings = currentPdfDrawings(part.drawing_files, documents);
  const ownStepId = currentPartStepId(part, documents);
  const [name, setName] = useState('');
  const [desc, setDesc] = useState('');
  const [lang, setLang] = useState<Lang>(ui);
  const [material, setMaterial] = useState('');
  const [spec, setSpec] = useState('');
  const [qty, setQty] = useState('1');
  const [kind, setKind] = useState<Part['kind']>('made');
  const [parentId, setParentId] = useState<string>(part.parent_id || '');
  const [err, setErr] = useState<string | null>(null);

  const canProcure = canEditProcurement(ctx.role);

  const [procSupplier, setProcSupplier] = useState(procurementLine?.supplier || '');
  const [procPo, setProcPo] = useState(procurementLine?.po_number || '');
  const [procLeadDays, setProcLeadDays] = useState(String(procurementLine?.lead_time_days ?? 0));
  const [procOrderedOn, setProcOrderedOn] = useState(procurementLine?.ordered_on || '');
  const [procConfirmedOn, setProcConfirmedOn] = useState(procurementLine?.confirmed_on || '');
  const [procRequestedOn, setProcRequestedOn] = useState(procurementLine?.requested_on || '');
  const [procQtyOrdered, setProcQtyOrdered] = useState(procurementLine?.qty_ordered !== null && procurementLine?.qty_ordered !== undefined ? String(procurementLine.qty_ordered) : '');
  const [procNote, setProcNote] = useState(procurementLine?.note || '');
  const [receipts, setReceipts] = useState<Receipt[]>(procurementLine?.receipts || []);
  const [procBusy, setProcBusy] = useState(false);
  const [procMsg, setProcMsg] = useState<string | null>(null);

  // New receipt form state
  const [showAddReceipt, setShowAddReceipt] = useState(false);
  const [rcptTime, setRcptTime] = useState(() => {
    const d = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
    return d.toISOString().slice(0, 16);
  });
  const [rcptQty, setRcptQty] = useState('');
  const [rcptAccepted, setRcptAccepted] = useState('');
  const [rcptRejected, setRcptRejected] = useState('0');
  const [rcptInspector, setRcptInspector] = useState('');
  const [rcptNote, setRcptNote] = useState('');

  useEffect(() => {
    setParentId(part.parent_id || '');
  }, [part.parent_id]);

  useEffect(() => {
    if (procurementLine) {
      setProcSupplier(procurementLine.supplier || '');
      setProcPo(procurementLine.po_number || '');
      setProcLeadDays(String(procurementLine.lead_time_days ?? 0));
      setProcOrderedOn(procurementLine.ordered_on || '');
      setProcConfirmedOn(procurementLine.confirmed_on || '');
      setProcRequestedOn(procurementLine.requested_on || '');
      setProcQtyOrdered(procurementLine.qty_ordered !== null && procurementLine.qty_ordered !== undefined ? String(procurementLine.qty_ordered) : '');
      setProcNote(procurementLine.note || '');
      setReceipts(procurementLine.receipts || []);
    }
  }, [procurementLine]);

  const saveProcurement = async (newRcpts?: Receipt[]) => {
    setProcBusy(true);
    setProcMsg(null);
    setErr(null);
    try {
      const payload: Partial<ProcurementLine> = {
        supplier: procSupplier.trim(),
        po_number: procPo.trim(),
        lead_time_days: Math.max(0, parseInt(procLeadDays) || 0),
        ordered_on: procOrderedOn.trim() || null,
        need_by: procurementLine?.need_by || null,
        confirmed_on: procConfirmedOn.trim() || null,
        requested_on: procRequestedOn.trim() || null,
        qty_ordered: procQtyOrdered.trim() ? Math.max(0, parseFloat(procQtyOrdered)) : null,
        note: procNote.trim() || null,
        receipts: newRcpts ?? receipts,
      };
      await productionApi.saveProcurementLine(ctx.die, ctx.config, part.id, payload);
      setProcMsg(t('saved'));
      setTimeout(() => setProcMsg(null), 3000);
      onProcurementSaved?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setProcBusy(false);
    }
  };

  const handleRecordReceipt = async () => {
    const q = parseFloat(rcptQty);
    const acc = parseFloat(rcptAccepted);
    const rej = parseFloat(rcptRejected || '0');
    if (isNaN(q) || isNaN(acc) || isNaN(rej) || q <= 0 || acc < 0 || rej < 0) {
      setErr(t('procurement.invalidReceiptQty', 'Please enter valid non-negative quantities.'));
      return;
    }
    if (Math.abs(acc + rej - q) > 1e-4) {
      setErr(t('procurement.mismatchReceipt', 'Accepted + Rejected must equal Total Received Qty.'));
      return;
    }
    const newEntry: Receipt = {
      date: rcptTime ? rcptTime.slice(0, 10) : new Date().toISOString().slice(0, 10),
      timestamp: rcptTime ? (rcptTime.length === 16 ? `${rcptTime}:00` : rcptTime) : undefined,
      qty: q,
      accepted: acc,
      rejected: rej,
      inspector: rcptInspector.trim(),
      note: rcptNote.trim(),
    };
    const nextList = [...receipts, newEntry];
    setReceipts(nextList);
    setShowAddReceipt(false);
    setRcptQty('');
    setRcptAccepted('');
    setRcptRejected('0');
    setRcptInspector('');
    setRcptNote('');
    await saveProcurement(nextList);
  };

  const startEdit = () => {
    setName(displayText(part.name, part.name.src_lang, true).text);
    setDesc(displayText(part.description, part.description.src_lang, true).text);
    setLang(part.name.src_lang);
    setMaterial(part.material_i18n ? (part.material_i18n[ui] || part.material_i18n.zh || part.material) : part.material);
    setSpec(part.spec_i18n ? (part.spec_i18n[ui] || part.spec_i18n.zh || part.spec) : part.spec);
    setQty(String(part.qty_per_motor));
    setKind(part.kind);
    setParentId(part.parent_id || '');
    setErr(null);
    setEditing(true);
  };

  const save = async () => {
    try {
      await productionApi.updatePart(ctx.die, ctx.config, part.id, {
        name: makeBilingual(name, lang),
        description: makeBilingual(desc, lang),
        material,
        spec,
        kind,
        ...quantityPatch(part, qty),
        parent_id: parentId || null,
      });
      setEditing(false);
      onChanged();
    } catch (e) {
      setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
    }
  };

  const remove = async () => {
    if (!window.confirm(t('parts.deleteConfirm'))) return;
    try {
      try {
        await productionApi.deletePart(ctx.die, ctx.config, part.id);
      } catch (e) {
        // its BOM lines go with it only when the editor says so (never a line left pointing at a deleted part)
        if (!(e instanceof ProductionApiError && e.code === 'part_in_bom')) throw e;
        if (!window.confirm(t('parts.deleteWithBom'))) return;
        await productionApi.deletePart(ctx.die, ctx.config, part.id, true);
      }
      onChanged();
      onClose?.();
    } catch (e) {
      setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) }));
    }
  };

  // Material & specification bilingual resolution
  const mat = part.material_i18n ? (part.material_i18n[ui] || part.material_i18n.zh) : part.material;
  const spc = part.spec_i18n ? (part.spec_i18n[ui] || part.spec_i18n.zh) : part.spec;

  // Filter linked documents and the part's thread
  // the factory's panel has the part's drawings and its STEP as buttons already: only the other papers are listed there
  const ownFiles = new Set(side === undefined ? [] : [...part.drawing_files.map((d) => d.file_id), part.optional_step?.file_id ?? '']);
  const linkedDocs = documents.filter((d) => d.part_id === part.id && !ownFiles.has(d.file_id) && (side === undefined || d.status !== 'superseded'));
  const partThread = threads.find((th) => th.part_id === part.id);

  const unitPrice = costRow?.unit_price ?? null;
  const currency = costRow?.currency || DEFAULT_CURRENCY;
  const note = costRow?.note || '';
  const orderTotalParts = partOrderQty(part, orderQuantity);

  const availableAssemblies = allParts.filter((p) => p.kind === 'assembly' && p.id !== part.id);
  const parentPart = allParts.find((p) => p.id === part.parent_id);

  return (
    <Paper sx={{ ...PANEL, p: beside ? 1.5 : 2, position: 'relative', ...(beside ? { containerType: 'inline-size' } : {}) }}>
      {/* Header bar */}
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          {side && <Typography component="span" sx={{ fontSize: 15, fontWeight: 700, color: 'var(--text-0)' }}>{side} ·</Typography>}
          <PartName name={part.name} bold size={15} />
          {side === undefined && <>
          <Chip size="small" label={t(kindLabelKey(part.kind))} sx={CHIP} />
          {parentPart && (
            <Chip
              size="small"
              label={`${t('parts.parentAssembly', 'Sub-assembly')}: ${displayText(parentPart.name, ui).text}`}
              sx={CHIP}
            />
          )}
          <Chip size="small" label={perOrder ? t('bom.perOrder') : `× ${part.qty_per_motor} (${t('parts.qty')})`} sx={CHIP} />
          {(!perOrder || part.per_order) && <Chip size="small" label={`${t('col.orderQty')}: ${orderTotalParts}`} sx={CHIP} />}
          </>}
          <Chip size="small" label={t('parts.revision', { rev: part.revision })} sx={CHIP} />
          {ctx.canEdit && !editing && (
            <>
              <Button size="small" sx={{ textTransform: 'none', fontSize: 11 }} onClick={startEdit}>
                {t('edit')}
              </Button>
              <Button size="small" sx={{ textTransform: 'none', fontSize: 11, color: '#f87171' }} onClick={() => void remove()}>
                {t('remove')}
              </Button>
            </>
          )}
        </Box>
        {onClose && (
          <IconButton size="small" onClick={onClose} aria-label={t('shopOrders.close')} sx={{ color: 'var(--text-3)' }}>
            <CloseIcon fontSize="small" />
          </IconButton>
        )}
      </Box>

      {editing ? (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1, mb: 2 }}>
          <BilingualInput label={t('parts.name')} value={name} lang={lang} onChange={(v, l) => { setName(v); setLang(l); }} />
          <BilingualInput label={t('parts.description')} value={desc} lang={lang} multiline onChange={(v, l) => { setDesc(v); setLang(l); }} />
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            <TextField select size="small" label={t('parts.kind')} value={kind} onChange={(e) => setKind(e.target.value as Part['kind'])} sx={{ width: 140 }}>
              {(['made', 'purchased', 'consumable', 'assembly'] as const).map((k) => (
                <MenuItem key={k} value={k}>{t(`parts.kindValue.${k}`)}</MenuItem>
              ))}
            </TextField>
            {ctx.canEdit && ctx.role !== 'oem' && (
              <TextField
                select
                size="small"
                label={t('parts.parentAssembly', 'Sub-assembly')}
                value={parentId}
                onChange={(e) => setParentId(e.target.value)}
                sx={{ width: 170 }}
              >
                <MenuItem value="">{t('parts.noParent', 'None (Motor root)')}</MenuItem>
                {availableAssemblies.map((a) => (
                  <MenuItem key={a.id} value={a.id}>
                    {displayText(a.name, ui).text}
                  </MenuItem>
                ))}
              </TextField>
            )}
            {!perOrder && <TextField size="small" label={t('parts.qty')} value={qty} onChange={(e) => setQty(e.target.value)} sx={{ width: 100 }} />}
            <TextField size="small" label={t('parts.material')} value={material} onChange={(e) => setMaterial(e.target.value)} sx={{ flex: 1, minWidth: 160 }} />
            <TextField size="small" label={t('parts.spec')} value={spec} onChange={(e) => setSpec(e.target.value)} sx={{ flex: 1, minWidth: 160 }} />
          </Box>
          <Box sx={{ display: 'flex', gap: 1 }}>
            <Button size="small" variant="contained" disabled={!name.trim()} sx={{ textTransform: 'none' }} onClick={() => void save()}>
              {t('save')}
            </Button>
            <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setEditing(false)}>
              {t('cancel')}
            </Button>
          </Box>
        </Box>
      ) : side !== undefined ? (
        <FactoryPartHead ctx={ctx} part={part} documents={documents} lang={ui === 'zh' ? 'zh' : 'en'} spec={spc || ''} kind={t(kindLabelKey(part.kind))} parent={parentPart ? displayText(parentPart.name, ui).text : ''}
          quantity={perOrder ? `${orderTotalParts} (${t('bom.perOrder')})` : t('factory.quantityOf', { total: orderTotalParts, each: part.qty_per_motor })}
          state={[t(`procurement.statusValue.${procurementLine?.status || 'not_ordered'}`, procurementLine?.status || 'not_ordered'), procurementLine?.need_by || procurementLine?.due_on ? `${t('procurement.colDue')} ${formatShortDate(procurementLine?.need_by || procurementLine?.due_on)}` : ''].filter(Boolean).join(', ')}
          onShowIn3D={onShowIn3D && !isServicePart(part) && (ctx.productType ?? 'motor') === 'motor' && partFamilies(part.name.en || '').length > 0 ? () => onShowIn3D(part.id) : undefined} onError={setPdfError} />
      ) : (
        <>
          {/* Material & Spec */}
          {(mat || spc) && (
            <Typography sx={{ fontSize: 12.5, color: 'var(--text-2)', mb: 1 }}>
              {[mat && `${t('bom.material')}: ${mat}`, spc && `${t('bom.spec')}: ${spc}`].filter(Boolean).join(' · ')}
            </Typography>
          )}

          {/* Description */}
          {part.description && (part.description.en || part.description.zh) && (
            <Box sx={{ mb: 1.5, p: 1, bgcolor: 'var(--panel)', borderRadius: 1 }}>
              <BilingualText value={part.description} size={12.5} />
            </Box>
          )}
        </>
      )}

      {categories && ctx.canEdit && <CategoryField ctx={ctx} part={part} data={categories} lang={ui === 'zh' ? 'zh' : 'en'} onChanged={() => { onCategoryChanged?.(); onChanged(); }} onError={setPdfError} />}

      {side !== undefined && pdfError && <Typography role="alert" sx={{ fontSize: 12.5, color: '#dc2626', mt: 0.75 }}>{t('failed', { reason: pdfError })}</Typography>}
      {/* Drawings & 3D Downloads */}
      {side === undefined && <>
      <Divider sx={{ my: 1.5 }} />
      <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-2)', mb: 0.75 }}>
        {t('tabs.documents')} & {t('parts.drawings')}
      </Typography>

      {ctx.canEdit && (() => {
        const { issues: bad, extra } = partFileWarnings(part, allParts, documents);
        return bad.length || extra ? (
          <Alert severity="warning" data-testid="file-name-issues" sx={{ mb: 1, fontSize: 12 }}>
            {bad.map((i) => <Box key={i.code}>{t(`parts.nameCheck.${i.code}`, { files: i.files.join(', '), part: part.name.en || part.id })}</Box>)}
            {extra && extra.drawings.length > 0 && <Box data-testid="extra-drawings">{t('parts.extraCurrent.drawings', { files: extra.drawings.join(', ') })}</Box>}
            {extra && extra.models.length > 0 && <Box data-testid="extra-models">{t('parts.extraCurrent.models', { files: extra.models.join(', ') })}</Box>}
          </Alert>
        ) : null;
      })()}

      {/* PDF downloads first and prominent */}
      {part.drawing_files.filter((d) => d.kind === 'pdf' && !d.stale).length > 0 && (
        <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 1.5 }}>
          {part.drawing_files.filter((d) => d.kind === 'pdf' && !d.stale).map((d) => (
            <Button
              key={d.file_id}
              variant="contained"
              size="small"
              sx={{
                textTransform: 'none',
                fontSize: 12,
                fontWeight: 600,
                bgcolor: '#dc2626',
                color: '#ffffff',
                '&:hover': { bgcolor: '#b91c1c' },
                px: 1.5,
                py: 0.4,
              }}
              onClick={() => void openFileInNewWindow(ctx.die, ctx.config, d.file_id, 'pdf')}
            >
              PDF · {d.name || t('parts.download')}
            </Button>
          ))}
        </Box>
      )}

      {/* the current PDF drawings of THIS part, opened under the buttons (owner 2026-11-30); they load when the row is opened, nothing for a closed row.
          The same file route as the download: who may not download a drawing gets no preview either (the error line shows the server's answer). */}
      {(pdfDrawings.length > 0 || ownStepId) && (
        <Box sx={{ display: 'grid', ...(beside ? { gridTemplateColumns: 'minmax(0, 1fr)', ...(pdfDrawings.length > 0 && ownStepId ? { '@container (min-width: 960px)': { gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)' } } : {}) }
          : { gridTemplateColumns: { xs: '1fr', lg: pdfDrawings.length > 0 && ownStepId ? 'minmax(0, 1fr) minmax(0, 1fr)' : '1fr' } }), gap: 1.5, mb: 1.5, alignItems: 'start' }}>
          {pdfDrawings.length > 0 && (
            <Box data-testid="part-pdf-previews" sx={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 }}>
              {pdfDrawings.map((d) => (
                <DocPreview key={d.file_id} ctx={ctx} doc={{ file_id: d.file_id, name: viewFileTitle(d.file_id, part, documents, t('parts.download')) }} onError={setPdfError} />
              ))}
              {pdfError && <Typography role="alert" sx={{ fontSize: 11, color: '#f87171' }}>{t('failed', { reason: pdfError })}</Typography>}
            </Box>
          )}
          {ownStepId && <PartStepView ctx={ctx} fileId={ownStepId} title={viewFileTitle(ownStepId, part, documents, part.name.en || part.name.zh || part.id)} />}
        </Box>
      )}

      </>}

      {/* the cutting files (DXF), each labelled by its kind: one current file per kind (owner 2026-12-04) */}
      {part.drawing_files.some((d) => d.kind === 'dxf' && !d.stale) && (
        <Box data-testid="part-dxf-files" sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 1.5 }}>
          {part.drawing_files.filter((d) => d.kind === 'dxf' && !d.stale).map((d) => (
            <Button key={d.file_id} size="small" variant="outlined" sx={{ textTransform: 'none', fontSize: 12 }}
              onClick={() => void downloadFile(ctx.die, ctx.config, d.file_id, d.name)}>
              {t(`parts.fileKind.${fileKindLabelKey(d.name)}`)} · {d.name || t('parts.download')}
            </Button>
          ))}
        </Box>
      )}

      {/* the drawings; the part's 3-D view lives in the 3D tab (owner 2026-11-25) */}
      {side === undefined && <>
      <Box sx={{ display: 'flex', gap: 2, alignItems: 'flex-start', flexWrap: 'wrap' }}>
        <Box sx={{ flex: '1 1 480px', minWidth: 0 }}>
          {part.drawing_files.filter((d) => d.kind === 'png' && !d.stale).map((d) => {
            // a click on the picture opens the drawing full screen: its PDF (same name) when there is one, else the PNG
            const stem = d.name.replace(/\.png$/i, '');
            const pdf = part.drawing_files.find((x) => x.kind === 'pdf' && x.name.replace(/\.pdf$/i, '') === stem);
            return (
              <Box key={d.file_id}>
                <Chip size="small" label={t(`parts.fileKind.${fileKindLabelKey(d.name)}`)} sx={{ ...CHIP, mb: 0.5 }} />
                <InlineDrawing ctx={ctx} d={d} pdf={pdf} />
              </Box>
            );
          })}
          {part.drawing_files.filter((d) => !d.stale).length === 0 && (
            <Typography sx={{ fontSize: 11.5, color: 'var(--text-4)', mb: 1 }}>{t('parts.noDrawings')}</Typography>
          )}
        </Box>
      </Box>

      <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap', mt: 1 }}>
        {part.optional_step && !part.optional_step.stale && (
          <Button
            size="small"
            variant="outlined"
            sx={{ textTransform: 'none', fontSize: 11, py: 0.25 }}
            onClick={() => void downloadFile(ctx.die, ctx.config, part.optional_step!.file_id, `${part.id}.step`)}
          >
            {t('parts.partStep')}
          </Button>
        )}
        {onShowIn3D && !isServicePart(part) && (ctx.productType ?? 'motor') === 'motor' && partFamilies(part.name.en || '').length > 0 && (
          <Button size="small" variant="outlined" startIcon={<ViewInArIcon sx={{ fontSize: 16 }} />} data-testid="show-in-3d"
            sx={{ textTransform: 'none', fontSize: 11, py: 0.25 }} onClick={() => onShowIn3D(part.id)}>
            {t('tab3d.show')}
          </Button>
        )}
      </Box>

      </>}

      {ctx.canEdit && (part.category === 'board' || categories?.parts[part.id]?.effective === 'board') && (
        <PartSection title={t('boards.title')} summary="" testId="part-board"><BoardSet ctx={ctx} partId={part.id} /></PartSection>
      )}

      {/* Linked Documents */}
      {linkedDocs.length > 0 && (
        <>
          <Divider sx={{ my: 1.5 }} />
          <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-2)', mb: 0.5 }}>
            {t('parts.linkedDocs', 'Linked documents')}
          </Typography>
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            {linkedDocs.map((doc) => (
              <Button
                key={doc.id}
                size="small"
                variant="outlined"
                sx={{ textTransform: 'none', fontSize: 11, py: 0.25 }}
                onClick={() => void downloadFile(ctx.die, ctx.config, doc.file_id, doc.name)}
              >
                {doc.name}
              </Button>
            ))}
          </Box>
        </>
      )}

      {/* Part Discussion */}
      {side !== undefined ? <FactoryPartTalk ctx={ctx} partId={part.id} thread={partThread} lang={ui === 'zh' ? 'zh' : 'en'} onSent={onChanged} /> : <>
      <Divider sx={{ my: 1.5 }} />
      <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-2)', mb: 0.5 }}>
        {t('tabs.discussion')}
      </Typography>

      {/* Thread messages if any */}
      {partThread && partThread.messages.length > 0 ? (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, mb: 1 }}>
          {partThread.messages.map((m) => (
            <Box key={m.id} sx={{ p: 1, bgcolor: 'var(--panel)', borderRadius: 1 }}>
              <Typography sx={{ fontSize: 11, color: 'var(--text-3)', mb: 0.25 }}>
                {m.author_email} · {m.created_at.slice(0, 16).replace('T', ' ')}
              </Typography>
              <BilingualText value={m.text} chat size={12} />
            </Box>
          ))}
        </Box>
      ) : (
        <Typography sx={{ fontSize: 11.5, color: 'var(--text-4)', mb: 1 }}>
          {t('parts.noThreads', 'No discussions for this part.')}
        </Typography>
      )}
      </>}

      {/* Cost, procurement and receipts come after the drawings and files, each collapsed to one line (owner 2026-12-03) */}
      {canEditPrices(ctx.role, ctx.canEdit, ctx.canOrder) && onCostChange && (
        <PartSection key={`${part.id}-section-cost`} testId="section-cost" title={t('costs.summaryTitle')} summary={unitPrice !== null ? formatMoney(unitPrice, currency) : t('costs.missing')}>
          <Box sx={{ my: 1.5, p: 1.25, bgcolor: 'var(--panel)', borderRadius: 1 }}>
            <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap', alignItems: 'center' }}>
              <TextField
                size="small"
                type="number"
                label={`${t(perOrder ? 'bom.orderPrice' : 'bom.unitPrice')} (${currency})`}
                value={unitPrice !== null ? unitPrice : ''}
                placeholder={t('costs.missing')}
                disabled={!!costRow?.order_lock}
                onChange={(e) => {
                  const val = e.target.value.trim();
                  const num = val === '' ? null : Number(val);
                  onCostChange(part.id, num !== null && !isNaN(num) ? num : null, currency, note);
                }}
                sx={{ width: 140 }}
              />
              <TextField
                select
                size="small"
                label={t('bom.currency')}
                value={currency}
                disabled={!!costRow?.order_lock}
                onChange={(e) => onCostChange(part.id, unitPrice, e.target.value, note)}
                sx={{ width: 90 }}
              >
                <MenuItem value="CNY">CNY</MenuItem>
                <MenuItem value="USD">USD</MenuItem>
                <MenuItem value="EUR">EUR</MenuItem>
              </TextField>
              {costRow?.order_lock && <OrderPriceLink lock={costRow.order_lock} onOpen={onOpenOrder} />}
              <TextField
                size="small"
                label={t('bom.note')}
                value={note}
                placeholder="e.g. includes fasteners"
                onChange={(e) => onCostChange(part.id, unitPrice, currency, e.target.value)}
                sx={{ flex: 1, minWidth: 160 }}
              />
              {unitPrice !== null && !perOrder && (
                <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>
                  {t('bom.lineTotal', { count: orderQuantity })}: {formatMoney(unitPrice * orderQuantity, currency)}
                </Typography>
              )}
            </Box>
          </Box>
        </PartSection>
      )}
      <PartSection key={`${part.id}-section-procurement`} testId="section-procurement" title={t('procurement.blockTitle', 'Procurement & Incoming Inspection')}
        summary={[t(`procurement.statusValue.${procurementLine?.status || 'not_ordered'}`, procurementLine?.status || 'not_ordered'),
          t('procurement.receivedShort', { received: procurementLine?.received_qty ?? 0, needed: procurementLine?.qty_needed ?? orderTotalParts })].join(' · ')}>
        {/* Procurement & Quality Inspection Block */}
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1, flexWrap: 'wrap', gap: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography sx={{ fontSize: 13, fontWeight: 700, color: 'var(--text-1)' }}>
              {t('procurement.blockTitle', 'Procurement & Incoming Inspection')}
            </Typography>
            {procurementLine?.status && (
              <Chip
                size="small"
                label={t(`procurement.statusValue.${procurementLine.status}`, procurementLine.status)}
                sx={{
                  height: 20,
                  fontSize: 10.5,
                  fontWeight: 600,
                  bgcolor: getStatusColor(procurementLine.status).bg,
                  color: getStatusColor(procurementLine.status).text,
                  border: `1px solid ${getStatusColor(procurementLine.status).border}`,
                }}
              />
            )}
            {procurementLine?.has_quality_issue && (
              <Chip
                size="small"
                label={t('procurement.qualityIssue', 'Quality Issue (Rejections)')}
                sx={{ height: 20, fontSize: 10.5, fontWeight: 600, bgcolor: 'rgba(239, 68, 68, 0.15)', color: '#ef4444', border: '1px solid rgba(239, 68, 68, 0.4)' }}
              />
            )}
          </Box>

          {canProcure && (
            <Button
              size="small"
              variant="contained"
              disabled={procBusy}
              onClick={() => void saveProcurement()}
              sx={{ textTransform: 'none', fontSize: 12, height: 26 }}
            >
              {procBusy ? t('saving') : t('procurement.saveLine', 'Save Procurement')}
            </Button>
          )}
        </Box>

        {procMsg && <Alert severity="success" sx={{ mb: 1, py: 0.25, fontSize: 12 }}>{procMsg}</Alert>}

        {/* Procurement PO Fields */}
        <Box sx={{ p: 1.5, bgcolor: 'var(--panel)', borderRadius: 1.5, mb: 1.5, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap' }}>
            <TextField
              size="small"
              label={t('procurement.supplier', 'Supplier')}
              value={procSupplier}
              disabled={!canProcure}
              onChange={(e) => setProcSupplier(e.target.value)}
              sx={{ flex: 1.5, minWidth: 160 }}
              placeholder="e.g. Baosteel / Guangdong Magnet"
            />
            <TextField
              size="small"
              label={t('procurement.poNumber', 'PO Number')}
              value={procPo}
              disabled={!canProcure}
              onChange={(e) => setProcPo(e.target.value)}
              sx={{ flex: 1, minWidth: 130 }}
              placeholder="e.g. PO-2026-088"
            />
            <TextField
              size="small"
              type="number"
              label={t('procurement.leadTimeDays', 'Lead Time (days)')}
              value={procLeadDays}
              disabled={!canProcure}
              onChange={(e) => setProcLeadDays(e.target.value)}
              sx={{ width: 120 }}
            />
            <TextField
              size="small"
              type="number"
              label={t('procurement.qtyOrdered', 'Qty Ordered (override)')}
              value={procQtyOrdered}
              disabled={!canProcure}
              onChange={(e) => setProcQtyOrdered(e.target.value)}
              placeholder={String(orderTotalParts)}
              sx={{ width: 150 }}
            />
          </Box>

          <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap' }}>
            <TextField
              size="small"
              type="date"
              InputLabelProps={{ shrink: true }}
              label={t('procurement.orderedOn', 'Ordered Date')}
              value={procOrderedOn}
              disabled={!canProcure}
              onChange={(e) => setProcOrderedOn(e.target.value)}
              sx={{ width: 140 }}
            />
            <TextField
              size="small"
              type="date"
              InputLabelProps={{ shrink: true }}
              label={t('procurement.confirmedOn', 'Supplier Promised')}
              value={procConfirmedOn}
              disabled={!canProcure}
              onChange={(e) => setProcConfirmedOn(e.target.value)}
              sx={{ width: 150 }}
            />
            <TextField
              size="small"
              InputLabelProps={{ shrink: true }}
              label={t('procurement.colReceived', 'Received')}
              value={procurementLine?.received_on ? formatReceiptTime(procurementLine.received_on) : ''}
              disabled
              placeholder={t('procurement.receivedPending', 'Empty until complete')}
              sx={{ width: 175, '& .MuiInputBase-input': { color: procurementLine?.received_on ? '#10b981' : undefined } }}
            />
            <TextField
              size="small"
              label={t('procurement.note', 'Procurement Note')}
              value={procNote}
              disabled={!canProcure}
              onChange={(e) => setProcNote(e.target.value)}
              placeholder="e.g. Includes express air freight"
              sx={{ flex: 1, minWidth: 180 }}
            />
          </Box>

          {/* Derived Dates info */}
          <Box sx={{ display: 'flex', gap: 2, flexWrap: 'wrap', pt: 0.5, fontSize: 11.5, color: 'var(--text-3)' }}>
            {procurementLine?.need_by && (
              <span>
                {t('procurement.needBy', 'Need By (Assembly)')}: <strong style={{ color: 'var(--text-1)' }}>{procurementLine.need_by}</strong>
              </span>
            )}
            {procurementLine?.order_by && (
              <span>
                {t('procurement.orderBy', 'MRP Order By')}: <strong style={{ color: procurementLine.is_to_order ? '#f97316' : 'var(--text-1)' }}>{procurementLine.order_by}</strong>
              </span>
            )}
            {procurementLine?.expected_arrival && (
              <span>
                {t('procurement.expectedArrival', 'Expected Arrival')}: <strong style={{ color: procurementLine.is_late ? '#ef4444' : procurementLine.is_at_risk ? '#f59e0b' : 'var(--text-1)' }}>{procurementLine.expected_arrival}</strong>
              </span>
            )}
            <span>
              {t('procurement.receivedSummary', 'Received')}: <strong style={{ color: procurementLine?.status === 'received' ? '#10b981' : 'var(--text-1)' }}>{procurementLine?.received_qty ?? 0} / {procurementLine?.qty_needed ?? orderTotalParts}</strong>
            </span>
            {procurementLine?.shop && (
              <span data-testid="card-covered">
                {t('procurement.covered')}: <strong style={{ color: procurementLine.shop.covered ? 'var(--text-1)' : '#f97316' }}>{procurementLine.shop.covered_qty} / {procurementLine.qty_needed ?? orderTotalParts}</strong>
              </span>
            )}
            {procurementLine?.shop?.orders.map((o, k) => (
              <span key={k} data-testid="card-shop-order">
                {t('procurement.shopOrder')}: <strong style={{ color: 'var(--text-1)' }}>{shopOrderText(t, o)}</strong>
              </span>
            ))}
          </Box>
        </Box>
      </PartSection>
      <PartSection key={`${part.id}-section-receipts`} testId="section-receipts" title={t('procurement.receiptsTitle', 'Goods Receipts & Incoming Inspection (Partial Deliveries)')}
        summary={receipts.length ? t('procurement.receiptsCount', { count: receipts.length }) : t('procurement.noReceipts', 'No receipts recorded yet.')}>
        {/* Incoming Inspection & Receipts Table */}
        <Box sx={{ mb: 1.5 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.75 }}>
            <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-2)' }}>
              {t('procurement.receiptsTitle', 'Goods Receipts & Incoming Inspection (Partial Deliveries)')}
            </Typography>
            {canProcure && !showAddReceipt && (
              <Button
                size="small"
                onClick={() => setShowAddReceipt(true)}
                sx={{ textTransform: 'none', fontSize: 11.5, py: 0.2 }}
              >
                + {t('procurement.addReceipt', 'Record Incoming Receipt')}
              </Button>
            )}
          </Box>

          {receipts.length > 0 ? (
            <Box sx={{ border: '1px solid var(--line-soft)', borderRadius: 1, overflow: 'hidden', mb: 1 }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
                <thead>
                  <tr style={{ background: 'var(--panel)', color: 'var(--text-3)', textAlign: 'left' }}>
                    <th style={{ padding: '6px 10px' }}>{t('procurement.rcptTimestamp', 'Date & Time')}</th>
                    <th style={{ padding: '6px 10px', textAlign: 'right' }}>{t('procurement.rcptQty', 'Delivered')}</th>
                    <th style={{ padding: '6px 10px', textAlign: 'right' }}>{t('procurement.rcptAccepted', 'Accepted')}</th>
                    <th style={{ padding: '6px 10px', textAlign: 'right' }}>{t('procurement.rcptRejected', 'Rejected')}</th>
                    <th style={{ padding: '6px 10px' }}>{t('procurement.rcptInspector', 'Inspector')}</th>
                    <th style={{ padding: '6px 10px' }}>{t('procurement.rcptNote', 'Inspection Note')}</th>
                  </tr>
                </thead>
                <tbody>
                  {receipts.map((rcpt, idx) => (
                    <tr key={idx} style={{ borderTop: '1px solid var(--line-soft)' }}>
                      <td style={{ padding: '5px 10px', whiteSpace: 'nowrap' }}>{formatReceiptTime(rcpt.timestamp || rcpt.date)}</td>
                      <td style={{ padding: '5px 10px', textAlign: 'right' }}>{rcpt.qty}</td>
                      <td style={{ padding: '5px 10px', textAlign: 'right', color: '#10b981', fontWeight: 600 }}>{rcpt.accepted}</td>
                      <td style={{ padding: '5px 10px', textAlign: 'right', color: rcpt.rejected > 0 ? '#ef4444' : 'var(--text-4)' }}>{rcpt.rejected}</td>
                      <td style={{ padding: '5px 10px', color: 'var(--text-3)' }}>{rcpt.inspector || '—'}</td>
                      <td style={{ padding: '5px 10px', color: 'var(--text-3)' }}>{rcpt.note || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Box>
          ) : (
            <Typography sx={{ fontSize: 11.5, color: 'var(--text-4)', mb: 1 }}>
              {t('procurement.noReceipts', 'No receipts recorded yet.')}
            </Typography>
          )}

          {/* Add Receipt Sub-form */}
          {showAddReceipt && canProcure && (
            <Box sx={{ p: 1.5, bgcolor: 'var(--panel)', border: '1px solid var(--line-soft)', borderRadius: 1.5, mb: 1, display: 'flex', flexDirection: 'column', gap: 1 }}>
              <Typography sx={{ fontSize: 11.5, fontWeight: 700, color: '#38bdf8' }}>
                {t('procurement.recordInspection', 'New Incoming Goods Receipt')}
              </Typography>
              <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                <TextField
                  size="small"
                  type="datetime-local"
                  InputLabelProps={{ shrink: true }}
                  label={t('procurement.rcptTimestamp', 'Date & Time')}
                  value={rcptTime}
                  onChange={(e) => setRcptTime(e.target.value)}
                  sx={{ width: 195 }}
                />
                <TextField
                  size="small"
                  type="number"
                  label={t('procurement.rcptQty', 'Total Qty')}
                  value={rcptQty}
                  onChange={(e) => {
                    setRcptQty(e.target.value);
                    if (!rcptAccepted) setRcptAccepted(e.target.value);
                  }}
                  sx={{ width: 100 }}
                />
                <TextField
                  size="small"
                  type="number"
                  label={t('procurement.rcptAccepted', 'Accepted')}
                  value={rcptAccepted}
                  onChange={(e) => setRcptAccepted(e.target.value)}
                  sx={{ width: 100 }}
                />
                <TextField
                  size="small"
                  type="number"
                  label={t('procurement.rcptRejected', 'Rejected')}
                  value={rcptRejected}
                  onChange={(e) => setRcptRejected(e.target.value)}
                  sx={{ width: 100 }}
                />
                <TextField
                  size="small"
                  label={t('procurement.rcptInspector', 'Inspector')}
                  value={rcptInspector}
                  onChange={(e) => setRcptInspector(e.target.value)}
                  placeholder="QC Inspector"
                  sx={{ width: 130 }}
                />
                <TextField
                  size="small"
                  label={t('procurement.rcptNote', 'Inspection Note')}
                  value={rcptNote}
                  onChange={(e) => setRcptNote(e.target.value)}
                  placeholder="Pass / Scratches noted"
                  sx={{ flex: 1, minWidth: 160 }}
                />
              </Box>
              <Box sx={{ display: 'flex', gap: 1, justifyContent: 'flex-end', mt: 0.5 }}>
                <Button size="small" onClick={() => setShowAddReceipt(false)} sx={{ textTransform: 'none', fontSize: 11.5 }}>
                  {t('cancel')}
                </Button>
                <Button size="small" variant="contained" onClick={handleRecordReceipt} sx={{ textTransform: 'none', fontSize: 11.5 }}>
                  {t('procurement.confirmReceipt', 'Save Receipt & Inspection')}
                </Button>
              </Box>
            </Box>
          )}
        </Box>
      </PartSection>

      {err && <Alert severity="error" sx={{ mt: 1.5, fontSize: 12 }}>{err}</Alert>}
    </Paper>
  );
};

export interface ExtraDetailPanelProps {
  extra: ExtraCost;
  currency?: string;
  onClose?: () => void;
}

export const ExtraDetailPanel: React.FC<ExtraDetailPanelProps> = ({
  extra,
  currency = DEFAULT_CURRENCY,
  onClose,
}) => {
  const ui = useContentLang();
  const name = ui === 'zh' ? (extra.name.zh || extra.name.en) : (extra.name.en || extra.name.zh);

  return (
    <Paper sx={{ ...PANEL, p: 2, position: 'relative' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
          <Typography sx={{ fontSize: 15, fontWeight: 700, color: 'var(--text-0)' }}>
            {name}
          </Typography>
          <Typography sx={{ fontSize: 14, fontWeight: 600, color: '#38bdf8' }}>
            {formatMoney(extra.amount, currency)}
          </Typography>
        </Box>
        {onClose && (
          <IconButton size="small" onClick={onClose} sx={{ color: 'var(--text-3)' }}>
            <CloseIcon fontSize="small" />
          </IconButton>
        )}
      </Box>
    </Paper>
  );
};

export default PartDetailPanel;
