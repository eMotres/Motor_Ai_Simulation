/** What the server says does not fit, on the picture it was drawn with (the Geometry and Materials viewer, the cross-section of Configure),
 *  or, `refused`, why the 3-D model has no picture. */
import React from 'react';
import { Alert } from '@mui/material';
import { useTranslation } from 'react-i18next';
import type { GeometryWarning } from '../../stores/geometryWarningStore';
import { geometryWarningText } from '../../lib/geometryWarningText';

const GeometryWarningBanner: React.FC<{ warnings: GeometryWarning[]; refused?: boolean }> = ({ warnings, refused = false }) => {
  const { t } = useTranslation('geometry');
  return <>{warnings.map((w, i) => (
    <Alert key={`${w.code}-${i}`} severity={refused ? 'error' : 'warning'} data-testid="geometry-warning" sx={{ py: 0, borderRadius: 0, fontSize: 13, flexShrink: 0 }}>
      {geometryWarningText(w, (key, values) => t(key, values), refused)}
    </Alert>
  ))}</>;
};
export default GeometryWarningBanner;
