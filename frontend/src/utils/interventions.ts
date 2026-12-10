// src/utils/interventions.ts
// Media normalization + badge helpers + taxonomy-based tag colors (stable)
// Includes: aliasing for common typos + normalized lookup helper
// Includes: helper to generate colors from interventions.json taxonomy
// Includes: language helpers for available_languages arrays

import type React from 'react';

import interventionsConfig from '@/config/interventions.json';
import { isHttpUrl, matchesHost } from '@/utils/urlUtils';
import { isRecord, asString, asArray } from '@/utils/typeGuards';

import EducationIcon from '@/assets/icons/interventions/education.svg?react';
import ExerciseIcon from '@/assets/icons/interventions/exercise.svg?react';
import AudioIcon from '@/assets/icons/interventions/audio.svg?react';
import TextIcon from '@/assets/icons/interventions/text.svg?react';
import VideoIcon from '@/assets/icons/interventions/video.svg?react';
import WebsiteIcon from '@/assets/icons/interventions/website.svg?react';

export type InterventionIcon = React.ComponentType<{ className?: string }>;

export const getTypeIcon = (value: string): InterventionIcon | null => {
  const normalized = value.trim().toLocaleLowerCase();

  if (normalized.includes('exercise')) return ExerciseIcon;
  if (normalized.includes('education')) return EducationIcon;
  if (normalized.includes('instruction')) return EducationIcon;

  return null;
};

export const getContentTypeIcon = (value: string): InterventionIcon | null => {
  const normalized = value.trim().toLocaleLowerCase();

  if (normalized.includes('audio')) return AudioIcon;
  if (normalized.includes('brochure') || normalized.includes('pdf')) return TextIcon;
  if (
    normalized.includes('video') ||
    normalized.includes('graphics') ||
    normalized.includes('image')
  )
    return VideoIcon;
  if (normalized.includes('website') || normalized.includes('app')) return WebsiteIcon;

  return null;
};

export type LangOpt = { language: string; title?: string | null };

export type InterventionMedia = {
  kind: 'external' | 'file';
  media_type: 'audio' | 'video' | 'image' | 'pdf' | 'website' | 'app' | 'streaming' | 'text';
  provider?: string | null;
  title?: string | null;

  // external
  url?: string | null;
  embed_url?: string | null;

  // file
  file_path?: string | null;
  file_url?: string | null; // from BE (absolute URL)
  mime?: string | null;

  thumbnail?: string | null;

  // Multi-media slot: null/absent = primary, 2,3,… = additional slots
  media_slot?: number | null;
};

/** ---------------- tiny type helpers ---------------- */

const get = (obj: unknown, key: string): unknown => (isRecord(obj) ? obj[key] : undefined);

const norm = (v: unknown) => asString(v).trim();
const lower = (v: unknown) => norm(v).toLowerCase();

/** ---------------- URL helpers ---------------- */

const isSpotify = (u: string) => matchesHost(u, 'spotify.com');
const isYouTube = (u: string) => matchesHost(u, 'youtube.com', 'youtu.be');
const isVimeo = (u: string) => matchesHost(u, 'vimeo.com');
const isSoundCloud = (u: string) => matchesHost(u, 'soundcloud.com');

/** ---------------- Media type guessing ---------------- */

export const guessMediaTypeFromFilePath = (p: string): InterventionMedia['media_type'] => {
  const path = lower(p);
  if (!path) return 'text';

  if (path.match(/\.(mp3|wav|m4a|ogg|webm)$/)) return 'audio';
  if (path.match(/\.(mp4|mov|m4v|webm)$/)) return 'video';
  if (path.endsWith('.pdf')) return 'pdf';
  if (path.match(/\.(png|jpg|jpeg|gif|webp)$/)) return 'image';

  return 'text';
};

export const guessMediaTypeFromUrl = (u: string): InterventionMedia['media_type'] => {
  const url = lower(u);
  if (!url) return 'website';

  if (isSpotify(url)) return 'streaming';
  if (isYouTube(url) || isVimeo(url)) return 'video';
  if (isSoundCloud(url)) return 'audio';

  if (url.match(/\.(mp3|wav|m4a|ogg|webm)(\?|$)/)) return 'audio';
  if (url.match(/\.(mp4|mov|m4v|webm)(\?|$)/)) return 'video';
  if (url.match(/\.(pdf)(\?|$)/)) return 'pdf';
  if (url.match(/\.(png|jpg|jpeg|gif|webp)(\?|$)/)) return 'image';

  return 'website';
};

export const guessProvider = (u: string) => {
  const url = lower(u);
  if (!url) return 'website';
  if (isSpotify(url)) return 'spotify';
  if (isYouTube(url)) return 'youtube';
  if (isSoundCloud(url)) return 'soundcloud';
  if (isVimeo(url)) return 'vimeo';
  return 'website';
};

