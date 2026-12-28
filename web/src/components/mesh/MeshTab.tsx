// The Mesh tab (owner 2026-12-28): 2D | 3D.  2D is the element mesh of the cross-section with its settings, 3D the volume mesh of Electromagnetic 3D; whoever may
// not open that calculation has the 2-D page only, without sub-tabs.
import React, { lazy, Suspense } from 'react';
import { useTranslation } from 'react-i18next';
import { oneOf } from '../../lib/viewMemory';
import { useRememberedView } from '../../lib/useRememberedView';
import SubTabs from '../common/SubTabs';
import { HeaderTabs } from '../common/PanelHeader';
import MeshPanel from './MeshPanel';
import { MESH_PAGE } from './meshPage';

const Mesh3DPage = lazy(() => import('./Mesh3DPage'));
const PAGES = ['2d', '3d'] as const;

const MeshTab: React.FC<{ solid: boolean }> = ({ solid }) => {
  const { t } = useTranslation();
  const [page, setPage] = useRememberedView<typeof PAGES[number]>(MESH_PAGE, '2d', oneOf(PAGES));
  if (!solid) return <MeshPanel />;
  return <>
    <HeaderTabs tab="mesh"><SubTabs value={page} items={PAGES.map((id) => ({ id, label: id.toUpperCase() }))} onChange={setPage} ariaLabel={t('tabs.mesh')} testId="mesh-tabs" /></HeaderTabs>
    {page === '3d' ? <Suspense fallback={null}><Mesh3DPage /></Suspense> : <MeshPanel />}
  </>;
};
export default MeshTab;
