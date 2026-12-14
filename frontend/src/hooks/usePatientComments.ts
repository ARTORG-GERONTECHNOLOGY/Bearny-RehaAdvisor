// src/hooks/usePatientComments.ts
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import apiClient from '@/api/client';
import commentsSeenStore from '@/stores/commentsSeenStore';
import type { PatientComment } from '@/types';
import { extractApiErrorWithDetails } from '@/utils/apiErrorMessages';

const asComments = (data: unknown): PatientComment[] | null => {
  const list = (data as { comments?: unknown } | null)?.comments;
  return Array.isArray(list) ? (list as PatientComment[]) : null;
};

// Mount once per patient (key={patientId}): state is not reset when patientId changes.
export const usePatientComments = (
  patientId: string,
  onChange?: (comments: PatientComment[]) => void
) => {
  const { t } = useTranslation();
  const [comments, setComments] = useState<PatientComment[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [draft, setDraft] = useState('');

  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  });

  const apply = useCallback(
    (list: PatientComment[]) => {
      setComments(list);
      // The API returns newest first.
      commentsSeenStore.markSeen(patientId, list[0]?.created_at);
      onChangeRef.current?.(list);
    },
    [patientId]
  );

  useEffect(() => {
    // Closing the modal before the response arrives must not mark the comments seen.
    let cancelled = false;
    setLoading(true);
    setError('');
    apiClient
      .get(`/patients/${patientId}/comments/`)
      .then((res) => {
        if (!cancelled) apply(asComments(res.data) ?? []);
      })
      .catch((err: unknown) => {
        if (!cancelled)
          setError(extractApiErrorWithDetails(err, t('Failed to load comments.')).message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [patientId, apply, t]);

  const addComment = async () => {
    const text = draft.trim();
    if (!text || submitting) return;
    setSubmitting(true);
    setError('');
    try {
      const res = await apiClient.post(`/patients/${patientId}/comments/`, { text });
      const list = asComments(res.data);
      if (list) apply(list);
      setDraft('');
    } catch (err: unknown) {
      setError(extractApiErrorWithDetails(err, t('Failed to add comment.')).message);
    } finally {
      setSubmitting(false);
    }
  };

  return { comments, loading, error, submitting, draft, setDraft, addComment };
};
