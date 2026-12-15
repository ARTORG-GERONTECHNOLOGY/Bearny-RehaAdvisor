import React from 'react';
import { useTranslation } from 'react-i18next';
import { FaChevronDown } from 'react-icons/fa';

import { Badge } from '@/components/ui/badge';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Spinner } from '@/components/ui/spinner';
import InfoBubble from '@/components/common/InfoBubble';
import { useInterventionTextFeedback } from '@/hooks/useInterventionTextFeedback';
import { fmtDateTime } from '@/utils/patientStatus';

type Props = {
  interventionId: string;
  /** Only this patient's feedback; without it, the feedback of the caller's patients. */
  patientId?: string;
  title: string;
  info?: string;
};

/** A collapsible list of patients' free-text feedback on an intervention, for therapists. */
const InterventionTextFeedback: React.FC<Props> = ({ interventionId, patientId, title, info }) => {
  const { t } = useTranslation();
  const { entries, loading, error } = useInterventionTextFeedback(interventionId, patientId);
  const empty = !loading && !error && entries.length === 0;

  return (
    <Collapsible
      // Another intervention or patient starts closed, so an empty list can't stay stuck open.
      key={`${interventionId}|${patientId ?? ''}`}
      className="group/tf rounded-md border"
      disabled={loading || empty}
    >
      <div className="relative flex items-center gap-2 p-3">
        {/* A full-row layer, so the info button can sit next to the title without nesting buttons. */}
        <CollapsibleTrigger asChild>
          <button
            type="button"
            aria-label={title}
            className="absolute inset-0 rounded-md disabled:cursor-default"
          />
        </CollapsibleTrigger>
        <span className="font-semibold leading-none">{title}</span>
        {info && (
          <span className="relative z-10 flex">
            <InfoBubble tooltip={info} />
          </span>
        )}
        <span className="ml-auto flex items-center gap-2" data-testid="text-feedback-count">
          {loading ? (
            <Spinner aria-label={t('Loading…')} />
          ) : (
            <Badge variant="dashboard">{error ? '–' : entries.length}</Badge>
          )}
          <FaChevronDown
            aria-hidden
            className="text-zinc-400 transition-transform group-data-[state=open]/tf:rotate-180 group-data-[disabled]/tf:opacity-40"
          />
        </span>
      </div>
      <CollapsibleContent>
        {error ? (
          <div className="px-3 pb-3 text-sm text-destructive">{error}</div>
        ) : (
          <ul className="flex max-h-80 flex-col gap-3 overflow-y-auto px-3 pb-3">
            {entries.map((e, idx) => (
              <li
                key={`${e.date ?? ''}-${idx}`}
                className="border-b border-border pb-2 last:border-b-0"
              >
                <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span>{fmtDateTime(e.date ?? undefined)}</span>
                  {e.source === 'library' && <Badge variant="dashboard">{t('Library')}</Badge>}
                </div>
                {e.text && <p className="mt-1 text-sm whitespace-pre-wrap">{e.text}</p>}
                {e.audio_url && (
                  <audio controls preload="none" src={e.audio_url} className="mt-1 w-full" />
                )}
              </li>
            ))}
          </ul>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
};

export default InterventionTextFeedback;
