import {
  guessMediaTypeFromFilePath,
  guessMediaTypeFromUrl,
  guessProvider,
  getAllMedia,
  getPrimaryMedia,
  getPlayableUrl,
  getMediaHref,
  getMediaKey,
  getVisibleMedia,
  getMediaOpenLink,
  isLinkOnlyMedia,
  toLangOpts,
  getTypeIcon,
  getContentTypeIcon,
  indexLibraryCompletions,
  findLibraryCompletion,
  indexPatientRatings,
  findPatientRating,
  getPlannedDateIfOtherDay,
  getMovedFromDate,
  toInterventionView,
  getInterventionTags,
  getInterventionAim,
  getAimBadgeClass,
} from '@/utils/interventions';
import type { InterventionMedia } from '@/utils/interventions';

// ─── guessMediaTypeFromFilePath ───────────────────────────────────────────────

describe('guessMediaTypeFromFilePath', () => {
  it('returns "text" for empty path', () => {
    expect(guessMediaTypeFromFilePath('')).toBe('text');
  });
  it.each([
    ['file.mp3', 'audio'],
    ['file.wav', 'audio'],
    ['file.m4a', 'audio'],
    ['file.mp4', 'video'],
    ['file.mov', 'video'],
    ['file.m4v', 'video'],
    ['file.pdf', 'pdf'],
    ['file.png', 'image'],
    ['file.jpg', 'image'],
    ['file.webp', 'image'],
    ['file.txt', 'text'],
  ])('returns correct type for %s', (path, expected) => {
    expect(guessMediaTypeFromFilePath(path)).toBe(expected);
  });
});

// ─── guessMediaTypeFromUrl ────────────────────────────────────────────────────

describe('guessMediaTypeFromUrl', () => {
  it('returns "website" for empty url', () => {
    expect(guessMediaTypeFromUrl('')).toBe('website');
  });
  it.each([
    ['https://open.spotify.com/track/abc', 'streaming'],
    ['https://www.youtube.com/watch?v=abc', 'video'],
    ['https://youtu.be/abc', 'video'],
    ['https://vimeo.com/abc', 'video'],
    ['https://soundcloud.com/artist/track', 'audio'],
    ['https://example.com/song.mp3', 'audio'],
    ['https://example.com/song.wav', 'audio'],
    ['https://example.com/clip.mp4', 'video'],
    ['https://example.com/clip.mov', 'video'],
    ['https://example.com/doc.pdf', 'pdf'],
    ['https://example.com/photo.png', 'image'],
    ['https://example.com/photo.jpg', 'image'],
    ['https://example.com/page', 'website'],
  ])('returns correct type for %s', (url, expected) => {
    expect(guessMediaTypeFromUrl(url)).toBe(expected);
  });
});

// ─── guessProvider ────────────────────────────────────────────────────────────

describe('guessProvider', () => {
  it('returns "website" for empty url', () => {
    expect(guessProvider('')).toBe('website');
  });
  it.each([
    ['https://open.spotify.com/track/abc', 'spotify'],
    ['https://www.youtube.com/watch?v=abc', 'youtube'],
    ['https://soundcloud.com/artist/track', 'soundcloud'],
    ['https://vimeo.com/abc', 'vimeo'],
    ['https://example.com/page', 'website'],
  ])('returns correct provider for %s', (url, expected) => {
    expect(guessProvider(url)).toBe(expected);
  });
});

// ─── getAllMedia ──────────────────────────────────────────────────────────────

