import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import apiClient from '@/api/client';
import { extractApiErrorWithDetails } from '@/utils/apiErrorMessages';
import { asString, isRecord } from '@/utils/typeGuards';

export type TextFeedbackEntry = {
  text: string;
  audio_url: string | null;
  date: string | null;
  source: 'plan' | 'library';
};

const asEntries = (data: unknown): TextFeedbackEntry[] => {
  const list = isRecord(data) && Array.isArray(data.feedback) ? data.feedback : [];
  return list.filter(isRecord).map((e) => ({
    text: asString(e.text),
    audio_url: asString(e.audio_url) || null,
    date: asString(e.date) || null,
    source: e.source === 'library' ? 'library' : 'plan',
  }));
};

/** Patients' free-text feedback on an intervention: one patient's with patientId, else the caller's patients'. */
export const useInterventionTextFeedback = (interventionId: string, patientId?: string) => {
  const { t } = useTranslation();
  const [entries, setEntries] = useState<TextFeedbackEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!interventionId) {
      setEntries([]);
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError('');
    apiClient
      .get(`/interventions/${interventionId}/text-feedback/`, {
        params: patientId ? { patient_id: patientId } : undefined,
      })
      .then((res) => {
        if (!cancelled) setEntries(asEntries(res.data));
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setEntries([]);
        setError(extractApiErrorWithDetails(err, t('Failed to load feedback.')).message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [interventionId, patientId, t]);

  return { entries, loading, error };
};
