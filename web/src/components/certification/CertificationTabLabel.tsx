// The label of the project's "Certification" tab (owner 2026-12-05), in its own small file so the section loads only when it opens.
import React from 'react';
import { useTranslation } from 'react-i18next';

const CertificationTabLabel: React.FC = () => {
  const { t } = useTranslation('certification');
  return <>{t('tab', { defaultValue: 'Certification' })}</>;
};

export default CertificationTabLabel;
