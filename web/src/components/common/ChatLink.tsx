/** "Chat" at the end of the tab row of a project and of a production: the chat of this project, in a tab of its own (lib/chatLink). */
import React from 'react';
import { Button } from '@mui/material';
import ForumOutlinedIcon from '@mui/icons-material/ForumOutlined';
import { useTranslation } from 'react-i18next';
import { chatHref, type ChatPlace } from '../../lib/chatLink';
import { isFramed } from '../../lib/framed';

const ChatLink: React.FC<{ place: ChatPlace }> = ({ place }) => {
  const { t } = useTranslation('common');
  if (isFramed()) return null;                                // the chat stands beside this page already
  return (
    <Button data-testid="open-chat" size="small" component="a" href={chatHref(place)} target="_blank" rel="noopener" startIcon={<ForumOutlinedIcon />}
      sx={{ textTransform: 'none', whiteSpace: 'nowrap', flexShrink: 0, ml: 1 }}>{t('openChat')}</Button>
  );
};

export default ChatLink;