/** ---------------- Media normalization ---------------- */

/**
 * Normalize media:
 * - Prefer new model: item.media[]
 * - Fallback to legacy: link/media_file/media_url
 */
export function getAllMedia(item?: unknown): InterventionMedia[] {
  const mediaRaw = get(item, 'media');
  const list = asArray<unknown>(mediaRaw);

  // New model
  if (list.length) {
    return list
      .map((m): InterventionMedia | null => {
        if (!isRecord(m)) return null;

        const kind = (get(m, 'kind') === 'file' ? 'file' : 'external') as InterventionMedia['kind'];

        const url = norm(get(m, 'url'));
        const embed = norm(get(m, 'embed_url')) || norm(get(m, 'embedUrl'));
        const fileUrl = norm(get(m, 'file_url')) || norm(get(m, 'fileUrl'));
        const filePath = norm(get(m, 'file_path')) || norm(get(m, 'filePath'));

        const rawMediaType = norm(get(m, 'media_type')) || norm(get(m, 'mediaType'));
        const derivedType =
          (rawMediaType as InterventionMedia['media_type']) ||
          (kind === 'file'
            ? guessMediaTypeFromUrl(fileUrl) || guessMediaTypeFromFilePath(filePath)
            : guessMediaTypeFromUrl(embed || url));

        const slotRaw = get(m, 'media_slot');
        const mediaSlot = typeof slotRaw === 'number' ? slotRaw : null;

        return {
          kind,
          media_type: (derivedType || 'website') as InterventionMedia['media_type'],
          provider: (get(m, 'provider') as string) ?? (url ? guessProvider(url) : null),
          title: (get(m, 'title') as string) ?? null,
          url: (get(m, 'url') as string) ?? null,
          embed_url: (get(m, 'embed_url') as string) ?? (get(m, 'embedUrl') as string) ?? null,
          file_path: (get(m, 'file_path') as string) ?? (get(m, 'filePath') as string) ?? null,
          file_url: (get(m, 'file_url') as string) ?? (get(m, 'fileUrl') as string) ?? null,
          mime: (get(m, 'mime') as string) ?? null,
          thumbnail: (get(m, 'thumbnail') as string) ?? null,
          media_slot: mediaSlot,
        };
      })
      .filter((x): x is InterventionMedia => Boolean(x))
      .filter((m) => m.kind === 'external' || m.kind === 'file')
      .sort((a, b) => {
        const sa = a.media_slot ?? 1;
        const sb = b.media_slot ?? 1;
        return sa - sb;
      });
  }

  // Legacy fallback
  const out: InterventionMedia[] = [];
  const link = norm(get(item, 'link')) || norm(get(item, 'url'));
  const mf = norm(get(item, 'media_file')) || norm(get(item, 'file_path'));
  const mu = norm(get(item, 'media_url'));

  if (link && isHttpUrl(link)) {
    out.push({
      kind: 'external',
      media_type: guessMediaTypeFromUrl(link),
      provider: guessProvider(link),
      url: link,
      title: null,
      embed_url: null,
      file_path: null,
      file_url: null,
      mime: null,
      thumbnail: null,
    });
  }

  // if backend gave absolute media URL
  if (mu && isHttpUrl(mu)) {
    out.push({
      kind: 'file',
      media_type: guessMediaTypeFromUrl(mu),
      provider: null,
      title: null,
      url: null,
      embed_url: null,
      file_path: null,
      file_url: mu,
      mime: null,
      thumbnail: null,
    });
  } else if (mf) {
    out.push({
      kind: 'file',
      media_type: guessMediaTypeFromFilePath(mf),
      provider: null,
      title: null,
      url: null,
      embed_url: null,
      file_path: mf,
      file_url: null,
      mime: null,
      thumbnail: null,
    });
  }

  return out;
}

export function getPrimaryMedia(item?: unknown): InterventionMedia | null {
  const list = getAllMedia(item);
  return list.length ? list[0] : null;
}

export const getPlayableUrl = (m?: InterventionMedia | null): string => {
  if (!m) return '';

  // For spotify we prefer embed (if provided)
  if (m.media_type === 'streaming' && lower(m.provider) === 'spotify' && m.embed_url) {
    return m.embed_url;
  }

  if (m.kind === 'external') return norm(m.url || '');
  if (m.kind === 'file') return norm(m.file_url || m.file_path || '');
  return '';
};

