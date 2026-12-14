import { CommentsSeenStore } from '@/stores/commentsSeenStore';

let mockUserId = 'therapist-1';
jest.mock('@/stores/authStore', () => ({
  __esModule: true,
  default: { getStoredUserId: () => mockUserId },
}));

describe('CommentsSeenStore', () => {
  beforeEach(() => {
    localStorage.clear();
    mockUserId = 'therapist-1';
  });

  it('reports nothing new when the patient has no comments', () => {
    expect(new CommentsSeenStore().hasUnseen('p1', null)).toBe(false);
  });

  it('reports comments as new until they are marked seen', () => {
    const store = new CommentsSeenStore();
    expect(store.hasUnseen('p1', '2026-01-01T10:00:00+00:00')).toBe(true);

    store.markSeen('p1', '2026-01-01T10:00:00+00:00');

    expect(store.hasUnseen('p1', '2026-01-01T10:00:00+00:00')).toBe(false);
  });

  it('reports a comment newer than the seen one as new', () => {
    const store = new CommentsSeenStore();
    store.markSeen('p1', '2026-01-01T10:00:00+00:00');

    expect(store.hasUnseen('p1', '2026-01-01T10:05:00+00:00')).toBe(true);
  });

  it('compares instants, not strings, across UTC offsets', () => {
    const store = new CommentsSeenStore();
    store.markSeen('p1', '2026-01-01T11:00:00+01:00');

    expect(store.hasUnseen('p1', '2026-01-01T10:00:00+00:00')).toBe(false);
  });

  it('persists across instances via localStorage', () => {
    new CommentsSeenStore().markSeen('p1', '2026-01-01T10:00:00+00:00');

    expect(new CommentsSeenStore().hasUnseen('p1', '2026-01-01T10:00:00+00:00')).toBe(false);
  });

  it("keeps each therapist's seen state separate", () => {
    const store = new CommentsSeenStore();
    store.markSeen('p1', '2026-01-01T10:00:00+00:00');

    mockUserId = 'therapist-2';

    expect(store.hasUnseen('p1', '2026-01-01T10:00:00+00:00')).toBe(true);
  });

  it('starts empty when the stored value is corrupt', () => {
    localStorage.setItem('patientCommentsSeen', '{not json');

    expect(new CommentsSeenStore().seen).toEqual({});
  });
});
