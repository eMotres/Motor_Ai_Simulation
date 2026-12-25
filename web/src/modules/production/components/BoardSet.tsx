/**
 * The recorded file set of a circuit board in the part's row (owner 2026-12-25): the files of ONE revision that belong together, each with its role.  A board is
 * ordered from this set.  "Record the file set" proposes the roles from the names; the person sets them and saves; a saved set never changes, a new one follows it.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { downloadFile, productionApi } from '../api';
import { firstForm, formBody, formProblem, otherRevision, paramShown, paramWrong, type SetForm, type SetRow } from '../boardSets';
import type { BoardInfo, BoardParams, BoardSet as SetRec, BoardWarning, ProdCtx } from '../types';

const small = { textTransform: 'none' as const, fontSize: 12 };
const chip = { height: 20, fontSize: 11 };

/** One warning as a sentence. */
export const useWarningText = () => {
  const { t } = useTranslation('production');
  return (w: BoardWarning) => t(`boards.warn.${w.code}`, { file: w.file ?? '', refs: w.refs ?? '' });
};

/** The parameters of the board in one line; "" when none were given. */
export const useParamsText = () => {
  const { t } = useTranslation('production');
  return (p: BoardParams | undefined) => (!p ? '' : [
    p.layers && t('boards.params.layersIs', { n: p.layers }), p.thickness_mm && `${p.thickness_mm} mm`,
    p.copper_oz && t('boards.params.copperIs', { oz: p.copper_oz }), p.inner_copper_oz && t('boards.params.innerIs', { oz: p.inner_copper_oz }),
    p.finish && t(`boards.params.finishes.${p.finish}`), p.colour && t(`boards.params.colours.${p.colour}`), p.sides && t(`boards.params.sidesOf.${p.sides}`)].filter(Boolean).join(', '));
};

/** The files of a set (or of one variant of it): the role, the name (a click downloads it), the marks. */
export const BoardFiles: React.FC<{ ctx: Pick<ProdCtx, 'die' | 'config'>; set: SetRec; variant?: string; onError: (e: string) => void }> = ({ ctx, set, variant, onError }) => {
  const { t } = useTranslation('production');
  const files = variant === undefined ? set.files : set.files.filter((f) => !f.variants.length || f.variants.includes(variant));
  return (
    <Box data-testid="board-files" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      {files.map((f) => (
        <Box key={f.file_id} sx={{ display: 'flex', gap: 0.75, alignItems: 'center', flexWrap: 'wrap', minWidth: 0 }}>
          <Chip size="small" label={t(`boards.role.${f.role}`)} sx={{ ...chip, minWidth: 84 }} />
          <Tooltip title={`sha256 ${f.sha256}`}>
            <Button size="small" sx={{ ...small, justifyContent: 'flex-start', textAlign: 'left', overflowWrap: 'anywhere', minWidth: 0 }}
              onClick={() => void downloadFile(ctx.die, ctx.config, f.file_id, f.name).catch((e) => onError(e instanceof Error ? e.message : String(e)))}>{f.name}</Button>
          </Tooltip>
          {variant === undefined && f.variants.map((v) => <Chip key={v} size="small" variant="outlined" label={v} sx={chip} />)}
          {f.unchanged && <Tooltip title={t('boards.unchangedTip')}><Chip size="small" color="info" variant="outlined" label={t('boards.unchanged')} sx={chip} /></Tooltip>}
          {f.stale && <Chip size="small" color="warning" label={t('boards.stale')} sx={chip} data-testid="board-file-stale" />}
        </Box>
      ))}
    </Box>
  );
};

