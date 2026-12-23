/** The productions the caller may see (members; admins see all). Click a row to open it. */
import React, { useCallback, useEffect, useState } from 'react';
import { Box, Button, Chip, CircularProgress, Paper, Table, TableBody, TableCell, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { HeaderRight } from '../../../components/common/PanelHeader';
import ViewModeToggle, { useViewMode } from '../../../components/common/ViewModeToggle';
import { VIEW_MODE_KEYS } from '../../../lib/viewMode';
import { RevisionLabel } from '../../../components/common/MotorRevisionText';
import { useAuth } from '../../../contexts/AuthContext';
import BilingualText from './BilingualText';
import MyParts from './MyParts';
import { productionApi } from '../api';
import { productionListName, productionRole } from '../helpers';
import { TONE_COLOR, tone } from '../confirmations';
import { childName, groupByDie, readCollapsed, writeCollapsed, type TreeEntry } from '../productionTree';
import { productionUnreadKey, unreadFor } from '../../../lib/unreadMessages';
import UnreadBadge from '../../../components/common/UnreadBadge';
import CardMotorThumb, { useDieIndex } from '../../../components/common/CardMotorThumb';
import { productionCardMotor } from '../../../lib/cardMotor';
import { useUnreadCounts } from '../../../lib/useUnreadMessages';
import type { Production } from '../types';
import { NARROW } from '../../../lib/narrowLayout';
import { DisplayStateRowControl, DisplayStateFilter, WokeBadge } from '../../../components/common/DisplayStateControl';
import { activityAfter, filterCounts, filterRows, productionStateKey, stateOf, type DisplayFilter, type DisplayState } from '../../../lib/displayState';
import { displayStateApi, useDisplayStates } from '../../../lib/displayStateApi';

// the designation first, the die / configuration keys in its tooltip (owner 2026-12-17: the factory looks for the motor by its name)
const ListName: React.FC<{ p: Production; child?: boolean }> = ({ p, child = false }) => {
  const { name: full, keys: fullKeys } = productionListName(p);
  // under its die's parent row a production is named by its designation or configuration; the full keys stay in the tooltip
  const name = child ? childName(p) : full;
  const keys = child ? `${p.die} / ${p.config}` : fullKeys;
  return keys ? <Tooltip title={keys}><span data-testid="production-list-name">{name}</span></Tooltip> : <span data-testid="production-list-name">{name}</span>;
};

// the confirmation of changes (owner 2026-12-17): agreed / required, coloured green / amber / red; staff only (the server sends it to them)
const ConfirmBadge: React.FC<{ p: Production }> = ({ p }) => {
  const { t } = useTranslation('production');
  if (!p.confirm || !p.confirm.required) return null;
  const c = p.confirm, col = TONE_COLOR[tone(c)];
  return (
    <Tooltip title={t('confirm.line', { seen: c.seen, agreed: c.agreed, n: c.required, disagreed: c.disagreed, none: c.no_answer })}>
      <Chip size="small" variant="outlined" data-testid="confirm-badge" label={`✓ ${c.agreed}/${c.required}${c.disagreed ? ` · ✗ ${c.disagreed}` : ''}`}
        sx={{ ml: 0.75, height: 16, fontSize: 10, color: col, borderColor: col }} />
    </Tooltip>
  );
};

const ProductionListPage: React.FC<{ onOpen: (p: Production) => void }> = ({ onOpen }) => {
  const { t } = useTranslation('production');
  const { user, isAdmin, role: accountRole } = useAuth();
  const [items, setItems] = useState<Production[] | null>(null);
  const unreadCounts = useUnreadCounts();
  const [viewMode, setViewMode] = useViewMode(VIEW_MODE_KEYS.production, 'list');
  const dieIndex = useDieIndex(viewMode === 'cards');   // the catalog's dies, for the motor picture of each card
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true); setErr(null);
    try { setItems(await productionApi.list()); }
    catch (e) { setErr(t('errors.load', { reason: e instanceof Error ? e.message : String(e) })); }
    finally { setLoading(false); }
  }, [t]);
  useEffect(() => { void load(); }, [load]);
  const unreadOf = (p: Production) => unreadFor(unreadCounts, 'productions', productionUnreadKey(p.die, p.config), p.unread_messages);
  // Active / Parked / Archived (owner 2026-11-16): staff only; the factory's list stays exactly as before
  const { states: displayStates, reload: reloadDisplayStates } = useDisplayStates(isAdmin || accountRole === 'engineer');
  const [displayFilter, setDisplayFilter] = useState<DisplayFilter>('active');        // never remembered: a list opens on Active after a look at the archive
  const stateKey = (p: Production) => productionStateKey(p.die, p.config);
  const prodState = (p: Production) => stateOf(displayStates?.productions, stateKey(p));
  const prodWoke = (p: Production) => activityAfter(displayStates?.productions[stateKey(p)], [p.updated_at], unreadOf(p));
  const setProdState = async (p: Production, next: DisplayState, reason: string) => {
    try { await displayStateApi.set({ kind: 'production', die: p.die, config: p.config }, next, reason); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    reloadDisplayStates();
  };
  const shown = items && displayStates ? filterRows(items, displayFilter, prodState) : items;
  // the tree (owner 2026-12-17): the productions of one die under one collapsible parent; nothing stored, only the rows shown here
  const tree: TreeEntry<Production>[] = groupByDie(shown ?? [], unreadOf);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => readCollapsed());
  const toggle = (die: string) => setCollapsed((s0) => { const s = new Set(s0); if (s.has(die)) s.delete(die); else s.add(die); writeCollapsed(s); return s; });
  const groupSummary = (g: Extract<TreeEntry<Production>, { kind: 'group' }>) => (
    <>
      <Chip size="small" variant="outlined" label={t('tree.count', { count: g.children.length })} sx={{ ml: 1, height: 18, fontSize: 10.5 }} />
      <UnreadBadge count={g.unread} />
      {g.openRemarks ? <Chip size="small" color="warning" variant="outlined" label={t('discussion.openShort', { count: g.openRemarks })} sx={{ ml: 0.75, height: 16, fontSize: 10 }} /> : null}
      {g.statuses.map((s) => (
        <Chip key={s.status} size="small" label={g.statuses.length > 1 ? `${s.count} ${t(`status.${s.status}`)}` : t(`status.${s.status}`)}
          sx={{ ml: 0.75, height: 18, fontSize: 10.5, bgcolor: 'var(--panel)', color: 'var(--text-2)' }} />
      ))}
    </>
  );
  const toggleIcon = (die: string) => (collapsed.has(die) ? <ChevronRightIcon sx={{ fontSize: 18 }} /> : <ExpandMoreIcon sx={{ fontSize: 18 }} />);
  const stateExtra = (p: Production) => displayStates
    ? <><WokeBadge show={prodWoke(p)} /><Box component="span" sx={{ ml: 1 }}><DisplayStateRowControl rec={displayStates.productions[stateKey(p)]} onChange={(next, reason) => setProdState(p, next, reason)} /></Box></>
    : null;

  const renderCard = (p: Production, child: boolean) => {
    const role = productionRole(p, user?.email ?? '', isAdmin);
    const unread = unreadOf(p);
    const motor = productionCardMotor(p, dieIndex);
    return (
      <Paper key={`${p.die}/${p.config}`} tabIndex={0} onClick={() => onOpen(p)} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onOpen(p); } }}
        sx={{ position: 'relative', p: 1.8, minHeight: motor ? 118 : undefined, cursor: 'pointer', bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', '&:hover': { borderColor: 'primary.main' } }}>
        <Typography sx={{ fontWeight: 700, color: 'var(--text-0)' }}><ListName p={p} child={child} /><RevisionLabel rev={p.product_revision?.rev} /><UnreadBadge count={unread} /><ConfirmBadge p={p} />{p.open_remarks ? <Chip size="small" color="warning" variant="outlined" label={t('discussion.openShort', { count: p.open_remarks })} sx={{ ml: 0.75, height: 16, fontSize: 10 }} /> : null}</Typography>
        {displayStates && <Box sx={{ mt: 0.5 }} onClick={(e) => e.stopPropagation()}>{stateExtra(p)}</Box>}
        <Box sx={{ pr: motor ? 9 : 0 }}>   {/* keeps the text clear of the picture in the corner */}
          <Box sx={{ mt: 0.5 }}><BilingualText value={p.title} size={12} /></Box>
          <Box sx={{ mt: 1.2, display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
            <Chip size="small" label={t(`status.${p.status}`)} />
            <Chip size="small" variant="outlined" label={`${t('col.revision')} ${p.current_revision}`} />
          </Box>
          <Typography sx={{ mt: 1.2, fontSize: 11, color: 'var(--text-2)' }}>{t('col.orderQty')}: {p.order_quantity}</Typography>
          {role && <Typography sx={{ fontSize: 11, color: 'var(--text-2)' }}>{t('col.role')}: {t(`role.${role}`)}</Typography>}
        </Box>
        {motor && <CardMotorThumb motor={motor} />}
      </Paper>
    );
  };
  const renderRow = (p: Production, child: boolean) => {
    const role = productionRole(p, user?.email ?? '', isAdmin);
    const unread = unreadOf(p);
    return (
      <TableRow key={`${p.die}/${p.config}`} hover tabIndex={0} sx={{ cursor: 'pointer' }} onClick={() => onOpen(p)} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onOpen(p); } }}>
    <TableCell sx={{ color: 'var(--text-0)', fontWeight: 600, pl: child ? 5 : undefined }}><ListName p={p} child={child} /><RevisionLabel rev={p.product_revision?.rev} /><UnreadBadge count={unread} /><ConfirmBadge p={p} />{p.open_remarks ? <Chip size="small" color="warning" variant="outlined" label={t('discussion.openShort', { count: p.open_remarks })} sx={{ ml: 0.75, height: 16, fontSize: 10 }} /> : null}{stateExtra(p)}</TableCell>
    <TableCell><BilingualText value={p.title} size={12.5} /></TableCell>
    <TableCell align="right">{p.order_quantity}</TableCell>
    <TableCell align="center">{p.current_revision}</TableCell>
    <TableCell align="center"><Chip size="small" label={t(`status.${p.status}`)} sx={{ height: 18, fontSize: 10.5, fontWeight: 700, bgcolor: 'var(--panel)', color: 'var(--text-2)' }} /></TableCell>
    <TableCell align="center" sx={{ color: 'var(--text-2)' }}>{role ? t(`role.${role}`) : ''}</TableCell>
      </TableRow>
    );
  };

  return (
    <Box>
      <HeaderRight tab="production">
        {displayStates && items && <DisplayStateFilter value={displayFilter} onChange={setDisplayFilter} counts={filterCounts(items, prodState, prodWoke)} />}
        <HelpTip title={t('titleTip')} />
        <ViewModeToggle mode={viewMode} onChange={setViewMode} />
        <Button size="small" startIcon={<RefreshIcon sx={{ fontSize: 16 }} />} disabled={loading} onClick={() => void load()}
          sx={{ color: 'var(--text-2)', textTransform: 'none', fontSize: 12 }}>{t('refresh')}</Button>
      </HeaderRight>
      {loading && <Box sx={{ display: 'flex', gap: 1.5, color: 'var(--text-3)', py: 3 }}><CircularProgress size={18} /><Typography sx={{ fontSize: 13 }}>{t('loading')}</Typography></Box>}
      {err && <Typography sx={{ fontSize: 12, color: '#f87171' }}>{err}</Typography>}
      {/* a supplier limited to part categories: his parts of every production first (owner 2026-12-15) */}
      {items?.some((p) => p.scope) && <MyParts onOpen={(die, config) => { const p = items.find((x) => x.die === die && x.config === config); if (p) onOpen(p); }} />}
      {!loading && !err && items && items.length === 0 && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
          <Typography sx={{ fontSize: 13, color: 'var(--text-4)' }}>{t('none')}</Typography>
          <HelpTip title={t('noneTip')} />
        </Box>
      )}
      {!loading && !err && items && items.length > 0 && viewMode === 'cards' && (
        <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill,minmax(260px,1fr))', gap: 1.5 }}>
          {tree.map((e) => (e.kind === 'single' ? renderCard(e.p, false) : (
            <React.Fragment key={`g:${e.die}`}>
              <Box data-testid="production-tree-group" role="button" tabIndex={0} aria-expanded={!collapsed.has(e.die)} onClick={() => toggle(e.die)}
                onKeyDown={(ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggle(e.die); } }}
                sx={{ gridColumn: '1 / -1', display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.25, cursor: 'pointer', mt: 0.5,
                  px: 0.5, py: 0.5, borderBottom: '1px solid var(--line-soft)', color: 'var(--text-0)' }}>
                {toggleIcon(e.die)}<Typography sx={{ fontWeight: 700, fontSize: 13.5 }}>{e.die}</Typography>{groupSummary(e)}
              </Box>
              {!collapsed.has(e.die) && e.children.map((p) => renderCard(p, true))}
            </React.Fragment>
          )))}
        </Box>
      )}
      {!loading && !err && items && items.length > 0 && viewMode === 'list' && (
        <Paper sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5, overflow: 'auto' }}>
          <Table size="small" sx={{
            /* Phone: keep the columns readable and scroll the table sideways (the Paper scrolls). */
            [NARROW]: { minWidth: 680 },
            '& td, & th': { borderColor: 'var(--panel)', fontSize: 12.5 },
            '& th': { color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', fontSize: 10, letterSpacing: '0.04em' },
          }}>
            <TableHead>
              <TableRow>
                <TableCell>{t('col.motor')}</TableCell><TableCell>{t('col.title')}</TableCell>
                <TableCell align="right">{t('col.orderQty')}</TableCell><TableCell align="center">{t('col.revision')}</TableCell>
                <TableCell align="center">{t('col.status')}</TableCell><TableCell align="center">{t('col.role')}</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {tree.map((e) => (e.kind === 'single' ? renderRow(e.p, false) : (
                <React.Fragment key={`g:${e.die}`}>
                  <TableRow data-testid="production-tree-group" hover tabIndex={0} aria-expanded={!collapsed.has(e.die)} sx={{ cursor: 'pointer' }}
                    onClick={() => toggle(e.die)} onKeyDown={(ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggle(e.die); } }}>
                    <TableCell colSpan={6} sx={{ color: 'var(--text-0)', fontWeight: 700 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap' }}>{toggleIcon(e.die)}{e.die}{groupSummary(e)}</Box>
                    </TableCell>
                  </TableRow>
                  {!collapsed.has(e.die) && e.children.map((p) => renderRow(p, true))}
                </React.Fragment>
              )))}
            </TableBody>
          </Table>
        </Paper>
      )}
    </Box>
  );
};

export default ProductionListPage;
