/**
 * MyMotorsPanel — the signed-in user's PRIVATE motor space (Motors tab).
 *
 * Shows the motors the user duplicated from the shared catalog plus motors
 * other users shared.  ▶ loads a motor as THIS CLIENT'S COPY (local geometry
 * + materials overlay + operating point — the same path as an ordinary
 * user's ▶ on a shared duty; nothing on the server changes).  Rename /
 * share / delete apply only to the user's own entries.
 */
import React, { useEffect, useState } from 'react';
import { Box, Typography, IconButton, Tooltip, Chip } from '@mui/material';
import { useAuth } from '../../contexts/AuthContext';
import { TextPromptDialog, ConfirmDialog,
         type TextPromptState, type ConfirmState } from '../common/PromptDialogs';
import { loadCompareRow, machineOfPayload } from '../../lib/compareApply';
import { guardLoad } from '../../lib/loadGuard';
import { machineLoadDeps } from '../../lib/machineLoadDeps';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';

// UI strings: locales/<lng>/motors.json (docs/I18N.md).
const tx = nsT('motors');

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

interface MyMotor {
  id: string; name: string; owner: string; shared: boolean;
  created_at?: string;
  src?: { die: string; config: string; duty?: string | null };
  machine?: { stator_diameter?: number; motor_length?: number;
              num_slots?: number; num_poles?: number };
}

