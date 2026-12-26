/**
 * The texts of a card that the server translated into English, because the person spoke a language the application does not keep (owner 2026-12-26: names in the
 * application are in English).  Each one stands under the words of the person and can be corrected here; the corrected words prepare the same card again.
 */
import { useState } from 'react';
import { Box, Button, TextField, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import type { OperationInput, OperationTranslated } from '../../lib/supportFlow';
import { button, text } from './cardStyles';

export default function TranslatedWords({ of, busy, onChanged, onCorrect }: { of: OperationTranslated; busy: boolean; onChanged: (on: boolean) => void; onCorrect: (input: OperationInput) => void }) {
  const { t } = useTranslation('support');
  const [now, setNow] = useState<Record<string, string>>({});
  const differ = (texts: Record<string, string>) => of.texts.filter((w) => (texts[w.key] ?? w.en).trim() !== w.en);
  const changed = differ(now);
  const write = (texts: Record<string, string>) => { setNow(texts); onChanged(differ(texts).length > 0); };
  return (
    <Box data-testid="operation-translated" sx={{ mt: 0.75, display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Typography sx={{ ...text, fontWeight: 600 }}>{t('operation.translated.title')}</Typography>
      {of.texts.map((w) => (
        <Box key={w.key}>
          <Typography sx={{ ...text, overflowWrap: 'anywhere' }}>{t(`operation.field.${w.key}`)}: {w.said}</Typography>
          <TextField size="small" fullWidth multiline maxRows={4} disabled={busy} value={now[w.key] ?? w.en} onChange={(e) => write({ ...now, [w.key]: e.target.value })}
            slotProps={{ htmlInput: { 'aria-label': t(`operation.field.${w.key}`), 'data-testid': 'operation-translated-text' } }} sx={{ mt: 0.25 }} />
        </Box>
      ))}
      {changed.length > 0 && (
        <Button size="small" variant="outlined" data-testid="operation-correct" disabled={busy || changed.some((w) => !now[w.key].trim())} sx={{ ...button, alignSelf: 'flex-start' }}
          onClick={() => onCorrect({ ...of.input, ...Object.fromEntries(changed.map((w) => [w.key, now[w.key].trim()])) })}>{t('operation.translated.use')}</Button>
      )}
    </Box>
  );
}
