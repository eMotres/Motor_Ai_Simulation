/**
 * The factory's revision banner (owner 2026-12-08): shown to the OEM role only, in Chinese whatever the UI language with the English line
 * under it.  It lists the revisions the factory is about to confirm (number + one-line summary), a button that acknowledges them through the
 * same API as the Changes tab, and a link to that tab.
 */
import React, { useState } from 'react';
import { Alert, Box, Button, Typography } from '@mui/material';
import { productionApi } from '../api';
import { FACTORY_ACK_LABELS, factoryAckLines, factoryRevisionLine } from '../factoryAck';
import type { Revision } from '../types';

const FactoryAckBanner: React.FC<{ die: string; config: string; pending: Revision[]; onOpenChanges: () => void; onDone: () => void }> = ({ die, config, pending, onOpenChanges, onDone }) => {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const lines = factoryAckLines(pending.length);
  const acknowledge = async () => {
    setBusy(true); setErr(null);
    try { for (const r of pending) await productionApi.ackRevision(die, config, r.number); onDone(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  return (
    <Alert severity="warning" icon={false} sx={{ mb: 1, alignItems: 'flex-start' }} data-testid="production-ack-banner">
      <Typography sx={{ fontSize: 14, fontWeight: 700 }} lang="zh-CN">{lines.zh}</Typography>
      <Typography sx={{ fontSize: 11.5, opacity: 0.8 }} lang="en">{lines.en}</Typography>
      <Box component="ul" sx={{ m: 0, mt: 0.75, pl: 2.25 }} data-testid="production-ack-list">
        {pending.map((r) => {
          const l = factoryRevisionLine(r);
          return (
            <li key={r.number}>
              <Typography component="span" sx={{ fontSize: 13, fontWeight: 700 }}>{l.number}</Typography>
              <Typography component="span" sx={{ fontSize: 13 }} lang="zh-CN"> · {l.zh}</Typography>
              {l.en && l.en !== l.zh && <Typography component="span" sx={{ fontSize: 11, opacity: 0.75 }} lang="en"> ({l.en})</Typography>}
            </li>
          );
        })}
      </Box>
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap', mt: 1 }}>
        <Button size="small" variant="contained" color="warning" disabled={busy} onClick={() => void acknowledge()} sx={{ textTransform: 'none' }} data-testid="production-ack-button">
          {FACTORY_ACK_LABELS.acknowledge.zh} / {FACTORY_ACK_LABELS.acknowledge.en}
        </Button>
        <Button size="small" color="inherit" onClick={onOpenChanges} sx={{ textTransform: 'none' }} data-testid="production-ack-open">
          {FACTORY_ACK_LABELS.seeChanges.zh} / {FACTORY_ACK_LABELS.seeChanges.en}
        </Button>
        {err && <Typography sx={{ fontSize: 12, color: '#b91c1c' }}>{err}</Typography>}
      </Box>
    </Alert>
  );
};

export default FactoryAckBanner;
