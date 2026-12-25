/** The place the assistant opens (page.open): the way to it in the words of the page itself, and one button.  Nothing is changed from here, the person presses on the page. */
import { Box, Button, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { ASSISTANT_PAGES, assistantPageHref, type AssistantPage } from '../../lib/assistantPages';
import { useUIStore } from '../../stores/uiStore';
import { button, soft, text } from './cardStyles';

export default function PageCard({ card, title, zh, onTab }: { card: AssistantPage; title: string; zh: boolean; onTab?: () => void }) {
  const labels = ASSISTANT_PAGES[card.page] ?? [];
  const { t } = useTranslation(['support', ...new Set(labels.map((k) => k.slice(0, k.indexOf(':'))))]);
  const setActiveTab = useUIStore((s) => s.setActiveTab);
  const href = assistantPageHref(card, zh);
  const way = labels.map((k) => t(k));
  if (!href && card.where !== 'app') return null;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.25 }}>
      {title && <Typography sx={{ ...text, fontWeight: 700 }}>{title}</Typography>}
      <Typography data-testid="operation-way" sx={text}>{way.join(' → ')}</Typography>
      <Typography sx={soft}>{t('support:operation.page.youPress')}</Typography>
      <Button size="small" variant="outlined" data-testid="operation-open" sx={{ ...button, alignSelf: 'flex-start', mt: 0.5 }}
        {...(href ? { component: 'a', href } : { onClick: () => { setActiveTab(card.view as Parameters<typeof setActiveTab>[0]); onTab?.(); } })}>{t('support:operation.page.open')}</Button>
    </Box>
  );
}
