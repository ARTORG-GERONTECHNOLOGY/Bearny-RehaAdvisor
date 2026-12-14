// src/stores/commentsSeenStore.ts
import { makeAutoObservable } from 'mobx';
import authStore from '@/stores/authStore';

const STORAGE_KEY = 'patientCommentsSeen';

// Per therapist, so colleagues sharing a clinic browser don't clear each other's badges.
const seenKey = (patientId: string) => `${authStore.getStoredUserId()}:${patientId}`;

const load = (): Record<string, string> => {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
  } catch {
    return {};
  }
};

export class CommentsSeenStore {
  // seenKey → created_at of the newest comment the therapist has seen
  seen: Record<string, string> = load();

  constructor() {
    makeAutoObservable(this, {}, { autoBind: true });
  }

  hasUnseen(patientId: string, lastCommentAt?: string | null): boolean {
    if (!lastCommentAt) return false;
    const seenAt = this.seen[seenKey(patientId)];
    return !seenAt || Date.parse(lastCommentAt) > Date.parse(seenAt);
  }

  markSeen(patientId: string, lastCommentAt?: string | null) {
    if (!lastCommentAt) return;
    this.seen[seenKey(patientId)] = lastCommentAt;
    localStorage.setItem(STORAGE_KEY, JSON.stringify(this.seen));
  }
}

const commentsSeenStore = new CommentsSeenStore();
export default commentsSeenStore;
