// src/stores/rehabTableStore.ts
import i18next from 'i18next';
import { makeAutoObservable, observable, runInAction } from 'mobx';
import apiClient from '@/api/client';
import authStore from '@/stores/authStore';
import { filterInterventions } from '@/utils/filterUtils';
import { translateText } from '@/utils/translate';
import { toLocalYMD } from '@/utils/dateFormat';
import { guessScheduleFromDates, type GuessedSchedule } from '@/utils/scheduleGuess';
import {
  findLibraryCompletion,
  indexLibraryCompletions,
  indexPatientRatings,
} from '@/utils/interventions';
import { extractApiError, toStr } from '@/utils/apiErrorMessages';
import config from '@/config/config.json';
import type { Intervention, InterventionDate } from '@/types';

type TitleMap = Record<string, { title: string; lang: string | null }>;
type TypeMap = Record<string, string>;

// -------------------- Domain types --------------------

type PatientPlan = {
  interventions: Intervention[];
} & Record<string, unknown>;

const EMPTY_PLAN: PatientPlan = { interventions: [] };

const capitalize = (s: string) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : '');

// Some plan/cat fields are not in the shared Intervention type yet (legacy/new model overlap)
type PlanLike = {
  _id?: string;
  id?: string;
  title?: string;
  description?: string;
  content_type?: string;
  link?: string;
  tags?: unknown;
  benefitFor?: unknown;
  preview_img?: string;
  dates?: Array<{ datetime: string }>;
  frequency?: unknown;
  notes?: unknown;
  require_video_feedback?: unknown;
  media_url?: unknown;
  media_file?: unknown;
} & Record<string, unknown>;

// Defaults passed into Repeat modal; create mode only carries the guessed schedule.
type RepeatDefaults = {
  effectiveFrom?: string; // YYYY-MM-DD
  frequency?: string;
  notes?: string;
  require_video_feedback?: boolean;
  scheduleGuessed?: boolean;
  // For guessing again when the effective date changes.
  sessions?: InterventionDate[];
  planEnd?: Date | null;
} & GuessedSchedule;

const getId = (x: unknown): string => {
  if (!x || typeof x !== 'object') return '';
  const o = x as { _id?: unknown; id?: unknown };
  const v = o._id ?? o.id;
  return typeof v === 'string' ? v : '';
};

const getContentType = (x: unknown): string => {
  if (!x || typeof x !== 'object') return '';
  const o = x as { content_type?: unknown; contentType?: unknown };
  const v = o.content_type ?? o.contentType;
  return typeof v === 'string' ? v : '';
};

// Datetime and status per session.
const getRawDates = (x: unknown): Array<Record<string, unknown>> => {
  const dates = x && typeof x === 'object' ? (x as { dates?: unknown }).dates : undefined;
  return Array.isArray(dates) ? dates.filter((d) => d && typeof d === 'object') : [];
};

const getDates = (x: unknown): Array<{ datetime: string; status: string }> => {
  if (!x || typeof x !== 'object') return [];
  const o = x as { dates?: unknown };
  if (!Array.isArray(o.dates)) return [];
  return o.dates.flatMap((d) => {
    if (!d || typeof d !== 'object') return [];
    const { datetime, status } = d as { datetime?: unknown; status?: unknown };
    return typeof datetime === 'string' ? [{ datetime, status: String(status || '') }] : [];
  });
};

const isTruthy = (v: unknown): boolean => v === true || v === 'true' || v === 1 || v === '1';

// -------------------- Store --------------------

export class RehabTableStore {
  // ---------------------------------------------------------------------------
  // UI State
  // ---------------------------------------------------------------------------
  loading = true;
  error: string | null = null;

  // Tabs
  topTab: 'interventions' | 'questionnaires' = 'interventions';

  // Patient context
  patientUsername = '';
  patientData: PatientPlan = EMPTY_PLAN;
  explicitPatientId: string | null = null;

  // Data
  allInterventions: Intervention[] = []; // catalog (includes private if backend adds them)
  recommendations: Intervention[] = [];

