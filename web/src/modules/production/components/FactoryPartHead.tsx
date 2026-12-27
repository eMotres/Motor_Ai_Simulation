/** The open part as the factory needs it first: the drawing, its files, and what to make it of, how many and until when. */
import React, { useEffect, useState } from 'react';
import { Box, Button, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { downloadFile, fileObjectUrl, openFileInNewWindow, productionApi } from '../api';
import { materialText, rowFiles } from '../factoryParts';
import { makeBilingual, remarkCounts } from '../helpers';
import type { DocumentRec, Part, ProdCtx, Thread } from '../types';
import BilingualText from './BilingualText';

/** The drawing itself: its picture when there is one (it opens at once), else the first page of the PDF. */
const Preview: React.FC<{ ctx: ProdCtx; id: string; kind: 'png' | 'pdf'; title: string; onOpen: () => void }> = ({ ctx, id, kind, title, onOpen }) => {
  const { t } = useTranslation('production');
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let live = true; let made: string | null = null;
    setUrl(null);
    void fileObjectUrl(ctx.die, ctx.config, id).then((u) => (kind === 'png' ? u : fetch(u).then((r) => r.blob()).then((b) => { URL.revokeObjectURL(u); return URL.createObjectURL(new Blob([b], { type: 'application/pdf' })); })))
      .then((u) => { made = u; if (live) setUrl(u); else URL.revokeObjectURL(u); }).catch(() => undefined);
    return () => { live = false; if (made) URL.revokeObjectURL(made); };
  }, [ctx.die, ctx.config, id, kind]);
  const frame = { width: '100%', height: 250, border: '1px solid var(--line-soft)', borderRadius: 1, bgcolor: '#fff', display: 'block' } as const;
  if (!url) return <Box sx={frame} />;
  return kind === 'png'
    ? <Box component="button" type="button" onClick={onOpen} title={t('parts.openFull')} aria-label={t('parts.openFull')} sx={{ all: 'unset', cursor: 'zoom-in', display: 'block', width: '100%' }}><Box component="img" src={url} alt={title} sx={{ ...frame, objectFit: 'contain' }} /></Box>
    : <Box component="iframe" src={`${url}#view=FitH&navpanes=0&toolbar=0&pagemode=none`} title={title} sx={frame} />;
};

const FactoryPartHead: React.FC<{ ctx: ProdCtx; part: Part; documents: DocumentRec[]; lang: 'en' | 'zh'; spec: string; quantity: string; state: string; kind: string; parent: string; onShowIn3D?: () => void; onError: (e: string) => void }> =
  ({ ctx, part, documents, lang, spec, quantity, state, kind, parent, onShowIn3D, onError }) => {
    const { t } = useTranslation('production');
    const f = rowFiles(part, documents);
    const png = (part.drawing_files ?? []).find((d) => d.kind === 'png' && !d.stale);
    const m = materialText(part, lang);
    const open = (id: string, k: string) => void openFileInNewWindow(ctx.die, ctx.config, id, k).catch((e) => onError(String(e)));
    const shown = png ? { id: png.file_id, kind: 'png' as const, title: png.name } : f.pdfs[0] ? { id: f.pdfs[0].file_id, kind: 'pdf' as const, title: f.pdfs[0].name } : null;
    const lines: Array<[string, string]> = [[t('factory.material'), m.material], [t('categories.coating'), m.finish], [t('bom.spec'), spec], [t('factory.quantity'), quantity], [t('procurement.colStatus'), state], [t('parts.kind'), kind], [t('parts.parentAssembly'), parent]];
    const btn = { textTransform: 'none', flex: '1 1 90px', minHeight: 32 } as const;
    return (
      <Box data-testid="factory-part-head">
        {shown && <Preview ctx={ctx} id={shown.id} kind={shown.kind} title={shown.title} onOpen={() => (f.pdfs[0] ? open(f.pdfs[0].file_id, 'pdf') : open(shown.id, shown.kind))} />}
        {(f.pdfs.length > 0 || f.step || onShowIn3D) && (
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', my: 1.25 }}>
            {f.pdfs.map((d, i) => <Button key={d.file_id} size="small" variant="contained" title={d.name} sx={btn} onClick={() => open(d.file_id, 'pdf')}>{t('factory.drawing')} PDF{i > 0 ? ` ${i + 1}` : ''}</Button>)}
            {f.step && <Button size="small" variant="outlined" sx={btn} onClick={() => void downloadFile(ctx.die, ctx.config, f.step!, part.optional_step?.name || `${part.id}.step`).catch((e) => onError(String(e)))}>STEP</Button>}
            {onShowIn3D && <Button size="small" variant="outlined" data-testid="show-in-3d" sx={btn} onClick={onShowIn3D}>3D</Button>}
          </Box>
        )}
        {!shown && !f.step && <Typography sx={{ fontSize: 12.5, color: 'var(--text-2)', mb: 1 }}>{t('parts.noDrawings')}</Typography>}
        <Box component="dl" sx={{ m: 0 }}>
          {lines.filter(([, v]) => v).map(([k, v]) => (
            <Box key={k} sx={{ display: 'flex', gap: 1.25, py: 0.5, borderBottom: '1px solid var(--line-soft)', fontSize: 12.5 }}>
              <Box component="dt" sx={{ width: 96, flexShrink: 0, color: 'var(--text-2)' }}>{k}</Box>
              <Box component="dd" sx={{ m: 0, minWidth: 0, color: 'var(--text-0)', fontWeight: 600, overflowWrap: 'anywhere' }}>{v}</Box>
            </Box>
          ))}
        </Box>
        {(part.description?.en || part.description?.zh) && <Box sx={{ mt: 1, p: 1, bgcolor: 'var(--panel)', borderRadius: 1 }}><BilingualText value={part.description} size={12.5} /></Box>}
      </Box>
    );
  };