const MyMotorsPanel: React.FC = () => {
  useTranslation('motors'); // re-render on language change; lazy-loads the namespace
  const { user } = useAuth();
  const [mine, setMine] = useState<MyMotor[]>([]);
  const [shared, setShared] = useState<MyMotor[]>([]);
  // false where every account has a motor space of its own (the servers): nobody else would see a shared motor, so no button
  const [canShare, setCanShare] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [askText, setAskText] = useState<TextPromptState | null>(null);
  const [askConfirm, setAskConfirm] = useState<ConfirmState | null>(null);

  const load = async () => {
    try {
      const r = await fetch(`${API}/api/my_motors`);
      if (!r.ok) { setMine([]); setShared([]); return; }
      const d = await r.json();
      setMine(d.mine ?? []); setShared(d.shared ?? []); setCanShare(d.can_share === true);
    } catch { /* backend away — the section just stays empty */ }
  };
  useEffect(() => {
    if (!user) return;
    void load();
    const onChanged = () => { void load(); };
    window.addEventListener('family-changed', onChanged);
    return () => window.removeEventListener('family-changed', onChanged);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  if (!user || (mine.length === 0 && shared.length === 0)) return null;

  // The same road as a Compare row (lib/compareApply): the active die is released first, the geometry goes with its winding, nothing
  // follows a refusal, and every material and the operating point go with it.  The write used to be taken for done, so after a refusal
  // the winding and materials of the copy lay on the sheet of the previous motor.
  const applyMotor = async (m: MyMotor) => {
    if (!(await guardLoad({ die: m.name, config: '', duty: null }))) return;
    setMsg(null);
    try {
      const r = await fetch(`${API}/api/my_motors/${encodeURIComponent(m.id)}/payload`);
      if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
      const res = await loadCompareRow(m.name, machineOfPayload(await r.json()), machineLoadDeps(`My motors: ${m.name}`));
      if (!res.ok) { setMsg(`✗ ${res.error}`); return; }
      // The stored numbers of the previous motor leave the Simulation tab; the panels read their fields again.
      for (const e of ['sim-design-applied', 'sim-settings-restored', 'family-machine-changed']) window.dispatchEvent(new CustomEvent(e));
      setMsg(res.incomplete.length ? `✗ '${m.name}' is loaded only in part: ${res.incomplete.join('; ')}. Load it again before a run.`
        : `✓ '${m.name}' loaded (your copy)`);
    } catch (e: any) { setMsg(`✗ ${e?.message ?? e}`); }
  };

  const rename = (m: MyMotor) => setAskText({
    title: `Rename '${m.name}'`, label: 'New name', initial: m.name,
    onSubmit: async (name) => {
      const r = await fetch(`${API}/api/my_motors/${encodeURIComponent(m.id)}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }) });
      setMsg(r.ok ? `✓ renamed to '${name}'` : `✗ ${(await r.json()).detail ?? r.status}`);
      void load();
    },
  });
  const toggleShare = async (m: MyMotor) => {
    const r = await fetch(`${API}/api/my_motors/${encodeURIComponent(m.id)}/share?unshare=${m.shared}`,
      { method: 'POST' });
    setMsg(r.ok ? (m.shared ? `✓ '${m.name}' is private again` : `✓ '${m.name}' is now shared`)
                : `✗ ${(await r.json()).detail ?? r.status}`);
    void load();
  };
  const remove = (m: MyMotor) => setAskConfirm({
    title: `Delete '${m.name}' from your motors?`,
    body: 'Only your private copy is deleted; the catalog motor it came from stays.',
    onConfirm: async () => {
      const r = await fetch(`${API}/api/my_motors/${encodeURIComponent(m.id)}`, { method: 'DELETE' });
      setMsg(r.ok ? `✓ deleted` : `✗ ${(await r.json()).detail ?? r.status}`);
      void load();
    },
  });

  const Row: React.FC<{ m: MyMotor; own: boolean }> = ({ m, own }) => (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.4 }}>
      <Tooltip title="Load this motor as your working copy (nothing shared changes)">
        <IconButton size="small" onClick={() => void applyMotor(m)}
          sx={{ color: '#34d399', p: 0.25 }}>▶</IconButton>
      </Tooltip>
      <Typography sx={{ fontSize: 12, color: 'var(--text-1)', fontWeight: 600 }}>{m.name}</Typography>
      {m.machine?.stator_diameter != null && (
        <Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>
          Ø {m.machine.stator_diameter} mm · {m.machine.num_slots}s/{m.machine.num_poles}p · {m.machine.motor_length} mm
        </Typography>
      )}
      {own ? (
        <>
          <Chip size="small" label={m.shared ? 'shared' : 'private'}
            sx={{ height: 16, fontSize: 9,
                  color: m.shared ? '#34d399' : 'var(--text-3)',
                  bgcolor: 'transparent',
                  border: `1px solid ${m.shared ? '#34d39955' : 'var(--line-soft)'}` }} />
          <Tooltip title={tx('rename')}><IconButton size="small" onClick={() => rename(m)}
            sx={{ color: 'var(--text-3)', p: 0.25, fontSize: 13 }}>✎</IconButton></Tooltip>
          {(canShare || m.shared) && (
            <Tooltip title={m.shared ? 'Make private again' : 'Share with everyone'}>
              <IconButton size="small" onClick={() => void toggleShare(m)}
                sx={{ color: '#60a5fa', p: 0.25, fontSize: 13 }}>{m.shared ? '🔒' : '⤴'}</IconButton>
            </Tooltip>
          )}
          <Tooltip title={tx('deleteYourCopy')}><IconButton size="small" onClick={() => remove(m)}
            sx={{ color: '#f87171', p: 0.25, fontSize: 13, ml: 1.5 }}>✕</IconButton></Tooltip>
        </>
      ) : (
        <Chip size="small" label={`by ${m.owner}`}
          sx={{ height: 16, fontSize: 9, color: 'var(--text-3)',
                bgcolor: 'transparent', border: '1px solid var(--line-soft)' }} />
      )}
    </Box>
  );

  return (
    <Box sx={{ p: 2, mb: 2, borderRadius: 2, border: '1px solid var(--line-soft)',
               bgcolor: 'var(--panel-2)' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5 }}>
        <Typography sx={{ fontWeight: 800, color: '#a78bfa', fontSize: '0.95rem' }}>
          {tx('myMotors')}
        </Typography>
        <Box sx={{ flex: 1 }} />
        {msg && <Typography sx={{ fontSize: 11,
          color: msg.startsWith('✗') ? '#fca5a5' : '#34d399' }}>{msg}</Typography>}
      </Box>
      {mine.map(m => <Row key={m.id} m={m} own />)}
      {shared.length > 0 && (
        <>
          <Typography sx={{ fontSize: 10, color: 'var(--text-4)', mt: 1,
            textTransform: 'uppercase', letterSpacing: '0.04em' }}>{tx('sharedByOthers')}</Typography>
          {shared.map(m => <Row key={m.id} m={m} own={false} />)}
        </>
      )}
      <TextPromptDialog state={askText} onClose={() => setAskText(null)} />
      <ConfirmDialog state={askConfirm} onClose={() => setAskConfirm(null)} />
    </Box>
  );
};

export default MyMotorsPanel;
