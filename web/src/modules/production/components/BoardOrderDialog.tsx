/**
 * What a person answers before a circuit board goes into an order (owner 2026-12-25): the assembly variant, and every warning of the file set ticked one by one.
 * The caller repeats its own request with the answers (``boards``); the order keeps what was confirmed.
 */
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../../../components/common/HelpTip';
import { answersBody, answersReady, firstAnswers, warningsOf, type Answer, type Answers } from '../boardSets';
import type { BoardAnswer, BoardQuestion, ProdCtx } from '../types';
import { BoardFiles, useWarningText } from './BoardSet';

const BoardOrderDialog: React.FC<{ ctx: Pick<ProdCtx, 'die' | 'config'>; questions: BoardQuestion[]; lang: 'en' | 'zh'; busy: boolean; onClose: () => void; onAnswer: (boards: Record<string, BoardAnswer>) => void }> =
  ({ ctx, questions, lang, busy, onClose, onAnswer }) => {
    const { t } = useTranslation('production');
    const text = useWarningText();
    const [answers, setAnswers] = useState<Answers>(() => firstAnswers(questions));
    const [err, setErr] = useState<string | null>(null);
    useEffect(() => { setAnswers(firstAnswers(questions)); setErr(null); }, [questions]);
    const change = (id: string, next: Partial<Answer>) => setAnswers((a) => ({ ...a, [id]: { ...a[id], ...next } }));
    return (
      <Dialog open onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth data-testid="board-order-dialog">
        <DialogTitle sx={{ fontSize: 15, display: 'flex', alignItems: 'center', gap: 0.5 }}>{t('boards.ask.title')}<HelpTip title={t('boards.ask.tip')} /></DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          {questions.map((q) => {
            const a = answers[q.part_id];
            const variant = q.set?.variants.find((v) => v.name === a?.variant);
            return (
              <Box key={q.part_id} data-testid="board-question" sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                <Typography sx={{ fontSize: 13.5, fontWeight: 700 }}>{q.name[lang] || q.name.en || q.name.zh || q.part_id}{q.set ? ` · ${t('parts.revision', { rev: q.set.revision })}` : ''}</Typography>
                {q.reason === 'newer' && <Alert severity="info" sx={{ fontSize: 12.5 }}>{t('boards.ask.newer')}</Alert>}
                {q.set && !(q.set.variants.length === 1 && !q.set.variants[0].name) && (
                  <TextField select size="small" required label={t('boards.ask.variant')} value={a?.variant ?? ''} onChange={(e) => change(q.part_id, { variant: String(e.target.value), confirmed: [] })} data-testid="board-variant">
                    {q.set.variants.map((v) => <MenuItem key={v.name} value={v.name}>{v.name}</MenuItem>)}
                  </TextField>
                )}
                {q.set && variant && <BoardFiles ctx={ctx} set={q.set} variant={variant.name} onError={(e) => setErr(t('failed', { reason: e }))} />}
                {variant && !variant.gerber && <Alert severity="error" sx={{ fontSize: 12.5 }}>{t('boards.noGerber')}</Alert>}
                {warningsOf(q, a).map((w) => (
                  <FormControlLabel key={w.key} sx={{ m: 0, alignItems: 'flex-start' }} label={<Typography sx={{ fontSize: 12.5, pt: 0.75, overflowWrap: 'anywhere' }}>{text(w)}</Typography>}
                    control={<Checkbox size="small" checked={a?.confirmed.includes(w.key) ?? false} inputProps={{ 'aria-label': text(w) }}
                      onChange={(e) => change(q.part_id, { confirmed: e.target.checked ? [...(a?.confirmed ?? []), w.key] : (a?.confirmed ?? []).filter((k) => k !== w.key) })} />} />
                ))}
              </Box>
            );
          })}
          {err && <Alert severity="error" sx={{ fontSize: 12.5 }}>{err}</Alert>}
        </DialogContent>
        <DialogActions>
          <Button size="small" disabled={busy} sx={{ textTransform: 'none' }} onClick={onClose}>{t('cancel')}</Button>
          <Button size="small" variant="contained" disabled={busy || !answersReady(questions, answers)} sx={{ textTransform: 'none' }} data-testid="board-answer" onClick={() => onAnswer(answersBody(questions, answers))}>{t('boards.ask.go')}</Button>
        </DialogActions>
      </Dialog>
    );
  };

export default BoardOrderDialog;
