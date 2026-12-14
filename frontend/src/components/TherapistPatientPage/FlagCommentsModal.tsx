// src/components/TherapistPatientPage/FlagCommentsModal.tsx
import React from 'react';
import { useTranslation } from 'react-i18next';
import { observer } from 'mobx-react-lite';

import StandardModal from '@/components/common/StandardModal';
import PatientCommentsContent from '@/components/TherapistPatientPage/PatientCommentsContent';
import { TherapistPatientsStore } from '@/stores/therapistPatientsStore';

type Props = {
  store: TherapistPatientsStore;
};

const FlagCommentsModal: React.FC<Props> = observer(({ store }) => {
  const { t } = useTranslation();
  const patientId = store.flagCommentsPatientId;

  return (
    <StandardModal
      show={store.showFlagCommentsModal}
      onHide={store.closeFlagComments}
      title={t('Comments')}
      description={store.flagCommentsPatientName || undefined}
      size="lg"
    >
      {patientId && (
        <PatientCommentsContent
          patientId={patientId}
          onChange={(comments) => store.updateCommentSummary(patientId, comments)}
        />
      )}
    </StandardModal>
  );
});

export default FlagCommentsModal;
