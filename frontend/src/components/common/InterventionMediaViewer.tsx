import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { PlayableMedia } from '@/components/common/PlayableMedia';
import { Button } from '@/components/ui/button';
import { getPlayableUrl, type InterventionMedia } from '@/utils/interventions';
import { isHttpUrl } from '@/utils/urlUtils';
import ArrowLeftIcon from '@/assets/icons/arrow-left-fill.svg?react';
import ArrowRightIcon from '@/assets/icons/arrow-right-fill.svg?react';

const MAX_DOTS = 7;

const OneMedia: React.FC<{ m: InterventionMedia; label: string }> = ({ m, label }) => {
  const { t } = useTranslation();
  const playable = getPlayableUrl(m);

  if (m.media_type === 'pdf') {
    return (
      <>
        <div className="flex">
          {isHttpUrl(playable) && (
            <iframe
              src={playable}
              title={label}
              className="border-0 aspect-[5/7] w-full max-w-96 mx-auto"
            >
              <p>{t('Failed to load media, use the link below to open it in a new tab.')}</p>
            </iframe>
          )}
        </div>
        <Button asChild size="dashboard" variant="secondary">
          <a href={playable} target="_blank" rel="noreferrer">
            {t('Open PDF')}
          </a>
        </Button>
      </>
    );
  }

  if (m.media_type === 'image') {
    return (
      <img
        src={playable}
        alt={label}
        loading="lazy"
        className="max-w-full h-auto rounded max-h-[420px] object-contain"
      />
    );
  }

  return <PlayableMedia m={m} label={label} openText={t('Open link')} />;
};

/** Shows an intervention's media one item at a time, with prev/next when there are several. */
const InterventionMediaViewer: React.FC<{ media: InterventionMedia[] }> = ({ media }) => {
  const { t } = useTranslation();
  const [active, setActive] = useState(0);

  useEffect(() => setActive(0), [media]);

  if (!media.length) return <div className="text-muted-foreground">{t('No media available.')}</div>;

  const total = media.length;
  const index = Math.min(active, total - 1);
  const labelOf = (i: number) => media[i].title || `${t('Media')} ${i + 1}`;

  const current = (
    <div className="mb-3">
      <div className="font-semibold mb-1">{labelOf(index)}</div>
      <OneMedia key={index} m={media[index]} label={labelOf(index)} />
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
