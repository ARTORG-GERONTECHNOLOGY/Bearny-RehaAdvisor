import React, { useEffect, useMemo } from 'react';
import { observer } from 'mobx-react-lite';
import { useTranslation } from 'react-i18next';
import { Alert } from '@/components/ui/alert';

import authStore from '@/stores/authStore';
import { RehabTableStore } from '@/stores/rehabTableStore';

import InterventionLeftPanel from '@/components/RehaTablePage/InterventionLeftPanel';
import InterventionCalendar from '@/components/RehaTablePage/InterventionCalendar';

import PatientInterventionPopUp from '@/components/RehaTablePage/PatientInterventionPopUp';
import InterventionRepeatModal from '@/components/RehaTablePage/InterventionRepeatModal';
import InterventionStatsModal from '@/components/RehaTablePage/InterventionStatsModal';
import InterventionFeedbackModal from '@/components/RehaTablePage/InterventionFeedbackModal';
import InterventionRemoveModal from '@/components/RehaTablePage/InterventionRemoveModal';
import '@/assets/styles/RehabTable.css';
import { RehabilitationPlanContentLoadingSkeleton } from '@/components/skeletons/TherapistPatientDetailSkeleton';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import {
  DATE_STATUS_LABELS,
  findLibraryCompletion,
  getInterventionDateStatusClass,
} from '@/utils/interventions';

interface RehabilitationPlanContentProps {
  patientId: string;
}

