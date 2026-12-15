import React, { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { FaLock } from 'react-icons/fa';
import { Clock } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ButtonGroup } from '@/components/ui/button-group';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';
import { RatingSummary } from '@/components/common/InterventionMeta';
import InterventionMediaViewer from '@/components/common/InterventionMediaViewer';
import InterventionTextFeedback from '@/components/common/InterventionTextFeedback';
import { useInterventionVariant } from '@/hooks/useInterventionVariant';
import {
  getAimBadgeClass,
  getAllMedia,
  getVisibleMedia,
  getInterventionAim,
  getInterventionTags,
  getContentTypeIcon,
  getTypeIcon,
  type PatientRating,
} from '@/utils/interventions';
import { asString, isRecord } from '@/utils/typeGuards';

type Props = {
  show: boolean;
  /** A library item or a rehabilitation plan entry. */
  item: unknown;
  handleClose: () => void;
  /** The patient's own rating; shown only where a patient is in context. */
  patientRating?: PatientRating | null;
  /** The patient in context; adds a section with only their text feedback. */
  patientId?: string;
};

type PatientType = { type?: unknown; diagnosis?: unknown; frequency?: unknown };

const num = (v: unknown) => (typeof v === 'number' ? v : null);

const TranslatedText: React.FC<{ shown: string; original: string; translated: boolean }> = ({
  shown,
  original,
  translated,
}) =>
  translated ? (
    <Tooltip>
      <TooltipTrigger asChild>
        <span>{shown}</span>
      </TooltipTrigger>
      <TooltipContent>{original}</TooltipContent>
    </Tooltip>
  ) : (
    <>{original}</>
  );

