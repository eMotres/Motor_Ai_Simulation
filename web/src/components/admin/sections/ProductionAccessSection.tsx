/**
 * Admin · Production access — one row per die / configuration: whether it has a production, who the members are
 * (owner / engineer / OEM producer). Click a row for a drawer: create the production, add or remove members
 * (registered accounts, role per member). An OEM member without a signed NDA gets a warning chip.
 * "Parts he sees" (owner 2026-12-15): an OEM member can be limited to part categories (a CNC supplier sees only CNC parts); the drawer
 * shows the EXACT parts and files he would see before he is invited or the setting is changed, and what he gains or loses.
 * "Supplier company" (owner 2026-12-16): the Directory company an OEM member works for; the orders placed with that company are his (he sees
 * them and prices every line).  Empty: his confirmed company in the Directory is used, if he has exactly one.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Autocomplete, Box, Button, Chip, CircularProgress, Divider, Drawer, IconButton, MenuItem, Paper, Table, TableBody,
  TableCell, TableHead, TableRow, TextField, Tooltip, Typography,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import CloseIcon from '@mui/icons-material/Close';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../common/HelpTip';
import { productionApi } from '../../../modules/production/api';
import OrderRightsCard from '../../../modules/production/components/OrderRightsCard';
import ConfirmSettings from './ConfirmSettings';
import DigestSettings from '../../digest/DigestSettings';
import { parseAdminLink } from '../../../lib/adminLink';
import { makeBilingual, memberLabel, oemWithoutNda, productionKey } from '../../../modules/production/helpers';
import type { Bilingual, MemberRole, Production, ScopePreview } from '../../../modules/production/types';
import { chooseCats, chooseMode, editWrite, initScope, inviteCategories, scopeBlocked, storedList, valueOf, type ScopeMode, type ScopeState } from '../../../modules/production/scopeEdit';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const PANEL = { bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1.5 } as const;
const CHIP_SX = { height: 18, fontSize: 10.5, fontWeight: 700 } as const;
const ROLES: MemberRole[] = ['owner', 'engineer', 'oem'];
const ROLE_COLOR: Record<MemberRole, string> = { owner: '#2563eb', engineer: '#16a34a', oem: '#d97706' };
const WARN = '#dc2626';

interface DieLite { name: string; config_names?: string[] }
interface Row { die: string; config: string; production: Production | null }
interface RegistryUser { email: string }

const ProductionAccessSection: React.FC = () => {
  const { t } = useTranslation('admin');
  const [rows, setRows] = useState<Row[]>([]);
  const [users, setUsers] = useState<RegistryUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  // the production page's "Manage" link opens this production's drawer (?production=die/config)
  const [sel, setSel] = useState<{ die: string; config: string } | null>(() => {
    const p = parseAdminLink(window.location.search)?.production;
    const i = p ? p.lastIndexOf('/') : -1;
    return p && i > 0 ? { die: p.slice(0, i), config: p.slice(i + 1) } : null;
  });
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true); setErr(null);
    try {
      const [dies, prods, u] = await Promise.all([
        fetch(`${API}/api/admin/dies`).then((r) => { if (!r.ok) throw new Error(`dies HTTP ${r.status}`); return r.json(); }),
        productionApi.adminList(),
        fetch(`${API}/api/auth/users`).then((r) => (r.ok ? r.json() : { users: [] })).catch(() => ({ users: [] })),
      ]);
      const byKey = new Map(prods.map((p) => [productionKey(p), p]));
      const out: Row[] = [];
      for (const d of (dies.dies ?? []) as DieLite[]) {
        for (const c of d.config_names ?? []) {
          out.push({ die: d.name, config: c, production: byKey.get(productionKey({ die: d.name, config: c })) ?? null });
          byKey.delete(productionKey({ die: d.name, config: c }));
        }
      }
      // a production whose die/config is no longer in the list stays visible so it can be removed
      for (const p of byKey.values()) out.push({ die: p.die, config: p.config, production: p });
      setRows(out); setUsers(u.users ?? []);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setLoading(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return rows.filter((r) => !q || `${r.die} ${r.config}`.toLowerCase().includes(q));
  }, [rows, search]);
  const current = sel ? rows.find((r) => r.die === sel.die && r.config === sel.config) ?? null : null;

  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 1.5, flexWrap: 'wrap' }}>
        <Typography sx={{ fontSize: 16, fontWeight: 800, color: 'var(--text-0)' }}>{t('production.title')}</Typography>
        <HelpTip title={t('production.tip')} />
        {notice && <Typography sx={{ fontSize: 11, color: notice.startsWith('✓') ? '#34d399' : '#f87171' }}>{notice}</Typography>}
        <Box sx={{ flex: 1 }} />
        <TextField size="small" placeholder={t('production.search')} value={search} onChange={(e) => setSearch(e.target.value)}
          sx={{ minWidth: 180 }} />
        <Button size="small" startIcon={<RefreshIcon sx={{ fontSize: 16 }} />} onClick={() => void load()} disabled={loading}
          sx={{ color: 'var(--text-2)', textTransform: 'none', fontSize: 12 }}>{t('production.refresh')}</Button>
      </Box>
      {loading && <Box sx={{ display: 'flex', gap: 1.5, color: 'var(--text-3)', py: 4 }}><CircularProgress size={18} /><Typography sx={{ fontSize: 13 }}>{t('production.loading')}</Typography></Box>}
      {err && !loading && <Typography sx={{ fontSize: 12, color: '#f87171', mb: 1 }}>{err}</Typography>}
      {!loading && !err && (
        <Paper sx={{ ...PANEL, p: 0, overflow: 'hidden' }}>
          <Table size="small" sx={{
            '& td, & th': { borderColor: 'var(--panel)', fontSize: 12.5 },
            '& th': { color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', fontSize: 10, letterSpacing: '0.04em' },
          }}>
            <TableHead>
              <TableRow>
                <TableCell>{t('production.colMotor')}</TableCell>
                <TableCell align="center">{t('production.colStatus')}</TableCell>
                <TableCell>{t('production.colMembers')}</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {filtered.map((r) => {
                const p = r.production;
                const noNda = p ? oemWithoutNda(p) : [];
                return (
                  <TableRow key={`${r.die}/${r.config}`} hover sx={{ cursor: 'pointer' }} onClick={() => setSel({ die: r.die, config: r.config })}>
                    <TableCell sx={{ color: 'var(--text-0)', fontWeight: 600 }}>{r.die} / {r.config}</TableCell>
                    <TableCell align="center">
                      <Chip size="small" label={p ? t(`production.status.${p.status}`) : t('production.none')}
                        sx={{ ...CHIP_SX, color: p ? '#16a34a' : 'var(--text-4)', bgcolor: p ? '#16a34a1f' : 'var(--panel)' }} />
                    </TableCell>
                    <TableCell>
                      <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                        {(p?.members ?? []).map((m) => (
                          <Chip key={m.email} size="small" label={memberLabel(m)} sx={{ ...CHIP_SX, color: ROLE_COLOR[m.role], bgcolor: `${ROLE_COLOR[m.role]}1f` }} />
                        ))}
                        {p && (
                          <Chip size="small" data-testid="rights-chip" label={(p.order_rights ?? 'legacy') === 'explicit'
                            ? t('production.rightsNamed', { count: p.members.filter((m) => (m.rights ?? []).includes('orders_prices')).length })
                            : t('production.rightsEveryEngineer')} sx={{ ...CHIP_SX, color: 'var(--text-2)', bgcolor: 'var(--panel)' }} />
                        )}
                        {noNda.length > 0 && (
                          <Tooltip title={t('production.noNdaTip', { list: noNda.join(', ') })}>
                            <Chip size="small" label={t('production.noNda', { count: noNda.length })} sx={{ ...CHIP_SX, color: WARN, bgcolor: `${WARN}1f` }} />
                          </Tooltip>
                        )}
                      </Box>
                    </TableCell>
                  </TableRow>
                );
              })}
              {filtered.length === 0 && (
                <TableRow><TableCell colSpan={3} sx={{ color: 'var(--text-4)', textAlign: 'center', py: 3 }}>{t('production.noRows')}</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </Paper>
      )}
      <ProductionDrawer row={current} users={users} onClose={() => setSel(null)}
        onChanged={(msg) => { setNotice(msg); void load(); }} />
    </Box>
  );
};

const ProductionDrawer: React.FC<{
  row: Row | null; users: RegistryUser[]; onClose: () => void; onChanged: (msg: string) => void;
}> = ({ row, users, onClose, onChanged }) => {
  const { t } = useTranslation('admin');
  const [title, setTitle] = useState('');
  const [qty, setQty] = useState('100');
  const [email, setEmail] = useState<string | null>(null);
  const [role, setRole] = useState<MemberRole>('oem');
  const [addScope, setAddScope] = useState<ScopeState>(initScope(null));   // All parts: the default for a new member
  const [addKey, setAddKey] = useState(0);                                     // a fresh editor after every invite
  const [editScope, setEditScope] = useState<{ email: string; state: ScopeState } | null>(null);
  const [editCompany, setEditCompany] = useState<{ email: string; id: string | null } | null>(null);
  const [companies, setCompanies] = useState<Array<{ id: string; legal_name: string; local_name?: string }>>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setTitle(''); setQty('100'); setEmail(null); setRole('oem'); setAddScope(initScope(null)); setEditScope(null); setEditCompany(null); setErr(null); }, [row?.die, row?.config]);
  useEffect(() => { if (row) productionApi.adminCompanies().then(setCompanies).catch(() => setCompanies([])); }, [row]);
  const companyName = (id?: string | null) => { const c = companies.find((x) => x.id === id); return c ? c.legal_name || c.local_name || c.id : id ?? ''; };

  const act = async (fn: () => Promise<unknown>, okMsg: string) => {
    setBusy(true); setErr(null);
    try { await fn(); onChanged(`✓ ${okMsg}`); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const p = row?.production ?? null;
  const taken = new Set((p?.members ?? []).map((m) => m.email.toLowerCase()));

  return (
    <Drawer anchor="right" open={!!row} onClose={onClose} PaperProps={{ sx: { width: 380, bgcolor: 'var(--panel)', p: 2.5 } }}>
      {row && (
        <>
          <Typography sx={{ fontSize: 15, fontWeight: 800, color: 'var(--text-0)', mb: 2 }}>{row.die} / {row.config}</Typography>
          {!p ? (
            <>
              <Typography sx={{ fontSize: 11, color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', mb: 1 }}>{t('production.create')}</Typography>
              <TextField size="small" fullWidth label={t('production.titleField')} value={title} onChange={(e) => setTitle(e.target.value)} sx={{ mb: 1 }} />
              <TextField size="small" fullWidth label={t('production.qtyField')} value={qty} onChange={(e) => setQty(e.target.value)} sx={{ mb: 1.5 }} />
              <Button size="small" variant="contained" disabled={busy || !title.trim() || !(Number(qty) > 0)} sx={{ textTransform: 'none' }}
                onClick={() => void act(() => productionApi.adminCreate(row.die, row.config, makeBilingual(title, 'en'), Number(qty), []), t('production.created'))}>
                {t('production.create')}
              </Button>
            </>
          ) : (
            <>
              <Typography sx={{ fontSize: 11, color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', mb: 0.5 }}>{t('production.colMembers')}</Typography>
              {p.members.length === 0 && <Typography sx={{ fontSize: 12, color: 'var(--text-4)' }}>{t('production.noMembers')}</Typography>}
              {p.members.map((m) => (
                <Box key={m.email} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.25 }}>
                  <Typography sx={{ fontSize: 12.5, flex: 1, color: 'var(--text-1)' }}>{m.email}</Typography>
                  <Chip size="small" label={t(`production.role.${m.role}`)} sx={{ ...CHIP_SX, color: ROLE_COLOR[m.role], bgcolor: `${ROLE_COLOR[m.role]}1f` }} />
                  {m.role === 'oem' && (
                    <Tooltip title={storedList(m.categories) && !storedList(m.categories)!.length ? t('production.scope.noneTip') : t('production.scope.tip')}>
                      <Chip size="small" clickable data-testid={`scope-chip-${m.email}`} onClick={() => setEditScope({ email: m.email, state: initScope(m.categories) })}
                        label={storedList(m.categories) ? (storedList(m.categories)!.length ? storedList(m.categories)!.join(', ') : t('production.scope.none')) : t('production.scope.all')}
                        sx={{ ...CHIP_SX, ...(storedList(m.categories) && !storedList(m.categories)!.length ? { color: WARN, bgcolor: `${WARN}1f` } : { color: 'var(--text-2)', bgcolor: 'var(--panel-2)' }) }} />
                    </Tooltip>
                  )}
                  {m.role === 'oem' && (
                    <Tooltip title={t('production.company.tip')}>
                      <Chip size="small" clickable data-testid={`company-chip-${m.email}`} onClick={() => setEditCompany({ email: m.email, id: m.company_id ?? null })}
                        label={m.company_id ? companyName(m.company_id) : t('production.company.none')}
                        sx={{ ...CHIP_SX, maxWidth: 120, color: m.company_id ? 'var(--text-1)' : 'var(--text-4)', bgcolor: 'var(--panel-2)' }} />
                    </Tooltip>
                  )}
                  {m.role === 'oem' && oemWithoutNda(p).some((e) => e.toLowerCase() === m.email.toLowerCase()) && (
                    <Tooltip title={t('production.noNdaOne')}><Chip size="small" label={t('production.noNdaShort')} sx={{ ...CHIP_SX, color: WARN, bgcolor: `${WARN}1f` }} /></Tooltip>
                  )}
                  <IconButton size="small" disabled={busy} aria-label={t('production.removeMember')}
                    onClick={() => void act(() => productionApi.adminRemoveMember(row.die, row.config, m.email), t('production.removed', { email: m.email }))}>
                    <CloseIcon sx={{ fontSize: 15 }} />
                  </IconButton>
                </Box>
              ))}
              {editScope && (
                <Box sx={{ ...PANEL, p: 1.25, mt: 1 }} data-testid="scope-edit">
                  <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-1)', mb: 0.5 }}>{editScope.email}</Typography>
                  <ScopeEditor key={`edit-${editScope.email}`} die={row.die} config={row.config} email={editScope.email} state={editScope.state}
                    onChange={(state) => setEditScope({ ...editScope, state })} />
                  <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
                    <Button size="small" variant="contained" disabled={busy || scopeBlocked(editScope.state)} sx={{ textTransform: 'none' }} data-testid="scope-save"
                      onClick={() => void act(async () => {
                        // an untouched Save writes nothing; null (All) only when chosen explicitly
                        const w = editWrite(editScope.state);
                        if (w.write) await productionApi.adminAddMember(row.die, row.config, editScope.email, 'oem', w.categories);
                        setEditScope(null);
                      }, t('production.scope.saved'))}>{t('production.scope.save')}</Button>
                    <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setEditScope(null)}>{t('production.scope.cancel')}</Button>
                  </Box>
                </Box>
              )}
              {editCompany && (
                <Box sx={{ ...PANEL, p: 1.25, mt: 1 }} data-testid="company-edit">
                  <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-1)', mb: 0.75 }}>{editCompany.email}</Typography>
                  <Autocomplete size="small" options={companies.map((c) => c.id)} value={editCompany.id} getOptionLabel={(id) => companyName(id)}
                    onChange={(_, v) => setEditCompany({ ...editCompany, id: v })}
                    renderInput={(params) => <TextField {...params} label={t('production.company.label')} size="small" />} />
                  <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
                    <Button size="small" variant="contained" disabled={busy} sx={{ textTransform: 'none' }} data-testid="company-save"
                      onClick={() => void act(async () => {
                        await productionApi.adminAddMember(row.die, row.config, editCompany.email, 'oem', undefined, editCompany.id);
                        setEditCompany(null);
                      }, t('production.company.saved'))}>{t('production.scope.save')}</Button>
                    <Button size="small" sx={{ textTransform: 'none' }} onClick={() => setEditCompany(null)}>{t('production.scope.cancel')}</Button>
                  </Box>
                </Box>
              )}
              <Divider sx={{ my: 2, borderColor: 'var(--line-soft)' }} />
              <Typography sx={{ fontSize: 11, color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', mb: 1 }}>{t('production.addMember')}</Typography>
              <Autocomplete size="small" options={users.map((u) => u.email).filter((e) => !taken.has(e.toLowerCase()))} value={email}
                onChange={(_, v) => setEmail(v)} renderInput={(params) => <TextField {...params} label={t('production.account')} size="small" />} />
              <TextField select size="small" fullWidth label={t('production.roleField')} value={role} onChange={(e) => setRole(e.target.value as MemberRole)} sx={{ mt: 1, mb: 1.5 }}>
                {ROLES.map((r) => <MenuItem key={r} value={r}>{t(`production.role.${r}`)}</MenuItem>)}
              </TextField>
              {role === 'oem' && <ScopeEditor key={`add-${addKey}`} die={row.die} config={row.config} state={addScope} onChange={setAddScope} />}
              <Button size="small" variant="contained" disabled={busy || !email || (role === 'oem' && scopeBlocked(addScope))} sx={{ textTransform: 'none', mt: 1 }} data-testid="add-member"
                onClick={() => void act(async () => {
                  await productionApi.adminAddMember(row.die, row.config, email!, role, role === 'oem' ? inviteCategories(addScope) : undefined);
                  setEmail(null); setAddScope(initScope(null)); setAddKey((k) => k + 1);
                }, t('production.added'))}>
                {t('production.add')}
              </Button>
              {/* every access setting of a production lives here (owner 2026-12-17), not on the production page */}
              <OrderRightsCard prod={p} die={row.die} config={row.config} onChanged={() => onChanged(t('production.rightsSaved'))} />
              <Box sx={{ mt: 1.5 }} data-testid="production-digest"><DigestSettings target={{ kind: 'production', die: row.die, config: row.config }} /></Box>
              <ConfirmSettings die={row.die} config={row.config} members={p.members} />
              <Divider sx={{ my: 2, borderColor: 'var(--line-soft)' }} />
              <Button size="small" disabled={busy} sx={{ textTransform: 'none', color: '#f87171' }}
                onClick={() => { if (window.confirm(t('production.deleteConfirm'))) void act(async () => { await productionApi.adminDelete(row.die, row.config); onClose(); }, t('production.deleted')); }}>
                {t('production.delete')}
              </Button>
            </>
          )}
          {err && <Typography sx={{ fontSize: 11, color: '#f87171', mt: 1 }}>{err}</Typography>}
        </>
      )}
    </Drawer>
  );
};