  // i18n
  userLang = 'en';

  // translations for visible items
  titleMap: TitleMap = {};
  typeMap: TypeMap = {};

  // filters (ALL tab)
  searchTerm = '';
  patientTypeFilter = '';
  contentTypeFilter = '';
  tagFilter: string[] = [];
  benefitForFilter: string[] = [];
  languageFilter: string[] = [];
  statusFilter: string[] = [];

  // filters (ACTIVE tab)
  activeSearchTerm = '';
  activePatientTypeFilter = '';
  activeContentTypeFilter = '';
  activeTagFilter: string[] = [];
  activeBenefitForFilter: string[] = [];
  activeLanguageFilter: string[] = [];
  activeStatusFilter: string[] = [];

  // filters (PAST tab)
  pastSearchTerm = '';
  pastPatientTypeFilter = '';
  pastContentTypeFilter = '';
  pastTagFilter: string[] = [];
  pastBenefitForFilter: string[] = [];
  pastLanguageFilter: string[] = [];
  pastStatusFilter: string[] = [];

  // tag translation function (set from component)
  translateTag: ((tag: string) => string) | undefined = undefined;

  // Selected intervention + modals
  selectedExerciseId: string | null = null;

  showExerciseStats = false;
  showRepeatModal = false;
  showInfoInterventionModal = false;
  showRemoveModal = false;

  showFeedbackBrowser = false;
  feedbackBrowserIntervention: Intervention | null = null;
  feedbackInitialDatetime: string | null = null;

  repeatMode: 'create' | 'modify' = 'create';
  modifyDefaults: RepeatDefaults | null = null;

  // analytics
  private entryTime = 0;

  constructor() {
    makeAutoObservable(this, { translateTag: observable.ref }, { autoBind: true });
  }

  // ---------------------------------------------------------------------------
  // Derived / helpers
  // ---------------------------------------------------------------------------
  get patientIdForCalls() {
    return this.explicitPatientId || this.patientUsername;
  }

  get specialisations(): string[] {
    const raw = authStore.specialisations || [];
    return (raw || []).map((s) => String(s).trim()).filter(Boolean);
  }

  get diagnoses(): string[] {
    const specs = this.specialisations;
    const cfg = config as unknown as {
      patientInfo?: { function?: Record<string, { diagnosis?: unknown }> };
    };
    const fn = cfg?.patientInfo?.function || {};
    return Array.isArray(specs)
      ? specs.flatMap((spec) => {
          const dx = fn?.[spec]?.diagnosis;
          return Array.isArray(dx) ? dx.map(String) : [];
        })
      : [];
  }