/** Intervention details for therapists, from the library and from a patient's plan. */
const InterventionDetailPopup: React.FC<Props> = ({
  show,
  item,
  handleClose,
  patientRating,
  patientId,
}) => {
  const { t } = useTranslation();
  const v = useInterventionVariant(item, show);
  const current = v.current;

  const media = useMemo(() => getVisibleMedia(getAllMedia(current)), [current]);
  const tags = useMemo(() => getInterventionTags(current), [current]);
  const aim = getInterventionAim(current);

  if (!current) return null;

  const title = asString(current.title);
  const description = asString(current.description);
  const isPrivate = Boolean(current.is_private);
  const provider = asString(current.provider).trim();
  const externalId = asString(current.external_id).trim();
  const originalLang = asString(current.original_language).trim().toUpperCase();
  const showLangRow = v.loadingLangs || v.langOptions.length > 0;
  // "for all levels" and "unisex" say nothing about who the intervention suits.
  const facts = [
    { label: 'Cognitive level', value: current.cognitive_level, neutral: 'for all levels' },
    { label: 'Physical level', value: current.physical_level, neutral: 'for all levels' },
    { label: 'Sex specific', value: current.sex_specific, neutral: 'unisex' },
  ]
    .map((f) => ({ ...f, value: asString(f.value).trim() }))
    .filter((f) => f.value && f.value.toLowerCase() !== f.neutral);
  const duration = num(current.duration);
  const contentType = asString(current.content_type).trim();
  const ContentTypeIcon = getContentTypeIcon(contentType);
  const AimIcon = getTypeIcon(aim);
  const patientTypes = (Array.isArray(current.patient_types) ? current.patient_types : []).filter(
    isRecord
  ) as PatientType[];
  // From the prop, not the current variant: a switched variant carries no rating.
  const base = isRecord(item) ? item : {};
  const interventionId = asString(base._id) || asString(current._id);

  return (
    <TooltipProvider>
      <Dialog open={show} onOpenChange={(open) => !open && handleClose()}>
        <DialogContent className="max-w-3xl" onPointerDownOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 flex-wrap">
              {isPrivate && (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span className="text-muted-foreground">
                      <FaLock />
                    </span>
                  </TooltipTrigger>
                  <TooltipContent>{t('Private intervention')}</TooltipContent>
                </Tooltip>
              )}
              <TranslatedText
                shown={v.translatedTitle}
                original={title}
                translated={Boolean(v.titleLang)}
              />
            </DialogTitle>
            {externalId && (
              <div className="text-xs text-muted-foreground">
                {t('ID')}: {externalId}
              </div>
            )}
            <RatingSummary
              rating={num(base.avg_rating)}
              count={num(base.rating_count)}
              patientRating={patientRating?.averageRating}
              patientCount={patientRating?.ratingCount}
            />
          </DialogHeader>

          <div className="w-full">
            {(showLangRow || originalLang) && (
              <div className="mb-3">
                {showLangRow && (
                  <div>
                    <div className="flex items-center justify-between mb-2">
                      <h5 className="text-base font-semibold mb-0">{t('Languages')}</h5>
                      {v.loadingLangs && (
                        <small className="text-sm text-muted-foreground">{t('Loading…')}</small>
                      )}
                    </div>
                    <ButtonGroup>
                      {v.langOptions.map(({ language }) => {
                        const active = language === v.currentLang;
                        return (
                          <Button
                            key={language}
                            size="dashboard"
                            variant={active ? undefined : 'secondary'}
                            onClick={() => void v.switchLang(language)}
                            aria-pressed={active}
                          >
                            {language.toUpperCase()}
                          </Button>
                        );
                      })}
                    </ButtonGroup>
                  </div>
                )}
                {originalLang && (
                  <div className="mt-1 text-xs text-muted-foreground">
                    {t('Original language')}: {originalLang}
                  </div>
                )}
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-3">
              <div>
                <h5 className="text-base font-semibold mb-2">{t('Description')}</h5>
                <p className="text-muted-foreground mb-2">
                  <TranslatedText
                    shown={v.translatedText}
                    original={description}
                    translated={Boolean(v.detectedLang)}
                  />
                </p>

                {(aim || contentType) && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {aim && (
                      <Badge variant="dashboard" className={getAimBadgeClass(aim)}>
                        {AimIcon && <AimIcon className="size-4" />}
                        {t(aim)}
                      </Badge>
                    )}
                    {contentType && (
                      <Badge variant="dashboard" className="bg-brand/5 border-brand text-brand">
                        <span className="sr-only">{t('Media type')}: </span>
                        {ContentTypeIcon && <ContentTypeIcon className="size-4" />}
                        {t(contentType)}
                      </Badge>
                    )}
                  </div>
                )}
                {(provider || duration !== null || facts.length > 0) && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {provider && (
                      <Badge variant="dashboard">
                        {t('Provider')}: {provider}
                      </Badge>
                    )}
                    {duration !== null && (
                      <Badge variant="dashboard">
                        <span className="sr-only">{t('Duration')}: </span>
                        <Clock className="size-3.5" aria-hidden="true" />
                        {duration} {t('min')}
                      </Badge>
                    )}
                    {facts.map(({ label, value }) => (
                      <Badge key={label} variant="dashboard">
                        {t(label)}: {t(value)}
                      </Badge>
                    ))}
                  </div>
                )}

                {tags.length > 0 && (
                  <div className="mt-3">
                    <div className="font-semibold mb-1">{t('Tags')}</div>
                    <div className="flex flex-wrap gap-2" aria-label={t('Tags')}>
                      {tags.map((tag) => (
                        <Badge key={tag} variant="dashboard">
                          {t(tag, { defaultValue: tag })}
                        </Badge>
                      ))}
                    </div>
                  </div>
                )}

                {!isPrivate && patientTypes.length > 0 && (
                  <div className="mt-3">
                    <div className="font-semibold mb-1">{t('Recommended for')}</div>
                    <div className="flex flex-wrap gap-2">
                      {patientTypes.map((pt, idx) => (
                        <Badge key={idx} variant="dashboard">
                          {[pt.type, pt.diagnosis, pt.frequency]
                            .map((x) => asString(x).trim())
                            .filter(Boolean)
                            .map((x) => t(x))
                            .join(' • ')}
                        </Badge>
                      ))}
                    </div>
                  </div>
                )}

                {asString(current.preview_img) && (
                  <div className="mt-3">
                    <div className="font-semibold mb-2">{t('Preview')}</div>
                    <img
                      src={asString(current.preview_img)}
                      alt={t('Preview')}
                      loading="lazy"
                      className="max-w-full h-auto rounded max-h-60 object-cover"
                    />
                  </div>
                )}
              </div>

              <div>
                <h5 className="text-base font-semibold mb-2">{t('Media')}</h5>
                <div>
                  <InterventionMediaViewer media={media} />
                </div>
              </div>

              {interventionId && (
                <div>
                  <h5 className="text-base font-semibold mb-2">{t('Text Feedback')}</h5>
                  <div className="flex flex-col gap-2">
                    {patientId && (
                      <InterventionTextFeedback
                        interventionId={interventionId}
                        patientId={patientId}
                        title={t('This patient')}
                      />
                    )}
                    <InterventionTextFeedback
                      interventionId={interventionId}
                      title={t('Your patients')}
                      info={t(
                        'Feedback from patients in your clinics and projects. The star rating includes all patients.'
                      )}
                    />
                  </div>
                </div>
              )}
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </TooltipProvider>
  );
};

export default InterventionDetailPopup;
