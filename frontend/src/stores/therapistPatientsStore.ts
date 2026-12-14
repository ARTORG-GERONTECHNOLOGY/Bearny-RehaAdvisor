// src/stores/therapistPatientsStore.ts
import { makeAutoObservable, runInAction } from 'mobx';
import apiClient from '@/api/client';
import authStore from '@/stores/authStore';
import { PatientComment, PatientType } from '@/types';
import { extractApiErrorWithDetails, toStr } from '@/utils/apiErrorMessages';
import { SessionCache } from '@/utils/sessionCache';

export type SortKey =
  | 'ampel'
  | 'created'
  | 'last_login'
  | 'adherence'
  | 'feedback'
  | 'wear'
  | 'flag';

export type RedcapCandidate = {
  project: string;
  record_id?: string;
  pat_id?: string;
  identifier: string;
  dag?: string;
};

const patientsCache = new SessionCache('therapistPatientsStore');

const redcapKey = (c: RedcapCandidate) => `${c.project}::${(c.identifier || '').trim()}`;

export class TherapistPatientsStore {
  patients: PatientType[] = [];

  // UI state
  loading = false;
  // `loading` alone can't gate the skeleton: it is still false before the fetch effect runs.
  hasLoaded = false;

  error = '';
  errorDetails: string | null = null;
  showErrorDetails = false;

  // popups
  showAddPatientPopup = false;

  // ✅ REDCap import modal
  showImportRedcapModal = false;
  redcapLoading = false;
  redcapError = '';
  redcapCandidates: RedcapCandidate[] = [];

  // ✅ per-row passwords
  redcapRowPasswords: Record<string, string> = {};

  // ✅ import tracking
  importingKey: string | null = null; // which row is importing right now
  importedKeys: Record<string, boolean> = {}; // grey-out rows that were imported

  // ✅ flag toggle
  togglingFlagIds: Set<string> = new Set(); // patient _ids currently being (un)flagged

  // ✅ flag + comments modal
  showFlagCommentsModal = false;
  flagCommentsPatientId: string | null = null;
  flagCommentsPatientName = '';
  comments: PatientComment[] = [];
  commentsLoading = false;
  commentsError = '';
  commentSubmitting = false;
  newCommentText = '';

  // filters
  searchTerm = '';
  sexFilter = '';
  birthdateFilter = '';
  diseaseFilter = '';
  groupFilter = '';
  clinicFilter = '';
  showCompleted = false;

  // sort
  sortBy: SortKey = 'ampel';

  // Bumped per fetchPatients() call so a stale fetch can't overwrite a newer one's patients.
  private fetchGeneration = 0;

  constructor() {
    makeAutoObservable<TherapistPatientsStore, 'fetchGeneration'>(
      this,
      { fetchGeneration: false },
      { autoBind: true }
    );
    // Skips the skeleton on revisits; fetchPatients still refreshes the list.
    const cached = patientsCache.get<PatientType[]>(authStore.getStoredUserId());
    if (Array.isArray(cached)) {
      this.patients = cached;
      this.hasLoaded = true;
    }
  }

  private saveToCache() {
    const therapistId = authStore.getStoredUserId();
    if (therapistId) patientsCache.set(therapistId, this.patients);
  }

  private clearCache() {
    patientsCache.remove(authStore.getStoredUserId());
  }

  // -------------------------
  // Actions
  // -------------------------
  setSearchTerm(v: string) {
    this.searchTerm = v;
  }
  setSexFilter(v: string) {
    this.sexFilter = v;
  }
  setBirthdateFilter(v: string) {
    this.birthdateFilter = v;
  }
  setDiseaseFilter(v: string) {
    this.diseaseFilter = v;
  }
  setGroupFilter(v: string) {
    this.groupFilter = v;
  }
  setClinicFilter(v: string) {
    this.clinicFilter = v;
  }
  setShowCompleted(v: boolean) {
    this.showCompleted = v;
  }
  setSortBy(v: SortKey) {
    this.sortBy = v;
  }

  resetFilters() {
    this.searchTerm = '';
    this.sexFilter = '';
    this.birthdateFilter = '';
    this.diseaseFilter = '';
    this.groupFilter = '';
    this.clinicFilter = '';
    this.showCompleted = false;
    this.sortBy = 'ampel';
  }

  openAddPatient() {
    this.showAddPatientPopup = true;
  }

  closeAddPatient() {
    this.showAddPatientPopup = false;
  }

  toggleErrorDetails() {
    this.showErrorDetails = !this.showErrorDetails;
  }

  // -------------------------
  // ✅ REDCap modal controls
  // -------------------------
  openImportRedcap() {
    this.showImportRedcapModal = true;
  }

  closeImportRedcap() {
    if (this.importingKey) return; // don't close while importing
    this.showImportRedcapModal = false;
    this.redcapError = '';
    this.redcapRowPasswords = {};
    this.importingKey = null;
    this.importedKeys = {};
  }

