// "What you need to do" on top of the Production list for a factory member (owner 2026-12-17: «все действия были очевидные и люди
// понимали что сделать»): one sentence and one button per thing that waits for HIM - sign the NDA, enter prices for an order, confirm a
// revision, read new messages - each button opens the production on the tab that does it.  Nothing waiting = one line that says so.
// The rows come from GET /api/production/my-todo (production/todo.py): counts and numbers only, never a price or another member.
import React, { useEffect, useState } from 'react';
import { Box, Button, Paper, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { productionApi } from '../api';
import { productionListName, todoRows } from '../helpers';
import { rememberProductionTab } from '../supplierOrders';
import type { TodoRow } from '../types';

/** The presentational panel (no fetching), so a render test can drive every row kind. */
export const TodoList: React.FC<{ rows: TodoRow[]; onOpen: (r: TodoRow) => void }> = ({ rows, onOpen }) => {
  const { t } = useTranslation('production');
  const shown = todoRows(rows);
  return (
    <Paper data-testid="production-todo" sx={{ p: 1.5, mb: 1.5, bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mb: shown.length ? 1 : 0 }}>
        <Typography sx={{ fontSize: 13.5, fontWeight: 700, color: 'var(--text-0)' }}>{t('todo.title')}</Typography>
        <HelpTip title={t('todo.titleTip')} />
      </Box>
      {shown.length === 0 ? (
        <Typography data-testid="production-todo-empty" sx={{ fontSize: 12.5, color: 'var(--text-2)' }}>{t('todo.none')}</Typography>
      ) : (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
          {shown.map((r, i) => {
            const name = productionListName(r).name;
            return (
              <Box key={`${r.kind}:${r.die}/${r.config}:${r.order_id ?? r.number ?? i}`} data-testid={`production-todo-${r.kind}`}
                sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', justifyContent: 'space-between' }}>
                <Typography sx={{ fontSize: 12.5, color: 'var(--text-1)', flex: '1 1 220px', minWidth: 0, overflowWrap: 'anywhere' }}>
                  {t(`todo.${r.kind}`, { name, number: r.number ?? '', count: r.kind === 'prices' ? r.lines ?? 0 : r.count ?? 0 })}
                </Typography>
                <Button size="small" variant={i === 0 ? 'contained' : 'outlined'} onClick={() => onOpen(r)} sx={{ textTransform: 'none', flexShrink: 0 }}>
                  {t(`todo.${r.kind}Do`)}
                </Button>
              </Box>
            );
          })}
        </Box>
      )}
    </Paper>
  );
};

const TodoPanel: React.FC<{ onOpen: (die: string, config: string) => void; reloadKey?: number }> = ({ onOpen, reloadKey = 0 }) => {
  const [rows, setRows] = useState<TodoRow[] | null>(null);
  useEffect(() => {
    let live = true;
    productionApi.myTodo().then((r) => { if (live) setRows(r); }).catch(() => { if (live) setRows(null); });   // no answer: no panel, the list still works
    return () => { live = false; };
  }, [reloadKey]);
  if (rows === null) return null;
  return <TodoList rows={rows} onOpen={(r) => { if (r.tab) rememberProductionTab(r.die, r.config, r.tab); onOpen(r.die, r.config); }} />;
};

export default TodoPanel;
