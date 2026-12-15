import React from 'react';
import { useTranslation } from 'react-i18next';

import { canPlayInline, OpenLinkButton, PlayableMedia } from '@/components/common/PlayableMedia';
import { Button } from '@/components/ui/button';
import {
  getMediaOpenLink,
  getPlayableUrl,
  isLinkOnlyMedia,
  PLAYABLE_MEDIA_TYPES,
  type InterventionMedia,
} from '@/utils/interventions';
import { isHttpUrl } from '@/utils/urlUtils';
import OpenExternalIcon from '@/assets/icons/open-external-fill.svg?react';

/** A compact open link for a media item, shown next to or below it. */
export const MediaOpenLink: React.FC<{ m: InterventionMedia; label: string }> = ({ m, label }) => {
  const { t } = useTranslation();
  const link = getMediaOpenLink(m);
  if (!link) return null;

  return (
    <Button
      asChild
      variant="secondary"
      className="h-11 flex-none bg-white border-brand px-4 has-[svg]:pr-3 text-base text-brand [&_svg]:size-5"
    >
      <a href={link.href} target="_blank" rel="noreferrer" aria-label={`${t(link.text)}: ${label}`}>
        {t(link.text)}
        <OpenExternalIcon aria-hidden="true" />
      </a>
    </Button>
  );
};

// False where the browser can't show a PDF in a frame (Chrome on Android shows "content is blocked").
const canPreviewPdf = () =>
  typeof navigator === 'undefined' || navigator.pdfViewerEnabled !== false;

/** True when the item is shown as its open link only, including media this browser can't show. */
export const showsAsLinkOnly = (m: InterventionMedia): boolean =>
  isLinkOnlyMedia(m) ||
  (PLAYABLE_MEDIA_TYPES.includes(m.media_type) && !canPlayInline(m)) ||
  (m.media_type === 'pdf' && !canPreviewPdf());

// Chrome's viewer opens its thumbnail sidebar in a wide frame; this keeps it closed.
const pdfPreviewSrc = (url: string) => (url.includes('#') ? url : `${url}#navpanes=0`);

/** One intervention media item; with showLink, also its own link to open it in a new tab. */
const InterventionMediaItem: React.FC<{
  m: InterventionMedia;
  label: string;
  showLink?: boolean;
  fullWidth?: boolean;
}> = ({ m, label, showLink = true, fullWidth = false }) => {
  const playable = getPlayableUrl(m);
  const link = showLink ? getMediaOpenLink(m) : null;
  const linkButton = link ? <OpenLinkButton href={link.href} text={link.text} /> : null;

  if (m.media_type === 'pdf') {
    return (
      <div>
        {isHttpUrl(playable) && canPreviewPdf() && (
          <iframe
            src={pdfPreviewSrc(playable)}
            title={label}
            className={`border-0 aspect-[5/7] w-full block ${fullWidth ? '' : 'max-w-96 mx-auto'}`}
          />
        )}
        {linkButton}
      </div>
    );
  }

  if (m.media_type === 'image') {
    return (
      <div>
        <img
          src={playable}
          alt={label}
          loading="lazy"
          className={
            fullWidth
              ? 'w-full object-contain rounded-3xl'
              : 'mx-auto max-w-full h-auto max-h-[420px] object-contain rounded-3xl'
          }
        />
        {linkButton}
      </div>
    );
  }

  if (PLAYABLE_MEDIA_TYPES.includes(m.media_type) && canPlayInline(m)) {
    return <PlayableMedia m={m} label={label} showOpenLink={showLink} />;
  }

  return linkButton;
};

export default InterventionMediaItem;