  /**
   * Therapist rehab-plan endpoint returns schedule + notes, but NOT media/description.
   * We merge plan items with catalog details so the info popup can show media/desc again.
   */
  private mergePlanWithCatalog(plan: PatientPlan, catalog: Intervention[]): PatientPlan {
    const catalogMap = new Map<string, Intervention>();
    const catalogByExtId = new Map<string, Intervention>();
    for (const it of catalog || []) {
      catalogMap.set(it._id, it);
      if ((it as any).external_id) catalogByExtId.set((it as any).external_id, it);
    }

    const merged: Intervention[] = (plan?.interventions || []).map((p0) => {
      const p = (p0 as unknown as PlanLike) || {};
      const catalogMatch = catalogMap.get((p._id as string) || '');
      const extIdFallback = !catalogMatch
        ? catalogByExtId.get((p as any).external_id || '')
        : undefined;
      const full = (catalogMatch ?? extIdFallback) as unknown as PlanLike | undefined;

      // keep schedule fields from plan (dates/notes/frequency/etc)
      // keep media/desc/etc from catalog if plan doesn't have it
      const out: PlanLike = {
        ...(full || {}),
        ...(p || {}),
        // When matched via external_id (not _id), adopt the catalog's _id so
        // all downstream _id-based lookups (hasFutureDates, InterventionLeftPanel)
        // resolve correctly.
        ...(extIdFallback ? { _id: (extIdFallback as any)._id as string } : {}),
        title:
          (typeof p.title === 'string' && p.title) ||
          (typeof full?.title === 'string' ? full.title : '') ||
          '',
        description:
          (typeof p.description === 'string' && p.description) ||
          (typeof full?.description === 'string' ? full.description : '') ||
          '',
        media_url:
          (typeof p.media_url === 'string' && p.media_url) ||
          (typeof full?.media_url === 'string' ? full.media_url : '') ||
          (typeof full?.media_file === 'string' ? full.media_file : '') ||
          '',
        media_file:
          (typeof p.media_file === 'string' && p.media_file) ||
          (typeof full?.media_file === 'string' ? full.media_file : '') ||
          '',
        link:
          (typeof p.link === 'string' && p.link) ||
          (typeof full?.link === 'string' ? full.link : '') ||
          '',
        tags: (Array.isArray(p.tags) && p.tags) || (Array.isArray(full?.tags) ? full.tags : []),
        benefitFor:
          (Array.isArray(p.benefitFor) && p.benefitFor) ||
          (Array.isArray(full?.benefitFor) ? full.benefitFor : []),
        content_type:
          (typeof p.content_type === 'string' && p.content_type) ||
          (typeof full?.content_type === 'string' ? full.content_type : '') ||
          '',
        preview_img:
          (typeof p.preview_img === 'string' && p.preview_img) ||
          (typeof full?.preview_img === 'string' ? full.preview_img : '') ||
          '',
      };

      // Cast back to Intervention for the rest of the app. (We keep extra fields too.)
      return out as unknown as Intervention;
    });

    return { ...(plan || {}), interventions: merged };
  }

  // Indexed by intervention id so lookups don't each scan all of patientData.interventions.
  private get planInterventionsById(): Map<string, unknown> {
    const map = new Map<string, unknown>();
    (this.patientData?.interventions || []).forEach((i) => {
      if (!map.has(i._id)) map.set(i._id, i);
    });
    return map;
  }

  private get planInterventionsByExternalId(): Map<string, unknown> {
    const map = new Map<string, unknown>();
    (this.patientData?.interventions || []).forEach((i) => {
      const ext = (i as { external_id?: unknown }).external_id;
      if (typeof ext === 'string' && ext && !map.has(ext)) map.set(ext, i);
    });
    return map;
  }

  // The catalog can list another language variant than the one assigned; external_id is shared.
  private planItemFor(it: Intervention): unknown {
    const ext = (it as { external_id?: unknown }).external_id;
    return (
      this.planInterventionsById.get(it._id) ??
      (typeof ext === 'string' ? this.planInterventionsByExternalId.get(ext) : undefined)
    );
  }

  private hasFutureDates(interventionId: string) {
    const planItem = this.planInterventionsById.get(interventionId);
    const dates = getDates(planItem);
    const now = new Date();
    return dates.some((d) => new Date(d.datetime) > now);
  }

  private get matchedPatientItems(): Intervention[] {
    const ids = this.planInterventionsById;
    return (this.allInterventions || []).filter((it) => ids.has(it._id));
  }

  get activePatientItems(): Intervention[] {
    return this.matchedPatientItems.filter((it) => this.hasFutureDates(it._id));
  }

  get pastPatientItems(): Intervention[] {
    return this.matchedPatientItems.filter((it) => !this.hasFutureDates(it._id));
  }

  get libraryCompletions() {
    return indexLibraryCompletions(this.patientData?.library_completions);
  }

  get patientRatings() {
    return indexPatientRatings(this.patientData?.patient_ratings);
  }

  // External ids (or ids) of everything the patient opened, including unplanned library views.
  private get viewedInterventions(): Set<string> {
    const raw = this.patientData?.viewed_interventions;
    return new Set(Array.isArray(raw) ? raw.map(String) : []);
  }

