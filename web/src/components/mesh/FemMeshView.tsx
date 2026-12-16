/**
 * FemMeshView - the solver's triangle mesh in the shared 3-D viewer (modules/viewer3d): the same toolbar row, cube and part tree as every other
 * model view, with the spec of a field scene (no section, exploded view or measuring).  The mesh is flat coloured per domain, its triangle edges and
 * domain outlines are the Edges control.
 */
import React, { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { UnifiedViewer } from '../../modules/viewer3d';
import { femMeshParts, femMeshTree, type FemMeshPayload } from '../../lib/femMeshParts';

let serial = 0;                                  // one key per mesh object: a new mesh is a new scene, a re-render of the same one is not

const FemMeshView: React.FC<{ payload: FemMeshPayload | null }> = ({ payload }) => {
  const { t } = useTranslation('model3d');
  const parts = useMemo(() => (payload && payload.n_triangles > 0 ? femMeshParts(payload) : null), [payload]);
  const sourceKey = useMemo(() => `mesh:${++serial}`, [payload]);   // eslint-disable-line react-hooks/exhaustive-deps
  const tree = useMemo(() => (parts ? femMeshTree(parts, (name) => t(`meshDomains.${name}`)) : null), [parts, t]);
  if (!parts) return null;
  return <UnifiedViewer sourceKey={sourceKey} resetKey={sourceKey} activeParts={parts} toolbarSpec="field" tree={tree}
    treeTitle={t('meshDomains.title')} contextLostText={t('contextLost')} noViewText="" />;
};

export default FemMeshView;
