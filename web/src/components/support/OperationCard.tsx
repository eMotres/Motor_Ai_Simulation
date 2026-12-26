/**
 * The card of an operation the assistant named (owner 2026-12-25).  The server built it from the BOM and the orders as the signed-in person: the assistant itself saw
 * none of it.  A draft order is made or changed only by the button here; placing, sending, paying, cancelling and deleting stay buttons of the order's own page, which
 * this card only opens.  The file set of a circuit board, the shop's number of an order, a goods receipt and the fields of a production (schedule, checklist, a part, the
 * number of motors), of a project and of their files are written by the same press.  A message is only text: the person puts it into the page and sends it there.  A place is only opened.  A choice runs the same operation again with the more exact words, and the answer takes the place of this card.
 */
import { lazy, Suspense, useState, type ReactNode } from 'react';
import { Box, Button, CircularProgress, MenuItem, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { appLinkPath, type ProjectViewId } from '../../lib/appLink';
import { setLocale } from '../../i18n/persist';
import { watchChunkImport } from '../../lib/chunkReload';
import { keepPrepared } from '../../lib/preparedMessage';
import { conversationId } from '../../lib/support';
import { groupLeftOut, normalizeOperation, type AssistantMade, type OwnTab, type Operation, type OperationChange, type OperationInput, type OperationLeft, type OperationLine, type OperationOpen, type OperationOption, type OperationRow, type OperationSpec, type TwoNames } from '../../lib/supportFlow';
import { developmentApi, DevelopmentApiError } from '../../modules/development/api';
import { productionApi, ProductionApiError } from '../../modules/production/api';
import { boardQuestions } from '../../modules/production/boardSets';
import type { BoardAnswer, BoardQuestion } from '../../modules/production/types';
import { button, soft, text, warn } from './cardStyles';
import TranslatedWords from './TranslatedWords';

const boardCards = watchChunkImport(() => import('./BoardCards'));
const BoardSetCard = lazy(() => boardCards().then((m) => ({ default: m.BoardSetCard })));
const BoardCheckCard = lazy(() => boardCards().then((m) => ({ default: m.BoardCheckCard })));
const BoardAnswers = lazy(() => boardCards().then((m) => ({ default: m.BoardAnswers })));
const PageCard = lazy(watchChunkImport(() => import('./PageCard')));

const FEW = 8;
/** choices that may be long: a list to open, not a row of buttons */
const PLACES = ['production', 'project', 'message_place', 'listed', 'not_found_listed', 'project_above', 'not_found_project_above', 'digest', 'not_found_digest'];
type Place = { die?: string; config?: string; project_id?: string; own?: boolean };
const isOwn = (m: AssistantMade): m is Extract<AssistantMade, { tab: OwnTab }> => 'tab' in m && ['list', 'new_project', 'directory', 'tickets', 'mine'].includes(m.tab);
const codeOf = (e: unknown): string | null => {
  if (e instanceof ProductionApiError) return e.code;
  const code = e instanceof DevelopmentApiError ? (e.body as { detail?: { code?: unknown } } | null)?.detail?.code : null;
  return typeof code === 'string' ? code : null;
};

/** `onTab`: a tab of the application was opened behind the chat, which covers it on a phone */
export default function OperationCard({ first, lang, onTab }: { first: Operation; lang: string; onTab?: () => void }) {
  const { t, i18n } = useTranslation('support');
  const zh = lang.toLowerCase().startsWith('zh');
  const [op, setOp] = useState<Operation>(first);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [all, setAll] = useState(false);
  const [made, setMade] = useState<AssistantMade | null>(null);
  /** the boards a person answers for before the draft is made, and what was answered already */
  const [asking, setAsking] = useState<{ questions: BoardQuestion[]; given: Record<string, BoardAnswer> } | null>(null);
  const [closed, setClosed] = useState(false);
  /** the card whose translated text the person is changing: it is saved only after the corrected text was taken */
  const [correcting, setCorrecting] = useState('');
  const [copied, setCopied] = useState(false);
  const two = (n?: TwoNames) => (n ? (zh ? n.zh || n.en : n.en || n.zh) : '');

  const run = async (step: () => Promise<void>) => {
    setBusy(true); setError('');
    try { await step(); }
    catch (e) {
      setError(t(`operation.error.${codeOf(e) ?? 'other'}`, { defaultValue: e instanceof Error ? e.message : String(e) }));
    }
    setBusy(false);
  };
  const choose = (o: OperationOption, name = op.name) => run(async () => {
    const at: Place = o.project_id || o.die ? o : op, body = { name, input: o.input, sid: conversationId() };
    if (!op.own && !at.project_id && !(at.die && at.config)) return;
    const next = normalizeOperation(op.own ? await developmentApi.assistantPrepareOwn(body) : at.project_id ? await developmentApi.assistantPrepare(at.project_id, body) : await productionApi.assistantPrepare(at.die!, at.config!, body));
    if (next) { setOp(next); setAll(false); }
  });
  const create = (card: string, at: Place, given?: Record<string, BoardAnswer>) => {
    if (op.kind === 'draft' && op.boards?.length && !given) { setError(''); setAsking({ questions: op.boards, given: {} }); return Promise.resolve(); }
    return run(async () => {
      try { setMade(at.own ? takeOver(await developmentApi.assistantConfirmOwn(card)) : at.project_id ? await developmentApi.assistantConfirm(at.project_id, card) : await productionApi.assistantConfirm(at.die!, at.config!, card, given)); setAsking(null); }
      catch (e) {
        const questions = boardQuestions(e);
        setAsking(questions && { questions, given: given ?? {} });
        if (!questions) throw e;
      }
    });
  };
  /** the language is saved already: the page only takes it over */
  const takeOver = (m: AssistantMade) => { if ('locale' in m && (m.locale === 'en' || m.locale === 'zh-CN')) void setLocale(i18n, m.locale, { remote: false }); return m; };
  const dismiss = (card: string, at: Place) => run(async () => {
    await (at.own ? developmentApi.assistantDismissOwn(card) : at.project_id ? developmentApi.assistantDismiss(at.project_id, card) : productionApi.assistantDismiss(at.die!, at.config!, card));
    setClosed(true);
  });

  const openButton = (href: string | null, label: string, before?: () => void) => (href
    ? <Button size="small" variant={before ? 'contained' : 'outlined'} component="a" href={href} onClick={before} data-testid="operation-open" sx={{ ...button, alignSelf: 'flex-start' }}>{label}</Button> : null);
  const link = (die: string, config: string, tab: 'orders' | 'bom' | 'timeline' | 'checklist' | 'documents' | 'discussion' | 'tests', item: string | undefined, label: string) =>
    openButton(appLinkPath({ kind: 'production', die, config, tab, ...(item ? { item } : {}) }), label);
  const projectLink = (id: string, view: ProjectViewId | '') => openButton(appLinkPath({ kind: 'project', id, ...(view ? { view } : {}) }), t(`operation.open.${view || 'project'}`));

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

  const supplierWarning = (s: { why: string; asked?: string }) => (s.why && s.why !== 'none'
    ? <Typography sx={warn}>{t(s.asked ? 'operation.draft.supplierAsked' : `operation.draft.supplierWhy.${s.why}`, { name: s.asked ?? '' })}</Typography> : null);
  const showAll = (n: number) => (n > FEW && !all ? <Button size="small" onClick={() => setAll(true)} data-testid="operation-all" sx={button}>{t('operation.draft.showAll', { n })}</Button> : null);
  /** the positions of a card, each with its quantity on the right and its notes below */
  const positions = <L extends { part_id: string; name: TwoNames }>(lines: L[], quantity: (l: L) => string, notes: (l: L) => string[]) => (
    <Box sx={{ mt: 0.5 }}>
      {(all ? lines : lines.slice(0, FEW)).map((l) => (
        <Box key={l.part_id} data-testid="operation-line" sx={{ borderTop: '1px solid var(--line-soft)', py: 0.4, display: 'flex', flexWrap: 'wrap', columnGap: 1, justifyContent: 'space-between' }}>
          <Typography sx={{ ...text, fontWeight: 600, overflowWrap: 'anywhere' }}>{two(l.name) || l.part_id}</Typography>
          <Typography sx={text}>{quantity(l)}</Typography>
          {notes(l).map((n) => <Typography key={n} sx={{ ...warn, flexBasis: '100%' }}>{n}</Typography>)}
        </Box>
      ))}
      {showAll(lines.length)}
    </Box>
  );
  const openOwn = (m: Extract<AssistantMade, { tab: OwnTab }>) => {
    if (m.project_id) return projectLink(m.project_id, '');
    if (m.die && m.config) return openButton(appLinkPath({ kind: 'production', die: m.die, config: m.config }), t('operation.open.production'));
    return m.tab === 'directory' ? openButton(`${zh ? '/zh-cn' : ''}/?tab=admin&section=directory`, t('operation.open.directory')) : null;
  };
  const openMade = ({ name, die = '', config = '', project_id }: Place & { name: string }, m: AssistantMade) => {
    if ('part_id' in m) return link(die, config, 'bom', m.part_id, t('operation.open.bom'));
    if ('order_id' in m) return link(die, config, 'orders', m.order_id, t('operation.open.order', { number: m.number }));
    if (isOwn(m)) return openOwn(m);
    if (project_id) return projectLink(project_id, m.tab === 'motors' || m.tab === 'documents' || m.tab === 'specification' ? m.tab : '');
    if (m.tab === '' || m.tab === 'motors' || m.tab === 'stock' || m.tab === 'specification') return null;
    const item = m.tab === 'bom' || name === 'order.prices' ? m.item : '';                      // the id of a shop order opens nothing
    return link(die, config, m.tab, item || undefined, t(m.tab === 'orders' ? 'operation.open.list' : `operation.open.${m.tab}`));
  };
  /** the person's press: what the card shows is written, or it is closed */
  const press = (d: { id: string; name: string } & Place, words: { save: string; leave: string; made: string; closed: string }) => (made ? (
    <Box sx={{ mt: 0.75, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Typography data-testid="operation-made" sx={{ ...text, fontWeight: 700 }}>{words.made}</Typography>
      {openMade(d, made)}
    </Box>
  ) : closed ? <Typography sx={{ ...text, mt: 0.75 }}>{words.closed}</Typography> : (
    <Box sx={{ mt: 0.75, display: 'flex', flexWrap: 'wrap', gap: 1 }}>
      <Button size="small" variant="contained" data-testid="operation-create" disabled={busy || correcting === d.id} onClick={() => void create(d.id, d)} sx={button}>
        {busy ? <CircularProgress size={14} /> : words.save}
      </Button>
      <Button size="small" data-testid="operation-dismiss" disabled={busy} onClick={() => void dismiss(d.id, d)} sx={button}>{words.leave}</Button>
    </Box>
  ));
  const stock = (read: boolean) => <Typography sx={{ ...soft, mt: 0.5 }}>{t(read ? 'operation.draft.stockNotSubtracted' : 'operation.draft.stockUnseen')}</Typography>;

  const draft = (d: Extract<Operation, { kind: 'draft' }>) => (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t(d.list === 'tooling' ? 'operation.draft.titleTooling' : 'operation.draft.title')}: {two(d.title)}</Typography>
      {d.list !== 'tooling' && <Typography sx={text}>{t('operation.draft.motors')}: <b>{d.motors}</b>{d.motors_from === 'production' ? ` (${t('operation.draft.motorsDefault')})` : ''}</Typography>}
      <Typography sx={text}>{t('operation.draft.supplier')}: <b>{d.supplier.id ? d.supplier.name : t('operation.draft.noSupplier')}</b></Typography>
      {supplierWarning(d.supplier)}
      {positions(d.lines, (l) => sum(l, d.motors, d.list), lineNotes)}
      {d.left_out.length > 0 && <Box sx={{ mt: 0.5 }}><Typography sx={{ ...text, fontWeight: 600 }}>{t('operation.left.title')}</Typography>{left(d.left_out)}</Box>}
      {stock(d.stock_read)}
      {press(d, { save: t(d.boards?.length ? 'operation.draft.createBoards' : 'operation.draft.create'), leave: t('operation.draft.dismiss'), made: t('operation.draft.made', { number: made && 'number' in made ? made.number : '' }), closed: t('operation.draft.closed') })}
      {asking && <Suspense fallback={null}><BoardAnswers place={d} questions={asking.questions} lang={zh ? 'zh' : 'en'} busy={busy} onClose={() => setAsking(null)}
        onAnswer={(boards) => void create(d.id, d, { ...asking.given, ...boards })} /></Suspense>}
    </>
  );

  /** what was said in a language the application does not keep; gone once the card was pressed */
  const translated = (d: Extract<Operation, { kind: 'fields' | 'receipt' }>) => (d.translated && !made && !closed
    ? <TranslatedWords key={d.id} of={d.translated} busy={busy} onChanged={(on) => setCorrecting(on ? d.id : '')} onCorrect={(input) => void choose({ input })} /> : null);

  /** the parts every card of a board shares */
  const board = (b: Extract<Operation, { kind: 'board_set' | 'board_check' }>): { two: typeof two; busy: boolean; again: (input: OperationInput, name?: string) => void; page: ReactNode } => ({
    two, busy, again: (input, name) => void choose({ input }, name), page: link(b.die, b.config, 'bom', b.part.id, t('operation.open.bom')),
  });
  const shopNumber = (d: Extract<Operation, { kind: 'shop_number' }>) => (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t('operation.shop.title', { number: d.order.number })}: {two(d.title)}</Typography>
      <Typography sx={text}>{t(`operation.status.${d.order.status}`, { defaultValue: d.order.status })}{d.supplier ? `, ${d.supplier}` : ''}</Typography>
      <Typography sx={text}>{t('operation.shop.number')}: <b>{d.was && d.was.number !== d.shop.number ? `${d.was.number} → ${d.shop.number}` : d.shop.number}</b></Typography>
      <Typography sx={text}>{t('operation.shop.on')}: <b>{d.was && d.was.on !== d.shop.on ? `${d.was.on} → ${d.shop.on}` : d.shop.on}</b></Typography>
      {press(d, { save: t('operation.shop.save'), leave: t('operation.shop.dismiss'), made: t('operation.shop.made', { number: d.order.number }), closed: t('operation.shop.closed') })}
    </>
  );

  const receipt = (d: Extract<Operation, { kind: 'receipt' }>) => (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t('operation.receipt.title', { number: d.order.number })}: {two(d.title)}</Typography>
      {d.supplier && <Typography sx={text}>{t('operation.draft.supplier')}: <b>{d.supplier}</b></Typography>}
      <Typography sx={text}>{t('operation.receipt.on')}: <b>{d.on}</b></Typography>
      {d.note && <Typography sx={text}>{t('operation.receipt.note')}: {d.note}</Typography>}
      {positions(d.lines, (l) => t('operation.receipt.now', { n: l.now, sum: l.came + l.now, qty: l.qty }), (l) => (l.came > 0 ? [t('operation.receipt.before', { n: l.came })] : []))}
      {d.left_out.length > 0 && <Box sx={{ mt: 0.5 }}>{left(d.left_out)}</Box>}
      <Typography sx={{ ...text, mt: 0.5 }}>{d.open > 0 ? t('operation.receipt.open', { n: d.open }) : t('operation.receipt.full')}</Typography>
      {translated(d)}
      {press(d, { save: t('operation.receipt.save'), leave: t('operation.receipt.dismiss'), made: t('operation.receipt.made', { number: d.order.number }), closed: t('operation.receipt.closed') })}
    </>
  );

  /** values of the schedule, the checklist or the BOM: what stands there -> what comes, under the name of the row they belong to */
  const fields = (d: Extract<Operation, { kind: 'fields' }>) => {
    const value = (v: TwoNames) => two(v) || t('operation.fields.empty');
    const shown = all ? d.rows : d.rows.slice(0, FEW);
    return (
      <>
        <Typography sx={{ ...text, fontWeight: 700 }}>{t(`operation.fields.title.${d.tab || 'project'}`)}{d.tab === 'stock' ? '' : `: ${two(d.title)}`}</Typography>
        {d.name.startsWith('shop_order.') && <Typography data-testid="operation-only-record" sx={soft}>{t('operation.fields.onlyRecord')}</Typography>}
        {shown.map((r, i) => (
          <Box key={i} data-testid="operation-line" sx={{ mt: 0.4 }}>
            {r.of && two(r.of) !== two(shown[i - 1]?.of ?? undefined) && <Typography sx={{ ...text, fontWeight: 600, overflowWrap: 'anywhere' }}>{two(r.of)}</Typography>}
            <Typography sx={{ ...text, overflowWrap: 'anywhere' }}>{two(r.field)}: {value(r.was)} → <b>{value(r.now)}</b></Typography>
          </Box>
        ))}
        {showAll(d.rows.length)}
        {d.left_out.length > 0 && <Box sx={{ mt: 0.5 }}>{left(d.left_out)}</Box>}
        {d.spec && effect(d.spec)}
        {translated(d)}
        {press(d, { save: t('operation.fields.save'), leave: t('operation.fields.dismiss'), made: t('operation.fields.made'), closed: t('operation.fields.closed') })}
      </>
    );
  };

  /** what the changed answers of a specification bring with them; read before the press */
  const effect = (s: OperationSpec) => (
    <Box data-testid="operation-spec" sx={{ mt: 0.75, display: 'flex', flexDirection: 'column', gap: 0.4 }}>
      {s.checks.map((c, i) => <Typography key={i} data-testid="operation-spec-check" sx={warn}>{t(`operation.spec.check.${c.code}`, { of: two(c.of), field: two(c.field) })}</Typography>)}
      {s.recalculation && <Typography data-testid="operation-spec-recalculation" sx={text}>{s.recalculation.needed ? t('operation.spec.recalculation', { what: two(s.recalculation.text) }) : t('operation.spec.noRecalculation')}</Typography>}
      {s.submitted !== null && <Typography data-testid="operation-spec-submitted" sx={text}>{t('operation.spec.submitted', { version: s.submitted })}</Typography>}
    </Box>
  );

  /** a message is never sent from here: its text goes into the field of the page, where the person reads it again, chooses who sees it and sends it */
  const message = (d: Extract<Operation, { kind: 'message' }>) => (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t(`operation.message.${d.tab}`)}: {two(d.title)}</Typography>
      <Typography data-testid="operation-text" sx={{ ...text, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', mt: 0.5, p: 0.75, border: '1px solid var(--line-soft)', borderRadius: 1 }}>{d.text}</Typography>
      <Box sx={{ mt: 0.75, display: 'flex', flexWrap: 'wrap', gap: 1 }}>
        {openButton(d.project_id ? appLinkPath({ kind: 'project', id: d.project_id, view: 'messages' }) : appLinkPath({ kind: 'production', die: d.die ?? '', config: d.config ?? '', tab: 'discussion' }),
          t(`operation.message.open.${d.tab}`), () => keepPrepared(d, d.text))}
        <Button size="small" data-testid="operation-copy" onClick={() => void navigator.clipboard?.writeText(d.text).then(() => setCopied(true), () => undefined)} sx={button}>{t(copied ? 'operation.message.copied' : 'operation.message.copy')}</Button>
      </Box>
    </>
  );

  const edit = (d: Extract<Operation, { kind: 'edit' }>) => {
    const none = t('operation.draft.noSupplier');
    const supplier = d.supplier.id ? d.supplier.name : none;
    const quantity = (l: OperationChange) => (l.change === 'removed' ? t('operation.edit.removed', { was: l.was })
      : l.change === 'added' ? t('operation.edit.added', { sum: sum(l, d.motors, d.list) })
        : l.change === 'same' ? t('operation.edit.byHand', { n: l.qty })
          : l.was === l.qty ? sum(l, d.motors, d.list) : `${l.was} → ${sum(l, d.motors, d.list)}`);
    return (
      <>
        <Typography sx={{ ...text, fontWeight: 700 }}>{t('operation.edit.title', { number: d.order.number })}: {two(d.title)}</Typography>
        {d.list !== 'tooling' && <Typography sx={text}>{t('operation.draft.motors')}: <b>{d.motors === d.motors_was ? d.motors : `${d.motors_was} → ${d.motors}`}</b></Typography>}
        <Typography sx={text}>{t('operation.draft.supplier')}: <b>{supplier === (d.supplier_was || none) ? supplier : `${d.supplier_was || none} → ${supplier}`}</b></Typography>
        {supplierWarning(d.supplier)}
        {positions(d.lines, quantity, (l) => (l.change === 'removed' ? [] : lineNotes(l)))}
        {d.same > 0 && <Typography sx={soft}>{t('operation.edit.same', { n: d.same })}</Typography>}
        {d.left_out.length > 0 && <Box sx={{ mt: 0.5 }}><Typography sx={{ ...text, fontWeight: 600 }}>{t('operation.edit.leftTitle')}</Typography>{left(d.left_out)}</Box>}
        {stock(d.stock_read)}
        {press(d, { save: t('operation.edit.save'), leave: t('operation.edit.dismiss'), made: t('operation.edit.made', { number: d.order.number }), closed: t('operation.edit.closed') })}
      </>
    );
  };

  const parts = (p: Extract<Operation, { kind: 'parts' }>) => {
    const note = (r: OperationRow) => [
      ...(['need', 'qty', 'came', 'coming', 'stock'] as const).flatMap((k) => (r[k] ? [t(`operation.parts.note.${k}`, { n: r[k] })] : [])),
      ...(r.ordered_on ?? r.marked_on ? [t('operation.parts.note.orderedOn', { date: r.ordered_on ?? r.marked_on })] : []),
      ...(r.expected ? [t(`operation.parts.note.${r.late ? 'late' : 'expected'}`, { date: r.expected })] : []),
      ...(r.shop_qty ? [t('operation.draft.shop', { n: r.shop_qty, numbers: (r.shop_orders ?? []).join(', ') })] : [])].join('; ');
    const long = p.groups.some((g) => g.rows.length > FEW);
    return (
      <>
        <Typography sx={{ ...text, fontWeight: 700 }}>{t(`operation.parts.${p.about}`)}: {two(p.title)}</Typography>
        {p.categories.length > 0 && <Typography sx={text}>{p.categories.map(two).join(', ')}</Typography>}
        {p.motors !== undefined && <Typography sx={text}>{t('operation.draft.motors')}: <b>{p.motors}</b>{p.motors_from === 'production' ? ` (${t('operation.draft.motorsDefault')})` : ''}</Typography>}
        {p.starts_on && <Typography sx={text}>{t('operation.parts.startsOn')}: <b>{p.starts_on}</b></Typography>}
        {p.here !== undefined && <Typography sx={text}>{t('operation.parts.here')}: <b>{p.here} / {p.total}</b></Typography>}
        {p.groups.length === 0 && <Typography sx={text}>{t(p.about === 'awaited' ? 'operation.parts.nothingAwaited' : p.about === 'missing' && p.total > 0 ? 'operation.parts.allHere' : 'operation.parts.nothing', { n: p.total })}</Typography>}
        {p.groups.map((g) => (
          <Box key={`${g.reason}${g.list}${g.number ?? ''}`} data-testid="operation-group" sx={{ mt: 0.5 }}>
            <Typography sx={{ ...text, fontWeight: 600 }}>
              {t(`operation.parts.reason.${g.reason}`, { number: g.number ?? '' })}{g.supplier ? `, ${g.supplier}` : ''}{g.list === 'tooling' ? ` (${t('operation.parts.tooling')})` : ''}: {g.rows.length}
            </Typography>
            {(all ? g.rows : g.rows.slice(0, FEW)).map((r) => (
              <Typography key={r.part_id} sx={{ ...(r.late ? warn : text), overflowWrap: 'anywhere', pl: 1 }}>{two(r.name) || r.part_id}{note(r) ? ` (${note(r)})` : ''}</Typography>
            ))}
            {g.order_id && link(p.die, p.config, 'orders', g.order_id, t('operation.open.order', { number: g.number ?? '' }))}
          </Box>
        ))}
        {long && !all && <Button size="small" onClick={() => setAll(true)} data-testid="operation-all" sx={button}>{t('operation.parts.showAll')}</Button>}
        <Box sx={{ mt: 0.75, display: 'flex', flexWrap: 'wrap', gap: 1 }}>
          {p.offer && <Button size="small" variant="contained" data-testid="operation-offer" disabled={busy} onClick={() => void choose({ input: p.offer!.input }, p.offer!.name)} sx={button}>
            {busy ? <CircularProgress size={14} /> : t('operation.parts.offer')}
          </Button>}
          {link(p.die, p.config, 'bom', undefined, t('operation.open.bom'))}
        </Box>
      </>
    );
  };

  /** what tells two options of one name apart */
  const beside = (o: OperationOption) => [o.word ? t(`operation.choose.${o.word}Label`) : '', o.note && o.note !== two(o.label) ? o.note : ''].filter(Boolean).map((x) => ` (${x})`).join('');
  const optionText = (o: OperationOption, about: string) => (o.word === 'new' ? t('operation.choose.addNew', { word: two(o.label) }) : o.all ? t(about === 'what' ? 'operation.choose.everything' : 'operation.choose.allOfThem', { n: o.all }) : `${two(o.label)}${o.count ? ` (${o.count})` : ''}${beside(o)}`);
  const pick = (c: Extract<Operation, { kind: 'choose' }>) => (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t(`operation.choose.${c.about}`, { word: c.word ?? '' })}</Typography>
      {PLACES.includes(c.about) ? (
        <TextField select size="small" fullWidth value="" disabled={busy} label={t(`operation.choose.${c.about}Label`)} onChange={(e) => void choose(c.options[Number(e.target.value)])}
          inputProps={{ 'data-testid': `operation-${c.about}` }} sx={{ mt: 1 }}>
          {c.options.map((o, i) => <MenuItem key={i} value={String(i)} sx={{ whiteSpace: 'normal' }}>{two(o.label)}{beside(o)}</MenuItem>)}
        </TextField>
      ) : (
        <Box sx={{ mt: 0.5, display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
          {(all || !c.about.startsWith('not_found') ? c.options : c.options.slice(0, FEW)).map((o, i) => <Button key={i} size="small" variant="outlined" data-testid="operation-option" disabled={busy} onClick={() => void choose(o)} sx={button}>{optionText(o, c.about)}</Button>)}
          {c.about.startsWith('not_found') && showAll(c.options.length)}
        </Box>
      )}
      {!!c.more && <Typography sx={{ ...soft, mt: 0.5 }}>{t('operation.choose.more', { n: c.more })}</Typography>}
      {!!c.more && c.die && c.config && link(c.die, c.config, 'bom', undefined, t('operation.open.bom'))}
      {busy && <CircularProgress size={14} sx={{ mt: 0.5 }} />}
    </>
  );

  const openOne = (o: OperationOpen, key?: string) => (
    <Box key={key} sx={{ display: 'flex', flexDirection: 'column', gap: 0.25, mt: 0.5 }}>
      <Typography sx={text}>{two(o.title)}{o.order ? `: ${o.order.number}, ${t(`operation.status.${o.order.status}`, { defaultValue: o.order.status })}` : ''}</Typography>
      {link(o.die, o.config, 'orders', o.order?.id, o.order ? t('operation.open.order', { number: o.order.number }) : t('operation.open.list'))}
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
        names: (r.names ?? []).map(two).join(', '), field: r.field ? t(`operation.field.${r.field}`, { defaultValue: r.field }) : '', message: r.message ?? '',
      })}</Typography>
      {r.left_out && left(r.left_out)}
    </>
  );

  return (
    <Box data-testid="operation-card" data-kind={op.kind} sx={{ overflowWrap: 'anywhere', mt: 0.6, border: '1px solid var(--line)', borderLeft: `3px solid ${op.kind === 'refused' ? '#f59e0b' : '#16a34a'}`, borderRadius: 1, p: 0.8, bgcolor: 'var(--panel-2)' }}>
      {op.kind === 'draft' && draft(op)}
      {op.kind === 'edit' && edit(op)}
      {op.kind === 'parts' && parts(op)}
      {(op.kind === 'board_set' || op.kind === 'board_check') && (
        <Suspense fallback={<CircularProgress size={14} />}>
          {op.kind === 'board_check' ? <BoardCheckCard card={op} {...board(op)} /> : <BoardSetCard card={op} {...board(op)}
            press={press(op, { save: t('operation.board.save'), leave: t('operation.board.dismiss'), made: t('operation.board.made', { revision: op.set?.revision ?? '' }), closed: t('operation.board.closed') })} />}
        </Suspense>
      )}
      {op.kind === 'shop_number' && shopNumber(op)}
      {op.kind === 'receipt' && receipt(op)}
      {op.kind === 'fields' && fields(op)}
      {op.kind === 'message' && message(op)}
      {op.kind === 'page' && <Suspense fallback={<CircularProgress size={14} />}><PageCard card={op} title={two(op.title)} zh={zh} onTab={onTab} /></Suspense>}
      {op.kind === 'choose' && pick(op)}
      {op.kind === 'open' && orders(op.action, [op])}
      {op.kind === 'orders' && orders(op.action, op.orders)}
      {op.kind === 'refused' && refused(op)}
      {error && <Typography role="alert" sx={{ fontSize: 12, color: 'error.main', mt: 0.5 }}>{error}</Typography>}
    </Box>
  );
}
