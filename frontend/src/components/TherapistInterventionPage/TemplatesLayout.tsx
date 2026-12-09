// src/components/TherapistInterventionPage/TemplatesLayout.tsx
import React from 'react';
import { FaPlus, FaMinus, FaEdit } from 'react-icons/fa';
import FilterBar from '@/components/TherapistInterventionPage/FilterBar';
import { InterventionMetaRow } from '@/components/common/InterventionMeta';

import type { TemplateItem } from '@/types/templates';
import type { TemplateSegment } from '@/utils/templateSchedule';
import type { InterventionTypeTh } from '@/types';
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { ButtonGroup } from '@/components/ui/button-group';
import { Button } from '@/components/ui/button';
import { Tooltip, TooltipTrigger, TooltipContent, TooltipProvider } from '@/components/ui/tooltip';

export type TemplatesFiltersState = {
  tSearchTerm: string;
  tDiagnosisFilter: string[];
  tLanguageFilter: string[];
  tContentTypeFilter: string;
  tTagFilter: string[];
};

type Props = {
  t: (key: string) => string;

  templateItems: TemplateItem[];
  tLoading: boolean;

  translatedTitles: Record<string, { title: string; lang: string | null }>;
  getSegments: (it: TemplateItem) => TemplateSegment[];
  segmentSummary: (seg: TemplateSegment, it: TemplateItem) => string;

  onTemplateItemClick: (it: TemplateItem) => void;
  onModifyTemplate: (it: TemplateItem) => void;
  onRemoveTemplateItem: (diagnosis: string, interventionId: string) => void;

  browseAllItems: InterventionTypeTh[];
  getLibraryItem: (ref: TemplateItem['intervention']) => InterventionTypeTh | undefined;
  findTemplateFor: (
    intervention: Pick<InterventionTypeTh, '_id' | 'external_id'>
  ) => TemplateItem | undefined;
  onOpenAssign: (id: string, title?: string, mode?: 'create' | 'modify') => void;
  onBrowseItemClick: (intervention: InterventionTypeTh) => void;

  filters: TemplatesFiltersState;
  onFilters: (next: TemplatesFiltersState) => void;
  onResetFilters: () => void;

  timeline: React.ReactNode;
};

const languagesOf = (it: InterventionTypeTh | undefined): string[] => {
  if (!it) return [];
  if (it.available_languages?.length) return it.available_languages;
  return it.language ? [it.language] : [];
};

