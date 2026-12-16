// The project's "Certification" section (owner 2026-12-05): the customer says which markets, which certificates and standards and what scope
// of testing is wanted; engineers read the same data as a summary.  Saved per project, every change logged (who, when, what).  No prices here.
// State and server calls here; the rendering is CertificationBody.
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, CircularProgress } from '@mui/material';
import { useTranslation } from 'react-i18next';
import CertificationBody from './CertificationBody';
import { certificationApi, changedFields, type CertForm, type CertView } from './certificationModel';

const ProjectCertification: React.FC<{ projectId: string; isAdmin?: boolean }> = ({ projectId, isAdmin = false }) => {
  const { ready } = useTranslation('certification');
  const [view, setView] = useState<CertView | null>(null);
  const [draft, setDraft] = useState<CertForm | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [note, setNote] = useState('');

  const adopt = useCallback((v: CertView) => { setView(v); setDraft(v.form); }, []);
  const load = useCallback(async () => {
    try { adopt(await certificationApi.get(projectId)); } catch (e: any) { setErr(e?.message ?? String(e)); }
  }, [projectId, adopt]);
  useEffect(() => { void load(); }, [load]);

  const run = async (fn: () => Promise<CertView | void>, keepDraft = false): Promise<boolean> => {
    setBusy(true); setErr(null); setSaved(false);
    try {
      const v = await fn();
      if (v) { if (keepDraft) setView(v); else adopt(v); }
      return true;
    } catch (e: any) { setErr(e?.message ?? String(e)); void load(); return false; } finally { setBusy(false); }   // a refusal reloads: the page shows what the server has
  };

  if (!ready || !view || !draft) return err ? <Alert severity="error">{err}</Alert> : <CircularProgress size={18} />;
  return (
    <CertificationBody view={view} draft={draft} busy={busy} err={err} saved={saved} note={note} isAdmin={isAdmin} editorOpen={editorOpen}
      onPatch={(p) => { setDraft({ ...draft, ...p }); setSaved(false); }}
      onSave={() => void run(async () => {
        const v = await certificationApi.save(projectId, view.version, Object.fromEntries(changedFields(view.form, draft).map((k) => [k, draft[k]])));
        setSaved(true);
        return v;
      })}
      onDiscard={() => setDraft(view.form)} onErrClose={() => setErr(null)} onNote={setNote}
      onUpload={(f) => void run(() => certificationApi.upload(projectId, f, note.trim())).then((ok) => { if (ok) setNote(''); })}
      onRemove={(f) => void run(() => certificationApi.remove(projectId, f.id))}
      onDownload={(f) => void run(() => certificationApi.download(projectId, f), true)}
      onEditor={setEditorOpen} onStandards={(list) => setView({ ...view, standards: list })} />
  );
};

export default ProjectCertification;
