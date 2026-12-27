/**
 * The factory's revision banner (owner 2026-12-08: the OEM role only, in Chinese whatever the UI language).  One line: the versions that wait,
 * what the newest one changes, the way to the Changes tab, and the button that acknowledges them through the same API as that tab.  The full
 * sentence and every waiting version stand in the tooltip; the English text joins the Chinese one when the interface is English.
 */
import React, { useState } from 'react';
import { Box, Button, Tooltip, Typography } from '@mui/material';
import { useNarrow } from '../../../components/common/useNarrow';
import { productionApi } from '../api';
import { FACTORY_ACK_LABELS, factoryAckLine, factoryAckLines, factoryRevisionLine } from '../factoryAck';
import { useContentLang } from './BilingualText';
import type { Revision } from '../types';

const FactoryAckBanner: React.FC<{ die: string; config: string; pending: Revision[]; onOpenChanges: () => void; onDone: () => void }> = ({ die, config, pending, onOpenChanges, onDone }) => {
  const english = useContentLang() === 'en';
  const narrow = useNarrow();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const line = factoryAckLine(pending);
  const full = factoryAckLines(pending.length);
  const words = (l: { zh: string; en: string }) => (english ? `${l.zh} / ${l.en}` : l.zh);
  const acknowledge = async () => {
    setBusy(true); setErr(null);
    try { for (const r of pending) await productionApi.ackRevision(die, config, r.number); onDone(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  const tip = (
    <Box data-testid="production-ack-list">
      <div lang="zh-CN">{full.zh}</div>
      <div lang="en">{full.en}</div>
      {pending.map((r) => { const l = factoryRevisionLine(r); return <div key={r.number}>{l.number} · {l.zh}{l.en && l.en !== l.zh ? ` (${l.en})` : ''}</div>; })}
    </Box>
  );
  return (
    <Box role="alert" data-testid="production-ack-banner" sx={{ mb: 1, display: 'flex', alignItems: 'center', gap: 1, minHeight: 40, pl: 1.75, pr: 1, py: 0.5, borderRadius: 1.5,
      color: 'var(--text-0)', bgcolor: 'color-mix(in srgb, #f59e0b 16%, var(--panel-2))', border: '1px solid color-mix(in srgb, #f59e0b 55%, transparent)' }}>
      <Tooltip title={tip}>
        <Box tabIndex={0} sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: narrow ? 'column' : 'row', gap: narrow ? 0 : 1.25 }}>
          <Typography component="span" sx={{ fontSize: 13, fontWeight: 700, whiteSpace: narrow ? 'normal' : 'nowrap' }}>{words(line)}</Typography>
          <Typography component="span" sx={{ fontSize: 13, minWidth: 0, ...(narrow ? {} : { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }) }}>
            {english && line.what.en !== line.what.zh ? `${line.what.zh} / ${line.what.en}` : line.what.zh}</Typography>
          {err && <Typography component="span" role="alert" sx={{ fontSize: 12.5, color: '#b91c1c' }}>{err}</Typography>}
        </Box>
      </Tooltip>
      {!narrow && <Button size="small" color="inherit" onClick={onOpenChanges} sx={{ textTransform: 'none', whiteSpace: 'nowrap', flexShrink: 0 }} data-testid="production-ack-open">{words(FACTORY_ACK_LABELS.seeChanges)}</Button>}
      <Button size="small" variant="contained" disabled={busy} onClick={() => void acknowledge()} data-testid="production-ack-button"
        sx={{ textTransform: 'none', whiteSpace: 'nowrap', flexShrink: 0, bgcolor: '#b45309', color: '#fff', '&:hover': { bgcolor: '#92400e' }, ...(narrow ? { minHeight: 44 } : {}) }}>
        {words(narrow ? FACTORY_ACK_LABELS.confirm : FACTORY_ACK_LABELS.acknowledge)}</Button>
    </Box>
  );
};

export default FactoryAckBanner;
