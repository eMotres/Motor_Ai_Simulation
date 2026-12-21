// One status line (owner 2026-12-17: «точно понимать что все ознакомлены и согласны или нет»): seen x/N · agreed y/N · disagreed z ·
// no answer w, coloured; a click shows each member's line with the reasons of a disagreement.
import React, { useState } from 'react';
import { Box, Chip, Collapse, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { TONE_COLOR, tone, type ConfirmBlock } from '../confirmations';

const ConfirmStatusLine: React.FC<{ block: ConfirmBlock | undefined; label?: string; testId?: string }> = ({ block, label, testId = 'confirm-status' }) => {
  const { t } = useTranslation('production');
  const [open, setOpen] = useState(false);
  if (!block || !block.counts.required) return null;
  const c = block.counts, col = TONE_COLOR[tone(c)];
  return (
    <Box data-testid={testId}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap', cursor: 'pointer' }} onClick={() => setOpen(!open)}>
        <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: col }} />
        {label && <Typography sx={{ fontSize: 12, fontWeight: 700 }}>{label}</Typography>}
        <Typography sx={{ fontSize: 12, color: 'var(--text-2)' }}>
          {t('confirm.line', { seen: c.seen, agreed: c.agreed, n: c.required, disagreed: c.disagreed, none: c.no_answer })}
        </Typography>
      </Box>
      <Collapse in={open}>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.25, mt: 0.5, pl: 2 }}>
          {block.members.map((m) => (
            <Box key={m.email} sx={{ display: 'flex', gap: 0.75, alignItems: 'center', flexWrap: 'wrap' }}>
              <Typography sx={{ fontSize: 12 }}>{m.email}</Typography>
              <Chip size="small" label={t(`confirm.summary.${m.summary}`)} sx={{ height: 18, fontSize: 10.5, color: m.summary === 'agreed' ? '#16a34a' : m.summary === 'disagreed' ? '#dc2626' : 'var(--text-2)' }} />
              {m.last_at && <Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>{String(m.last_at).slice(0, 16).replace('T', ' ')}</Typography>}
              {m.disagreed.map((d) => <Typography key={d.item} sx={{ fontSize: 11.5, color: '#dc2626' }}>{d.reason}</Typography>)}
            </Box>
          ))}
        </Box>
      </Collapse>
    </Box>
  );
};

export default ConfirmStatusLine;