/** The part's conversation with a question field: the same thread as in the Discussion tab (files and answers stay there). */
export const FactoryPartTalk: React.FC<{ ctx: ProdCtx; partId: string; thread: Thread | undefined; lang: 'en' | 'zh'; onSent: () => void }> = ({ ctx, partId, thread, lang, onSent }) => {
  const { t } = useTranslation('production');
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const messages = thread?.messages ?? [];
  const open = remarkCounts(messages).open;
  const send = async () => {
    if (!text?.trim()) return;
    setBusy(true); setErr(null);
    try {
      const th = thread ?? await productionApi.createThread(ctx.die, ctx.config, partId);
      await productionApi.postMessage(ctx.die, ctx.config, th.id, makeBilingual(text.trim(), lang), []);
      setText(null); onSent();
    } catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); }
    finally { setBusy(false); }
  };
  return (
    <Box data-testid="factory-part-talk" sx={{ mt: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography sx={{ fontSize: 13, fontWeight: 700, color: 'var(--text-0)' }}>{t('tabs.discussion')}</Typography>
        {open > 0 && <Box component="span" sx={{ px: 1, borderRadius: 9, fontSize: 11.5, fontWeight: 600, lineHeight: '20px', color: 'var(--text-0)', bgcolor: 'color-mix(in srgb, #f59e0b 22%, transparent)' }}>{t('discussion.openShort', { count: open })}</Box>}
        <Box sx={{ flex: 1 }} />
        {text === null && <Button size="small" data-testid="factory-ask" sx={{ textTransform: 'none' }} onClick={() => setText('')}>{t('factory.ask')}</Button>}
      </Box>
      {messages.map((m) => (
        <Box key={m.id} sx={{ mt: 0.75, px: 1.25, py: 0.9, bgcolor: 'var(--panel)', borderRadius: 1 }}>
          <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>{[m.system ? '' : thread?.names?.[m.author_email]?.name || m.author_email, m.created_at.slice(5, 10)].filter(Boolean).join(', ')}</Typography>
          <BilingualText value={m.text} chat size={12.5} />
        </Box>
      ))}
      {text !== null && (
        <Box sx={{ mt: 0.75 }}>
          <TextField multiline minRows={2} fullWidth size="small" autoFocus value={text} disabled={busy} onChange={(e) => setText(e.target.value)} inputProps={{ 'aria-label': t('factory.ask'), 'data-testid': 'factory-ask-text' }} />
          <Box sx={{ display: 'flex', gap: 1, mt: 0.75 }}>
            <Button size="small" variant="contained" disabled={busy || !text.trim()} data-testid="factory-ask-send" sx={{ textTransform: 'none' }} onClick={() => void send()}>{t('discussion.send')}</Button>
            <Button size="small" disabled={busy} sx={{ textTransform: 'none' }} onClick={() => setText(null)}>{t('cancel')}</Button>
          </Box>
          {err && <Typography role="alert" sx={{ fontSize: 12.5, color: '#dc2626', mt: 0.5 }}>{err}</Typography>}
        </Box>
      )}
    </Box>
  );
};

export default FactoryPartHead;
