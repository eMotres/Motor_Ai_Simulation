import React, { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { UnifiedViewer } from '../../modules/viewer3d';
import { useActiveViewerAdapter } from '../model3d/ActiveModelAdapter';
import { useMotorStore, useUIStore } from '../../stores/motorStore';
import { useLastMotorState } from '../../lib/lastMotor';
import MaterialBar from './MaterialBar';
import GeometryWarningBanner from './GeometryWarningBanner';
import { useGeometryWarningStore } from '../../stores/geometryWarningStore';

const familyKey = (key:string|null):string|null => key?.startsWith('coil_')?'coils':key?.startsWith('magnet_')?'magnets':key;
/** An account with no motor open (`geometry` null, see ParameterVariationTable) gets no picture: the shape the server would answer with is
 *  the machine its workspace started on, not a motor somebody opened. */
const UnifiedActiveMotorScene: React.FC<{ force3d?: boolean }> = (props) => {
  const noMotor = useMotorStore((s) => s.geometry === null);
  const restoring = useLastMotorState().status === 'loading';
  return noMotor && !restoring ? null : <Scene {...props} />;
};

const Scene: React.FC<{ force3d?: boolean }> = ({ force3d = false }) => {
  const { t } = useTranslation('geometry');
  const renderMode = useUIStore((s) => s.renderMode);
  const toggleRenderMode = useUIStore((s) => s.toggleRenderMode);
  const selected = useUIStore((s) => s.selectedPart);
  const setSelectedPart = useUIStore((s) => s.setSelectedPart);
  const source = useActiveViewerAdapter();
  const warnings = useGeometryWarningStore((s) => s.warnings);
  useEffect(() => { if (force3d && renderMode === '2d') toggleRenderMode(); }, [force3d, renderMode, toggleRenderMode]);
  return <UnifiedViewer sourceKey={source.sourceKey} resetKey={source.sourceKey} activeParts={source.parts} toolbarSpec="full" tree={source.tree}
    selectedKey={selected} onSelectedKeyChange={(key) => setSelectedPart(familyKey(key) as Parameters<typeof setSelectedPart>[0])}
    contextLostText={t('contextLost')} hostExtras={<><GeometryWarningBanner warnings={warnings} /><MaterialBar /></>} />;
};
export default UnifiedActiveMotorScene;