  // Keeps items with a session in a selected status. Beyond that, "accessed" matches an intervention the
  // patient opened (planned or not) but never completed, and "not_seen" one they never opened or completed.
  // Done via the library counts as completed, like its badge.
  private filterByStatus(items: Intervention[], statusFilter: string[]): Intervention[] {
    if (!statusFilter.length) return items;
    const viewed = this.viewedInterventions;
    const library = this.libraryCompletions;
    return items.filter((it) => {
      const statuses = getDates(this.planItemFor(it)).map((d) => d.status);
      if ((findLibraryCompletion(library, it)?.completedCount || 0) > 0) statuses.push('completed');
      if (statuses.some((st) => statusFilter.includes(st))) return true;
      if (statuses.includes('completed')) return false;
      const opened =
        viewed.has(it._id) ||
        viewed.has(String((it as { external_id?: unknown }).external_id || ''));
      return statusFilter.includes(opened ? 'accessed' : 'not_seen');
    });
  }

  // Shared by the three filtered* getters below — the only thing that differs
  // per section is which seven filter fields feed in.
  private filterSection(
    items: Intervention[],
    sectionFilters: {
      patientTypeFilter: string;
      languageFilter: string[];
      contentTypeFilter: string;
      tagFilter: string[];
      benefitForFilter: string[];
      statusFilter: string[];
      searchTerm: string;
    }
  ): Intervention[] {
    return filterInterventions(
      this.filterByStatus(items, sectionFilters.statusFilter),
      this.titleMap,
      {
        diagnosisFilter: sectionFilters.patientTypeFilter ? [sectionFilters.patientTypeFilter] : [],
        languageFilter: sectionFilters.languageFilter.map((l) => l.toLowerCase()),
        contentTypeFilter: sectionFilters.contentTypeFilter,
        tagFilter: sectionFilters.tagFilter,
        benefitForFilter: sectionFilters.benefitForFilter,
        searchTerm: sectionFilters.searchTerm,
        includeTagsInSearch: true,
        getTagLabel: this.translateTag,
      }
    );
  }

  get filteredRecommendations(): Intervention[] {
    return this.filterSection(this.recommendations, {
      patientTypeFilter: this.patientTypeFilter,
      languageFilter: this.languageFilter,
      contentTypeFilter: this.contentTypeFilter,
      tagFilter: this.tagFilter,
      benefitForFilter: this.benefitForFilter,
      statusFilter: this.statusFilter,
      searchTerm: this.searchTerm,
    });
  }

  get filteredActivePatientItems(): Intervention[] {
    return this.filterSection(this.activePatientItems, {
      patientTypeFilter: this.activePatientTypeFilter,
      languageFilter: this.activeLanguageFilter,
      contentTypeFilter: this.activeContentTypeFilter,
      tagFilter: this.activeTagFilter,
      benefitForFilter: this.activeBenefitForFilter,
      statusFilter: this.activeStatusFilter,
      searchTerm: this.activeSearchTerm,
    });
  }

  get filteredPastPatientItems(): Intervention[] {
    return this.filterSection(this.pastPatientItems, {
      patientTypeFilter: this.pastPatientTypeFilter,
      languageFilter: this.pastLanguageFilter,
      contentTypeFilter: this.pastContentTypeFilter,
      tagFilter: this.pastTagFilter,
      benefitForFilter: this.pastBenefitForFilter,
      statusFilter: this.pastStatusFilter,
      searchTerm: this.pastSearchTerm,
    });
  }

  get selectedExerciseFromPlan(): Intervention | null {
    if (!this.selectedExerciseId) return null;

    const planItem = (this.patientData?.interventions || []).find(
      (x) => x._id === this.selectedExerciseId
    );
    if (planItem) return planItem;

    return (this.allInterventions || []).find((x) => x._id === this.selectedExerciseId) || null;
  }

  get selectedAssignment(): Intervention | null {
    if (!this.selectedExerciseId) return null;
    return (
      (this.patientData?.interventions || []).find((x) => x._id === this.selectedExerciseId) || null
    );
  }

