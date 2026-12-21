// What the person's MCP agent PREPARED and waits for him (owner 2026-12-17: «все сабмиты и подтверждения пускай пока делают люди»;
// development/agent_pending.py).  One row per open action: what it does, which agent, until when; Confirm runs it as the person (only if
// nothing changed since the agent prepared it), Reject drops it.  Nothing is shown when nothing waits.
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Paper, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { developmentApi, type AgentPendingAction } from '../api';

const AgentPendingPanel: React.FC<{ projectId: string; onDone?: () => void }> = ({ projectId, onDone }) => {
  const { t } = useTranslation('development');
  const [rows, setRows] = useState<AgentPendingAction[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    try { setRows(await developmentApi.agentPending(projectId)); } catch { setRows([]); }      // a panel never breaks the page
  }, [projectId]);
  useEffect(() => { void load(); }, [load]);
  if (!rows.length && !err) return null;
  const act = async (row: AgentPendingAction, confirm: boolean) => {
    setBusy(row.id); setErr(null);
    try {
      if (confirm) await developmentApi.confirmAgentPending(projectId, row.id); else await developmentApi.rejectAgentPending(projectId, row.id);
      await load(); onDone?.();
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); await load(); }
    finally { setBusy(null); }
  };
  return (
    <Paper data-testid="agent-pending" sx={{ p: 1.5, mb: 1.5, bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: 1 }}>
        <Typography sx={{ fontSize: 13.5, fontWeight: 700 }}>{t('agentPending.title')}</Typography>
        <HelpTip title={t('agentPending.tip')} />
      </Box>
      {err && <Alert severity="error" sx={{ mb: 1, fontSize: 12 }}>{err}</Alert>}
      {rows.map((row) => (
        <Box key={row.id} data-testid={`agent-pending-${row.id}`} sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 0.75 }}>
          <Typography sx={{ fontSize: 12.5, flex: '1 1 240px', minWidth: 0, overflowWrap: 'anywhere' }}>
            {t('agentPending.row', { agent: row.agent?.agent || t('agentPending.anAgent'),
              what: t(`agentPending.kind.${row.kind}`, { revision: row.payload?.revision ?? '', defaultValue: row.what }), until: row.expires_at.slice(0, 10) })}
          </Typography>
          <Button size="small" variant="contained" disabled={!!busy} onClick={() => void act(row, true)} sx={{ textTransform: 'none' }}>{t('agentPending.confirm')}</Button>
          <Button size="small" disabled={!!busy} onClick={() => void act(row, false)} sx={{ textTransform: 'none' }}>{t('agentPending.reject')}</Button>
        </Box>
      ))}
    </Paper>
  );
};

export default AgentPendingPanel;