const nameOf = (n: Bilingual | string | undefined, lang: string): string =>
  typeof n === 'string' ? n : (lang.startsWith('zh') ? n?.zh || n?.en : n?.en || n?.zh) ?? '';

/** "Parts he sees": all, or a set of part categories, with the exact parts and files such a member would see (server preview). */
const ScopeEditor: React.FC<{ die: string; config: string; email?: string; state: ScopeState; onChange: (state: ScopeState) => void }> = ({ die, config, email, state, onChange }) => {
  const value = valueOf(state);
  const { t, i18n } = useTranslation('admin');
  const lang = i18n.language || 'en';
  const [pv, setPv] = useState<ScopePreview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [shareBusy, setShareBusy] = useState(false);
  const [tick, setTick] = useState(0);
  // three states, never mixed up: All, a list, and no part.  CONTROLLED: the parent keeps mode, ids and "touched" (scopeEdit.ts), so the
  // screen shows what is sent; "Only these categories" with nothing chosen keeps the picker open and blocks Save / Add
  const mode: ScopeMode = state.mode;
  const key = value === null ? '*' : `[${value.join(',')}]`;
  useEffect(() => {
    let alive = true;
    setErr(null);
    void productionApi.adminScopePreview(die, config, value, email).then((r) => { if (alive) setPv(r); })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : String(e)); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [die, config, email, key, tick]);
  const share = (fileId: string) => {
    if (!value || value.length === 0) return;
    setShareBusy(true);
    productionApi.shareFile(die, config, fileId, value, true).then(() => setTick((n) => n + 1))
      .catch((e) => setErr(e instanceof Error ? e.message : String(e))).finally(() => setShareBusy(false));
  };
  const setModeTo = (m: ScopeMode) => onChange(chooseMode(state, m, (pv?.choices ?? []).map((c) => c.id)));
  const choices = pv?.choices ?? [];
  const label = (id: string) => { const c = choices.find((x) => x.id === id); return c ? (lang.startsWith('zh') ? c.zh : c.en) : id; };
  const fileName = (id: string) => pv?.files?.find((f) => f.file_id === id)?.name ?? id;
  const partName = (id: string) => nameOf(pv?.parts?.find((p) => p.id === id)?.name, lang) || id;
  return (
    <Box sx={{ mt: 1 }} data-testid="scope-editor">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
        <TextField select size="small" label={t('production.scope.field')} value={mode} onChange={(e) => setModeTo(e.target.value as ScopeMode)}
          sx={{ minWidth: 150 }} inputProps={{ 'data-testid': 'scope-mode' }}>
          <MenuItem value="all">{t('production.scope.all')}</MenuItem>
          <MenuItem value="list">{t('production.scope.list')}</MenuItem>
          <MenuItem value="none">{t('production.scope.none')}</MenuItem>
        </TextField>
        {mode === 'list' && (
          <Autocomplete multiple size="small" fullWidth options={choices.map((c) => c.id)}
            value={state.cats.filter((id) => choices.some((c) => c.id === id))} getOptionLabel={label}
            onChange={(_, v) => onChange(chooseCats(state, v))} renderInput={(params) => <TextField {...params} label={t('production.scope.categories')} />} />
        )}
        <HelpTip title={t('production.scope.tip')} />
      </Box>
      {(pv?.current_unknown ?? []).length > 0 && (
        <Tooltip title={t('production.scope.repairTip')}>
          <Typography sx={{ fontSize: 12, fontWeight: 700, color: WARN, mt: 0.5 }} data-testid="scope-repair">
            {t('production.scope.repair', { ids: pv!.current_unknown!.join(', ') })}
          </Typography>
        </Tooltip>
      )}
      {scopeBlocked(state) && <Typography sx={{ fontSize: 11.5, color: WARN, mt: 0.5 }} data-testid="scope-choose-one">{t('production.scope.chooseOne')}</Typography>}
      {err && <Typography sx={{ fontSize: 11, color: '#f87171', mt: 0.5 }}>{err}</Typography>}
      {value !== null && !scopeBlocked(state) && pv && !pv.whole_production && (
        <Box sx={{ ...PANEL, p: 1, mt: 0.75, maxHeight: 260, overflow: 'auto' }} data-testid="scope-preview">
          <Tooltip title={t('production.scope.freeTextTip')}>
            <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-1)' }}>
              {t('production.scope.sees', { parts: pv.part_count ?? 0, files: pv.file_count ?? 0 })}
            </Typography>
          </Tooltip>
          {(pv.parts ?? []).map((p) => <Typography key={p.id} sx={{ fontSize: 12, color: 'var(--text-1)' }}>{nameOf(p.name, lang)}{p.number ? ` · ${p.number}` : ''}</Typography>)}
          {(pv.files ?? []).map((f) => <Typography key={f.file_id} sx={{ fontSize: 11.5, color: 'var(--text-2)', pl: 1.5 }}>{f.name}</Typography>)}
          {(pv.unconfirmed ?? []).length > 0 && (
            <Tooltip title={t('production.scope.unconfirmedTip')}>
              <Typography sx={{ fontSize: 12, fontWeight: 700, color: '#d97706', mt: 0.75 }}>
                {t('production.scope.unconfirmed', { n: pv.unconfirmed!.length })}: {pv.unconfirmed!.map((p) => nameOf(p.name, lang)).join(', ')}
              </Typography>
            </Tooltip>
          )}
          {(pv.shared_hidden ?? []).length > 0 && (<>
            <Tooltip title={t('production.scope.sharedTip')}>
              <Typography sx={{ fontSize: 12, fontWeight: 700, color: '#d97706', mt: 0.75 }} data-testid="scope-shared-hidden">
                {t('production.scope.shared', { n: pv.shared_hidden!.length })}
              </Typography>
            </Tooltip>
            {pv.shared_hidden!.map((f) => (
              <Box key={f.file_id} sx={{ display: 'flex', alignItems: 'center', gap: 1, pl: 1.5 }}>
                <Typography sx={{ fontSize: 11.5, color: 'var(--text-2)', flex: 1 }}>{f.name}</Typography>
                {value && value.length > 0 && (
                  <Tooltip title={t('production.scope.shareTip', { cats: value.map(label).join(', ') })}>
                    <span><Button size="small" disabled={shareBusy} sx={{ textTransform: 'none', fontSize: 11.5, py: 0 }} data-testid={`scope-share-${f.file_id}`}
                      onClick={() => share(f.file_id)}>{t('production.scope.share')}</Button></span>
                  </Tooltip>
                )}
              </Box>
            ))}
          </>)}
          {pv.gains && (pv.gains.parts.length + pv.gains.files.length > 0) && (
            <Typography sx={{ fontSize: 12, color: '#16a34a', mt: 0.75 }}>{t('production.scope.gains')}: {[...pv.gains.parts.map(partName), ...pv.gains.files.map(fileName)].join(', ')}</Typography>
          )}
          {pv.loses && (pv.loses.parts.length + pv.loses.files.length > 0) && (
            <Typography sx={{ fontSize: 12, color: '#dc2626', mt: 0.5 }}>{t('production.scope.loses')}: {[...pv.loses.parts, ...pv.loses.files].join(', ')}</Typography>
          )}
        </Box>
      )}
    </Box>
  );
};

export default ProductionAccessSection;