describe('getAllMedia', () => {
  it('returns [] for undefined', () => {
    expect(getAllMedia(undefined)).toEqual([]);
  });

  it('returns [] for item with no media or links', () => {
    expect(getAllMedia({})).toEqual([]);
  });

  it('wraps a single media object into a one-item list', () => {
    const [m] = getAllMedia({
      media: { kind: 'external', media_type: 'video', url: 'https://x.test/v.mp4' },
    });
    expect(m).toMatchObject({ media_type: 'video', url: 'https://x.test/v.mp4' });
  });

  describe('new model (media array)', () => {
    it('parses external media with explicit media_type', () => {
      const item = {
        media: [{ kind: 'external', url: 'https://youtube.com/watch?v=x', media_type: 'video' }],
      };
      const result = getAllMedia(item);
      expect(result).toHaveLength(1);
      expect(result[0].kind).toBe('external');
      expect(result[0].media_type).toBe('video');
      expect(result[0].url).toBe('https://youtube.com/watch?v=x');
    });

    it('guesses media_type for external media when not provided', () => {
      const item = {
        media: [{ kind: 'external', url: 'https://open.spotify.com/track/abc' }],
      };
      const [m] = getAllMedia(item);
      expect(m.media_type).toBe('streaming');
    });

    it('parses file media with file_url', () => {
      const item = {
        media: [
          { kind: 'file', file_url: 'https://cdn.example.com/audio.mp3', mime: 'audio/mpeg' },
        ],
      };
      const [m] = getAllMedia(item);
      expect(m.kind).toBe('file');
      expect(m.file_url).toBe('https://cdn.example.com/audio.mp3');
      expect(m.mime).toBe('audio/mpeg');
    });

    it('guesses media_type for file media from file_url when media_type absent', () => {
      const item = {
        media: [{ kind: 'file', file_url: 'https://cdn.example.com/clip.mp4' }],
      };
      const [m] = getAllMedia(item);
      expect(m.media_type).toBe('video');
    });

    it('filters out non-record entries in media array', () => {
      const item = { media: [null, 'string', { kind: 'external', url: 'https://example.com' }] };
      const result = getAllMedia(item);
      expect(result).toHaveLength(1);
    });

    it('supports camelCase aliases (embedUrl, fileUrl, filePath)', () => {
      const item = {
        media: [
          {
            kind: 'external',
            embedUrl: 'https://open.spotify.com/embed/track/abc',
            mediaType: 'streaming',
          },
        ],
      };
      const [m] = getAllMedia(item);
      expect(m.embed_url).toBe('https://open.spotify.com/embed/track/abc');
      expect(m.media_type).toBe('streaming');
    });
  });

  describe('legacy fallback', () => {
    it('uses link field when no media array', () => {
      const item = { link: 'https://youtube.com/watch?v=abc' };
      const result = getAllMedia(item);
      expect(result).toHaveLength(1);
      expect(result[0].kind).toBe('external');
      expect(result[0].media_type).toBe('video');
    });

    it('uses media_url field as file when it is an absolute URL', () => {
      const item = { media_url: 'https://cdn.example.com/file.mp3' };
      const result = getAllMedia(item);
      expect(result).toHaveLength(1);
      expect(result[0].kind).toBe('file');
      expect(result[0].file_url).toBe('https://cdn.example.com/file.mp3');
    });

    it('uses media_file field as file_path when media_url is not an HTTP URL', () => {
      const item = { media_file: 'uploads/document.pdf' };
      const result = getAllMedia(item);
      expect(result).toHaveLength(1);
      expect(result[0].kind).toBe('file');
      expect(result[0].file_path).toBe('uploads/document.pdf');
      expect(result[0].media_type).toBe('pdf');
    });

    it('ignores link that is not an HTTP URL', () => {
      const item = { link: 'not-a-url' };
      expect(getAllMedia(item)).toHaveLength(0);
    });
  });
});

// ─── getPrimaryMedia ──────────────────────────────────────────────────────────

describe('getPrimaryMedia', () => {
  it('returns null for undefined item', () => {
    expect(getPrimaryMedia(undefined)).toBeNull();
  });

  it('returns null for item with no media', () => {
    expect(getPrimaryMedia({})).toBeNull();
  });

  it('returns the first media item', () => {
    const item = {
      media: [
        { kind: 'external', url: 'https://youtube.com/watch?v=a', media_type: 'video' },
        { kind: 'external', url: 'https://example.com', media_type: 'website' },
      ],
    };
    const m = getPrimaryMedia(item);
    expect(m?.media_type).toBe('video');
  });
});

// ─── getMediaHref ─────────────────────────────────────────────────────────────