  // ---------------------------------------------------------------------------
  // Simple setters (needed by LeftPanel controlled inputs)
  // ---------------------------------------------------------------------------
  setUserLang(lang: string) {
    this.userLang = lang || 'en';
  }

  setTranslateTag(fn: (tag: string) => string) {
    this.translateTag = fn;
  }

  setError(v: string | null) {
    this.error = v;
  }

  setTopTab(v: 'interventions' | 'questionnaires') {
    this.topTab = v;
  }

  setSearchTerm(v: string) {
    this.searchTerm = v;
  }
  setPatientTypeFilter(v: string) {
    this.patientTypeFilter = v;
  }
  setContentTypeFilter(v: string) {
    this.contentTypeFilter = v;
  }
  setTagFilter(v: string[]) {
    this.tagFilter = Array.isArray(v) ? v : [];
  }
  setBenefitForFilter(v: string[]) {
    this.benefitForFilter = Array.isArray(v) ? v : [];
  }
  setLanguageFilter(v: string[]) {
    this.languageFilter = Array.isArray(v) ? v : [];
  }
  setStatusFilter(v: string[]) {
    this.statusFilter = Array.isArray(v) ? v : [];
  }

  resetAllFilters() {
    this.searchTerm = '';
    this.patientTypeFilter = '';
    this.contentTypeFilter = '';
    this.tagFilter = [];
    this.benefitForFilter = [];
    this.languageFilter = [];
    this.statusFilter = [];
  }

  setActiveSearchTerm(v: string) {
    this.activeSearchTerm = v;
  }
  setActivePatientTypeFilter(v: string) {
    this.activePatientTypeFilter = v;
  }
  setActiveContentTypeFilter(v: string) {
    this.activeContentTypeFilter = v;
  }
  setActiveTagFilter(v: string[]) {
    this.activeTagFilter = Array.isArray(v) ? v : [];
  }
  setActiveBenefitForFilter(v: string[]) {
    this.activeBenefitForFilter = Array.isArray(v) ? v : [];
  }
  setActiveLanguageFilter(v: string[]) {
    this.activeLanguageFilter = Array.isArray(v) ? v : [];
  }
  setActiveStatusFilter(v: string[]) {
    this.activeStatusFilter = Array.isArray(v) ? v : [];
  }
  resetActiveFilters() {
    this.activeSearchTerm = '';
    this.activePatientTypeFilter = '';
    this.activeContentTypeFilter = '';
    this.activeTagFilter = [];
    this.activeBenefitForFilter = [];
    this.activeLanguageFilter = [];
    this.activeStatusFilter = [];
  }

  setPastSearchTerm(v: string) {
    this.pastSearchTerm = v;
  }
  setPastPatientTypeFilter(v: string) {
    this.pastPatientTypeFilter = v;
  }
  setPastContentTypeFilter(v: string) {
    this.pastContentTypeFilter = v;
  }
  setPastTagFilter(v: string[]) {
    this.pastTagFilter = Array.isArray(v) ? v : [];
  }
  setPastBenefitForFilter(v: string[]) {
    this.pastBenefitForFilter = Array.isArray(v) ? v : [];
  }
  setPastLanguageFilter(v: string[]) {
    this.pastLanguageFilter = Array.isArray(v) ? v : [];
  }
  setPastStatusFilter(v: string[]) {
    this.pastStatusFilter = Array.isArray(v) ? v : [];
  }
  resetPastFilters() {
    this.pastSearchTerm = '';
    this.pastPatientTypeFilter = '';
    this.pastContentTypeFilter = '';
    this.pastTagFilter = [];
    this.pastBenefitForFilter = [];
    this.pastLanguageFilter = [];
    this.pastStatusFilter = [];
  }

