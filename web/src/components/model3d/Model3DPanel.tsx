// The "3D model" tab: look at, rotate, section and download the 3D model of a granted motor.
//
// One model for everybody (owner 2026-10-13): every signed-in user who may see the motor can look at it and rotate it.  The
// tools (parts, exploded view, section, measure) and the STEP download come together with the NDA: ONE flag, the server's
// `can_download` (403 on the STEP without it), decides what this panel shows (lib/model3d.ts panelParts).  Without NDA:
// the model, the motor picker, Fit, the "Download after NDA" note and the Sign button.  No bill of materials, no prices.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, IconButton, MenuItem, Popover, Select, Tooltip, Typography,
} from '@mui/material';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import DownloadIcon from '@mui/icons-material/Download';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import { useLastMotorState } from '../../lib/lastMotor';
import NdaDialog from './NdaDialog';
import VerificationStatus from './VerificationStatus';
import { lockedKind, parseAccess, type AccessInfo } from '../../lib/verification';

import { model3dToolbar, type Model3DItem } from '../../lib/viewerToolbar';
import { useAssemblyRows } from '../common/useAssemblyTree';
import { materialsForSelection, type MaterialChoiceName, type PartMaterialRow } from '../../lib/partMaterialInfo';
import { modelBase as base, responseDetail as detail, modelGlbUrl } from '../../lib/model3dHost';
import { usePartTreeData } from '../geometry/useConstruction';
import { UnifiedViewer } from '../../modules/viewer3d';
import {
  filenameFromDisposition, formatBytes, fullToolsOpen, modelKey, modelLabel, resolveModel, viewOf,
  type ModelInfo, type PartGroup,
} from '../../lib/model3d';

