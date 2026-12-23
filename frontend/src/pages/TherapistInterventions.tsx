// src/pages/TherapistInterventions.tsx
import React, { useEffect, useMemo, useRef, useState, useCallback } from 'react';
import { useSearchParams } from 'react-router';
import { FaPlus, FaTrash, FaCopy, FaUpload, FaEdit, FaBell } from 'react-icons/fa';
import { useTranslation } from 'react-i18next';
import { observer } from 'mobx-react-lite';

import ErrorAlert from '@/components/common/ErrorAlert';
import ImportInterventionsModal from '@/components/TherapistInterventionPage/ImportInterventionsModal';

import InterventionDetailPopup from '@/components/common/InterventionDetailPopup';
import AddInterventionPopup from '@/components/AddIntervention/AddRecomendationPopUp';

import TemplateAssignModal from '@/components/TherapistInterventionPage/TemplateAssignModal';
import TemplateTimeline from '@/components/TherapistInterventionPage/TemplateTimeline';
import NewTemplateSheet from '@/components/TherapistInterventionPage/NewTemplateSheet';
import CopyTemplateSheet from '@/components/TherapistInterventionPage/CopyTemplateSheet';
import EditTemplateMetaSheet from '@/components/TherapistInterventionPage/EditTemplateMetaSheet';

import authStore from '@/stores/authStore';
import { useRoleAuthGate } from '@/hooks/useRoleAuthGate';
import { therapistInterventionsLibraryStore } from '@/stores/interventionsLibraryStore';
import templateStore from '@/stores/templateStore';
import ApplyTemplateModal from '@/components/TherapistInterventionPage/ApplyTemplateModal';

import config from '@/config/config.json';
import apiClient from '@/api/client';

import { filterInterventions } from '@/utils/filterUtils';
import {
  countOccurrencesInRange,
  formatSegmentSummary,
  getSegments,
  lastSegment,
  type TemplateSegment,
} from '@/utils/templateSchedule';
import { translateText } from '@/utils/translate';
import { formatLocaleDate } from '@/utils/dateFormat';
import { Spinner } from '@/components/ui/spinner';

import type { TemplateItem, TemplatePayload } from '@/types/templates';
import type { InterventionTypeTh } from '@/types';

import MainTabs from '@/components/TherapistInterventionPage/MainTabs';
import LibraryFiltersCard, {
  LibraryFiltersState,
} from '@/components/TherapistInterventionPage/LibraryFiltersCard';
import LibraryListSection from '@/components/TherapistInterventionPage/LibraryListSection';
import AddInterventionRow from '@/components/TherapistInterventionPage/AddInterventionRow';
import TemplatesLayout, {
  TemplatesFiltersState,
} from '@/components/TherapistInterventionPage/TemplatesLayout';
import Layout from '@/components/Layout';
import PageHeader from '@/components/PageHeader';
import { Card, CardContent } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { ButtonGroup } from '@/components/ui/button-group';
import { Separator } from '@/components/ui/separator';
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group';
import { SearchIcon } from 'lucide-react';

const defaultLibraryFilters: LibraryFiltersState = {
  searchTerm: '',
  diagnosisFilter: [],
  languageFilter: [],
  contentTypeFilter: '',
  aimsFilter: [],
  tagFilter: [],
};

// Sentinel "no selection" values — Radix Select forbids empty-string item values.
const IMPLICIT_TEMPLATE_VALUE = '__implicit_template__';
const ALL_DIAGNOSES_VALUE = '__all_diagnoses__';

const defaultTemplatesFilters: TemplatesFiltersState = {
  tSearchTerm: '',
  tDiagnosisFilter: [],
  tLanguageFilter: [],
  tContentTypeFilter: '',
  tTagFilter: [],
};

