// Saved optimisation runs of the machine open in this workspace (headless runs imported on the motor, and runs filed
// from the tab): /api/optimization/runs.  Opening one puts its state into the same chart a run made here fills, and it
// stays there until it is closed or a run starts (motorStore.openedRun).
import React, { useEffect, useState } from 'react';
import { Box, Button, Typography } from '@mui/material';
import { useMotorStore } from '../../stores/motorStore';
import { activeDuty } from '../../lib/dutySettings';

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

export interface SavedRunRow {
  run_id: string;
  kind?: string;
  saved_at?: string;
  n_evals?: number | null;
  best_cost?: number | null;
  gap_layers?: number | null;
  source?: string | null;
  variables?: string[];
  /** The stored motor was changed after the run was saved. */
  catalog_changed?: boolean;
}

/** "auto · 120 evals · gap 1" - what the row says about the run. */
export const runLabel = (r: SavedRunRow): string =>
  [r.kind ?? 'run', r.n_evals != null ? `${r.n_evals} evals` : null,
   r.gap_layers != null ? `gap ${r.gap_layers}` : null, r.catalog_changed ? 'motor changed since' : null].filter(Boolean).join(' · ');

const SavedRuns: React.FC<{ running: boolean }> = ({ running }) => {
  const { connectedToApi, openedRun, openSavedRun, closeSavedRun } = useMotorStore();
  // the rows and the motor they are filed under: opening one needs both names
  const [list, setList] = useState<{ die: string; config: string; runs: SavedRunRow[] } | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!connectedToApi || running) return;
    let asked = 0;                       // only the newest question may answer: the motor can change while one is under way
    const load = async () => {
      const mine = ++asked;
      // The point on THIS screen; an account that works on its own copy has another machine open on the server.
      const p = activeDuty();
      let next: typeof list = null;
      try {
        const r = await fetch(`${API}/api/optimization/runs${p ? `?${new URLSearchParams({ die: p.die, config: p.config })}` : ''}`);
        if (r.ok) next = await r.json();
      } catch { /* the line stays away */ }
      if (mine === asked) setList(next);
    };
    void load();
    window.addEventListener('family-changed', load);
    return () => { asked = -1; window.removeEventListener('family-changed', load); };
  }, [connectedToApi, running]);

  const act = async (what: () => Promise<void>) => {
    setBusy(true); setErr(null);
    try { await what(); }
    catch (e: any) { setErr(`could not open the run: ${String(e?.message ?? e)}`); }
    finally { setBusy(false); }
  };

  const rows = list?.runs ?? [];
  if (!openedRun && rows.length === 0) return null;
  return (
    <Box sx={{ mb: 1 }}>
      <Button size="small" variant="text" disabled={running}
        onClick={() => setOpen(o => !o)}
        sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, color: 'var(--text-2)' }}
        title="Optimisation runs saved on this motor, including runs made without the app. Open one to see its charts; applying a point is checked against the machine loaded now.">
        Saved runs ({rows.length}){open ? ' ▴' : ' ▾'}
      </Button>
      {openedRun && (
        <Typography component="span" sx={{ fontSize: 11, color: '#fbbf24', ml: 1, overflowWrap: 'anywhere' }} title={`${openedRun.die} / ${openedRun.config}`}>
          showing the saved run {openedRun.run_id}
          <Button size="small" disabled={busy} onClick={() => act(closeSavedRun)}
            sx={{ textTransform: 'none', fontSize: 11, minWidth: 0, ml: 0.5 }}>Close</Button>
        </Typography>
      )}
      {err && <Typography component="span" sx={{ fontSize: 11, color: '#f87171', ml: 1 }}>{err}</Typography>}
      {open && (
        <Box sx={{ mt: 0.5, border: '1px solid var(--line-soft)', borderRadius: 1, p: 0.75 }}>
          {rows.map(row => (
            <Box key={row.run_id} sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, alignItems: 'center', py: 0.25, fontSize: 11 }}>
              <span style={{ flex: '1 1 140px', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                title={`${row.run_id}${row.saved_at ? ' — ' + row.saved_at : ''}${row.source ? ' — ' + row.source : ''}${row.variables?.length ? ' — ' + row.variables.join(', ') : ''}`}>
                {row.run_id}
              </span>
              <span style={{ color: 'var(--text-3)', whiteSpace: 'nowrap' }}>{runLabel(row)}</span>
              <Button size="small" disabled={busy || running} onClick={() => act(() => openSavedRun({ run_id: row.run_id, die: list!.die, config: list!.config }))}
                sx={{ textTransform: 'none', fontSize: 11, minWidth: 0 }}>Open</Button>
            </Box>
          ))}
        </Box>
      )}
    </Box>
  );
};

export default SavedRuns;