  setRedcapRowPassword(key: string, value: string) {
    this.redcapRowPasswords = {
      ...this.redcapRowPasswords,
      [key]: value,
    };
  }

  // -------------------------
  // ✅ Fetch candidates
  // -------------------------
  async fetchRedcapCandidates(t: (key: string) => string) {
    this.redcapLoading = true;
    this.redcapError = '';

    try {
      const res = await apiClient.get('/redcap/available-patients/', {
        params: {
          therapistUserId: authStore.id, // Mongo User _id
        },
      });

      const data = (res.data ?? {}) as Record<string, unknown>;
      const candidates = Array.isArray(data.candidates)
        ? (data.candidates as RedcapCandidate[])
        : [];

      // Surface per-project errors returned in a 200 response body
      const apiErrors = Array.isArray(data.errors)
        ? (data.errors as { project: string; error: string }[])
        : [];
      const errorMessage =
        apiErrors.length > 0 ? apiErrors.map((e) => `${e.project}: ${e.error}`).join(' | ') : '';

      runInAction(() => {
        this.redcapCandidates = candidates;
        if (errorMessage) this.redcapError = errorMessage;

        // keep existing rowPasswords for still-present keys
        const nextPw: Record<string, string> = {};
        candidates.forEach((c) => {
          const k = redcapKey(c);
          if (this.redcapRowPasswords[k] != null) nextPw[k] = this.redcapRowPasswords[k];
        });
        this.redcapRowPasswords = nextPw;

        // keep importedKeys only for still-present keys
        const nextImported: Record<string, boolean> = {};
        candidates.forEach((c) => {
          const k = redcapKey(c);
          if (this.importedKeys[k]) nextImported[k] = true;
        });
        this.importedKeys = nextImported;
      });
    } catch (err: unknown) {
      const { message } = extractApiErrorWithDetails(err, t('Failed to fetch REDCap patients.'));
      runInAction(() => {
        this.redcapError = message;
      });
    } finally {
      runInAction(() => {
        this.redcapLoading = false;
      });
    }
  }

  // -------------------------
  // ✅ Import one
  // -------------------------
  async importOneFromRedcap(c: RedcapCandidate, t: (key: string) => string) {
    const key = redcapKey(c);
    if (!key) return;

    const password = (this.redcapRowPasswords[key] || '').trim();
    if (!password) {
      this.redcapError = t('Please provide a password for this patient.');
      return;
    }

    // already imported or currently importing
    if (this.importedKeys[key] || this.importingKey) return;

    this.importingKey = key;
    this.redcapError = '';

    try {
      await apiClient.post('/redcap/import-patient/', {
        project: c.project,
        therapistUserId: authStore.id,
        patient_code: c.identifier, // ✅ IMPORTANT: identifier is what BE expects
        password,
      });

      runInAction(() => {
        this.importedKeys = { ...this.importedKeys, [key]: true };
      });

      // refresh patients list immediately
      await this.fetchPatients(t);

      // optionally refresh candidates list too (keeps UI accurate)
      await this.fetchRedcapCandidates(t);
    } catch (err: unknown) {
      const { message } = extractApiErrorWithDetails(err, t('Failed to import patient.'));
      runInAction(() => {
        this.redcapError = message;
      });
    } finally {
      runInAction(() => {
        this.importingKey = null;
      });
    }
  }

  // -------------------------
  // ✅ Flag toggle
  // -------------------------
  async toggleFlag(patient: PatientType, t: (key: string) => string) {
    const patientId = patient._id;
    if (!patientId || this.togglingFlagIds.has(patientId)) return;

    const nextFlagged = !patient.flagged;
    this.togglingFlagIds.add(patientId);

    try {
      const res = await apiClient.patch(`/patients/${patientId}/flag/`, { flagged: nextFlagged });
      const data = res.data as {
        flagged?: boolean;
        flagged_at?: string | null;
        flagged_by?: string;
      };

      runInAction(() => {
        const target = this.patients.find((p) => p._id === patientId);
        if (target) {
          target.flagged = data.flagged ?? nextFlagged;
          target.flagged_at = data.flagged_at ?? null;
          target.flagged_by = data.flagged_by ?? '';
        }
        this.saveToCache();
      });
    } catch (err: unknown) {
      const { message } = extractApiErrorWithDetails(err, t('Failed to update flag.'));
      runInAction(() => {
        this.error = message;
      });
    } finally {
      runInAction(() => {
        this.togglingFlagIds.delete(patientId);
      });
    }
  }

