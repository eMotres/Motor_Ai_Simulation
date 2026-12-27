/** The sub-tabs of a production as the factory sees them: the same pages, the counts as badges; on a phone the four daily pages and "More". */
import React, { useState } from 'react';
import { Box, Button, IconButton, Menu, MenuItem, Tooltip } from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import { useTranslation } from 'react-i18next';
import SubTabs from '../../../components/common/SubTabs';
import { useNarrow } from '../../../components/common/useNarrow';
import { splitPhoneTabs } from '../factoryParts';

export interface TabCount { n: number; urgent: boolean; tip: string }

/** The way back on a phone: the arrow alone, so that the four daily pages fit beside it (the picture of the factory's phone page); its name is in the
 *  tooltip and for a screen reader.  Everywhere else the shared BackToListButton with its label stays. */
export const PhoneBack: React.FC<{ label: string; onClick: () => void }> = ({ label, onClick }) => (
  <Tooltip title={label}><IconButton data-testid="production-back" aria-label={label} onClick={onClick} color="primary" sx={{ width: 40, height: 40, flexShrink: 0 }}><ArrowBackIcon sx={{ fontSize: 20 }} /></IconButton></Tooltip>
);

const FactoryTabs: React.FC<{ value: string; tabs: readonly string[]; counts: Record<string, TabCount | undefined>; onChange: (id: string) => void; onReselect: (id: string) => void }> =
  ({ value, tabs, counts, onChange, onReselect }) => {
    const { t } = useTranslation('production');
    const narrow = useNarrow();
    const [anchor, setAnchor] = useState<HTMLElement | null>(null);
    const { main, more } = narrow ? splitPhoneTabs(tabs) : { main: [...tabs], more: [] as string[] };
    const label = (id: string) => {
      const c = counts[id];
      return (
        <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}>
          {t(`tabs.${id}`)}
          {c && c.n > 0 && <Box component="span" data-testid={`tab-count-${id}`} sx={{ minWidth: 18, height: 18, px: 0.6, borderRadius: 9, fontSize: 11, fontWeight: 700, lineHeight: '18px', textAlign: 'center',
            ...(c.urgent ? { bgcolor: '#dc2626', color: '#fff' } : { bgcolor: 'var(--panel)', color: 'var(--text-1)' }) }}>{c.n}</Box>}
        </Box>
      );
    };
    const inMore = more.includes(value);
    const items = main.map((id) => ({ id, label: label(id), tip: counts[id]?.tip, testId: `production-tab-${id}` }));
    return (
      <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
        <SubTabs value={value} items={items} ariaLabel={t('title')} onChange={onChange} onReselect={onReselect} />
        {/* pinned beside the row: it must not scroll out of sight with the longer words of a language */}
        {more.length > 0 && <Button size="small" data-testid="production-tab-more" aria-haspopup="menu" aria-expanded={!!anchor} onClick={(e) => setAnchor(e.currentTarget)} color={inMore ? 'primary' : 'inherit'}
          sx={{ textTransform: 'none', whiteSpace: 'nowrap', flexShrink: 0, minWidth: 0, px: 0.75, minHeight: 36, fontSize: '0.8rem', borderRadius: 0, borderBottom: '2px solid', borderColor: inMore ? 'primary.main' : 'transparent' }}>
          {inMore ? t(`tabs.${value}`) : t('factory.more')} ▾</Button>}
        <Menu open={!!anchor} anchorEl={anchor} onClose={() => setAnchor(null)}>
          {more.map((id) => <MenuItem key={id} selected={id === value} sx={{ minHeight: 44 }} onClick={() => { setAnchor(null); onChange(id); }}>{label(id)}</MenuItem>)}
        </Menu>
      </Box>
    );
  };

export default FactoryTabs;