export const getMediaBadge = (media: InterventionMedia[]) => {
  if (!media.length) return { label: 'No media', variant: 'dashboard' as const };

  const types = new Set(media.map((m) => m.media_type));
  if (types.size > 1) return { label: 'Mixed', variant: 'dashboard-info' as const };

  const only = [...types][0];
  switch (only) {
    case 'video':
      return { label: 'Video', variant: 'dashboard-destructive' as const };
    case 'audio':
    case 'streaming':
      return { label: 'Audio', variant: 'dashboard-warning' as const };
    case 'pdf':
      return { label: 'PDF', variant: 'dashboard-info' as const };
    case 'image':
      return { label: 'Image', variant: 'dashboard-success' as const };
    case 'app':
      return { label: 'App', variant: 'dashboard' as const };
    case 'website':
    case 'text':
    default:
      return { label: 'Link', variant: 'dashboard' as const };
  }
};

/** Translation key per intervention date status, in legend order. */
export const DATE_STATUS_LABELS = {
  completed: 'Completed',
  accessed: 'Accessed',
  missed: 'Missed',
  today: 'today',
  upcoming: 'Upcoming',
} as const;

/** Status filter choices and their translation keys; "not_seen" is not a session status, so it has its own label. */
export const DATE_STATUS_FILTER_OPTIONS = [
  { value: 'completed', label: DATE_STATUS_LABELS.completed },
  { value: 'accessed', label: DATE_STATUS_LABELS.accessed },
  { value: 'missed', label: DATE_STATUS_LABELS.missed },
  { value: 'not_seen', label: 'Not seen yet' },
] as const;

/** Tailwind classes for an intervention date's status badge (completed/accessed/missed/today/upcoming). */
export const getInterventionDateStatusClass = (status: string): string => {
  switch (String(status || '').toLowerCase()) {
    case 'completed':
      return 'border border-ok bg-ok/5 text-ok';
    case 'accessed':
      return 'border border-blue-500 bg-blue-500/5 text-blue-500';
    case 'missed':
      return 'border border-pink bg-pink/5 text-pink';
    case 'today':
      return 'border border-yellow bg-yellow/5 text-yellow';
    default:
      return 'border border-chartMuted bg-chartMuted/5 text-zinc-500';
  }
};

/** The planned time of a session completed on another day than planned, in the viewer's time zone; else null. */
export const getPlannedDateIfOtherDay = (entry: {
  datetime?: string;
  planned_datetime?: string;
}): Date | null => {
  if (!entry.planned_datetime || !entry.datetime) return null;
  const planned = new Date(entry.planned_datetime);
  const done = new Date(entry.datetime);
  if (Number.isNaN(planned.getTime()) || Number.isNaN(done.getTime())) return null;
  return planned.toDateString() === done.toDateString() ? null : planned;
};

/** The day the patient moved a session away from (a YYYY-MM-DD day), as a local date; else null. */
export const getMovedFromDate = (entry: { moved_from?: string }): Date | null => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(entry.moved_from ?? '');
  if (!m) return null;
  const date = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return date.getMonth() === Number(m[2]) - 1 && date.getDate() === Number(m[3]) ? date : null;
};

/** What the patient completed or rated from the library, as the therapist plan returns it (library_completions). */
export type LibraryCompletion = {
  _id: string;
  external_id: string;
  dates: Array<Record<string, unknown>>;
  completedCount: number;
  ratingCount: number;
  averageRating: number;
};

/** Library completions by external_id and _id, so any catalog language variant finds its entry. */
export const indexLibraryCompletions = (raw: unknown): Map<string, LibraryCompletion> => {
  const map = new Map<string, LibraryCompletion>();
  for (const entry of asArray<unknown>(raw)) {
    if (!isRecord(entry)) continue;
    const completion: LibraryCompletion = {
      _id: asString(entry._id, ''),
      external_id: asString(entry.external_id, ''),
      dates: asArray<unknown>(entry.dates).filter(isRecord),
      completedCount: Number(entry.completedCount) || 0,
      ratingCount: Number(entry.ratingCount) || 0,
      averageRating: Number(entry.averageRating) || 0,
    };
    if (completion.external_id) map.set(completion.external_id, completion);
    if (completion._id) map.set(completion._id, completion);
  }
  return map;
};

const findByInterventionRef = <T>(index: Map<string, T>, item: unknown): T | null => {
  if (!isRecord(item)) return null;
  return index.get(asString(item.external_id, '')) ?? index.get(asString(item._id, '')) ?? null;
};

export const findLibraryCompletion = (
  index: Map<string, LibraryCompletion>,
  item: unknown
): LibraryCompletion | null => findByInterventionRef(index, item);

/** The patient's own rating of an intervention, from any plan or the library (patient_ratings). */
export type PatientRating = {
  _id: string;
  external_id: string;
  ratingCount: number;
  averageRating: number;
};

