/**
 * HistoryPopover — "last 10 stored results", a click away from solving again.
 *
 * Owner, 2026-09-22, first sentence of the ask: *"if I run the same coupling
 * parameters, it doesn't recompute, it loads the already-computed
 * variant; ... we need a check and to keep a small history, 10 computations"*.
 * The "Loaded from history — computed … · Recompute" one-liner
 * (`lib/historyNotice.ts`) answers HALF of that: it tells you when the
 * result on screen already came from a stored run. This is the other half —
 * a small button that lists the last 10 rows for one solve kind, so a run
 * you are not currently looking at can still be found and loaded WITHOUT
 * re-typing its parameters. Click a row to load it (nothing solved); the
 * trash icon deletes one entry.
 *
 * Presentational only: `list`/`onLoad`/`onDelete` are plugged in by the
 * caller, so the Simulation tab's EM ledger (its own pre-`run_history` store,
 * `routes/simulation.py`'s `/ledger/recent|/ledger/{key}/load|delete`) and
 * the Coupled result (the generic `motor_ai_sim.run_history`-backed
 * `/api/history` — kind `coupled.run`) share ONE button and one menu, a list each,
 * instead of growing two copies of the same list/load/delete/error-handling dance — the same
 * split `historyNotice.ts` keeps between formatting and fetching.
 */
import React from 'react';
import {
  Box, Button, IconButton, Menu, MenuItem, Tooltip, CircularProgress,
} from '@mui/material';
import HistoryIcon from '@mui/icons-material/History';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { historyRowLabel } from '../../lib/historyNotice';

export interface HistoryRow {
  key: string;
  summary?: string | null;
  computed_at?: string | null;
}

export interface HistorySection {
  /** The last-10 rows, newest first — whatever shape the backend for this
   *  kind returns, already reduced to `{key, summary, computed_at}`. */
  list: () => Promise<HistoryRow[]>;
  /** Load row `key` as the current result. Throws on failure (shown inline);
   *  resolving closes the popover — the caller's own state update is what
   *  makes the panel show the loaded run. */
  onLoad: (key: string) => Promise<void>;
  onDelete: (key: string) => Promise<void>;
  /** What the menu calls these rows: "Electromagnetic runs", "Coupled runs". */
  label: string;
}

interface Props {
  /** One list per store, under one button. */
  sections: HistorySection[];
  /** Disabled while a run/solve is already in flight — a
   *  load mid-solve would race the solve's own state update. */
  disabled?: boolean;
}

const tx = nsT('simulation');

const HistoryPopover: React.FC<Props> = ({ sections, disabled }) => {
  useTranslation('simulation');
  const [anchor, setAnchor] = React.useState<HTMLElement | null>(null);
  // one entry per section: null = still loading
  const [lists, setLists] = React.useState<Array<{ rows: HistoryRow[] | null; err: string | null }>>([]);
  const [busyKey, setBusyKey] = React.useState<string | null>(null);

  const put = (i: number, next: { rows?: HistoryRow[]; err: string | null }) =>
    setLists((all) => all.map((l, k) => (k === i ? { rows: next.rows ?? l.rows, err: next.err } : l)));
  const reload = () => {
    setLists(sections.map(() => ({ rows: null, err: null })));
    sections.forEach((s, i) => {
      s.list().then((rows) => put(i, { rows, err: null }))
        .catch((e: unknown) => put(i, { rows: [], err: String((e as Error)?.message ?? e) }));
    });
  };

  const open = (e: React.MouseEvent<HTMLElement>) => {
    setAnchor(e.currentTarget);
    reload();
  };
  const close = () => { if (!busyKey) setAnchor(null); };

  const doLoad = async (i: number, key: string) => {
    if (busyKey) return;
    setBusyKey(`${i}:${key}`); put(i, { err: null });
    try {
      await sections[i].onLoad(key);
      setBusyKey(null);
      setAnchor(null);
    } catch (e: unknown) {
      setBusyKey(null);
      put(i, { err: String((e as Error)?.message ?? e) });
    }
  };

  const doDelete = async (i: number, key: string, ev: React.MouseEvent) => {
    ev.stopPropagation();
    if (busyKey) return;
    setBusyKey(`${i}:${key}`); put(i, { err: null });
    try {
      await sections[i].onDelete(key);
      put(i, { rows: (lists[i]?.rows ?? []).filter(x => x.key !== key), err: null });
    } catch (e: unknown) {
      put(i, { err: String((e as Error)?.message ?? e) });
    }
    setBusyKey(null);
  };

  return (
    <>
      <Tooltip title={tx('page.historyTip')}>
        <span>
          <Button size="small" data-testid="sim-history" onClick={open} disabled={disabled} startIcon={<HistoryIcon sx={{ fontSize: 16 }} />}
            sx={{ color: 'var(--text-2)', fontSize: 12, textTransform: 'none', whiteSpace: 'nowrap' }}>
            {tx('page.history')}
          </Button>
        </span>
      </Tooltip>
      <Menu anchorEl={anchor} open={!!anchor} onClose={close}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
        slotProps={{ paper: { sx: { minWidth: 260, maxWidth: 420 } } }}>
        {sections.flatMap((s, i) => {
          const { rows, err } = lists[i] ?? { rows: null, err: null };
          return [
            <Box key={`${i}-head`} component="li" role="presentation" sx={{ px: 1.5, py: 0.5, fontSize: 12, fontWeight: 700, color: 'var(--text-2)',
              ...(i ? { borderTop: '1px solid var(--line-soft)', mt: 0.5, pt: 1 } : {}) }}>{s.label}</Box>,
            ...(rows === null ? [<MenuItem key={`${i}-wait`} disabled sx={{ fontSize: 12 }}><CircularProgress size={13} /></MenuItem>] : []),
            ...(rows !== null && rows.length === 0 && !err ? [<MenuItem key={`${i}-none`} disabled sx={{ fontSize: 12 }}>{tx('page.historyNone')}</MenuItem>] : []),
            ...(err ? [<MenuItem key={`${i}-err`} disabled sx={{ fontSize: 12, color: 'error.main', whiteSpace: 'normal' }}>{err}</MenuItem>] : []),
            ...(rows ?? []).map(r => (
              <MenuItem key={`${i}:${r.key}`} onClick={() => void doLoad(i, r.key)}
                disabled={!!busyKey}
                sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                     gap: 1, fontSize: 12 }}>
                <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 0.6,
                  whiteSpace: 'normal' }}>
                  {busyKey === `${i}:${r.key}` && <CircularProgress size={12} />}
                  {historyRowLabel(r)}
                </Box>
                <IconButton size="small" aria-label={tx('page.historyDelete')} onClick={(e) => void doDelete(i, r.key, e)}
                  disabled={!!busyKey}
                  sx={{ p: 0.25, color: 'var(--text-4)', '&:hover': { color: '#f87171' } }}>
                  <DeleteOutlineIcon sx={{ fontSize: 14 }} />
                </IconButton>
              </MenuItem>
            )),
          ];
        })}
      </Menu>
    </>
  );
};

export default HistoryPopover;