describe('getMediaHref', () => {
  it('returns empty string for null', () => {
    expect(getMediaHref(null)).toBe('');
  });

  it('skips a filled field without http(s) and takes the next web address', () => {
    expect(
      getMediaHref({
        kind: 'external',
        media_type: 'video',
        url: 'www.youtube.com/watch?v=x',
        embed_url: 'https://www.youtube.com/embed/x',
      })
    ).toBe('https://www.youtube.com/embed/x');
  });

  it('prefers url, then embed_url, file_url and file_path', () => {
    expect(
      getMediaHref({
        kind: 'external',
        media_type: 'website',
        url: 'https://a.example',
        embed_url: 'https://b.example',
      })
    ).toBe('https://a.example');
    expect(
      getMediaHref({ kind: 'file', media_type: 'pdf', file_url: 'https://c.example/doc.pdf' })
    ).toBe('https://c.example/doc.pdf');
  });

  it('returns empty string when the URL is not http(s)', () => {
    expect(getMediaHref({ kind: 'file', media_type: 'pdf', file_path: '/doc.pdf' })).toBe('');
  });
});

// ─── isLinkOnlyMedia / getMediaOpenLink ──────────────────────────────────────

describe('media open links', () => {
  it('treats only media without a preview as link-only', () => {
    expect(isLinkOnlyMedia({ kind: 'external', media_type: 'website' })).toBe(true);
    expect(isLinkOnlyMedia({ kind: 'external', media_type: 'image' })).toBe(false);
    expect(isLinkOnlyMedia({ kind: 'external', media_type: 'audio' })).toBe(false);
  });

  it('labels a pdf link Open PDF and everything else Open link', () => {
    expect(
      getMediaOpenLink({ kind: 'file', media_type: 'pdf', file_url: 'https://e.x/d.pdf' })?.text
    ).toBe('Open PDF');
    expect(
      getMediaOpenLink({ kind: 'external', media_type: 'video', url: 'https://e.x/v.mp4' })?.text
    ).toBe('Open link');
  });

  it('returns null without an http(s) URL', () => {
    expect(getMediaOpenLink({ kind: 'file', media_type: 'pdf', file_path: '/doc.pdf' })).toBeNull();
  });
});

// ─── getVisibleMedia ──────────────────────────────────────────────────────────

describe('getVisibleMedia', () => {
  const video: InterventionMedia = {
    kind: 'external',
    media_type: 'video',
    url: 'https://e.x/v.mp4',
    title: 'V',
  };

  it('drops media without a URL and link-only media without an http(s) link', () => {
    const list: InterventionMedia[] = [
      video,
      { kind: 'external', media_type: 'video', url: '' },
      { kind: 'file', media_type: 'website', file_path: 'uploads/page.html' },
    ];
    expect(getVisibleMedia(list)).toEqual([video]);
  });

  it('drops any media without an http(s) address, players included', () => {
    const list: InterventionMedia[] = [
      { kind: 'file', media_type: 'pdf', file_path: 'uploads/doc.pdf' },
      { kind: 'file', media_type: 'image', file_path: 'uploads/pic.png' },
      { kind: 'file', media_type: 'video', file_path: 'uploads/clip.mp4' },
      { kind: 'external', media_type: 'audio', url: 'www.example.com/a.mp3' },
      video,
    ];
    expect(getVisibleMedia(list)).toEqual([video]);
  });

  it('drops a repeat with the same URL and title, but keeps one with another title', () => {
    const renamed = { ...video, title: 'V2' };
    expect(getVisibleMedia([video, { ...video }, renamed])).toEqual([video, renamed]);
  });
});

// ─── getMediaKey ──────────────────────────────────────────────────────────────

describe('getMediaKey', () => {
  it('changes with the URL, not only with the position', () => {
    const a = getMediaKey({ kind: 'external', media_type: 'video', url: 'https://a.example' }, 0);
    const b = getMediaKey({ kind: 'external', media_type: 'video', url: 'https://b.example' }, 0);
    expect(a).not.toBe(b);
    expect(
      getMediaKey({ kind: 'external', media_type: 'video', url: 'https://a.example' }, 1)
    ).not.toBe(a);
  });
});

// ─── getPlayableUrl ───────────────────────────────────────────────────────────