const TherapistRecomendations: React.FC = observer(() => {
  const { i18n, t } = useTranslation();

  // ─────────────────────────── tabs ───────────────────────────
  type MainTab = 'library' | 'templates';
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get('tab');
  const mainTab: MainTab = tabParam === 'templates' ? 'templates' : 'library';
  const setMainTab = useCallback(
    (tab: MainTab) =>
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set('tab', tab);
          return next;
        },
        { replace: true }
      ),
    [setSearchParams]
  );

  // ─────────────────────────── auth gate ───────────────────────────
  const { isAllowed } = useRoleAuthGate('Therapist');

  // ─────────────────────────── global ui state ───────────────────────────
  const [error, setError] = useState('');

  // ─────────────────────────── popup (details) ───────────────────────────
  const [selectedItem, setSelectedItem] = useState<InterventionTypeTh | null>(null);
  const [showPopup, setShowPopup] = useState(false);

  // ─────────────────────────── add intervention popup ───────────────────────────
  const [showPopupAdd, setShowPopupAdd] = useState(false);

  // ─────────────────────────── templates (defaults) ───────────────────────────
  const [templateDiag, setTemplateDiag] = useState<string>('');
  const [templateHorizon, setTemplateHorizon] = useState<number>(84);
  const [templateItems, setTemplateItems] = useState<TemplateItem[]>([]);
  const [tLoading, setTLoading] = useState<boolean>(false);

  // ─────────────────────────── named templates ───────────────────────────
  const [activeTemplateId, setActiveTemplateId] = useState<string>('');
  const [templateSearch, setTemplateSearch] = useState('');
  const [showApplyModal, setShowApplyModal] = useState(false);
  const [showNewTemplateModal, setShowNewTemplateModal] = useState(false);
  const [newTemplateName, setNewTemplateName] = useState('');
  const [newTemplateDesc, setNewTemplateDesc] = useState('');
  const [newTemplatePublic, setNewTemplatePublic] = useState(false);
  const [newTemplateSubmitting, setNewTemplateSubmitting] = useState(false);

  // ─────────────────────────── copy modal ───────────────────────────
  const [showCopyModal, setShowCopyModal] = useState(false);
  const [copyModalName, setCopyModalName] = useState('');
  const [copyModalDesc, setCopyModalDesc] = useState('');
  const [copyModalSubmitting, setCopyModalSubmitting] = useState(false);

  // ─────────────────────────── edit meta modal ───────────────────────────
  const [showEditMetaModal, setShowEditMetaModal] = useState(false);
  const [editMetaName, setEditMetaName] = useState('');
  const [editMetaDesc, setEditMetaDesc] = useState('');
  const [editMetaPublic, setEditMetaPublic] = useState(false);
  const [editMetaSubmitting, setEditMetaSubmitting] = useState(false);

  // ─────────────────────────── change notifications ───────────────────────────
  type InterventionRef = {
    id: string;
    title: string;
    diagnosis: string;
    start_day: number;
    end_day: number | null;
    unit: string;
    interval: number;
    selectedDays: string[];
  };
  type TemplateSeen = {
    updatedAt: string;
    name: string;
    description: string;
    intervention_count: number;
    interventions: InterventionRef[];
  };
  type ModifiedRef = { prev: InterventionRef; curr: InterventionRef };
  type TemplateDiff = {
    date: string;
    metaChanges: string[];
    added: InterventionRef[];
    removed: InterventionRef[];
    modified: ModifiedRef[];
  };

  const [seenMap, setSeenMap] = useState<Record<string, TemplateSeen>>(() => {
    try {
      return JSON.parse(localStorage.getItem('templateSeenMap') || '{}');
    } catch {
      return {};
    }
  });
  const seenMapRef = useRef(seenMap);
  useEffect(() => {
    seenMapRef.current = seenMap;
  }, [seenMap]);

  // In-memory diffs computed this session — cleared on page refresh
  const [sessionDiffs, setSessionDiffs] = useState<Record<string, TemplateDiff>>({});
  const [showDiff, setShowDiff] = useState(false);

  // ─────────────────────────── import popup ───────────────────────────
  const [showPopupImport, setShowPopupImport] = useState(false);
  const handleOpenImport = () => setShowPopupImport(true);
  const handleCloseImport = () => setShowPopupImport(false);

  // Template assign modal (create/modify)
  const [assignOpen, setAssignOpen] = useState(false);
  const [assignInterventionId, setAssignInterventionId] = useState<string | null>(null);
  const [assignInterventionTitle, setAssignInterventionTitle] = useState<string | undefined>(
    undefined
  );
  const [assignMode, setAssignMode] = useState<'create' | 'modify'>('create');
  // Kept apart from templateDiag so opening the modal doesn't filter the template list.
  const [assignDiagnosis, setAssignDiagnosis] = useState<string>('');
  const [assignSegment, setAssignSegment] = useState<TemplateSegment | undefined>(undefined);

  // ─────────────────────────── Filters (library tab) ───────────────────────────
  const [libraryFilters, setLibraryFilters] = useState<LibraryFiltersState>(defaultLibraryFilters);

  // ─────────────────────────── Filters (templates → Browse All) ───────────────────────────
  const [templatesFilters, setTemplatesFilters] =
    useState<TemplatesFiltersState>(defaultTemplatesFilters);

  // ─────────────────────────── computed data ───────────────────────────

  const diagnoses = useMemo(
    () =>
      (authStore.specialisations || []).flatMap(
        (spec) => config?.patientInfo?.function?.[spec]?.diagnosis || []
      ),
    [authStore.specialisations]
  );

  // Template list filtered by the search box
  const filteredTemplates = useMemo(() => {
    const q = templateSearch.trim().toLowerCase();
    if (!q) return templateStore.templates;
    return templateStore.templates.filter(
      (tmpl) =>
        tmpl.name.toLowerCase().includes(q) || (tmpl.description || '').toLowerCase().includes(q)
    );
  }, [templateStore.templates, templateSearch]);

  // Public templates updated since last viewed (not owned by current therapist)
  const unseenTemplates = useMemo(() => {
    return templateStore.templates.filter((tmpl) => {
      if (tmpl.created_by === authStore.id) return false;
      const seen = seenMap[tmpl.id];
      return !seen || tmpl.updatedAt > seen.updatedAt;
    });
  }, [templateStore.templates, seenMap, authStore.id]);

  // Store-driven interventions
  const recommendations = therapistInterventionsLibraryStore.items;

  // translated titles (page-local cache)
  type TitleMap = Record<string, { title: string; lang: string | null }>;
  const [translatedTitles, setTranslatedTitles] = useState<TitleMap>({});

  const filteredInterventions = useMemo(() => {
    return filterInterventions(recommendations, translatedTitles, {
      diagnosisFilter: libraryFilters.diagnosisFilter,
      languageFilter: libraryFilters.languageFilter,
      contentTypeFilter: libraryFilters.contentTypeFilter,
      tagFilter: libraryFilters.tagFilter,
      benefitForFilter: libraryFilters.aimsFilter,
      searchTerm: libraryFilters.searchTerm,
      includeTagsInSearch: true,
      getTagLabel: t,
    });
  }, [recommendations, libraryFilters, translatedTitles, t]);

  const libraryIndex = useMemo(() => {
    const byId = new Map<string, InterventionTypeTh>();
    const byExternalId = new Map<string, InterventionTypeTh>();
    recommendations.forEach((r) => {
      byId.set(r._id, r);
      if (r.external_id) byExternalId.set(r.external_id, r);
    });
    return { byId, byExternalId };
  }, [recommendations]);
  // The library may list another language version of a template's intervention than the one stored.
  const getLibraryItem = useCallback(
    (ref: TemplateItem['intervention']) =>
      libraryIndex.byId.get(ref._id) ??
      (ref.external_id ? libraryIndex.byExternalId.get(ref.external_id) : undefined),
    [libraryIndex]
  );

  const templateFilteredAll = useMemo(() => {
    return filterInterventions(recommendations, translatedTitles, {
      diagnosisFilter: templatesFilters.tDiagnosisFilter,
      languageFilter: templatesFilters.tLanguageFilter,
      contentTypeFilter: templatesFilters.tContentTypeFilter,
      tagFilter: templatesFilters.tTagFilter,
      benefitForFilter: [], // templates don't use aims filter
      searchTerm: templatesFilters.tSearchTerm,
      includeTagsInSearch: true,
      getTagLabel: t,
    });
  }, [recommendations, templatesFilters, translatedTitles, t]);

  // ─────────────────────────── load library via MobX store ───────────────────────────
  useEffect(() => {
    if (!isAllowed) return;

    therapistInterventionsLibraryStore.fetchAll({
      mode: 'therapist',
      lang: i18n.language.slice(0, 2),
    });
  }, [isAllowed, i18n.language]);

  // surface store errors in existing ErrorAlert
  useEffect(() => {
    const storeErr = therapistInterventionsLibraryStore.error;
    if (storeErr) setError(storeErr);
  }, [therapistInterventionsLibraryStore.error]);

  // ─────────────────────────── translate titles ───────────────────────────
  useEffect(() => {
    let cancelled = false;

    (async () => {
      if (!recommendations.length) {
        if (!cancelled) setTranslatedTitles({});
        return;
      }

      const pairs = await Promise.all(
        recommendations.map(async (rec) => {
          try {
            const { translatedText, detectedSourceLanguage } = await translateText(
              rec.title,
              rec.language
            );
            return [
              rec._id,
              {
                title: translatedText || rec.title,
                // Only a changed title gets the "Translated from" badge.
                lang:
                  translatedText && translatedText !== rec.title
                    ? detectedSourceLanguage || null
                    : null,
              },
            ] as const;
          } catch {
            return [rec._id, { title: rec.title, lang: null }] as const;
          }
        })
      );

      if (!cancelled) setTranslatedTitles(Object.fromEntries(pairs));
    })();

    return () => {
      cancelled = true;
    };
  }, [recommendations, i18n.language]);

  // Ensure template item titles are translated too (only for missing ids)
  useEffect(() => {
    const missing = (templateItems || [])
      .map((it) => it?.intervention?._id)
      .filter(Boolean)
      .filter((id) => !translatedTitles[id as string]) as string[];

    if (!missing.length) return;

    let cancelled = false;
    (async () => {
      const pairs = await Promise.all(
        missing.map(async (id) => {
          const it = templateItems.find((x) => x.intervention._id === id)!;
          try {
            const { translatedText, detectedSourceLanguage } = await translateText(
              it.intervention.title,
              it.intervention.language
            );
            return [
              id,
              {
                title: translatedText || it.intervention.title,
                lang:
                  translatedText && translatedText !== it.intervention.title
                    ? detectedSourceLanguage || null
                    : null,
              },
            ] as const;
          } catch {
            return [id, { title: it.intervention.title, lang: null }] as const;
          }
        })
      );

      if (!cancelled) {
        setTranslatedTitles((prev) => ({ ...prev, ...Object.fromEntries(pairs) }));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [templateItems, i18n.language, translatedTitles]);

  // ─────────────────────────── templates fetch + actions ───────────────────────────
  const fetchTemplates = useCallback(
    async (diag?: string, horizon?: number, namedId?: string) => {
      try {
        setTLoading(true);
        const q = new URLSearchParams();
        if (diag) q.set('diagnosis', diag);

        let res: any;
        if (namedId) {
          q.set('horizon_days', String(horizon || 84));
          res = await apiClient.get<TemplatePayload>(
            `templates/${namedId}/calendar/?${q.toString()}`
          );
        } else {
          if (horizon) q.set('horizon', String(horizon));
          res = await apiClient.get<TemplatePayload>(
            `therapists/${authStore.id}/template-plan?${q.toString()}`
          );
        }
        setTemplateItems(res.data.items || []);
      } catch {
        setTemplateItems([]);
      } finally {
        setTLoading(false);
      }
    },
    [authStore.id]
  );

  useEffect(() => {
    if (mainTab === 'templates')
      fetchTemplates(templateDiag, templateHorizon, activeTemplateId || undefined);
  }, [mainTab, templateDiag, templateHorizon, activeTemplateId, fetchTemplates]);

  // Load named template list when entering templates tab
  useEffect(() => {
    if (mainTab === 'templates') {
      templateStore.fetchTemplates();
    }
  }, [mainTab]);

  // When template items load: compute intervention diff vs stored snapshot, then save updated snapshot
  useEffect(() => {
    if (!activeTemplateId || !templateItems.length) return;
    const tmpl = templateStore.templates.find((x) => x.id === activeTemplateId);
    if (!tmpl || tmpl.created_by === authStore.id) return;

    const oldInterventions = seenMapRef.current[activeTemplateId]?.interventions ?? [];

    const currentInterventions: InterventionRef[] = templateItems.map((it) => {
      const seg = getSegments(it)[0];
      return {
        id: it.intervention._id,
        title: it.intervention.title,
        diagnosis: it.diagnosis,
        start_day: seg.start_day,
        end_day: seg.end_day ?? null,
        unit: seg.unit,
        interval: seg.interval,
        selectedDays: seg.selectedDays,
      };
    });

    if (oldInterventions.length > 0) {
      // Key = id + diagnosis (same intervention may appear under multiple diagnoses)
      const key = (i: InterventionRef) => `${i.id}::${i.diagnosis}`;
      const oldMap = new Map(oldInterventions.map((i) => [key(i), i]));
      const newMap = new Map(currentInterventions.map((i) => [key(i), i]));

      const added = currentInterventions.filter((i) => !oldMap.has(key(i)));
      const removed = oldInterventions.filter((i) => !newMap.has(key(i)));
      const modified: ModifiedRef[] = currentInterventions
        .filter((curr) => {
          const prev = oldMap.get(key(curr));
          if (!prev) return false;
          return (
            curr.start_day !== prev.start_day ||
            curr.end_day !== prev.end_day ||
            curr.unit !== prev.unit ||
            curr.interval !== prev.interval ||
            JSON.stringify([...curr.selectedDays].sort()) !==
              JSON.stringify([...prev.selectedDays].sort())
          );
        })
        .map((curr) => ({ prev: oldMap.get(key(curr))!, curr }));

      if (added.length > 0 || removed.length > 0 || modified.length > 0) {
        setSessionDiffs((prev) => ({
          ...prev,
          [activeTemplateId]: {
            ...(prev[activeTemplateId] ?? { date: tmpl.updatedAt, metaChanges: [] }),
            added,
            removed,
            modified,
          },
        }));
      }
    }

    // Save updated snapshot with current intervention list
    setSeenMap((prev) => {
      const snap: TemplateSeen = {
        ...(prev[activeTemplateId] ?? {
          updatedAt: tmpl.updatedAt,
          name: tmpl.name,
          description: tmpl.description || '',
          intervention_count: tmpl.intervention_count,
        }),
        interventions: currentInterventions,
      };
      const updated = { ...prev, [activeTemplateId]: snap };
      localStorage.setItem('templateSeenMap', JSON.stringify(updated));
      return updated;
    });
  }, [templateItems, activeTemplateId]);

  const openAssignToTemplate = (id: string, title?: string) => {
    setAssignMode('create');
    setAssignInterventionId(id);
    setAssignInterventionTitle(title);
    setAssignDiagnosis(templateDiag);
    setAssignSegment(undefined);
    setAssignOpen(true);
  };

  const openModifyTemplate = (it: TemplateItem) => {
    setAssignMode('modify');
    setAssignInterventionId(it.intervention._id);
    setAssignInterventionTitle(
      translatedTitles[it.intervention._id]?.title ?? it.intervention.title
    );
    setAssignDiagnosis(it.diagnosis);
    setAssignSegment(lastSegment(it));
    setAssignOpen(true);
  };

  const removeTemplateItem = async (
    diagnosis: string,
    interventionId: string,
    startDay?: number
  ) => {
    try {
      if (activeTemplateId) {
        const q = diagnosis ? `?diagnosis=${encodeURIComponent(diagnosis)}` : '';
        await apiClient.delete(
          `templates/${activeTemplateId}/interventions/${interventionId}/${q}`
        );
      } else {
        const payload: any = { intervention_id: interventionId, diagnosis };
        if (typeof startDay === 'number') payload.start_day = startDay;
        await apiClient.post(
          `therapists/${authStore.id}/interventions/remove-from-patient-types/`,
          payload
        );
      }

      fetchTemplates(templateDiag, templateHorizon, activeTemplateId || undefined);
    } catch (e: any) {
      const data = e?.response?.data || {};
      const base =
        (Array.isArray(data.non_field_errors) && data.non_field_errors.join(' ')) ||
        data.message ||
        data.error ||
        t('Failed to delete from template.');

      if (data.field_errors) {
        const extra = Object.entries(data.field_errors)
          .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(' ') : v}`)
          .join('\n');
        setError(`${base}\n${extra}`);
      } else {
        setError(base);
      }
    }
  };

  // ─────────────────────────── named template actions ───────────────────────────
  const handleCreateTemplate = async () => {
    if (!newTemplateName.trim()) return;
    try {
      setNewTemplateSubmitting(true);
      const tmpl = await templateStore.createTemplate({
        name: newTemplateName.trim(),
        description: newTemplateDesc.trim(),
        is_public: newTemplatePublic,
      });
      setActiveTemplateId(tmpl.id);
      setShowNewTemplateModal(false);
      setNewTemplateName('');
      setNewTemplateDesc('');
      setNewTemplatePublic(false);
    } catch {
      // error shown via templateStore.error
    } finally {
      setNewTemplateSubmitting(false);
    }
  };

  const handleDeleteActiveTemplate = async () => {
    if (!activeTemplateId) return;
    if (!window.confirm(t('Delete this template? This cannot be undone.'))) return;
    await templateStore.deleteTemplate(activeTemplateId);
    setActiveTemplateId('');
    setTemplateItems([]);
  };

  const handleCopyActiveTemplate = () => {
    if (!activeTemplateId) return;
    const tmpl = templateStore.templates.find((x) => x.id === activeTemplateId);
    if (!tmpl) return;
    setCopyModalName(`${t('Copy of')} ${tmpl.name}`);
    setCopyModalDesc(tmpl.description || '');
    setShowCopyModal(true);
  };

  const handleConfirmCopy = async () => {
    if (!activeTemplateId) return;
    try {
      setCopyModalSubmitting(true);
      const copy = await templateStore.copyTemplate(
        activeTemplateId,
        copyModalName.trim(),
        copyModalDesc.trim()
      );
      setActiveTemplateId(copy.id);
      setShowCopyModal(false);
    } catch {
      // error surfaced via templateStore.error
    } finally {
      setCopyModalSubmitting(false);
    }
  };

  const handleOpenEditMeta = () => {
    const tmpl = templateStore.templates.find((x) => x.id === activeTemplateId);
    if (!tmpl) return;
    setEditMetaName(tmpl.name);
    setEditMetaDesc(tmpl.description || '');
    setEditMetaPublic(tmpl.is_public);
    setShowEditMetaModal(true);
  };

  const handleConfirmEditMeta = async () => {
    if (!activeTemplateId) return;
    const isOwnerOrAdmin =
      templateStore.templates.find((x) => x.id === activeTemplateId)?.created_by === authStore.id ||
      authStore.userType === 'Admin';
    try {
      setEditMetaSubmitting(true);
      const patch: Parameters<typeof templateStore.updateTemplate>[1] = {
        name: editMetaName.trim(),
        description: editMetaDesc.trim(),
      };
      if (isOwnerOrAdmin) patch.is_public = editMetaPublic;
      await templateStore.updateTemplate(activeTemplateId, patch);
      setShowEditMetaModal(false);
    } catch {
      // error surfaced via templateStore.error
    } finally {
      setEditMetaSubmitting(false);
    }
  };

  const handleTemplateSelect = (id: string) => {
    setShowDiff(false);
    setTemplateSearch('');
    setActiveTemplateId(id);
    if (!id) return;
    const tmpl = templateStore.templates.find((x) => x.id === id);
    if (!tmpl) return;

    const oldSnap = seenMapRef.current[id];
    const isUpdated = oldSnap && tmpl.updatedAt > oldSnap.updatedAt;

    // Compute meta-only diff immediately; intervention diff arrives when items load
    if (isUpdated) {
      const metaChanges: string[] = [];
      if (tmpl.name !== oldSnap.name) metaChanges.push(t('Name changed'));
      if ((tmpl.description || '') !== (oldSnap.description || ''))
        metaChanges.push(t('Description changed'));
      setSessionDiffs((prev) => ({
        ...prev,
        [id]: { date: tmpl.updatedAt, metaChanges, added: [], removed: [], modified: [] },
      }));
    }

    // Save snapshot — carry forward old intervention list until items load
    const snap: TemplateSeen = {
      updatedAt: tmpl.updatedAt,
      name: tmpl.name,
      description: tmpl.description || '',
      intervention_count: tmpl.intervention_count,
      interventions: oldSnap?.interventions ?? [],
    };
    const updated = { ...seenMapRef.current, [id]: snap };
    setSeenMap(updated);
    localStorage.setItem('templateSeenMap', JSON.stringify(updated));
  };

  // Keyed by external_id so any language version of an intervention matches.
  const templateItemsByIntervention = useMemo(() => {
    const map = new Map<string, TemplateItem[]>();
    templateItems.forEach((it) => {
      const key = it.intervention.external_id || it.intervention._id;
      const list = map.get(key);
      if (list) list.push(it);
      else map.set(key, [it]);
    });
    return map;
  }, [templateItems]);

  const findTemplateFor = useCallback(
    (intervention: Pick<InterventionTypeTh, '_id' | 'external_id'>): TemplateItem | undefined => {
      const candidates = templateItemsByIntervention.get(
        intervention.external_id || intervention._id
      );
      const matches = templateDiag
        ? candidates?.filter((it) => it.diagnosis === templateDiag)
        : candidates;
      // A template may hold several language versions; prefer the row's own.
      return matches?.find((it) => it.intervention._id === intervention._id) ?? matches?.[0];
    },
    [templateItemsByIntervention, templateDiag]
  );

  const segmentSummary = (seg: TemplateSegment, it: TemplateItem) =>
    formatSegmentSummary(seg, countOccurrencesInRange(it, seg.start_day, seg.end_day), t);

  const handleItemClick = (item: InterventionTypeTh) => {
    setSelectedItem(item);
    setShowPopup(true);
  };

  const handleClosePopup = () => {
    setSelectedItem(null);
    setShowPopup(false);
  };

  const handleTemplateItemClick = (it: TemplateItem) => {
    const full = getLibraryItem(it.intervention);
    if (full) handleItemClick(full);
    else
      setError(
        t('Full details for this intervention are not loaded yet. Please refresh the page.')
      );
  };

  // ---- controls ----
  const resetLibraryFilters = () => setLibraryFilters(defaultLibraryFilters);

  const resetTemplateFilters = () => setTemplatesFilters(defaultTemplatesFilters);

  const handleOpenAdd = () => setShowPopupAdd(true);
  const handleCloseAdd = () => setShowPopupAdd(false);

  // store loading (optional: show somewhere)
  const loading = therapistInterventionsLibraryStore.loading;

  return (
    <Layout>
      <PageHeader title={t('Interventions')} />

      <div className="flex flex-col gap-2 mt-4">
        {error && (
          <ErrorAlert
            message={error}
            onClose={() => {
              setError('');
              therapistInterventionsLibraryStore.clearError();
            }}
          />
        )}

        <MainTabs mainTab={mainTab} onChange={setMainTab} />

        {mainTab === 'library' ? (
          <>
            <AddInterventionRow onAdd={handleOpenAdd} onImport={handleOpenImport} />

            <LibraryFiltersCard
              t={t}
              filters={libraryFilters}
              onChange={setLibraryFilters}
              onReset={resetLibraryFilters}
            />

            <LibraryListSection
              loading={loading}
              items={filteredInterventions}
              onClick={handleItemClick}
              t={t}
              translatedTitles={translatedTitles}
            />
          </>
        ) : (
          <>
            <Button
              size="dashboard"
              onClick={() => setShowNewTemplateModal(true)}
              className="self-start"
            >
              <FaPlus />
              {t('Create new template')}
            </Button>

            {/* ── Named template management bar ── */}
            <Card className="my-3">
              <CardContent className="p-3">
                {/* ── Search & Selector ── */}
                <div className="flex items-center flex-wrap gap-2 mb-2">
                  {/* ── Template autocomplete search ── */}
                  <div className="relative" style={{ minWidth: 240 }}>
                    <InputGroup>
                      <InputGroupInput
                        placeholder={t('Search templates...')}
                        value={templateSearch}
                        onChange={(e) => setTemplateSearch(e.target.value)}
                        onFocus={() => templateSearch && setTemplateSearch(templateSearch)}
                        autoComplete="off"
                      />
                      <InputGroupAddon>
                        <SearchIcon />
                      </InputGroupAddon>
                    </InputGroup>
                    {templateSearch.trim() && (
                      <div
                        className="absolute bg-white border rounded shadow-sm mt-1 w-full"
                        style={{ zIndex: 1050, maxHeight: 260, overflowY: 'auto' }}
                      >
                        {filteredTemplates.length === 0 ? (
                          <div className="px-3 py-2 text-muted-foreground text-sm">
                            {t('No data available')}
                          </div>
                        ) : (
                          filteredTemplates.map((tmpl) => {
                            const isUnseen = unseenTemplates.some((u) => u.id === tmpl.id);
                            const q = templateSearch.trim();
                            const highlight = (text: string) => {
                              const idx = text.toLowerCase().indexOf(q.toLowerCase());
                              if (idx === -1) return <>{text}</>;
                              return (
                                <>
                                  {text.slice(0, idx)}
                                  <mark className="p-0 bg-yellow/50">
                                    {text.slice(idx, idx + q.length)}
                                  </mark>
                                  {text.slice(idx + q.length)}
                                </>
                              );
                            };
                            return (
                              <div
                                key={tmpl.id}
                                className={`px-3 py-2 border-b ${activeTemplateId === tmpl.id ? 'bg-primary/10' : ''}`}
                                style={{ cursor: 'pointer' }}
                                onMouseDown={(e) => {
                                  e.preventDefault(); // keep focus on input during click
                                  handleTemplateSelect(tmpl.id);
                                  setTemplateSearch('');
                                }}
                              >
                                <div className="flex items-center gap-1">
                                  {isUnseen && (
                                    <FaBell
                                      className="text-yellow"
                                      style={{ fontSize: '0.7rem' }}
                                    />
                                  )}
                                  <span className="font-semibold text-sm">
                                    {highlight(tmpl.name)}
                                  </span>
                                  {tmpl.is_public && (
                                    <Badge variant="dashboard" className="text-xs">
                                      {t('public')}
                                    </Badge>
                                  )}
                                  {tmpl.created_by !== authStore.id && (
                                    <span className="text-muted-foreground text-sm ms-1">
                                      — {tmpl.created_by_name}
                                    </span>
                                  )}
                                </div>
                                {tmpl.description && (
                                  <div className="text-muted-foreground text-sm truncate">
                                    {highlight(tmpl.description)}
                                  </div>
                                )}
                              </div>
                            );
                          })
                        )}
                      </div>
                    )}
                  </div>

                  {/* ── Full template selector (for browsing without search) ── */}
                  <div className="relative">
                    <Select
                      value={activeTemplateId || IMPLICIT_TEMPLATE_VALUE}
                      onValueChange={(value) =>
                        handleTemplateSelect(value === IMPLICIT_TEMPLATE_VALUE ? '' : value)
                      }
                    >
                      <SelectTrigger style={{ maxWidth: 280 }}>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={IMPLICIT_TEMPLATE_VALUE}>
                          {t('Implicit therapist template')}
                        </SelectItem>
                        {templateStore.templates.map((tmpl) => {
                          const isUnseen = unseenTemplates.some((u) => u.id === tmpl.id);
                          return (
                            <SelectItem key={tmpl.id} value={tmpl.id}>
                              {isUnseen ? '● ' : ''}
                              {tmpl.name}
                              {tmpl.is_public ? ` (${t('public')})` : ''}
                              {tmpl.created_by !== authStore.id ? ` — ${tmpl.created_by_name}` : ''}
                            </SelectItem>
                          );
                        })}
                      </SelectContent>
                    </Select>
                    {unseenTemplates.length > 0 && (
                      <Badge
                        variant="dashboard-warning"
                        className="absolute top-0 left-full -translate-x-1/2 -translate-y-1/2 bg-white"
                        title={t('{{count}} template(s) updated since last view', {
                          count: unseenTemplates.length,
                        })}
                      >
                        <FaBell />
                        {unseenTemplates.length}
                      </Badge>
                    )}
                  </div>

                  {templateStore.loading && <Spinner />}
                </div>

                <Separator className="my-4" />

                {/* ── Action Buttons ── */}
                {activeTemplateId && (
                  <ButtonGroup className="mb-3">
                    <Button
                      size="dashboard"
                      variant="secondary"
                      onClick={() => setShowApplyModal(true)}
                      title={t('Apply to patient')}
                      className="px-3"
                    >
                      <FaUpload />
                      {t('Apply')}
                    </Button>
                    <Button
                      size="dashboard"
                      variant="secondary"
                      onClick={handleOpenEditMeta}
                      title={t('Edit name / description')}
                      className="px-3"
                    >
                      <FaEdit />
                      {t('Edit')}
                    </Button>
                    <Button
                      size="dashboard"
                      variant="secondary"
                      onClick={handleCopyActiveTemplate}
                      title={t('Copy template')}
                      className="px-3"
                    >
                      <FaCopy />
                      {t('Copy')}
                    </Button>
                    {(templateStore.templates.find((x) => x.id === activeTemplateId)?.created_by ===
                      authStore.id ||
                      authStore.userType === 'Admin') && (
                      <Button
                        size="dashboard"
                        variant="secondary"
                        className="text-nok px-3"
                        onClick={handleDeleteActiveTemplate}
                        title={t('Delete template')}
                      >
                        <FaTrash />
                        {t('Delete')}
                      </Button>
                    )}
                  </ButtonGroup>
                )}

                {/* ── View options ── */}
                <div className="flex items-center flex-wrap gap-3">
                  <div>
                    <small className="text-sm text-muted-foreground">
                      {t('Diagnosis_patient_list')}:
                    </small>
                    <Select
                      value={templateDiag || ALL_DIAGNOSES_VALUE}
                      onValueChange={(value) =>
                        setTemplateDiag(value === ALL_DIAGNOSES_VALUE ? '' : value)
                      }
                    >
                      <SelectTrigger style={{ maxWidth: 200 }}>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={ALL_DIAGNOSES_VALUE}>{t('All')}</SelectItem>
                        {diagnoses.map((d) => (
                          <SelectItem key={d} value={d}>
                            {d}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div>
                    <small className="text-sm text-muted-foreground">{t('Horizon (days)')}:</small>
                    <Input
                      type="number"
                      min={14}
                      max={180}
                      style={{ maxWidth: 80 }}
                      value={templateHorizon}
                      onChange={(e) => setTemplateHorizon(parseInt(e.target.value || '84', 10))}
                    />
                  </div>
                </div>

                {activeTemplateId &&
                  (() => {
                    const tmpl = templateStore.templates.find((x) => x.id === activeTemplateId);
                    if (!tmpl) return null;
                    const diff = sessionDiffs[activeTemplateId];
                    return (
                      <div className="mt-3 flex flex-col" style={{ maxWidth: 480 }}>
                        {tmpl.description && (
                          <small className="text-sm text-muted-foreground">
                            {tmpl.description}
                          </small>
                        )}
                        {diff &&
                          (() => {
                            const scheduleLabel = (i: InterventionRef) => {
                              const end = i.end_day != null ? ` → ${t('day')} ${i.end_day}` : '';
                              const days = i.selectedDays.length
                                ? ` (${i.selectedDays.join(', ')})`
                                : '';
                              return `${t('day')} ${i.start_day}${end}, ${t('every')} ${i.interval} ${t(i.unit)}${days}`;
                            };
                            const scheduleChanges = (m: ModifiedRef) => {
                              const parts: string[] = [];
                              if (m.curr.start_day !== m.prev.start_day)
                                parts.push(
                                  `${t('start day')} ${m.prev.start_day} → ${m.curr.start_day}`
                                );
                              if (m.curr.end_day !== m.prev.end_day)
                                parts.push(
                                  `${t('end day')} ${m.prev.end_day ?? '∞'} → ${m.curr.end_day ?? '∞'}`
                                );
                              if (
                                m.curr.unit !== m.prev.unit ||
                                m.curr.interval !== m.prev.interval
                              )
                                parts.push(
                                  `${t('frequency')}: ${m.prev.interval} ${t(m.prev.unit)} → ${m.curr.interval} ${t(m.curr.unit)}`
                                );
                              if (
                                JSON.stringify([...m.curr.selectedDays].sort()) !==
                                JSON.stringify([...m.prev.selectedDays].sort())
                              )
                                parts.push(
                                  `${t('days')}: ${m.prev.selectedDays.join(', ') || '—'} → ${m.curr.selectedDays.join(', ') || '—'}`
                                );
                              return parts.join('; ');
                            };
                            const totalChanges =
                              diff.metaChanges.length +
                              diff.added.length +
                              diff.removed.length +
                              diff.modified.length;
                            return (
                              <div className="mt-1">
                                <Button
                                  type="button"
                                  size="dashboard"
                                  className="bg-yellow hover:bg-yellow/90"
                                  onClick={() => setShowDiff((v) => !v)}
                                >
                                  <FaBell />
                                  <span>
                                    {t('Updated')}: {formatLocaleDate(diff.date)} ({totalChanges})
                                  </span>
                                  <span>{showDiff ? '▲' : '▼'}</span>
                                </Button>
                                {showDiff && (
                                  <div className="mt-1 p-2 rounded border border-yellow bg-yellow/10">
                                    {diff.metaChanges.map((c) => (
                                      <small key={c} className="text-muted-foreground block">
                                        • {c}
                                      </small>
                                    ))}
                                    {diff.added.map((i) => (
                                      <small
                                        key={`${i.id}::${i.diagnosis}`}
                                        className="text-brand block"
                                      >
                                        + {translatedTitles[i.id]?.title ?? i.title}
                                        {i.diagnosis && (
                                          <span className="text-muted-foreground">
                                            {' '}
                                            [{i.diagnosis}]
                                          </span>
                                        )}
                                        <span className="text-muted-foreground">
                                          {' '}
                                          — {scheduleLabel(i)}
                                        </span>
                                      </small>
                                    ))}
                                    {diff.removed.map((i) => (
                                      <small
                                        key={`${i.id}::${i.diagnosis}`}
                                        className="text-nok block"
                                      >
                                        − {translatedTitles[i.id]?.title ?? i.title}
                                        {i.diagnosis && (
                                          <span className="text-muted-foreground">
                                            {' '}
                                            [{i.diagnosis}]
                                          </span>
                                        )}
                                      </small>
                                    ))}
                                    {diff.modified.map(({ prev, curr }) => (
                                      <small
                                        key={`${curr.id}::${curr.diagnosis}`}
                                        className="text-yellow block"
                                      >
                                        ~ {translatedTitles[curr.id]?.title ?? curr.title}
                                        {curr.diagnosis && (
                                          <span className="text-muted-foreground">
                                            {' '}
                                            [{curr.diagnosis}]
                                          </span>
                                        )}
                                        <span className="text-muted-foreground">
                                          {' '}
                                          — {scheduleChanges({ prev, curr })}
                                        </span>
                                      </small>
                                    ))}
                                  </div>
                                )}
                              </div>
                            );
                          })()}
                      </div>
                    );
                  })()}
              </CardContent>
            </Card>

            <TemplatesLayout
              t={t}
              // my template list
              templateItems={templateItems}
              tLoading={tLoading}
              translatedTitles={translatedTitles}
              getSegments={getSegments}
              segmentSummary={segmentSummary}
              onTemplateItemClick={handleTemplateItemClick}
              onModifyTemplate={openModifyTemplate}
              onRemoveTemplateItem={removeTemplateItem}
              // browse all list
              browseAllItems={templateFilteredAll}
              getLibraryItem={getLibraryItem}
              findTemplateFor={findTemplateFor}
              onOpenAssign={openAssignToTemplate}
              onBrowseItemClick={handleItemClick}
              // browse filters
              filters={templatesFilters}
              onFilters={setTemplatesFilters}
              onResetFilters={resetTemplateFilters}
              // right timeline
              timeline={
                <TemplateTimeline
                  items={templateItems}
                  horizonDays={templateHorizon}
                  translatedTitles={translatedTitles}
                />
              }
            />
          </>
        )}
      </div>

      {/* Apply named template to patient */}
      <ApplyTemplateModal
        show={showApplyModal}
        onHide={() => setShowApplyModal(false)}
        diagnoses={diagnoses}
        defaultDiagnosis={templateDiag || undefined}
        templateId={activeTemplateId || undefined}
        onApplied={(res) => {
          if (!res.partial_errors?.length) {
            setShowApplyModal(false);
          }
          setError('');
          const summary = t('Template applied: {{applied}} interventions, {{sessions}} sessions', {
            applied: res.applied,
            sessions: res.sessions_created,
          });
          window.alert(res.warning ? `${summary}\n\n${res.warning}` : summary);
        }}
      />

      {/* New template sheet */}
      <NewTemplateSheet
        open={showNewTemplateModal}
        onOpenChange={setShowNewTemplateModal}
        name={newTemplateName}
        description={newTemplateDesc}
        isPublic={newTemplatePublic}
        submitting={newTemplateSubmitting}
        onNameChange={setNewTemplateName}
        onDescriptionChange={setNewTemplateDesc}
        onPublicChange={setNewTemplatePublic}
        onSubmit={handleCreateTemplate}
      />

      {selectedItem && (
        <InterventionDetailPopup
          item={selectedItem}
          show={showPopup}
          handleClose={handleClosePopup}
        />
      )}

      <AddInterventionPopup
        show={showPopupAdd}
        handleClose={handleCloseAdd}
        onSuccess={() =>
          therapistInterventionsLibraryStore.fetchAll({
            mode: 'therapist',
            lang: i18n.language.slice(0, 2),
          })
        }
      />

      <ImportInterventionsModal
        show={showPopupImport}
        onHide={handleCloseImport}
        onSuccess={() =>
          therapistInterventionsLibraryStore.fetchAll({
            mode: 'therapist',
            lang: i18n.language.slice(0, 2),
          })
        }
      />

      {assignOpen && (
        <TemplateAssignModal
          show
          onHide={() => setAssignOpen(false)}
          interventionId={assignInterventionId}
          interventionTitle={assignInterventionTitle}
          diagnoses={diagnoses}
          defaultDiagnosis={assignDiagnosis || undefined}
          mode={assignMode}
          initialSegment={assignSegment}
          templateId={activeTemplateId || undefined}
          onSuccess={() =>
            fetchTemplates(templateDiag, templateHorizon, activeTemplateId || undefined)
          }
        />
      )}

      {/* Copy template sheet */}
      <CopyTemplateSheet
        open={showCopyModal}
        onOpenChange={setShowCopyModal}
        name={copyModalName}
        description={copyModalDesc}
        submitting={copyModalSubmitting}
        onNameChange={setCopyModalName}
        onDescriptionChange={setCopyModalDesc}
        onSubmit={handleConfirmCopy}
      />

      {/* Edit template name / description / visibility sheet */}
      <EditTemplateMetaSheet
        open={showEditMetaModal}
        onOpenChange={setShowEditMetaModal}
        name={editMetaName}
        description={editMetaDesc}
        isPublic={editMetaPublic}
        showPublicToggle={
          templateStore.templates.find((x) => x.id === activeTemplateId)?.created_by ===
            authStore.id || authStore.userType === 'Admin'
        }
        submitting={editMetaSubmitting}
        onNameChange={setEditMetaName}
        onDescriptionChange={setEditMetaDesc}
        onPublicChange={setEditMetaPublic}
        onSubmit={handleConfirmEditMeta}
      />
    </Layout>
  );
});

export default TherapistRecomendations;