const API = ((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '');
const REMEMBER = 'model3d.last';

const onlyKey = (only: ReadonlyArray<{ die: string; config: string }> | null): string => (only ? only.map((o) => `${o.die}\u0000${o.config}`).join('\u0001') : '');
const rd = (k: string): string | null => { try { return localStorage.getItem(k); } catch { return null; } };
const wr = (k: string, v: string): void => { try { localStorage.setItem(k, v); } catch { /* private window */ } };

export interface Model3DPanelProps {
  /** the project's "3D model" tab (owner 2026-11-22): only these motors (the project's linked configurations), the first one that
   * has a model opens; nothing is remembered for Configure.  Absent = the Configure tab (every model this account may open). */
  only?: ReadonlyArray<{ die: string; config: string }> | null;
  /** the project page in the chat's frame: nothing to sign or verify there */
  viewOnly?: boolean;
}

const Model3DPanel: React.FC<Model3DPanelProps> = ({ only = null, viewOnly = false }) => {
  // `ready` = the lazy namespace has arrived: until then t() would print the raw key ("downloadLocked", "nda.sign").
  const { t, ready, i18n } = useTranslation('model3d');
  const { selection: openMotor } = useLastMotorState();
  const [models, setModels] = useState<ModelInfo[] | null>(null);
  const [canDownload, setCanDownload] = useState(false);
  // the applicant verification behind it: signing the NDA opens a case, the tools open when it is VERIFIED (server `access`)
  const [access, setAccess] = useState<AccessInfo>({ state: 'nda', nda_signed: false });
  const [reload, setReload] = useState(0);
  const [ndaOpen, setNdaOpen] = useState(false);
  const [hasPdf, setHasPdf] = useState(false);
  const [key, setKey] = useState<string>('');
  // the motor open in Configure has no built model (only some motors have one yet)
  const [preparing, setPreparing] = useState(false);
  const [nodes, setNodes] = useState<PartGroup[]>([]);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [dl, setDl] = useState<'idle' | 'busy'>('idle');

  const model = useMemo(() => models?.find((m) => modelKey(m) === key) ?? null, [models, key]);

  useEffect(() => {
    if (only) return undefined;            // the Configure header names the model open in ITS tab, not the project's
    window.dispatchEvent(new CustomEvent('model3d-view-selected', { detail: { name: model ? modelLabel(model) : null } }));
    return () => { window.dispatchEvent(new CustomEvent('model3d-view-selected', { detail: { name: null } })); };
  }, [model, !!only]); // eslint-disable-line react-hooks/exhaustive-deps

  // the list of models this account may open
  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const r = await fetch(`${API}/api/model3d/models`);
        if (!r.ok) { if (live) setErr(await detail(r)); return; }
        const j = await r.json();
        if (!live) return;
        setCanDownload(j.can_download === true);
        setAccess(parseAccess(j.access, j.can_download === true));
        const all = j.models as ModelInfo[];
        setModels(only ? all.filter((m) => only.some((o) => o.die === m.die && o.config === m.config)) : all);
      } catch (e: any) { if (live) setErr(e?.message ?? String(e)); }
    })();
    return () => { live = false; };
  }, [reload, onlyKey(only)]); // eslint-disable-line react-hooks/exhaustive-deps

  // what the tab opens on: the motor open in Configure, until the person picks one here himself
  const pickedHere = useRef(false);
  useEffect(() => {
    if (!models || pickedHere.current) return;
    // the project tab: the first linked motor (in the project's order) that has a model; none = "in preparation"
    const first = only ? only.map((o) => models.find((m) => modelKey(m) === modelKey(o))).find((m) => !!m) ?? null : null;
    const pick = only ? { model: first, preparing: !first && only.length > 0 } : resolveModel(models, rd(REMEMBER), openMotor);
    setKey(pick.model ? modelKey(pick.model) : '');
    setPreparing(pick.preparing);
  }, [models, openMotor?.die, openMotor?.config]); // eslint-disable-line react-hooks/exhaustive-deps

  // does this account have a signed NDA PDF on file ("Your signed NDA")
  const loadMine = useCallback(async () => {
    try {
      const r = await fetch(`${API}/api/nda/mine`);
      if (r.ok) setHasPdf(((await r.json()) as { has_pdf?: boolean }).has_pdf === true);
    } catch { /* the link just stays hidden */ }
  }, []);
  useEffect(() => { void loadMine(); }, [loadMine]);

  // THE part tree of the open motor (names only, after the NDA) - the same tree as Geometry > Full and Materials > Full
  // owner 2026-10-15: the full construction (tree, tools) only for view 'full' (NDA + verification); everybody else sees the SIMPLIFIED model
  const full = fullToolsOpen(viewOf(model, canDownload));
  const { tree } = usePartTreeData(model?.die ?? null, model?.config ?? null, 'model3d', !!model && full, model?.glb_sha256 ?? 0);
  // THE tree: the "Motor Assembly" panel over the viewer (eye toggles, swatches, Coil n / Magnet n N|S ...), only after the NDA
  const assembly = useAssemblyRows(tree, nodes);

  // the material of the clicked part (owner 2026-12-17): the same full-view gate as the tree; known materials only (lib/partMaterialInfo)
  const [partMats, setPartMats] = useState<{ parts: PartMaterialRow[]; choices: MaterialChoiceName[] } | null>(null);
  useEffect(() => {
    setPartMats(null);
    if (!model || !full) return undefined;
    let live = true;
    fetch(`${API}/api/family/die/${encodeURIComponent(model.die)}/part_materials?config=${encodeURIComponent(model.config)}`, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => { if (live && j?.available) setPartMats({ parts: j.parts ?? [], choices: j.choices ?? [] }); })
      .catch(() => { /* no material card: the tree works without it */ });
    return () => { live = false; };
  }, [model?.die, model?.config, full]); // eslint-disable-line react-hooks/exhaustive-deps
  const materialLines = useMemo(() => materialsForSelection(selectedKey, assembly, partMats?.parts ?? null, partMats?.choices ?? null,
    i18n.language || 'en'), [selectedKey, assembly, partMats, i18n.language]);

  const [infoAnchor, setInfoAnchor] = useState<HTMLElement | null>(null);


  const download = async (file = 'model.step') => {
    if (!model) return;
    setDl('busy'); setErr(null);
    try {
      const r = await fetch(`${base(model)}/${file}`);
      if (!r.ok) { setErr(await detail(r)); return; }
      const name = filenameFromDisposition(r.headers.get('Content-Disposition'), `${model.motor_id}${file === 'simplified.step' ? '_simplified' : ''}.step`);
      const href = URL.createObjectURL(await r.blob());
      const a = document.createElement('a');
      a.href = href; a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(href), 10_000);
    } catch (e: any) { setErr(e?.message ?? String(e)); } finally { setDl('idle'); }
  };

  const downloadPdf = async () => {
    try {
      const r = await fetch(`${API}/api/nda/mine/pdf`);
      if (!r.ok) { setErr(await detail(r)); return; }
      const href = URL.createObjectURL(await r.blob());
      const a = document.createElement('a');
      a.href = href; a.download = filenameFromDisposition(r.headers.get('Content-Disposition'), 'NDA.pdf');
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(href), 10_000);
    } catch (e: any) { setErr(e?.message ?? String(e)); }
  };

  const picker = (
    <Select size="small" fullWidth value={key} displayEmpty disabled={!models?.length}
      onChange={(e) => { pickedHere.current = true; setKey(String(e.target.value)); setPreparing(false); if (!only) wr(REMEMBER, String(e.target.value)); }}
      renderValue={(v) => (v ? modelLabel(models?.find((m) => modelKey(m) === v) ?? { die: '', config: '' }) : (openMotor ? `${openMotor.die} · ${openMotor.config}` : ''))}
>
      {(models ?? []).map((m) => <MenuItem key={modelKey(m)} value={modelKey(m)} sx={{ fontSize: 13 }}>{modelLabel(m)}</MenuItem>)}
    </Select>
  );

  const entries = model3dToolbar({ canDownload, models: models?.length ?? 0, preparing, stepAvailable: !!model?.step_available, hasPdf, simplified: !!model?.simplified_available,
    ndaSigned: lockedKind(access) === 'verification' })
    .filter((e) => !viewOnly || !(['sign', 'verify', 'yourNda'] as Model3DItem[]).includes(e.id));
  const has = (id: Model3DItem) => entries.some((e) => e.id === id);
  const enabled = (id: Model3DItem) => entries.find((e) => e.id === id)?.enabled !== false;
  const inline = { display: 'flex', alignItems: 'center', gap: 0.75 } as const;

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <NdaDialog open={ndaOpen} onClose={() => setNdaOpen(false)} onSigned={() => { setReload((n) => n + 1); void loadMine(); }} />

      {/* ONE compact toolbar on top (it wraps on a narrow screen); the viewer below takes the whole width and height */}
      {ready && (
        <Box data-testid="model3d-toolbar" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.25, px: 1.25, py: 0.5, flexShrink: 0,
          borderBottom: '1px solid var(--line-soft)', bgcolor: 'var(--panel)' }}>
          {has('motor') && <Box sx={{ flex: '0 1 250px', minWidth: 170 }}>{picker}</Box>}
          {has('download') && (
            <Button size="small" variant="contained" disabled={!enabled('download') || dl === 'busy'} data-testid="tool-download"
              startIcon={dl === 'busy' ? <CircularProgress size={14} /> : <DownloadIcon sx={{ fontSize: 16 }} />}
              onClick={() => void download()} sx={{ textTransform: 'none', fontSize: 12.5 }}>
              {t('downloadStep')}{model?.step_bytes ? ` (${formatBytes(model.step_bytes)})` : ''}
            </Button>
          )}
          {has('simplified') && (
            <Tooltip title={t('downloadSimplifiedTip')}>
              <span>
                <Button size="small" variant="outlined" disabled={!enabled('simplified') || dl === 'busy'} data-testid="tool-download-simplified"
                  startIcon={<DownloadIcon sx={{ fontSize: 16 }} />} onClick={() => void download('simplified.step')}
                  sx={{ textTransform: 'none', fontSize: 12.5 }}>
                  {t('downloadSimplified')}{model?.simplified_step_bytes ? ` (${formatBytes(model.simplified_step_bytes)})` : ''}
                </Button>
              </span>
            </Tooltip>
          )}
          {has('yourNda') && (
            <Button size="small" onClick={() => void downloadPdf()} sx={{ textTransform: 'none', fontSize: 12, color: 'var(--text-2)' }}>
              {t('nda.yourNda')}
            </Button>
          )}
          {has('ndaNote') && (
            <Box sx={inline}>
              <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('downloadLocked')}</Typography>
              <HelpTip title={t('downloadLockedHelp')} />
            </Box>
          )}
          {has('verify') && <VerificationStatus access={access} />}
          {has('sign') && (
            <Button size="small" variant="contained" onClick={() => setNdaOpen(true)} sx={{ textTransform: 'none', fontSize: 12.5 }}>
              {t('nda.sign')}
            </Button>
          )}
          {models && !models.length && <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('none')}</Typography>}
          <Box sx={{ flex: 1 }} />
          {has('info') && (
            <>
              <Tooltip title={t('infoTip')}>
                <IconButton size="small" data-testid="tool-info" onClick={(e) => setInfoAnchor(e.currentTarget)} aria-label={t('infoTip')}>
                  <InfoOutlinedIcon sx={{ fontSize: 18 }} />
                </IconButton>
              </Tooltip>
              <Popover open={!!infoAnchor} anchorEl={infoAnchor} onClose={() => setInfoAnchor(null)}
                anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }} transformOrigin={{ vertical: 'top', horizontal: 'right' }}>
                <Box sx={{ p: 1.5, maxWidth: 320, display: 'flex', flexDirection: 'column', gap: 0.75 }}>
                  {model?.version && (
                    <Typography sx={{ fontSize: 11.5, color: 'var(--text-2)' }}>
                      {t('version', { template: model.version.template ?? '?', built: (model.version.built_at ?? '').slice(0, 10), hash: model.version.param_hash ?? '' })}
                    </Typography>
                  )}
                  <Typography sx={{ fontSize: 11.5, color: 'var(--text-3)' }}>{t('stamped')}</Typography>
                </Box>
              </Popover>
            </>
          )}
        </Box>
      )}

      <Box sx={{ position: 'relative', flex: 1, minHeight: 0, minWidth: 0 }}>
        <UnifiedViewer sourceKey={model ? `${modelKey(model)}:${model.glb_sha256 ?? ''}:${model.simplified_glb_sha256 ?? ''}` : ''} resetKey={`model3d:${model ? modelKey(model) : ''}`}
          glbUrl={modelGlbUrl(model, canDownload)} toolbarSpec={full ? 'full' : 'simplified'} tree={ready ? assembly : null}
          selectedKey={selectedKey} onSelectedKeyChange={setSelectedKey} contextLostText={t('contextLost')} simplifiedText={t('simplifiedLine')} simplifiedTip={t('simplifiedLineTip')}
          noViewText={t('noView')} onLoaded={({ groups }) => setNodes(groups)} hostExtras={<>
            {err && <Alert severity="error" sx={{ position: 'absolute', bottom: 8, left: 8, right: 8, fontSize: 12, zIndex: 3 }} onClose={() => setErr(null)}>{err}</Alert>}
            {ready && full && materialLines.length > 0 && (
              <Box data-testid="model3d-part-material" sx={{ position: 'absolute', left: 8, bottom: err ? 56 : 8, zIndex: 2, maxWidth: 320,
                px: 1.25, py: 0.75, borderRadius: 1.5, border: '1px solid var(--line)', bgcolor: 'var(--panel)', pointerEvents: 'auto' }}>
                <Typography sx={{ fontSize: 11, fontWeight: 600, color: 'var(--text-2)' }}>{t('material')}</Typography>
                {materialLines.map((l) => (
                  <Typography key={l.part} sx={{ fontSize: 12, color: 'var(--text-1)' }}>
                    {materialLines.length > 1 ? `${l.part}: ` : ''}<b>{l.material}</b>
                  </Typography>
                ))}
              </Box>
            )}
            {ready && preparing && !model && <Typography sx={{ position: 'absolute', top: '45%', left: 0, right: 0, textAlign: 'center', fontSize: 13, color: 'var(--text-3)' }}>{t('inPreparation')}</Typography>}
          </>} />
      </Box>
    </Box>
  );
};

export default Model3DPanel;