describe('getPlayableUrl', () => {
  it('returns empty string for null', () => {
    expect(getPlayableUrl(null)).toBe('');
  });

  it('returns embed_url for spotify streaming', () => {
    const m: InterventionMedia = {
      kind: 'external',
      media_type: 'streaming',
      provider: 'spotify',
      url: 'https://open.spotify.com/track/abc',
      embed_url: 'https://open.spotify.com/embed/track/abc',
    };
    expect(getPlayableUrl(m)).toBe('https://open.spotify.com/embed/track/abc');
  });

  it('returns url for external non-spotify', () => {
    const m: InterventionMedia = {
      kind: 'external',
      media_type: 'video',
      url: 'https://youtube.com/watch?v=x',
    };
    expect(getPlayableUrl(m)).toBe('https://youtube.com/watch?v=x');
  });

  it('returns file_url for file kind when available', () => {
    const m: InterventionMedia = {
      kind: 'file',
      media_type: 'audio',
      file_url: 'https://cdn.example.com/audio.mp3',
      file_path: 'uploads/audio.mp3',
    };
    expect(getPlayableUrl(m)).toBe('https://cdn.example.com/audio.mp3');
  });

  it('returns file_path for file kind when file_url is absent', () => {
    const m: InterventionMedia = {
      kind: 'file',
      media_type: 'pdf',
      file_path: 'uploads/doc.pdf',
    };
    expect(getPlayableUrl(m)).toBe('uploads/doc.pdf');
  });
});

// ─── toLangOpts ───────────────────────────────────────────────────────────────

describe('toLangOpts', () => {
  it('returns [] for null/undefined', () => {
    expect(toLangOpts(null)).toEqual([]);
    expect(toLangOpts(undefined)).toEqual([]);
  });

  it('returns [] for empty array', () => {
    expect(toLangOpts([])).toEqual([]);
  });

  it('converts array of strings', () => {
    expect(toLangOpts(['de', 'en'])).toEqual([
      { language: 'de', title: null },
      { language: 'en', title: null },
    ]);
  });

  it('converts array of objects', () => {
    const raw = [
      { language: 'de', title: 'Deutsch' },
      { language: 'en', title: null },
    ];
    expect(toLangOpts(raw)).toEqual([
      { language: 'de', title: 'Deutsch' },
      { language: 'en', title: null },
    ]);
  });

  it('filters out object entries with empty language', () => {
    const raw = [
      { language: '', title: 'None' },
      { language: 'fr', title: 'Français' },
    ];
    const result = toLangOpts(raw);
    expect(result).toHaveLength(1);
    expect(result[0].language).toBe('fr');
  });

  it('filters out non-record entries in object arrays', () => {
    const raw = [null, { language: 'it', title: null }];
    const result = toLangOpts(raw);
    expect(result).toHaveLength(1);
  });

  it('converts a single string with optional fallback title', () => {
    expect(toLangOpts('de', 'Deutsch')).toEqual([{ language: 'de', title: 'Deutsch' }]);
    expect(toLangOpts('en')).toEqual([{ language: 'en', title: null }]);
  });
});

// ─── getTypeIcon ──────────────────────────────────────────────────────────────

describe('getTypeIcon', () => {
  it('returns null for unknown type', () => {
    expect(getTypeIcon('')).toBeNull();
    expect(getTypeIcon('meditation')).toBeNull();
    expect(getTypeIcon('stretching')).toBeNull();
  });

  it.each(['exercise', 'Exercise', 'physical exercise therapy'])(
    'returns an icon for exercise-related value: %s',
    (value) => {
      expect(getTypeIcon(value)).not.toBeNull();
    }
  );

  it.each(['education', 'Educational Content', 'instruction', 'self-instruction guide'])(
    'returns an icon for education/instruction-related value: %s',
    (value) => {
      expect(getTypeIcon(value)).not.toBeNull();
    }
  );

  it('trims whitespace before matching', () => {
    expect(getTypeIcon('  exercise  ')).not.toBeNull();
  });

  it('is case-insensitive', () => {
    expect(getTypeIcon('EXERCISE')).not.toBeNull();
    expect(getTypeIcon('EDUCATION')).not.toBeNull();
  });

  it('returns the same icon for education and instruction', () => {
    expect(getTypeIcon('education')).toBe(getTypeIcon('instruction'));
  });
});

// ─── getContentTypeIcon ───────────────────────────────────────────────────────

