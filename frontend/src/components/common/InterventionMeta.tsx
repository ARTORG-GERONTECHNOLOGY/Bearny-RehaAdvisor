import React from 'react';
import { useTranslation } from 'react-i18next';
import { FaGlobe } from 'react-icons/fa';
import StarIcon from '@/assets/icons/interventions/star.svg?react';
import StarRating from '@/components/RehaTablePage/StarRating';

const hasRating = (rating: number | null | undefined, count: number | null | undefined) =>
  typeof rating === 'number' && rating > 0 && (count ?? 0) > 0;

const formatRating = (rating: number, count: number | null | undefined) =>
  `${rating.toFixed(1)} (${count})`;

type InterventionMetaRowProps = {
  typeLabel?: string;
  languages: string[];
  rating?: number | null;
  ratingCount?: number | null;
};

export const InterventionMetaRow: React.FC<InterventionMetaRowProps> = ({
  typeLabel,
  languages,
  rating,
  ratingCount,
}) => {
  const { t } = useTranslation();
  const parts: React.ReactNode[] = [];
  if (typeLabel) parts.push(<span key="type">{typeLabel}</span>);
  if (languages.length > 0) {
    parts.push(
      <span key="lang" className="flex items-center gap-1">
        <FaGlobe />
        {languages.map((l) => l.toUpperCase()).join(', ')}
      </span>
    );
  }
  if (hasRating(rating, ratingCount)) {
    const label = t('Average rating from all patients');
    parts.push(
      <span
        key="rating"
        className="inline-flex items-center gap-1"
        title={label}
        aria-label={`${label}: ${formatRating(rating!, ratingCount)}`}
        data-testid="compact-rating"
      >
        <StarIcon className="h-3 w-3" aria-hidden />
        {formatRating(rating!, ratingCount)}
      </span>
    );
  }

  return (
    <div className="text-zinc-500 text-xs flex items-center gap-2 flex-wrap">
      {parts.map((part, i) => (
        <React.Fragment key={i}>
          {i > 0 && <span>·</span>}
          {part}
        </React.Fragment>
      ))}
    </div>
  );
};

type RatingSummaryProps = {
  rating?: number | null;
  count?: number | null;
  patientRating?: number | null;
  patientCount?: number | null;
};

export const RatingSummary: React.FC<RatingSummaryProps> = ({
  rating,
  count,
  patientRating,
  patientCount,
}) => {
  const { t } = useTranslation();
  const showAll = hasRating(rating, count);
  const showPatient = hasRating(patientRating, patientCount);
  if (!showAll && !showPatient) return null;

  return (
    <div
      className="flex items-center gap-2 flex-wrap text-sm text-muted-foreground"
      data-testid="rating-summary"
    >
      {showAll && <StarRating value={rating} />}
      {showAll && (
        <span title={t('Average rating from all patients')}>
          {showPatient && `${t('All')} `}
          {formatRating(rating!, count)}
        </span>
      )}
      {showAll && showPatient && <span>·</span>}
      {showPatient && (
        <span>
          {t('This patient')} {formatRating(patientRating!, patientCount)}
        </span>
      )}
    </div>
  );
};