const TemplatesLayout: React.FC<Props> = ({
  t,
  templateItems,
  tLoading,
  translatedTitles,
  getSegments,
  segmentSummary,
  onTemplateItemClick,
  onModifyTemplate,
  onRemoveTemplateItem,
  browseAllItems,
  getLibraryItem,
  findTemplateFor,
  onOpenAssign,
  onBrowseItemClick,
  filters,
  onFilters,
  onResetFilters,
  timeline,
}) => {
  return (
    <TooltipProvider>
      <div className="grid grid-cols-1 md:grid-cols-12 gap-2">
        <div className="md:col-span-4 flex flex-col gap-2">
          <Card>
            <CardHeader>
              <CardTitle>{t('In Template')}</CardTitle>
              <CardAction>
                <Badge variant="dashboard">{templateItems.length}</Badge>
              </CardAction>
            </CardHeader>
            <CardContent className="flex flex-col gap-2 max-h-96 overflow-auto">
              {tLoading && <div className="text-zinc-500">{t('Loading...')}</div>}
              {!tLoading && templateItems.length === 0 && (
                <div className="text-zinc-500">{t('No template items')}</div>
              )}
              {templateItems.map((it, idx) => {
                const libraryItem = getLibraryItem(it.intervention);
                const contentType = libraryItem?.content_type || it.intervention.content_type;
                return (
                  <Card
                    key={`${it.intervention._id}-${it.diagnosis}-${idx}`}
                    className="flex justify-between items-start p-3 cursor-pointer hover:shadow-md transition-shadow"
                    onClick={() => onTemplateItemClick(it)}
                    title={t('Click to view details')}
                  >
                    <div>
                      <div className="font-semibold text-sm">
                        {translatedTitles[it.intervention._id]?.title || it.intervention.title}
                        {translatedTitles[it.intervention._id]?.lang && (
                          <span className="text-muted-foreground ms-2 text-xs">
                            ({t('Translated from')}: {translatedTitles[it.intervention._id]?.lang})
                          </span>
                        )}
                      </div>

                      <InterventionMetaRow
                        typeLabel={contentType ? t(contentType) : ''}
                        languages={languagesOf(libraryItem)}
                        rating={libraryItem?.avg_rating}
                        ratingCount={libraryItem?.rating_count}
                      />

                      <div className="text-xs text-muted-foreground mt-1">
                        {t('For')}: {it.diagnosis}
                      </div>

                      <div className="text-xs text-muted-foreground mt-1">
                        {getSegments(it).map((seg, i) => (
                          <div key={i}>{segmentSummary(seg, it)}</div>
                        ))}
                      </div>
                    </div>

                    <div onClick={(e) => e.stopPropagation()}>
                      <ButtonGroup orientation="vertical">
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <Button
                              size="dashboard"
                              variant="secondary"
                              onClick={() => onModifyTemplate(it)}
                              className="px-2"
                            >
                              <FaEdit />
                            </Button>
                          </TooltipTrigger>
                          <TooltipContent side="left">{t('Modify')}</TooltipContent>
                        </Tooltip>

                        <Tooltip>
                          <TooltipTrigger asChild>
                            <Button
                              size="dashboard"
                              variant="secondary"
                              onClick={() =>
                                onRemoveTemplateItem(it.diagnosis, it.intervention._id)
                              }
                              className="px-2"
                            >
                              <FaMinus className="text-nok" />
                            </Button>
                          </TooltipTrigger>
                          <TooltipContent side="left">{t('Remove')}</TooltipContent>
                        </Tooltip>
                      </ButtonGroup>
                    </div>
                  </Card>
                );
              })}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-3">
              <CardTitle>{t('Browse All')}</CardTitle>
              <CardAction>
                <Badge variant="dashboard">{browseAllItems.length}</Badge>
              </CardAction>
            </CardHeader>
            <CardContent>
              <FilterBar
                searchTerm={filters.tSearchTerm}
                setSearchTerm={(v) => onFilters({ ...filters, tSearchTerm: v })}
                diagnosisFilter={filters.tDiagnosisFilter}
                setDiagnosisFilter={(v) => onFilters({ ...filters, tDiagnosisFilter: v })}
                languageFilter={filters.tLanguageFilter}
                setLanguageFilter={(v) => onFilters({ ...filters, tLanguageFilter: v })}
                contentTypeFilter={filters.tContentTypeFilter}
                setContentTypeFilter={(v) => onFilters({ ...filters, tContentTypeFilter: v })}
                tagFilter={filters.tTagFilter}
                setTagFilter={(v) => onFilters({ ...filters, tTagFilter: v })}
                t={t}
                onReset={onResetFilters}
              />

              <div className="mt-3 flex flex-col gap-2 max-h-[420px] overflow-y-auto">
                {browseAllItems.length === 0 && (
                  <div className="text-muted-foreground px-2">
                    {t('No interventions match your filters.')}
                  </div>
                )}

                {browseAllItems.map((intervention) => {
                  const displayTitle =
                    translatedTitles[intervention._id]?.title ?? intervention.title;
                  const entry = findTemplateFor(intervention);
                  const inTemplate = !!entry;

                  return (
                    <Card
                      key={intervention._id}
                      className="flex justify-between items-start p-3 cursor-pointer hover:shadow-md transition-shadow"
                      title={t('Click to view details')}
                      onClick={() => onBrowseItemClick(intervention)}
                    >
                      <div>
                        <div className="font-semibold text-sm">{displayTitle}</div>

                        <InterventionMetaRow
                          typeLabel={intervention.content_type ? t(intervention.content_type) : ''}
                          languages={languagesOf(intervention)}
                          rating={intervention.avg_rating}
                          ratingCount={intervention.rating_count}
                        />
                      </div>

                      <div onClick={(e) => e.stopPropagation()}>
                        {!inTemplate ? (
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                size="dashboard"
                                variant="secondary"
                                onClick={() =>
                                  onOpenAssign(intervention._id, displayTitle, 'create')
                                }
                                className="px-2"
                              >
                                <FaPlus className="text-ok" />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent side="left">
                              {t('Add this intervention to your template')}
                            </TooltipContent>
                          </Tooltip>
                        ) : (
                          <ButtonGroup orientation="vertical">
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <Button
                                  size="dashboard"
                                  variant="secondary"
                                  onClick={() =>
                                    onOpenAssign(
                                      entry!.intervention._id,
                                      translatedTitles[entry!.intervention._id]?.title ??
                                        entry!.intervention.title,
                                      'modify'
                                    )
                                  }
                                  className="px-2"
                                >
                                  <FaEdit />
                                </Button>
                              </TooltipTrigger>
                              <TooltipContent side="left">{t('Modify')}</TooltipContent>
                            </Tooltip>

                            <Tooltip>
                              <TooltipTrigger asChild>
                                <Button
                                  size="dashboard"
                                  variant="secondary"
                                  onClick={() =>
                                    onRemoveTemplateItem(entry!.diagnosis, entry!.intervention._id)
                                  }
                                  className="px-2"
                                >
                                  <FaMinus className="text-nok" />
                                </Button>
                              </TooltipTrigger>
                              <TooltipContent side="left">{t('Remove')}</TooltipContent>
                            </Tooltip>
                          </ButtonGroup>
                        )}
                      </div>
                    </Card>
                  );
                })}
              </div>
            </CardContent>
          </Card>
        </div>

        <div className="md:col-span-8">
          <Card className="h-full">
            <CardContent className="p-4">
              <div className="min-h-[50vh] overflow-auto">{timeline}</div>
            </CardContent>
          </Card>
        </div>
      </div>
    </TooltipProvider>
  );
};

export default TemplatesLayout;
