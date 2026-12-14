// src/components/TherapistPatientPage/PatientCommentsContent.tsx
import React from 'react';
import { useTranslation } from 'react-i18next';

import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Spinner } from '@/components/ui/spinner';
import { usePatientComments } from '@/hooks/usePatientComments';
import type { PatientComment } from '@/types';
import { fmtDateTime } from '@/utils/patientStatus';

type Props = {
  patientId: string;
  onChange?: (comments: PatientComment[]) => void;
};

const CommentsPanel: React.FC<Props> = ({ patientId, onChange }) => {
  const { t } = useTranslation();
  const { comments, loading, error, submitting, draft, setDraft, addComment } = usePatientComments(
    patientId,
    onChange
  );

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void addComment();
  };

  return (
    <div>
      <form onSubmit={handleSubmit} className="flex flex-col gap-2">
        <Textarea
          value={draft}
          onChange={(e) => setDraft(e.currentTarget.value)}
          placeholder={String(t('e.g. Called patient, left voicemail.'))}
          disabled={submitting}
          maxLength={1000}
          rows={3}
          className="bg-white border-accent"
        />
        <div className="flex justify-end">
          <Button type="submit" size="dashboard" disabled={submitting || !draft.trim()}>
            {submitting ? String(t('Adding...')) : String(t('Add comment'))}
          </Button>
        </div>
      </form>

      {error && (
        <Alert variant="destructive" className="mt-3">
          {error}
        </Alert>
      )}

      <div className="mt-4">
        <h6 className="text-sm font-semibold mb-2">{t('History')}</h6>

        {loading ? (
          <div className="text-center py-4">
            <Spinner />
          </div>
        ) : comments.length === 0 ? (
          <div className="text-muted-foreground text-sm">{t('No comments yet.')}</div>
        ) : (
          <ul className="flex flex-col gap-3">
            {comments.map((c, idx) => (
              <li
                key={`${c.created_at ?? idx}-${c.commented_by}`}
                className="border-b border-border pb-2 last:border-b-0"
              >
                <div className="flex justify-between gap-2 text-xs text-muted-foreground">
                  <span>{c.commented_by || t('Unknown')}</span>
                  <span>{fmtDateTime(c.created_at || undefined)}</span>
                </div>
                <p className="text-sm mt-1 whitespace-pre-wrap">{c.text}</p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
};

// Keyed so a response for one patient can never render under another.
const PatientCommentsContent: React.FC<Props> = (props) => (
  <CommentsPanel key={props.patientId} {...props} />
);

export default PatientCommentsContent;
