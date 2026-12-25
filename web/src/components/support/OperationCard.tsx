/**
 * The card of an operation the assistant named (owner 2026-12-25).  The server built it from the BOM and the orders as the signed-in person: the assistant itself saw
 * none of it.  A draft order is written only by "Create the draft" here; placing, sending, paying, cancelling and deleting stay buttons of the order's own page, which
 * this card only opens.  A choice runs the same operation again with the more exact words, and the answer takes the place of this card.
 */
import { useState } from 'react';
import { Box, Button, CircularProgress, MenuItem, TextField, Typography, type Theme } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { appLinkPath } from '../../lib/appLink';
import { conversationId } from '../../lib/support';
import { groupLeftOut, normalizeOperation, type Operation, type OperationLeft, type OperationLine, type OperationOpen, type OperationOption, type TwoNames } from '../../lib/supportFlow';
import { productionApi, ProductionApiError } from '../../modules/production/api';

const FEW = 8;
const text = { fontSize: 12.5 } as const;
const soft = { fontSize: 12, color: 'var(--text-2)' } as const;
const warn = { fontSize: 12, color: (theme: Theme) => (theme.palette.mode === 'light' ? '#b45309' : '#f59e0b') } as const;
const button = { textTransform: 'none', fontSize: 13 } as const;