const RecordDialog: React.FC<{ ctx: ProdCtx; partId: string; info: BoardInfo; onClose: () => void; onSaved: (info: BoardInfo) => void }> = ({ ctx, partId, info, onClose, onSaved }) => {
  const { t } = useTranslation('production');
  const [form, setForm] = useState<SetForm>(() => firstForm(info));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const problem = formProblem(form);
  const row = (id: string, change: Partial<SetRow>) => setForm((f) => ({ ...f, rows: f.rows.map((r) => (r.file.file_id === id ? { ...r, ...change } : r)) }));
  const param = (key: keyof BoardParams, value: string) => setForm((f) => ({ ...f, params: { ...f.params, [key]: value } }));
  const save = async () => {
    setBusy(true); setErr(null);
    try { onSaved(await productionApi.recordBoardSet(ctx.die, ctx.config, partId, formBody(form))); }
    catch (e) { setErr(t('failed', { reason: e instanceof Error ? e.message : String(e) })); } finally { setBusy(false); }
  };
  return (
    <Dialog open onClose={busy ? undefined : onClose} maxWidth="md" fullWidth data-testid="board-record-dialog">
      <DialogTitle sx={{ fontSize: 15, display: 'flex', alignItems: 'center', gap: 0.5 }}>{t('boards.record')}<HelpTip title={t('boards.recordTip')} /></DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
        <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap', pt: 1 }}>
          <TextField size="small" required label={t('boards.revision')} value={form.revision} error={problem === 'revision'} onChange={(e) => setForm({ ...form, revision: e.target.value })}
            sx={{ width: 160 }} inputProps={{ maxLength: 40, 'data-testid': 'board-revision' }} />
          <FormControlLabel sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{t('boards.withAssembly')}</Typography>}
            control={<Checkbox size="small" checked={form.assembly} onChange={(e) => setForm({ ...form, assembly: e.target.checked })} inputProps={{ 'aria-label': t('boards.withAssembly') }} />} />
        </Box>
        <Box data-testid="board-params" sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
          {(['layers', 'thickness_mm', 'copper_oz', 'inner_copper_oz'] as const).filter((k) => paramShown(form, k)).map((k) => (
            <TextField key={k} size="small" label={t(`boards.params.${k}`)} value={form.params[k]} error={paramWrong(form, k)} onChange={(e) => param(k, e.target.value)}
              sx={{ width: 150 }} inputProps={{ inputMode: 'decimal', maxLength: 6, 'data-testid': `board-param-${k}` }} />
          ))}
          {(['finish', 'colour', 'sides'] as const).filter((k) => paramShown(form, k)).map((k) => (
            <TextField key={k} select size="small" label={t(`boards.params.${k}`)} value={form.params[k]} onChange={(e) => param(k, String(e.target.value))} sx={{ width: 190 }} data-testid={`board-param-${k}`}>
              <MenuItem value="">—</MenuItem>
              {info.choices[k].map((v) => <MenuItem key={v} value={v}>{t(`boards.params.${{ finish: 'finishes', colour: 'colours', sides: 'sidesOf' }[k]}.${v}`)}</MenuItem>)}
            </TextField>
          ))}
          <HelpTip title={t('boards.params.tip')} />
        </Box>
        {form.rows.length === 0 && <Alert severity="info" sx={{ fontSize: 12.5 }}>{t('boards.noFiles')}</Alert>}
        {form.rows.map((r) => (
          <Box key={r.file.file_id} data-testid="board-row" sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap', borderTop: '1px solid var(--line-soft)', pt: 1 }}>
            <FormControlLabel sx={{ m: 0, flex: '1 1 260px', minWidth: 0 }} label={<Typography sx={{ fontSize: 12.5, overflowWrap: 'anywhere' }}>{r.file.name}</Typography>}
              control={<Checkbox size="small" checked={r.use} onChange={(e) => row(r.file.file_id, { use: e.target.checked })} inputProps={{ 'aria-label': r.file.name }} />} />
            {!r.file.own && <Tooltip title={t('boards.otherPartTip')}><Chip size="small" variant="outlined" label={t('boards.otherPart')} sx={chip} /></Tooltip>}
            <TextField select size="small" label={t('boards.what')} value={r.role} disabled={!r.use} error={r.use && !r.role} onChange={(e) => row(r.file.file_id, { role: String(e.target.value) })} sx={{ width: 150 }}>
              {info.roles.map((k) => <MenuItem key={k} value={k}>{t(`boards.role.${k}`)}</MenuItem>)}
            </TextField>
            <Tooltip title={t('boards.variantsTip')}>
              <TextField size="small" label={t('boards.variants')} value={r.variants} disabled={!r.use} onChange={(e) => row(r.file.file_id, { variants: e.target.value })} sx={{ width: 190 }} />
            </Tooltip>
            {r.use && otherRevision(r.file, form.revision) && (
              <Tooltip title={t('boards.unchangedTip')}>
                <FormControlLabel sx={{ m: 0 }} label={<Typography sx={{ fontSize: 12.5 }}>{t('boards.unchangedFrom', { rev: r.file.revision })}</Typography>}
                  control={<Checkbox size="small" checked={r.unchanged} onChange={(e) => row(r.file.file_id, { unchanged: e.target.checked })} inputProps={{ 'aria-label': t('boards.unchangedFrom', { rev: r.file.revision }) }} />} />
              </Tooltip>
            )}
          </Box>
        ))}
        {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      </DialogContent>
      <DialogActions>
        {problem && <Typography role="status" sx={{ fontSize: 12.5, color: '#b45309', mr: 'auto', ml: 1 }}>{t(`boards.problem.${problem}`)}</Typography>}
        <Button size="small" disabled={busy} sx={small} onClick={onClose}>{t('cancel')}</Button>
        <Button size="small" variant="contained" disabled={busy || problem !== null} sx={small} data-testid="board-record-save" onClick={() => void save()}>{t('boards.record')}</Button>
      </DialogActions>
    </Dialog>
  );
};