describe('getContentTypeIcon', () => {
  it('returns null for unknown content type', () => {
    expect(getContentTypeIcon('')).toBeNull();
    expect(getContentTypeIcon('text')).toBeNull();
    expect(getContentTypeIcon('spreadsheet')).toBeNull();
  });

  it.each(['audio', 'Audio Recording'])('returns an icon for audio content: %s', (value) => {
    expect(getContentTypeIcon(value)).not.toBeNull();
  });

  it.each(['brochure', 'pdf', 'PDF Document', 'digital brochure'])(
    'returns an icon for brochure/pdf content: %s',
    (value) => {
      expect(getContentTypeIcon(value)).not.toBeNull();
    }
  );

  it.each(['video', 'graphics', 'image', 'Video Clip', '3D Graphics', 'Image Gallery'])(
    'returns an icon for video/graphics/image content: %s',
    (value) => {
      expect(getContentTypeIcon(value)).not.toBeNull();
    }
  );

  it.each(['website', 'app', 'Health Website', 'Mobile App'])(
    'returns an icon for website/app content: %s',
    (value) => {
      expect(getContentTypeIcon(value)).not.toBeNull();
    }
  );

  it('trims whitespace before matching', () => {
    expect(getContentTypeIcon('  audio  ')).not.toBeNull();
  });

  it('is case-insensitive', () => {
    expect(getContentTypeIcon('AUDIO')).not.toBeNull();
    expect(getContentTypeIcon('VIDEO')).not.toBeNull();
  });

  it('returns the same icon for brochure and pdf', () => {
    expect(getContentTypeIcon('brochure')).toBe(getContentTypeIcon('pdf'));
  });

  it('returns the same icon for video, graphics, and image', () => {
    expect(getContentTypeIcon('video')).toBe(getContentTypeIcon('graphics'));
    expect(getContentTypeIcon('video')).toBe(getContentTypeIcon('image'));
  });

  it('returns the same icon for website and app', () => {
    expect(getContentTypeIcon('website')).toBe(getContentTypeIcon('app'));
  });
});

describe('library completions lookup', () => {
  const raw = [
    {
      _id: 'iv-de',
      external_id: 'EXT-1',
      dates: [{ datetime: '2026-10-27T10:00:00+00:00', source: 'library' }, 'junk'],
      completedCount: 1,
      ratingCount: 1,
      averageRating: 4,
    },
    { _id: 'iv-2', external_id: '', dates: [], completedCount: 0 },
    'not-an-entry',
  ];

  it('finds an entry by external_id, so any language variant matches', () => {
    const index = indexLibraryCompletions(raw);
    const found = findLibraryCompletion(index, { _id: 'iv-en', external_id: 'EXT-1' });
    expect(found?._id).toBe('iv-de');
    expect(found?.dates).toHaveLength(1);
  });

  it('falls back to _id when the item has no external_id', () => {
    const index = indexLibraryCompletions(raw);
    expect(findLibraryCompletion(index, { _id: 'iv-2' })?.completedCount).toBe(0);
  });

  it('returns null for unknown items and tolerates a missing list', () => {
    expect(findLibraryCompletion(indexLibraryCompletions(raw), { _id: 'nope' })).toBeNull();
    expect(findLibraryCompletion(indexLibraryCompletions(undefined), { _id: 'iv-2' })).toBeNull();
    expect(findLibraryCompletion(indexLibraryCompletions(raw), null)).toBeNull();
  });
});

describe('patient ratings lookup', () => {
  const index = indexPatientRatings([
    { _id: 'fr-1', external_id: 'EXT-1', ratingCount: 4, averageRating: 2.8 },
    { _id: 'solo-1', external_id: '', ratingCount: '2', averageRating: '4' },
    'not a record',
  ]);

  it('finds any language version by external_id', () => {
    expect(findPatientRating(index, { _id: 'en-1', external_id: 'EXT-1' })).toMatchObject({
      ratingCount: 4,
      averageRating: 2.8,
    });
  });

  it('falls back to _id and coerces numbers', () => {
    expect(findPatientRating(index, { _id: 'solo-1' })).toMatchObject({
      ratingCount: 2,
      averageRating: 4,
    });
  });

  it('returns null for an unrated intervention or a non-record', () => {
    expect(findPatientRating(index, { _id: 'other' })).toBeNull();
    expect(findPatientRating(index, null)).toBeNull();
    expect(indexPatientRatings(undefined).size).toBe(0);
  });
});