  // -------------------------
  // ✅ Flag + comments modal
  // -------------------------
  openFlagComments(patient: PatientType, t: (key: string) => string) {
    this.showFlagCommentsModal = true;
    this.flagCommentsPatientId = patient._id;
    this.flagCommentsPatientName = `${patient.first_name || ''} ${patient.name || ''}`.trim();
    this.comments = [];
    this.commentsError = '';
    this.newCommentText = '';
    void this.fetchComments(t);
  }

  closeFlagComments() {
    this.showFlagCommentsModal = false;
    this.flagCommentsPatientId = null;
    this.flagCommentsPatientName = '';
    this.comments = [];
    this.commentsError = '';
    this.newCommentText = '';
  }

  setNewCommentText(v: string) {
    this.newCommentText = v;
  }

  async fetchComments(t: (key: string) => string) {
    const patientId = this.flagCommentsPatientId;
    if (!patientId) return;

    this.commentsLoading = true;
    this.commentsError = '';

    try {
      const res = await apiClient.get(`/patients/${patientId}/comments/`);
      const data = res.data as { comments?: PatientComment[] };

      runInAction(() => {
        // A response for a patient the modal moved off must not render under the current one.
        if (this.flagCommentsPatientId !== patientId) return;
        this.comments = Array.isArray(data.comments) ? data.comments : [];
      });
    } catch (err: unknown) {
      const { message } = extractApiErrorWithDetails(err, t('Failed to load comments.'));
      runInAction(() => {
        if (this.flagCommentsPatientId !== patientId) return;
        this.commentsError = message;
      });
    } finally {
      // Safe to scope: openFlagComments always refetches, so this can't strand the spinner.
      runInAction(() => {
        if (this.flagCommentsPatientId === patientId) this.commentsLoading = false;
      });
    }
  }

  async addComment(t: (key: string) => string) {
    const patientId = this.flagCommentsPatientId;
    const text = this.newCommentText.trim();
    if (!patientId || !text || this.commentSubmitting) return;

    this.commentSubmitting = true;
    this.commentsError = '';

    try {
      const res = await apiClient.post(`/patients/${patientId}/comments/`, { text });
      const data = res.data as { comments?: PatientComment[] };

      runInAction(() => {
        // The POST response carries the full list, so it leaks across patients the same way a read does.
        if (this.flagCommentsPatientId !== patientId) return;
        this.comments = Array.isArray(data.comments) ? data.comments : this.comments;
        this.newCommentText = '';
      });
    } catch (err: unknown) {
      const { message } = extractApiErrorWithDetails(err, t('Failed to add comment.'));
      runInAction(() => {
        if (this.flagCommentsPatientId !== patientId) return;
        this.commentsError = message;
      });
    } finally {
      // Unscoped on purpose: nothing else clears it, and addComment won't run while it is set.
      runInAction(() => {
        this.commentSubmitting = false;
      });
    }
  }

  // -------------------------
  // Data loading
  // -------------------------
  async fetchPatients(t: (key: string) => string) {
    const generation = ++this.fetchGeneration;
    // A manual refresh keeps the current rows on screen instead of flashing the skeleton.
    if (!this.patients.length) this.loading = true;
    this.error = '';
    this.errorDetails = null;
    this.showErrorDetails = false;

    try {
      const res = await apiClient.get(`therapists/${authStore.id}/patients`);
      // Covers every write below: there is no further await, so nothing can supersede us after this.
      if (generation !== this.fetchGeneration) return;
      const payload = res.data as unknown;

      // If API returns an error-ish envelope: { success:false, ... }
      if (
        payload &&
        typeof payload === 'object' &&
        (payload as { success?: unknown }).success === false
      ) {
        const p = payload as {
          message?: unknown;
          error?: unknown;
          details?: unknown;
          field_errors?: unknown;
          non_field_errors?: unknown;
        };

        const { message, details } = extractApiErrorWithDetails(
          { response: { data: p } },
          t('Failed to fetch patients. Please try again later.')
        );

        runInAction(() => {
          this.error = message;
          this.errorDetails = details;
          this.patients = [];
          this.clearCache();
        });
        return;
      }

      const list: PatientType[] = Array.isArray(payload)
        ? (payload as PatientType[])
        : payload &&
            typeof payload === 'object' &&
            Array.isArray((payload as { data?: unknown }).data)
          ? ((payload as { data: PatientType[] }).data as PatientType[])
          : [];

      const sorted = this.sortByCreatedDesc(list);

      runInAction(() => {
        this.patients = sorted;
        this.saveToCache();
      });
    } catch (err: unknown) {
      // Without this a stale failure would blank a list a newer fetch already filled.
      if (generation !== this.fetchGeneration) return;
      const { message, details } = extractApiErrorWithDetails(
        err,
        t('Failed to fetch patients. Please try again later.')
      );
      runInAction(() => {
        this.error = message;
        this.errorDetails = details;
        this.patients = [];
        this.clearCache();
      });
    } finally {
      // `finally` runs even on the early returns above, so the newer call keeps ownership.
      if (generation === this.fetchGeneration) {
        runInAction(() => {
          this.loading = false;
          this.hasLoaded = true;
        });
      }
    }
  }