  // ---------------------------------------------------------------------------
  // Init / cleanup
  // ---------------------------------------------------------------------------
  async initForPatient(patientId: string, t: (k: string) => unknown) {
    this.entryTime = Date.now();

    if (!patientId) {
      runInAction(() => {
        this.loading = false;
        this.error =
          typeof t === 'function' ? String(t('No patient selected.')) : 'No patient selected.';
      });
      return;
    }

    runInAction(() => {
      this.explicitPatientId = patientId;
      this.patientUsername = patientId;
      this.loading = true;
      this.error = null;
    });

    await Promise.allSettled([this.fetchAll(t), this.fetchInts(t)]);

    runInAction(() => {
      this.patientData = this.mergePlanWithCatalog(this.patientData, this.allInterventions);
      this.loading = false;
    });

    await this.translateVisibleItems();
  }

  async dispose() {
    const exitTime = Date.now();
    const durationMin = ((exitTime - this.entryTime) / 60000).toFixed(2);
    const patient = this.patientIdForCalls;
    const therapist = authStore?.id || 'unknown';

    try {
      await apiClient.post('/analytics/log', {
        userAgent: 'Therapist',
        user: therapist,
        patient,
        action: 'REHATABLE',
        started: new Date(this.entryTime).toISOString(),
        ended: new Date(exitTime).toISOString(),
        details: `Viewed ${patient} rehabilitation plan for ${durationMin} minutes`,
      });
    } catch {
      // ignore
    }
  }

  // ---------------------------------------------------------------------------
  // Data loading (✅ correct backend URLs)
  // ---------------------------------------------------------------------------
  async fetchAll(t: (k: string) => unknown) {
    try {
      const pid = this.patientIdForCalls;

      // /api/patients/rehabilitation-plan/therapist/<patient_id>/
      const res = await apiClient.get(`patients/rehabilitation-plan/therapist/${pid}/`);
      const raw = (res.data ?? {}) as Record<string, unknown>;

      const success = raw.success;
      const message = raw.message;

      if (success === false && typeof message === 'string' && !raw.interventions) {
        runInAction(() => {
          // No plan, but what the patient did in the library still shows on the cards.
          this.patientData = {
            ...EMPTY_PLAN,
            library_completions: raw.library_completions,
            patient_ratings: raw.patient_ratings,
            viewed_interventions: raw.viewed_interventions,
          };
          this.error = message;
        });
        return;
      }

      const interventions = Array.isArray(raw.interventions)
        ? (raw.interventions as Intervention[])
        : [];
      runInAction(() => {
        this.patientData = { ...raw, interventions } as PatientPlan;
      });

      if (this.allInterventions?.length) {
        runInAction(() => {
          this.patientData = this.mergePlanWithCatalog(this.patientData, this.allInterventions);
        });
      }
    } catch (e: unknown) {
      const msg = extractApiError(
        e,
        typeof t === 'function'
          ? String(t('Error loading patients interventions. Reload the page or try again later.'))
          : 'Error loading patients interventions. Reload the page or try again later.'
      );
      runInAction(() => {
        this.patientData = EMPTY_PLAN;
        this.error = msg;
      });
    }
  }

  async fetchInts(t: (k: string) => unknown) {
    try {
      const pid = this.patientIdForCalls;

      // /api/interventions/all/<patient_id>/
      const res = await apiClient.get(`interventions/all/${pid}/`);
      const data = res.data as unknown;

      const list: Intervention[] = Array.isArray(data)
        ? (data as Intervention[])
        : data &&
            typeof data === 'object' &&
            Array.isArray((data as { interventions?: unknown }).interventions)
          ? ((data as { interventions: Intervention[] }).interventions as Intervention[])
          : [];

      const uniq = new Map<string, Intervention>();
      (list || []).forEach((x) => uniq.set(x._id, x));
      const arr = [...uniq.values()];

      runInAction(() => {
        this.allInterventions = arr;
        this.recommendations = arr;
      });

      if (this.patientData?.interventions?.length) {
        runInAction(() => {
          this.patientData = this.mergePlanWithCatalog(this.patientData, this.allInterventions);
        });
      }
    } catch (e: unknown) {
      const msg = extractApiError(
        e,
        typeof t === 'function'
          ? String(t('Error loading interventions. Reload the page or try again later.'))
          : 'Error loading interventions.'
      );
      runInAction(() => {
        this.error = msg;
      });
    }
  }

