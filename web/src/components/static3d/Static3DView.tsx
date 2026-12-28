/**
 * Static3DView - the static 3-D views (geometry, mesh, solved field of one sector) in the shared 3-D viewer (modules/viewer3d): the same toolbar row,
 * cube and part tree as every other model view.  The panel's own controls (field, cuts, repeat, mirror, switches) stay in mesh/Mesh3DPage; what is drawn
 * is built by lib/static3dParts.  Repeat / mirror are instances over one geometry.
 */
import React, { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { UnifiedViewer } from '../../modules/viewer3d';
import { static3dParts, static3dTree, type Static3DInput } from '../../lib/static3dParts';

const Static3DView: React.FC<Static3DInput & { sourceKey: string }> = ({ sourceKey, ...input }) => {
  const { t } = useTranslation('model3d');
  // every prop the picture depends on is in the input; a switch rebuilds the parts under the same key and the camera stays
  const parts = useMemo(() => static3dParts(input), [input.geom, input.surface, input.scale, input.vectors, input.wireframe, input.showCoils, input.showEndTurns,   // eslint-disable-line react-hooks/exhaustive-deps
    input.showMagnetArrows, input.fullRing, input.mirrorZ, input.modelledHalfOnly, input.sectorDeg, input.nSectors, input.antiperiodic, input.radiusMm, input.showGrid, input.smooth]);
  const tree = useMemo(() => static3dTree(parts, (id, vars) => t(`static3d.${id}`, vars)), [parts, t]);
  return <UnifiedViewer sourceKey={sourceKey} resetKey={sourceKey} activeParts={parts} toolbarSpec="field" tree={tree} keepView
    treeTitle={t('static3d.title')} contextLostText={t('contextLost')} noViewText="" />;
};

export default Static3DView;