const RehabilitationPlanContent: React.FC<RehabilitationPlanContentProps> = observer(
  ({ patientId }) => {
    const { t, i18n } = useTranslation();

    const store = useMemo(() => new RehabTableStore(), [patientId]);

    // keep tag translation in sync with current language
    useEffect(() => {
      store.setTranslateTag(t);
    }, [store, t, i18n.language]);

    // init for this patient + cleanup
    useEffect(() => {
      if (!patientId) return;
      store.setUserLang(i18n.language || 'en');
      store.initForPatient(patientId, t as any);

      return () => {
        store.dispose();
      };
    }, [patientId, store]);

    // language changes
    useEffect(() => {
      store.setUserLang(i18n.language || 'en');
      store.translateVisibleItems();
    }, [i18n.language]);

    // An intervention outside the plan carries no patient rating; one given from the library still counts.
    const selectedItem = store.selectedExerciseFromPlan;
    const inPlan = Boolean(store.selectedAssignment);
    const libraryCompletions = store.libraryCompletions;
    const infoItem = useMemo(() => {
      if (!selectedItem || inPlan) return selectedItem;
      const library = findLibraryCompletion(libraryCompletions, selectedItem);
      return library?.ratingCount
        ? {
            ...selectedItem,
            patientAverageRating: library.averageRating,
            patientRatingCount: library.ratingCount,
          }
        : selectedItem;
    }, [selectedItem, inPlan, libraryCompletions]);

    const refreshAfterScheduleChange = async () => {
      await Promise.all([store.fetchAll(t as any), store.fetchInts(t as any)]);
      store.patientData = (store as any).mergePlanWithCatalog(
        store.patientData,
        store.allInterventions
      );
      await store.translateVisibleItems();
    };

    return (
      <div>
        {store.error && (
          <Alert
            variant="destructive"
            onClose={() => store.setError(null)}
            closeLabel={t('Close alert')}
            className="mb-2"
          >
            {store.error}
          </Alert>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-2">
          {/* LEFT */}
          <div className="col-span-1 lg:col-span-4 xl:col-span-3">
            {store.loading ? (
              <RehabilitationPlanContentLoadingSkeleton />
            ) : (
              <InterventionLeftPanel
                data={{
                  activeItems: store.filteredActivePatientItems,
                  pastItems: store.filteredPastPatientItems,
                  visibleItems: store.filteredRecommendations,
                  allItems: store.recommendations,
                  titleMap: store.titleMap,
                  typeMap: store.typeMap,
                  diagnoses: store.diagnoses,
                }}
                filters={{
                  all: {
                    searchTerm: store.searchTerm,
                    setSearchTerm: store.setSearchTerm,
                    patientTypeFilter: store.patientTypeFilter,
                    setPatientTypeFilter: store.setPatientTypeFilter,
                    contentTypeFilter: store.contentTypeFilter,
                    setContentTypeFilter: store.setContentTypeFilter,
                    tagFilter: store.tagFilter,
                    setTagFilter: store.setTagFilter,
                    benefitForFilter: store.benefitForFilter,
                    setBenefitForFilter: store.setBenefitForFilter,
                    languageFilter: store.languageFilter,
                    setLanguageFilter: store.setLanguageFilter,
                    statusFilter: store.statusFilter,
                    setStatusFilter: store.setStatusFilter,
                    resetFilters: store.resetAllFilters,
                  },
                  active: {
                    searchTerm: store.activeSearchTerm,
                    setSearchTerm: store.setActiveSearchTerm,
                    patientTypeFilter: store.activePatientTypeFilter,
                    setPatientTypeFilter: store.setActivePatientTypeFilter,
                    contentTypeFilter: store.activeContentTypeFilter,
                    setContentTypeFilter: store.setActiveContentTypeFilter,
                    tagFilter: store.activeTagFilter,
                    setTagFilter: store.setActiveTagFilter,
                    benefitForFilter: store.activeBenefitForFilter,
                    setBenefitForFilter: store.setActiveBenefitForFilter,
                    languageFilter: store.activeLanguageFilter,
                    setLanguageFilter: store.setActiveLanguageFilter,
                    statusFilter: store.activeStatusFilter,
                    setStatusFilter: store.setActiveStatusFilter,
                    resetFilters: store.resetActiveFilters,
                  },
                  past: {
                    searchTerm: store.pastSearchTerm,
                    setSearchTerm: store.setPastSearchTerm,
                    patientTypeFilter: store.pastPatientTypeFilter,
                    setPatientTypeFilter: store.setPastPatientTypeFilter,
                    contentTypeFilter: store.pastContentTypeFilter,
                    setContentTypeFilter: store.setPastContentTypeFilter,
                    tagFilter: store.pastTagFilter,
                    setTagFilter: store.setPastTagFilter,
                    benefitForFilter: store.pastBenefitForFilter,
                    setBenefitForFilter: store.setPastBenefitForFilter,
                    languageFilter: store.pastLanguageFilter,
                    setLanguageFilter: store.setPastLanguageFilter,
                    statusFilter: store.pastStatusFilter,
                    setStatusFilter: store.setPastStatusFilter,
                    resetFilters: store.resetPastFilters,
                  },
                }}
                actions={{
                  handleExerciseClick: store.handleExerciseClick,
                  showStats: store.showStats,
                  openFeedbackBrowser: store.openFeedbackBrowser,
                  handleModifyIntervention: store.openModifyIntervention,
                  handleDeleteExercise: (id: string) => store.openRemoveModal(id),
                  handleAddIntervention: store.openAddIntervention,
                }}
                patientData={store.patientData as any}
                t={t as any}
              />
            )}
          </div>

          {/* RIGHT */}
          <div className="col-span-1 lg:col-span-8 xl:col-span-9 flex flex-col">
            <Card className="flex flex-col flex-1 min-h-0">
              <CardHeader>
                <CardTitle>{t('Reha Calendar')}</CardTitle>
                <CardDescription className="flex flex-wrap items-center gap-1">
                  {t('Status')}:
                  {Object.entries(DATE_STATUS_LABELS).map(([status, label]) => (
                    <Badge
                      key={status}
                      variant="dashboard"
                      className={getInterventionDateStatusClass(status)}
                    >
                      {t(label)}
                    </Badge>
                  ))}
                </CardDescription>
              </CardHeader>
              <CardContent className="rehaCalendarWrap">
                <InterventionCalendar
                  patientData={store.patientData as any}
                  titleMap={store.titleMap}
                  onSelectIntervention={store.handleExerciseClick}
                  onSelectFeedback={store.openFeedbackBrowser}
                  onRescheduleEvent={(interventionId, oldDatetime, newStart) =>
                    store.rescheduleInterventionDate(
                      interventionId,
                      oldDatetime,
                      newStart,
                      (k: string) => t(k)
                    )
                  }
                />
              </CardContent>
            </Card>
          </div>
        </div>

        {/* INFO POPUP */}
        {store.showInfoInterventionModal && infoItem && (
          <PatientInterventionPopUp
            show
            item={infoItem as any}
            handleClose={store.closeInfoModal}
          />
        )}

        {/* REPEAT MODAL */}
        {store.showRepeatModal && store.selectedExerciseFromPlan && (
          <InterventionRepeatModal
            show
            onHide={store.closeRepeatModal}
            mode={store.repeatMode}
            intervention={store.selectedExerciseFromPlan as any}
            defaults={store.modifyDefaults}
            patient={store.patientIdForCalls}
            therapistId={authStore.id || undefined}
            onSuccess={async () => {
              await refreshAfterScheduleChange();
            }}
          />
        )}

        {/* STATS MODAL */}
        {store.showExerciseStats && store.selectedExerciseFromPlan && (
          <InterventionStatsModal
            show
            onHide={store.closeStatsModal}
            intervention={store.selectedExerciseFromPlan as any}
            patientData={store.patientData as any}
          />
        )}

        {/* REMOVE MODAL */}
        {store.showRemoveModal && store.selectedExerciseFromPlan && (
          <InterventionRemoveModal
            show
            onHide={store.closeRemoveModal}
            intervention={store.selectedExerciseFromPlan}
            onConfirm={async (occurrenceDatetime) => {
              const interventionId = store.selectedExerciseFromPlan?._id;
              if (!interventionId) return;
              await store.deleteExercise(interventionId, t as any, occurrenceDatetime);
              store.closeRemoveModal();
            }}
          />
        )}

        {/* FEEDBACK MODAL */}
        {store.showFeedbackBrowser && store.feedbackBrowserIntervention && (
          <InterventionFeedbackModal
            show
            onHide={store.closeFeedbackBrowser}
            intervention={store.feedbackBrowserIntervention as any}
            initialDatetime={store.feedbackInitialDatetime ?? undefined}
          />
        )}
      </div>
    );
  }
);

export default RehabilitationPlanContent;
