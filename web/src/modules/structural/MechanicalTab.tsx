/** Simulations > Mechanical: the motor's own page as it was, or any part given as STEP.  The switch stands on the right of the header row. */
import { lazy, Suspense, useEffect, useState } from 'react';
import { Box, CircularProgress } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { HeaderRight } from '../../components/common/PanelHeader';
import SubTabs from '../../components/common/SubTabs';
import { watchChunkImport } from '../../lib/chunkReload';
import { oneOf } from '../../lib/viewMemory';
import { useRememberedView } from '../../lib/useRememberedView';
import { strengthRoute } from './route';

const MechanicalPanel = lazy(watchChunkImport(() => import('../../components/mechanical/MechanicalPanel')));
const AnyPartPage = lazy(watchChunkImport(() => import('./AnyPartPage')));
type Page = 'motor' | 'part';

export default function MechanicalTab() {
  const { t } = useTranslation('structural');
  const [kept, keep] = useRememberedView<Page>('mechanical.page', 'motor', oneOf<Page>(['motor', 'part']));
  // a link to a run opens the second page, whatever was open last time (the page itself then takes the link out of the address)
  const [linked, setLinked] = useState(() => strengthRoute(window.location.href) !== null);
  useEffect(() => { if (linked) keep('part'); }, [linked, keep]);
  const page: Page = linked ? 'part' : kept;
  return (
    <>
      <HeaderRight tab="mechanical">
        <SubTabs<Page> value={page} onChange={(p) => { setLinked(false); keep(p); }} ariaLabel={t('switch')} testId="mechanical-switch"
          items={[{ id: 'motor', label: t('motor') }, { id: 'part', label: t('anyPart'), testId: 'mechanical-any-part' }]} />
      </HeaderRight>
      <Suspense fallback={<Box sx={{ p: 3 }}><CircularProgress size={22} /></Box>}>{page === 'part' ? <AnyPartPage /> : <MechanicalPanel />}</Suspense>
    </>
  );
}