  // ---------------------------------------------------------------------------
  // Translations for left lists (active, past, and all interventions)
  // ---------------------------------------------------------------------------
  async translateVisibleItems() {
    const items = this.recommendations || [];

    if (!items.length) {
      runInAction(() => {
        this.titleMap = {};
        this.typeMap = {};
      });
      return;
    }

    const newTitles: TitleMap = {};
    await Promise.all(
      items.map(async (rec) => {
        const id = rec._id;
        const title = rec.title;

        try {
          const { translatedText, detectedSourceLanguage } = await translateText(
            title,
            rec.language
          );
          newTitles[id] = {
            title: translatedText || title,
            lang: detectedSourceLanguage || null,
          };
        } catch {
          newTitles[id] = { title, lang: null };
        }
      })
    );

    // Known types are translated by the panel's t(); LibreTranslate covers types without a key.
    const newTypes: TypeMap = {};
    await Promise.all(
      items.map(async (rec) => {
        const id = rec._id;
        const label = capitalize(getContentType(rec));
        if (!label || i18next.exists(label)) {
          newTypes[id] = label;
          return;
        }
        try {
          const { translatedText } = await translateText(label, 'en');
          newTypes[id] = translatedText || label;
        } catch {
          newTypes[id] = label;
        }
      })
    );

    runInAction(() => {
      this.titleMap = newTitles;
      this.typeMap = newTypes;
    });
  }

  // ---------------------------------------------------------------------------
  // Modal open/close + click handlers (accept unknown, extract id safely)
  // ---------------------------------------------------------------------------
  private setSelected(intervention: unknown) {
    const id = getId(intervention);
    this.selectedExerciseId = id || null;
  }

  handleExerciseClick(intervention: unknown) {
    this.setSelected(intervention);
    this.showInfoInterventionModal = true;
  }

  closeInfoModal() {
    this.showInfoInterventionModal = false;
  }

  showStats(intervention: unknown) {
    this.setSelected(intervention);
    this.showExerciseStats = true;
  }

  closeStatsModal() {
    this.showExerciseStats = false;
  }

  openFeedbackBrowser(intervention: unknown, datetime?: string) {
    this.setSelected(intervention);

    // use merged plan item if possible (dates + feedback are there)
    const planItem = this.selectedExerciseFromPlan || null;
    const base = planItem || (intervention as Intervention);
    // Shown next to the plan's sessions in the popup only; the plan's own dates stay untouched.
    const library = findLibraryCompletion(this.libraryCompletions, intervention);
    this.feedbackBrowserIntervention = library
      ? ({
          ...base,
          dates: [...getRawDates(base), ...library.dates].sort((a, b) =>
            String(a.datetime || '').localeCompare(String(b.datetime || ''))
          ),
        } as unknown as Intervention)
      : base;
    this.feedbackInitialDatetime = datetime ?? null;
    this.showFeedbackBrowser = true;
  }

  closeFeedbackBrowser() {
    this.showFeedbackBrowser = false;
    this.feedbackBrowserIntervention = null;
    this.feedbackInitialDatetime = null;
  }

  openAddIntervention(intervention: unknown) {
    this.repeatMode = 'create';
    this.setSelected(intervention);
    // Scheduling a finished series again starts from its old pattern; a new one starts empty.
    const guess = guessScheduleFromDates(
      getRawDates(this.selectedAssignment) as unknown as InterventionDate[]
    );
    this.modifyDefaults =
      guess.unit || guess.startTime
        ? { ...guess, scheduleGuessed: guess.unit !== undefined }
        : null;
    this.showRepeatModal = true;
  }