export default function OperationCard({ first, lang }: { first: Operation; lang: string }) {
  const { t } = useTranslation('support');
  const zh = lang.toLowerCase().startsWith('zh');
  const [op, setOp] = useState<Operation>(first);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [all, setAll] = useState(false);
  const [made, setMade] = useState<{ order_id: string; number: string } | null>(null);
  const [closed, setClosed] = useState(false);
  const two = (n?: TwoNames) => (n ? (zh ? n.zh || n.en : n.en || n.zh) : '');

  const run = async (step: () => Promise<void>) => {
    setBusy(true); setError('');
    try { await step(); }
    catch (e) {
      const code = e instanceof ProductionApiError ? e.code : null;
      setError(t(`operation.error.${code ?? 'other'}`, { defaultValue: e instanceof Error ? e.message : String(e) }));
    }
    setBusy(false);
  };
  const choose = (o: OperationOption) => run(async () => {
    const die = o.die ?? op.die, config = o.config ?? op.config;
    if (!die || !config) return;
    const next = normalizeOperation(await productionApi.assistantPrepare(die, config, { name: op.name, input: o.input, sid: conversationId() }));
    if (next) setOp(next);
  });
  const create = (card: string, die: string, config: string) => run(async () => { setMade(await productionApi.assistantConfirm(die, config, card)); });
  const dismiss = (card: string, die: string, config: string) => run(async () => { await productionApi.assistantDismiss(die, config, card); setClosed(true); });

  const link = (die: string, config: string, item: string | undefined, label: string) => {
    const href = appLinkPath({ kind: 'production', die, config, tab: 'orders', ...(item ? { item } : {}) });
    return href ? <Button size="small" variant="outlined" component="a" href={href} data-testid="operation-open" sx={{ ...button, alignSelf: 'flex-start' }}>{label}</Button> : null;
  };

  const sum = (l: OperationLine, motors: number, list: string) => {
    if (l.edited) return t('operation.draft.asked', { n: l.qty });
    const base = l.per_order ? t('operation.draft.perOrder', { n: l.qty - l.spares }) : list === 'tooling' ? `${l.per_motor}` : t('operation.draft.perMotor', { per: l.per_motor, motors });
    return `${base}${l.spares ? ` + ${t('operation.draft.spare', { n: l.spares })}` : ''} = ${l.qty}`;
  };
  const lineNotes = (l: OperationLine): string[] => [
    ...(!l.drawing && !l.service ? [t('operation.draft.noDrawing')] : []),
    ...(l.stock > 0 ? [t('operation.draft.inStock', { n: l.stock })] : []),
    ...(l.received > 0 ? [t('operation.draft.received', { n: l.received })] : []),
    ...(l.shop_qty ? [t('operation.draft.shop', { n: l.shop_qty, numbers: (l.shop_orders ?? []).join(', ') })] : []),
    ...(l.marked_on ? [t('operation.draft.marked', { date: l.marked_on })] : []),
  ];
  const left = (rows: OperationLeft[]) => groupLeftOut(rows).map((g) => (
    <Typography key={`${g.reason}${g.number ?? ''}`} data-testid="operation-left" sx={{ ...soft, overflowWrap: 'anywhere' }}>
      {t(`operation.left.${g.reason}`, { number: g.number ?? '', defaultValue: g.reason })}: {g.rows.map((r) => two(r.name) || r.word || '?').join(', ')}
    </Typography>
  ));

  const draft = (d: Extract<Operation, { kind: 'draft' }>) => {
    const shown = all ? d.lines : d.lines.slice(0, FEW);
    const supplier = d.supplier.id ? d.supplier.name : t('operation.draft.noSupplier');
    return (
      <>
        <Typography sx={{ ...text, fontWeight: 700 }}>{t(d.list === 'tooling' ? 'operation.draft.titleTooling' : 'operation.draft.title')}: {two(d.title)}</Typography>
        {d.list !== 'tooling' && <Typography sx={text}>{t('operation.draft.motors')}: <b>{d.motors}</b>{d.motors_from === 'production' ? ` (${t('operation.draft.motorsDefault')})` : ''}</Typography>}
        <Typography sx={text}>{t('operation.draft.supplier')}: <b>{supplier}</b></Typography>
        {d.supplier.why && d.supplier.why !== 'none' && <Typography sx={warn}>{t(d.supplier.asked ? 'operation.draft.supplierAsked' : `operation.draft.supplierWhy.${d.supplier.why}`, { name: d.supplier.asked ?? '' })}</Typography>}
        <Box sx={{ mt: 0.5 }}>
          {shown.map((l) => (
            <Box key={l.part_id} data-testid="operation-line" sx={{ borderTop: '1px solid var(--line-soft)', py: 0.4, display: 'flex', flexWrap: 'wrap', columnGap: 1, justifyContent: 'space-between' }}>
              <Typography sx={{ ...text, fontWeight: 600, overflowWrap: 'anywhere' }}>{two(l.name) || l.part_id}</Typography>
              <Typography sx={{ ...text, whiteSpace: 'nowrap' }}>{sum(l, d.motors, d.list)}</Typography>
              {lineNotes(l).map((n) => <Typography key={n} sx={{ ...warn, flexBasis: '100%' }}>{n}</Typography>)}
            </Box>
          ))}
        </Box>
        {d.lines.length > FEW && !all && <Button size="small" onClick={() => setAll(true)} data-testid="operation-all" sx={button}>{t('operation.draft.showAll', { n: d.lines.length })}</Button>}
        {d.left_out.length > 0 && <Box sx={{ mt: 0.5 }}><Typography sx={{ ...text, fontWeight: 600 }}>{t('operation.left.title')}</Typography>{left(d.left_out)}</Box>}
        <Typography sx={{ ...soft, mt: 0.5 }}>{t(d.stock_read ? 'operation.draft.stockNotSubtracted' : 'operation.draft.stockUnseen')}</Typography>
        {made ? (
          <Box sx={{ mt: 0.75, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
            <Typography data-testid="operation-made" sx={{ ...text, fontWeight: 700 }}>{t('operation.draft.made', { number: made.number })}</Typography>
            {link(d.die, d.config, made.order_id, t('operation.open.order', { number: made.number }))}
          </Box>
        ) : closed ? <Typography sx={{ ...text, mt: 0.75 }}>{t('operation.draft.closed')}</Typography> : (
          <Box sx={{ mt: 0.75, display: 'flex', flexWrap: 'wrap', gap: 1 }}>
            <Button size="small" variant="contained" data-testid="operation-create" disabled={busy} onClick={() => void create(d.id, d.die, d.config)} sx={button}>
              {busy ? <CircularProgress size={14} /> : t('operation.draft.create')}
            </Button>
            <Button size="small" data-testid="operation-dismiss" disabled={busy} onClick={() => void dismiss(d.id, d.die, d.config)} sx={button}>{t('operation.draft.dismiss')}</Button>
          </Box>
        )}
      </>
    );
  };

  const optionText = (o: OperationOption, about: string) => (o.all ? t(about === 'what' ? 'operation.choose.everything' : 'operation.choose.allOfThem', { n: o.all }) : `${two(o.label)}${o.count ? ` (${o.count})` : ''}`);
  const pick = (c: Extract<Operation, { kind: 'choose' }>) => (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t(`operation.choose.${c.about}`, { word: c.word ?? '' })}</Typography>
      {c.about === 'production' ? (
        <TextField select size="small" fullWidth value="" disabled={busy} label={t('operation.choose.productionLabel')} onChange={(e) => void choose(c.options[Number(e.target.value)])}
          inputProps={{ 'data-testid': 'operation-production' }} sx={{ mt: 1 }}>
          {c.options.map((o, i) => <MenuItem key={`${o.die}/${o.config}`} value={String(i)} sx={{ whiteSpace: 'normal' }}>{two(o.label)}{o.note && o.note !== two(o.label) ? ` (${o.note})` : ''}</MenuItem>)}
        </TextField>
      ) : (
        <Box sx={{ mt: 0.5, display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
          {c.options.map((o, i) => <Button key={i} size="small" variant="outlined" data-testid="operation-option" disabled={busy} onClick={() => void choose(o)} sx={button}>{optionText(o, c.about)}</Button>)}
        </Box>
      )}
      {busy && <CircularProgress size={14} sx={{ mt: 0.5 }} />}
    </>
  );

  const openOne = (o: OperationOpen, key?: string) => (
    <Box key={key} sx={{ display: 'flex', flexDirection: 'column', gap: 0.25, mt: 0.5 }}>
      <Typography sx={text}>{two(o.title)}{o.order ? `: ${o.order.number}, ${t(`operation.status.${o.order.status}`, { defaultValue: o.order.status })}` : ''}</Typography>
      {link(o.die, o.config, o.order?.id, o.order ? t('operation.open.order', { number: o.order.number }) : t('operation.open.list'))}
    </Box>
  );
  const orders = (action: string, list: OperationOpen[]) => (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t(`operation.open.${action}`, { defaultValue: t('operation.open.view') })}</Typography>
      {list.map((o, i) => openOne(o, String(i)))}
    </>
  );

  const refused = (r: Extract<Operation, { kind: 'refused' }>) => (
    <>
      <Typography sx={text}>{t(`operation.refused.${r.reason}`, {
        defaultValue: r.message ?? t('operation.refused.failed'), value: r.value ?? '', words: (r.words ?? []).join(', '), categories: (r.categories ?? []).map(two).join(', '),
        field: r.field ? t(`operation.field.${r.field}`, { defaultValue: r.field }) : '', message: r.message ?? '',
      })}</Typography>
      {r.left_out && left(r.left_out)}
    </>
  );

  return (
    <Box data-testid="operation-card" data-kind={op.kind} sx={{ mt: 0.6, border: '1px solid var(--line)', borderLeft: `3px solid ${op.kind === 'refused' ? '#f59e0b' : '#16a34a'}`, borderRadius: 1, p: 0.8, bgcolor: 'var(--panel-2)' }}>
      {op.kind === 'draft' && draft(op)}
      {op.kind === 'choose' && pick(op)}
      {op.kind === 'open' && orders(op.action, [op])}
      {op.kind === 'orders' && orders(op.action, op.orders)}
      {op.kind === 'refused' && refused(op)}
      {error && <Typography role="alert" sx={{ fontSize: 12, color: 'error.main', mt: 0.5 }}>{error}</Typography>}
    </Box>
  );
}