describe('getPlannedDateIfOtherDay', () => {
  const local = (d: number, h: number) => new Date(2026, 11, d, h, 0).toISOString();

  it('returns the planned time when the session was done on another local day', () => {
    const planned = local(8, 9);
    expect(
      getPlannedDateIfOtherDay({ datetime: local(10, 14), planned_datetime: planned })
    ).toEqual(new Date(planned));
  });

  it('returns null when done on the planned local day', () => {
    expect(
      getPlannedDateIfOtherDay({ datetime: local(8, 23), planned_datetime: local(8, 0) })
    ).toBeNull();
  });

  it('returns null without a planned time or with an unreadable one', () => {
    expect(getPlannedDateIfOtherDay({ datetime: local(10, 14) })).toBeNull();
    expect(getPlannedDateIfOtherDay({ datetime: local(10, 14), planned_datetime: 'x' })).toBeNull();
  });
});

describe('getMovedFromDate', () => {
  it('reads the day as a local date', () => {
    expect(getMovedFromDate({ moved_from: '2026-12-07' })).toEqual(new Date(2026, 11, 7));
  });

  it('returns null without a day or with an unreadable one', () => {
    expect(getMovedFromDate({})).toBeNull();
    expect(getMovedFromDate({ moved_from: '2026-12-07T10:00:00Z' })).toBeNull();
    expect(getMovedFromDate({ moved_from: '2026-02-30' })).toBeNull();
  });
});

describe('toInterventionView', () => {
  it('returns null for a non-record', () => {
    expect(toInterventionView(null)).toBeNull();
    expect(toInterventionView('x')).toBeNull();
  });

  it('lets an empty top-level list fall back to the nested one', () => {
    const view = toInterventionView({
      tags: [],
      intervention: { title: 'T', tags: ['balance'] },
    });
    expect(view?.tags).toEqual(['balance']);
  });

  it('returns a library item unchanged', () => {
    const item = { _id: '1', title: 'T', language: 'de' };
    expect(toInterventionView(item)).toEqual(item);
  });

  it('flattens a plan entry and takes the title from intervention_title', () => {
    const view = toInterventionView({
      intervention: {
        _id: 'i1',
        title: 'Variant title',
        language: 'de',
        external_id: 'e1',
        media: [{ kind: 'file' }],
      },
      intervention_title: 'Plan title',
      description: 'Top description',
      content_type: '',
      notes: 'n',
    });
    expect(view).toMatchObject({
      _id: 'i1',
      title: 'Plan title',
      language: 'de',
      external_id: 'e1',
      description: 'Top description',
      notes: 'n',
    });
    expect(view).not.toHaveProperty('intervention');
  });

  it('keeps a nested value when the top-level one is blank', () => {
    const view = toInterventionView({
      intervention: { content_type: 'Exercise' },
      content_type: '',
    });
    expect(view?.content_type).toBe('Exercise');
  });
});

describe('getInterventionAim', () => {
  it('reads the first of aims, then aim', () => {
    expect(getInterventionAim({ aims: ['', 'Exercise'], aim: 'Education' })).toBe('Exercise');
    expect(getInterventionAim({ aim: 'Education' })).toBe('Education');
    expect(getInterventionAim({})).toBe('');
  });
});

describe('getAimBadgeClass', () => {
  it('colours exercise pink and everything else yellow', () => {
    expect(getAimBadgeClass('Exercise')).toContain('text-pink');
    expect(getAimBadgeClass('Education')).toContain('text-yellow');
  });
});

describe('getInterventionTags', () => {
  it('collects taxonomy fields without duplicates, leaving out aim and content type', () => {
    expect(
      getInterventionTags({
        aims: ['Exercise'],
        tags: ['Balance', 'Home'],
        topic: ['balance'],
        where: ['Home'],
        keywords: ['walk'],
        content_type: 'Video',
      })
    ).toEqual(['Balance', 'Home', 'walk']);
  });

  it('skips blanks', () => {
    expect(getInterventionTags({ topic: ['', ' ', 'sleep'], setting: null })).toEqual(['sleep']);
  });

  it('returns [] for a non-record', () => {
    expect(getInterventionTags(undefined)).toEqual([]);
  });
});