const BoardSet: React.FC<{ ctx: ProdCtx; partId: string }> = ({ ctx, partId }) => {
  const { t } = useTranslation('production');
  const text = useWarningText();
  const paramsText = useParamsText();
  const [info, setInfo] = useState<BoardInfo | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [form, setForm] = useState(false);
  const fail = useCallback((e: string) => setErr(t('failed', { reason: e })), [t]);
  const load = useCallback(() => productionApi.board(ctx.die, ctx.config, partId).then(setInfo), [ctx.die, ctx.config, partId]);
  useEffect(() => {
    let alive = true;
    setInfo(null); setErr(null);
    productionApi.board(ctx.die, ctx.config, partId).then((r) => { if (alive) setInfo(r); }).catch((e) => { if (alive) fail(e instanceof Error ? e.message : String(e)); });
    return () => { alive = false; };
  }, [ctx.die, ctx.config, partId, fail]);
  const now = info?.sets[0];
  return (
    <Box data-testid="board-set" sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
      {!info && !err && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('loading')}</Typography>}
      {info && (
        <>
          <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
            {now ? (
              <>
                <Tooltip title={t('boards.recordedBy', { by: now.created_by, at: now.created_at.slice(0, 16).replace('T', ' ') })}>
                  <Chip size="small" color="success" label={t('parts.revision', { rev: now.revision })} sx={{ ...chip, fontWeight: 700 }} data-testid="board-current" />
                </Tooltip>
                <Chip size="small" variant="outlined" label={t(now.assembly ? 'boards.withAssembly' : 'boards.bare')} sx={chip} />
                {now.params && <Typography data-testid="board-params-text" sx={{ fontSize: 12.5 }}>{paramsText(now.params)}</Typography>}
                {now.variants.every((v) => v.placed) && (
                  <Tooltip title={t('boards.placedTip')}><Chip size="small" color="success" variant="outlined" label={t('boards.placed')} sx={chip} data-testid="board-placed" /></Tooltip>
                )}
              </>
            ) : <Typography sx={{ fontSize: 12.5 }}>{t('boards.none')}</Typography>}
            {/* the files may have changed since the section was opened: the form starts from the list as it is now */}
            <Button size="small" variant="outlined" sx={small} data-testid="board-record" onClick={() => { setErr(null); load().then(() => setForm(true)).catch((e) => fail(e instanceof Error ? e.message : String(e))); }}>{t('boards.record')}</Button>
            <HelpTip title={t('boards.tip')} />
          </Box>
          {now && <BoardFiles ctx={ctx} set={now} onError={fail} />}
          {now?.variants.map((v) => {
            const wrong = [...(v.gerber ? [] : [t('boards.noGerber')]), ...v.warnings.map(text)];
            return wrong.length ? (
              <Alert key={v.name} severity={v.gerber ? 'warning' : 'error'} sx={{ fontSize: 12.5 }} data-testid="board-warnings">
                {v.name && <b>{v.name}</b>}{wrong.map((w) => <Box key={w}>{w}</Box>)}
              </Alert>
            ) : null;
          })}
          {info.sets.length > 1 && <Typography sx={{ fontSize: 12.5, color: 'var(--text-3)' }}>{t('boards.earlier', { list: info.sets.slice(1).map((s) => `${s.revision} (${s.created_at.slice(0, 10)})`).join(', ') })}</Typography>}
          {form && <RecordDialog ctx={ctx} partId={partId} info={info} onClose={() => setForm(false)} onSaved={(r) => { setInfo(r); setForm(false); }} />}
        </>
      )}
    </Box>
  );
};

export default BoardSet;
