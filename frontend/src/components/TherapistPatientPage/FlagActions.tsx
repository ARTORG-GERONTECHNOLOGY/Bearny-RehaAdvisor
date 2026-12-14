// src/components/TherapistPatientPage/FlagActions.tsx
import React from 'react';
import { Flag, MessageSquare } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { observer } from 'mobx-react-lite';

import type { PatientType } from '@/types';
import type { TherapistPatientsStore } from '@/stores/therapistPatientsStore';
import commentsSeenStore from '@/stores/commentsSeenStore';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { fmtDateTime, getPatientMongoId } from '@/utils/patientStatus';

type Props = {
  patient: PatientType;
  store: TherapistPatientsStore;
};

const FlagActions: React.FC<Props> = observer(({ patient, store }) => {
  const { t } = useTranslation();
  const mongoId = getPatientMongoId(patient);

  const flagTip = patient.flagged
    ? [
        t('Unflag patient'),
        [patient.flagged_by, patient.flagged_at ? fmtDateTime(patient.flagged_at) : '']
          .filter(Boolean)
          .join(' • '),
      ]
        .filter(Boolean)
        .join('\n')
    : String(t('Flag patient'));

  const commentCount = patient.comment_count ?? 0;
  const hasNewComments = commentsSeenStore.hasUnseen(mongoId, patient.last_comment_at);
  const commentsTip = hasNewComments
    ? `${t('View comments')}\n${t('New comments')}`
    : String(t('View comments'));

  return (
    <div className="flex items-center justify-center gap-1">
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label={String(patient.flagged ? t('Unflag patient') : t('Flag patient'))}
            aria-pressed={!!patient.flagged}
            disabled={store.togglingFlagIds.has(mongoId)}
            onClick={(e) => {
              e.stopPropagation();
              void store.toggleFlag(patient, t);
            }}
            className={`p-1 rounded hover:bg-back disabled:opacity-50 ${
              patient.flagged ? 'text-nok' : 'text-muted-foreground'
            }`}
          >
            <Flag className="h-4 w-4" fill={patient.flagged ? 'currentColor' : 'none'} />
          </button>
        </TooltipTrigger>
        <TooltipContent className="whitespace-pre-line">{flagTip}</TooltipContent>
      </Tooltip>

      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            aria-label={String(t('View comments'))}
            onClick={(e) => {
              e.stopPropagation();
              store.openFlagComments(patient);
            }}
            className="relative flex items-center gap-1 p-1 rounded hover:bg-back text-muted-foreground"
          >
            <MessageSquare className="h-4 w-4" />
            <span className="min-w-7 text-left text-xs">
              {commentCount > 0 ? `(${commentCount})` : ''}
            </span>
            {hasNewComments && (
              <span
                data-testid="new-comments-dot"
                className="absolute top-0.5 left-4 h-2 w-2 rounded-full bg-yellow"
              />
            )}
          </button>
        </TooltipTrigger>
        <TooltipContent className="whitespace-pre-line">{commentsTip}</TooltipContent>
      </Tooltip>
    </div>
  );
});

export default FlagActions;