  // -------------------------
  // Derived / computed
  // -------------------------
  get diseaseOptions(): string[] {
    const all: string[] = [];
    this.patients.forEach((p) => {
      if (Array.isArray(p.diagnosis)) p.diagnosis.forEach((d) => all.push(String(d)));
      else if (p.diagnosis) all.push(String(p.diagnosis));
    });
    return Array.from(new Set(all)).sort();
  }

  get groupOptions(): string[] {
    const groups = new Set<string>();
    this.patients.forEach((p) => {
      const g = (p as unknown as { study_group?: string | null }).study_group;
      if (g) groups.add(g);
    });
    return Array.from(groups).sort();
  }

  get clinicOptions(): string[] {
    const clinics = new Set<string>();
    this.patients.forEach((p) => {
      if (p.clinic) clinics.add(p.clinic);
    });
    return Array.from(clinics).sort();
  }

  get filteredPatients(): PatientType[] {
    let filtered = [...this.patients];

    if (this.sexFilter) filtered = filtered.filter((p) => p.sex === this.sexFilter);

    if (this.diseaseFilter) {
      filtered = filtered.filter((p) => {
        const diag = p.diagnosis;
        if (!diag) return false;
        if (Array.isArray(diag)) return diag.map((x) => String(x)).includes(this.diseaseFilter);
        return String(diag) === this.diseaseFilter;
      });
    }

    if (this.searchTerm.trim()) {
      const term = this.searchTerm.toLowerCase();
      filtered = filtered.filter((p) => {
        const first = (p.first_name || '').toLowerCase();
        const last = (p.name || '').toLowerCase();
        const full1 = `${first} ${last}`.trim();
        const full2 = `${last} ${first}`.trim();

        const username = typeof p.username === 'string' ? p.username.toLowerCase() : '';

        const pid = typeof p._id === 'string' ? p._id.toLowerCase() : '';

        const maybeCode = (p as unknown as { patient_code?: unknown }).patient_code;
        const pcode = typeof maybeCode === 'string' ? maybeCode.toLowerCase() : '';

        return (
          first.includes(term) ||
          last.includes(term) ||
          full1.includes(term) ||
          full2.includes(term) ||
          username.includes(term) ||
          pcode.includes(term) ||
          pid.includes(term)
        );
      });
    }

    if (this.birthdateFilter) {
      filtered = filtered.filter((p) => {
        const ageStr = typeof p.age === 'string' ? p.age : toStr(p.age);
        return ageStr.slice(0, 10) === this.birthdateFilter;
      });
    }

    if (this.groupFilter) {
      filtered = filtered.filter(
        (p) => (p as unknown as { study_group?: string | null }).study_group === this.groupFilter
      );
    }

    if (this.clinicFilter) {
      filtered = filtered.filter((p) => p.clinic === this.clinicFilter);
    }

    return filtered;
  }

  sortByCreatedDesc(list: PatientType[]) {
    return [...list].sort((a, b) => {
      const daRaw = (a as unknown as { created_at?: unknown }).created_at;
      const dbRaw = (b as unknown as { created_at?: unknown }).created_at;
      const da = new Date(
        typeof daRaw === 'string' || typeof daRaw === 'number' ? daRaw : 0
      ).getTime();
      const db = new Date(
        typeof dbRaw === 'string' || typeof dbRaw === 'number' ? dbRaw : 0
      ).getTime();
      return db - da;
    });
  }

  isCompletedPatient(p: PatientType) {
    const end = (p as unknown as { study_end_date?: unknown }).study_end_date;
    if (!end || typeof end !== 'string') return false;
    return new Date(end).getTime() <= Date.now();
  }

  splitCompleted(sortedFiltered: PatientType[]) {
    const active = sortedFiltered.filter((p) => !this.isCompletedPatient(p));
    const completed = sortedFiltered
      .filter((p) => this.isCompletedPatient(p))
      .sort((a, b) => {
        const eaRaw =
          (a as unknown as { study_end_date?: unknown; created_at?: unknown }).study_end_date ??
          (a as unknown as { created_at?: unknown }).created_at ??
          0;
        const ebRaw =
          (b as unknown as { study_end_date?: unknown; created_at?: unknown }).study_end_date ??
          (b as unknown as { created_at?: unknown }).created_at ??
          0;

        const ea = new Date(
          typeof eaRaw === 'string' || typeof eaRaw === 'number' ? eaRaw : 0
        ).getTime();
        const eb = new Date(
          typeof ebRaw === 'string' || typeof ebRaw === 'number' ? ebRaw : 0
        ).getTime();
        return eb - ea;
      });

    return { active, completed };
  }
}