export const indexPatientRatings = (raw: unknown): Map<string, PatientRating> => {
  const map = new Map<string, PatientRating>();
  for (const entry of asArray<unknown>(raw)) {
    if (!isRecord(entry)) continue;
    const rating: PatientRating = {
      _id: asString(entry._id, ''),
      external_id: asString(entry.external_id, ''),
      ratingCount: Number(entry.ratingCount) || 0,
      averageRating: Number(entry.averageRating) || 0,
    };
    if (rating.external_id) map.set(rating.external_id, rating);
    if (rating._id) map.set(rating._id, rating);
  }
  return map;
};

export const findPatientRating = (
  index: Map<string, PatientRating>,
  item: unknown
): PatientRating | null => findByInterventionRef(index, item);

/** Label derived from PRIMARY media item. Used by list rows. */
export function getMediaTypeLabelFromIntervention(item?: unknown): string {
  const m = getPrimaryMedia(item);
  if (!m) return 'None';

  switch (m.media_type) {
    case 'video':
      return 'Video';
    case 'audio':
      return 'Audio';
    case 'pdf':
      return 'PDF';
    case 'image':
      return 'Image';
    case 'streaming':
      return 'Streaming';
    case 'app':
      return 'App';
    case 'website':
      return 'Link';
    case 'text':
      return 'Text';
    default:
      return 'Link';
  }
}

/** Badge variant derived from PRIMARY media item. */
export function getBadgeVariantFromIntervention(item?: unknown): string {
  const m = getPrimaryMedia(item);
  if (!m) return 'dashboard';

  switch (m.media_type) {
    case 'video':
      return 'dashboard-destructive';
    case 'audio':
      return 'dashboard-warning';
    case 'pdf':
      return 'dashboard-info';
    case 'image':
      return 'dashboard-success';
    case 'streaming':
      return 'dashboard-info';
    case 'app':
      return 'dashboard';
    case 'website':
    case 'text':
    default:
      return 'dashboard';
  }
}

/** ---------------- Tag colors (taxonomy-driven) ---------------- */

const TAG_ALIASES: Record<string, string> = {
  'physical aciticity': 'physical activity',
  'physical acitivity': 'physical activity',
  'physiscal activity': 'physical activity',
  dislipidemia: 'dyslipidemia',
};

const normTagKey = (s: string) => {
  const k = String(s || '')
    .trim()
    .toLowerCase();
  return TAG_ALIASES[k] || k;
};

const uniq = (arr: unknown[]) =>
  Array.from(
    new Set(
      (arr || [])
        .map((x) => String(x))
        .map((x) => x.trim())
        .filter(Boolean)
    )
  );

export const getTaxonomyTags = (): string[] => {
  const tx = isRecord(interventionsConfig)
    ? (get(interventionsConfig, 'interventionsTaxonomy') as unknown)
    : undefined;

  const txx = isRecord(tx) ? tx : {};

  const buckets: unknown[] = [
    ...asArray(get(txx, 'topics')),
    ...asArray(get(txx, 'where')),
    ...asArray(get(txx, 'setting')),
    ...asArray(get(txx, 'cognitive_levels')),
    ...asArray(get(txx, 'physical_levels')),
    ...asArray(get(txx, 'duration_buckets')),
    ...asArray(get(txx, 'sex_specific')),
    ...asArray(get(txx, 'primary_diagnoses')),
    ...asArray(get(txx, 'input_from')),
    ...asArray(get(txx, 'original_languages')),
  ];

  return uniq(buckets).map(normTagKey);
};

export const generateTagColors = (tags: string[]) => {
  const tagColors: Record<string, string> = {};

  const uniqTags = Array.from(
    new Set((tags || []).map((t) => normTagKey(String(t))).filter(Boolean))
  );

  const hash = (s: string) => {
    let h = 0;
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return h;
  };

  uniqTags.forEach((tag) => {
    const h = hash(tag);
    const hue = h % 360;
    const sat = 68;
    const lit = 42;
    tagColors[tag] = `hsl(${hue}, ${sat}%, ${lit}%)`;
  });

  return tagColors;
};

export const getTagColor = (tagColors: Record<string, string>, tag: string) => {
  const key = normTagKey(tag);
  return tagColors?.[key];
};

/** -------- languages helpers -------- */

export const toLangOpts = (raw: unknown, fallbackTitle?: string): LangOpt[] => {
  if (!raw) return [];

  // backend might send ["de","it"] OR [{language,title}]
  if (Array.isArray(raw)) {
    if (!raw.length) return [];

    if (typeof raw[0] === 'string') {
      return raw.map((l) => ({ language: String(l), title: null }));
    }

    return raw
      .map((x) => {
        if (!isRecord(x)) return null;
        return {
          language: String(get(x, 'language') ?? '').trim(),
          title: (get(x, 'title') as string) ?? null,
        } as LangOpt;
      })
      .filter((x): x is LangOpt => Boolean(x && x.language));
  }

  // single string
  if (typeof raw === 'string') return [{ language: raw, title: fallbackTitle ?? null }];

  return [];
};
