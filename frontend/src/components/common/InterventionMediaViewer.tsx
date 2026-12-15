import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';

import InterventionMediaItem, {
  MediaOpenLink,
  showsAsLinkOnly,
} from '@/components/common/InterventionMediaItem';
import { Button } from '@/components/ui/button';
import { getMediaKey, type InterventionMedia } from '@/utils/interventions';
import ArrowLeftIcon from '@/assets/icons/arrow-left-fill.svg?react';
import ArrowRightIcon from '@/assets/icons/arrow-right-fill.svg?react';

const MAX_DOTS = 7;

/** Shows an intervention's media one item at a time, with prev/next when there are several. */
const InterventionMediaViewer: React.FC<{ media: InterventionMedia[] }> = ({ media }) => {
  const { t } = useTranslation();
  const [active, setActive] = useState(0);
  // By content, not identity: a refetch that rebuilds the same list keeps the current slide.
  const signature = media.map((m, i) => `${getMediaKey(m, i)}:${m.title || ''}`).join('|');
  const [shownSignature, setShownSignature] = useState(signature);
  // Reset during render, so a new list never draws an item at the old position.
  if (shownSignature !== signature) {
    setShownSignature(signature);
    setActive(0);
  }

  if (!media.length) return <div className="text-muted-foreground">{t('No media available.')}</div>;

  const total = media.length;
  const index = Math.min(active, total - 1);
  const labelOf = (i: number) => media[i].title || `${t('Media')} ${i + 1}`;

  const linkOnly = showsAsLinkOnly(media[index]);
  const current = (
    <div className="mb-3">
      <div className="mb-2 flex items-center gap-2">
        <div className="min-w-0 flex-1 font-semibold">{labelOf(index)}</div>
        {!linkOnly && <MediaOpenLink m={media[index]} label={labelOf(index)} />}
      </div>
      <InterventionMediaItem
        key={getMediaKey(media[index], index)}
        m={media[index]}
        label={labelOf(index)}
        showLink={linkOnly}
      />
    </div>
  );

  if (total === 1) return current;

  return (
    <div data-testid="media-carousel">
      <div className="flex items-center justify-between gap-2 mb-3">
        <Button
          type="button"
          size="dashboard"
          variant="secondary"
          onClick={() => setActive(Math.max(0, index - 1))}
          disabled={index === 0}
          aria-label={t('Previous media')}
          data-testid="media-prev"
        >
          <ArrowLeftIcon aria-hidden="true" />
        </Button>

        <div className="flex flex-1 min-w-0 flex-col items-center gap-1">
          {total <= MAX_DOTS && (
            <div
              className="flex flex-wrap items-center justify-center gap-1.5"
              role="tablist"
              aria-label={t('Media items')}
            >
              {media.map((_, i) => (
                <button
                  key={i}
                  type="button"
                  role="tab"
                  aria-selected={i === index}
                  aria-label={labelOf(i)}
                  className={`rounded-full p-0 transition-all ${
                    i === index ? 'size-2.5 bg-primary' : 'size-2 bg-zinc-300'
                  }`}
                  onClick={() => setActive(i)}
                  data-testid={`media-dot-${i}`}
                />
              ))}
            </div>
          )}
          <div className="text-xs text-muted-foreground select-none" aria-live="polite">
            {index + 1} / {total}
          </div>
        </div>

        <Button
          type="button"
          size="dashboard"
          variant="secondary"
          onClick={() => setActive(Math.min(total - 1, index + 1))}
          disabled={index === total - 1}
          aria-label={t('Next media')}
          data-testid="media-next"
        >
          <ArrowRightIcon aria-hidden="true" />
        </Button>
      </div>
      {current}
    </div>
  );
};

export default InterventionMediaViewer;