  openModifyIntervention(intervention: unknown) {
    this.repeatMode = 'modify';
    this.setSelected(intervention);

    const assigned = this.selectedAssignment as unknown;
    const dates = getDates(assigned)
      .map((d) => new Date(d.datetime))
      .filter((d) => !Number.isNaN(d.getTime()))
      .sort((a, b) => a.getTime() - b.getTime());

    const now = new Date();
    const next = dates.find((d) => d > now);

    const freqRaw =
      assigned && typeof assigned === 'object'
        ? (assigned as { frequency?: unknown }).frequency
        : undefined;
    const notesRaw =
      assigned && typeof assigned === 'object'
        ? (assigned as { notes?: unknown }).notes
        : undefined;
    const rvfRaw =
      assigned && typeof assigned === 'object'
        ? (assigned as { require_video_feedback?: unknown }).require_video_feedback
        : undefined;

    const effectiveFrom = next ? next : new Date(Date.now() + 86400000);
    const planEndRaw = this.patientData?.endDate;
    const sessions = getRawDates(assigned) as unknown as InterventionDate[];
    const planEnd = typeof planEndRaw === 'string' ? new Date(planEndRaw) : null;
    const guess = guessScheduleFromDates(sessions, { effectiveFrom, planEnd });

    this.modifyDefaults = {
      effectiveFrom: toLocalYMD(effectiveFrom),
      frequency: typeof freqRaw === 'string' ? freqRaw : toStr(freqRaw),
      notes: typeof notesRaw === 'string' ? notesRaw : toStr(notesRaw),
      require_video_feedback: isTruthy(rvfRaw),
      ...guess,
      // A guessed time alone leaves the form on its defaults, so it says nothing about the schedule.
      scheduleGuessed: guess.unit !== undefined,
      sessions,
      planEnd,
    };

    this.showRepeatModal = true;
  }

  closeRepeatModal() {
    this.showRepeatModal = false;
  }

  openRemoveModal(interventionId: string) {
    this.selectedExerciseId = interventionId || null;
    this.showRemoveModal = true;
  }

  closeRemoveModal() {
    this.showRemoveModal = false;
  }

  async deleteExercise(
    interventionId: string,
    t: (k: string) => unknown,
    occurrenceDatetime?: string
  ) {
    try {
      // POST /api/interventions/remove-from-patient/
      const res = await apiClient.post('interventions/remove-from-patient/', {
        patientId: this.patientIdForCalls,
        intervention: interventionId,
        ...(occurrenceDatetime ? { datetime: occurrenceDatetime } : {}),
      });

      if (res.status === 200 || res.status === 201) {
        await Promise.all([this.fetchAll(t), this.fetchInts(t)]);
        runInAction(() => {
          this.patientData = this.mergePlanWithCatalog(this.patientData, this.allInterventions);
        });
        // Not awaited: translation is rate-limited and can be slow; don't block the caller on it.
        void this.translateVisibleItems();
      }
    } catch (err: unknown) {
      const msg = extractApiError(
        err,
        typeof t === 'function'
          ? String(t('Failed to delete the intervention. Try again now or later.'))
          : 'Failed to delete.'
      );
      runInAction(() => {
        this.error = msg;
      });
    }
  }

  async rescheduleInterventionDate(
    interventionId: string,
    oldDatetime: string,
    newDate: Date,
    t: (k: string) => unknown
  ): Promise<boolean> {
    try {
      // POST /api/interventions/reschedule-date/
      const res = await apiClient.post('interventions/reschedule-date/', {
        patientId: this.patientIdForCalls,
        interventionId,
        oldDatetime,
        newDatetime: newDate.toISOString(),
      });

      if (res.status === 200 || res.status === 201) {
        await Promise.all([this.fetchAll(t), this.fetchInts(t)]);
        runInAction(() => {
          this.patientData = this.mergePlanWithCatalog(this.patientData, this.allInterventions);
          this.error = null;
        });
        // Not awaited: translation is rate-limited and can be slow; don't block the caller on it.
        void this.translateVisibleItems();
        return true;
      }
      return false;
    } catch (err: unknown) {
      const msg = extractApiError(
        err,
        typeof t === 'function'
          ? String(t('Failed to reschedule the intervention. Try again now or later.'))
          : 'Failed to reschedule.'
      );
      runInAction(() => {
        this.error = msg;
      });
      return false;
    }
  }
}
