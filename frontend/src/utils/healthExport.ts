// src/utils/healthExport.ts
import * as d3 from 'd3';
import jsPDF from 'jspdf';
import autoTable from 'jspdf-autotable';

import type { RefObject } from 'react';
import type { SvgRefs } from '@/components/Health/HealthMetricsCards';
import type HealthPageStore from '@/stores/healthPageStore';

import {
  isInRange,
  svgToImageDataUrl,
  toEuroDate,
  formatDateEU,
  statsOf,
  scalarCaption,
  bloodPressureCaption,
} from '@/utils/healthCharts';
import { formatDurationMinutes } from '@/utils/dateFormat';
import { filterAdherenceInRange } from '@/components/Health/charts/AdherenceLine';
import { filterWearTimeInRange } from '@/components/Health/charts/WearTimeChart';
import { filterRestingHRInRange } from '@/components/Health/charts/RestingHRChart';
import { filterBloodPressureInRange } from '@/components/Health/charts/BloodPressureChart';
import { filterHRZonesInRange } from '@/components/Health/charts/HRZonesStacked';
import { filterStepsInRange } from '@/components/Health/charts/StepsChart';
import { filterActiveMinutesInRange } from '@/components/Health/charts/ActiveMinutesChart';
import { filterWeightInRange } from '@/components/Health/charts/WeightChart';
import { filterExerciseInRange } from '@/components/Health/charts/ExerciseSessionsChart';
import { filterSleepInRange } from '@/components/Health/charts/SleepChart';
import { filterBreathingInRange } from '@/components/Health/charts/BreathingChart';
import { filterSedentaryInRange } from '@/components/Health/charts/SedentaryChart';

// ─────────────────────────────────────────────────────────
// CSV export
// ─────────────────────────────────────────────────────────
export const buildHealthCsvBlob = (
  store: HealthPageStore,
  from: Date,
  to: Date,
  selections: Record<string, boolean>,
  lang: string
): Blob => {
  const delim = ';';

  const csvEscape = (v: unknown) => {
    const s = String(v ?? '');
    const needsQuotes = /[",\n;]/.test(s);
    const escaped = s.replace(/"/g, '""');
    return needsQuotes ? `"${escaped}"` : escaped;
  };

  const emitRows2 = (header: string[], rows: (string | number | null | undefined)[][]) =>
    [header, ...rows].map((line) => line.map(csvEscape).join(delim)).join('\n') + '\n\n';

  let csv = '';

  const fitIn = store.fitbitData.filter((d) => isInRange(d.date, from, to));
  const qIn = store.questionnaireData.filter((d) => isInRange(d.date, from, to));

  // Total questionnaire score per day
  if (selections.totalScore && qIn.length) {
    const grouped = d3.groups(qIn, (d) => d.date.slice(0, 10));
    grouped.sort((a, b) => a[0].localeCompare(b[0]));
    const rows = grouped.map(([date, entries]) => {
      const score = d3.sum(entries, (e) => parseInt(e.answers?.[0]?.key || '0', 10));
      return [toEuroDate(date), score];
    });
    csv += emitRows2(['Date', 'Total Score'], rows);
  }

  // Adherence
  if (selections.adherence) {
    const adIn = store.adherenceData.filter((d) => isInRange(d.date, from, to));

    const rows = adIn
      .slice()
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((d) => ({
        label: d.date,
        sched: d.scheduled ?? 0,
        comp: d.completed ?? 0,
        pct: d.pct ?? null,
      }));

    const out = rows.map((r) => [toEuroDate(r.label), r.sched, r.comp, r.pct != null ? r.pct : '']);

    csv += emitRows2(['Date/Period', 'Scheduled', 'Completed', 'Adherence (%)'], out);
  }

  // Questionnaire rows
  if (selections.questionnaire) {
    const rows: (string | number)[][] = [];
    for (const e of qIn) {
      const questionText =
        e.questionTranslations?.find((x) => x.language === lang)?.text ||
        e.questionTranslations?.find((x) => x.language === 'en')?.text ||
        '';

      const answerKeys = (e.answers || []).map((a) => a.key).filter(Boolean);
      const answerTexts = (e.answers || [])
        .map((a) => {
          const text =
            a.translations?.find((x) => x.language === lang)?.text ||
            a.translations?.find((x) => x.language === 'en')?.text ||
            a.key;
          return String(text || '');
        })
        .filter(Boolean);
      const mediaUrls = (e.media_urls || []).filter(Boolean);

      rows.push([
        toEuroDate(e.date.slice(0, 10)),
        e.questionKey,
        questionText,
        answerKeys.join(' | '),
        answerTexts.join(' | '),
        e.comment || '',
        mediaUrls.join(' | '),
      ]);
    }
    csv += emitRows2(
      [
        'Date',
        'Question Key',
        'Question Text',
        'Answer Keys',
        'Answer Texts',
        'Comment',
        'Media URLs',
      ],
      rows
    );
  }

  // Helper scalar
  const emitScalar = (label: string, rows: { date: string; val?: number }[]) => {
    const sorted = rows
      .filter((r) => r.val != null)
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((r) => [toEuroDate(r.date.slice(0, 10)), r.val as number]);
    return sorted.length ? emitRows2(['Date', label], sorted) : '';
  };

  if (selections.restingHR)
    csv += emitScalar(
      'Resting Heart Rate',
      fitIn.map((d) => ({ date: d.date, val: (d as any).resting_heart_rate }))
    );
  if (selections.steps)
    csv += emitScalar(
      'Steps',
      fitIn.map((d) => ({ date: d.date, val: (d as any).steps }))
    );
  if (selections.activeMinutes)
    csv += emitScalar(
      'Active Minutes',
      fitIn.map((d) => ({ date: d.date, val: (d as any).active_minutes }))
    );
  if (selections.breathing)
    csv += emitScalar(
      'Breathing Rate',
      fitIn.map((d: any) => ({ date: d.date, val: d.breathing_rate?.breathingRate }))
    );
  if (selections.wearTime)
    csv += emitScalar(
      'Wear Time (min)',
      fitIn.map((d: any) => ({ date: d.date, val: d.wear_time_minutes }))
    );

  if (selections.sleep) {
    const rows = fitIn
      .filter((d: any) => d.sleep?.sleep_duration != null)
      .map((d: any) => {
        const h =
          d.sleep.minutes_asleep != null
            ? (d.sleep.minutes_asleep / 60).toFixed(2)
            : (d.sleep.sleep_duration / 3600000).toFixed(2);
        return [
          toEuroDate(d.date.slice(0, 10)),
          d.sleep.sleep_start ?? '',
          d.sleep.sleep_end ?? '',
          h,
        ];
      })
      .sort((a, b) => String(a[0]).localeCompare(String(b[0])));
    if (rows.length) csv += emitRows2(['Date', 'Sleep Start', 'Sleep End', 'Duration (h)'], rows);
  }

  if (selections.hrZones) {
    const rows: (string | number)[][] = [];
    fitIn.forEach((d) =>
      ((d as any).heart_rate_zones || []).forEach((z: any) => {
        rows.push([toEuroDate(d.date.slice(0, 10)), z.name, z.minutes, z.min ?? '', z.max ?? '']);
      })
    );
    rows.sort((a, b) => String(a[0]).localeCompare(String(b[0])));
    if (rows.length) csv += emitRows2(['Date', 'Zone', 'Minutes', 'Min HR', 'Max HR'], rows);
  }

  if (selections.weight) {
    const rows = fitIn
      .filter((d: any) => d.weight_kg != null)
      .map((d: any) => [toEuroDate(d.date.slice(0, 10)), d.weight_kg as number])
      .sort((a, b) => String(a[0]).localeCompare(String(b[0])));
    if (rows.length) csv += emitRows2(['Date', 'Weight (kg)'], rows);
  }

  if (selections.bloodPressure) {
    const rows = fitIn
      .filter((d: any) => d.bp_sys != null || d.bp_dia != null)
      .map((d: any) => [
        toEuroDate(d.date.slice(0, 10)),
        d.bp_sys != null ? d.bp_sys : '',
        d.bp_dia != null ? d.bp_dia : '',
      ])
      .sort((a, b) => String(a[0]).localeCompare(String(b[0])));
    if (rows.length) csv += emitRows2(['Date', 'Systolic (mmHg)', 'Diastolic (mmHg)'], rows);
  }

  if (selections.exercise) {
    const rows: (string | number | null)[][] = [];
    fitIn.forEach((d: any) => {
      const sessions = d.exercise?.sessions || [];
      sessions.forEach((s: any) => {
        const durMin = s.duration != null ? (s.duration as number) / 60000 : null;
        rows.push([
          toEuroDate(d.date.slice(0, 10)),
          s.name || '',
          durMin != null ? durMin.toFixed(1) : '',
          s.calories ?? '',
          s.averageHeartRate ?? '',
          s.maxHeartRate ?? '',
        ]);
      });
    });
    rows.sort((a, b) => String(a[0]).localeCompare(String(b[0])));
    if (rows.length) {
      csv += emitRows2(
        [
          'Date',
          'Exercise Name',
          'Duration (min)',
          'Calories (kcal)',
          'Avg HR (bpm)',
          'Max HR (bpm)',
        ],
        rows
      );
    }
  }

  return new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8;' });
};

// ─────────────────────────────────────────────────────────
// PDF export
// ─────────────────────────────────────────────────────────
type Section =
  | { type: 'chart'; ref: RefObject<HTMLDivElement>; key: string; title: string }
  | { type: 'questionnaire'; key: 'questionnaire'; title: string };

export const buildHealthPdf = async (
  store: HealthPageStore,
  svgRefs: SvgRefs,
  from: Date,
  to: Date,
  selections: Record<string, boolean>,
  t: (k: string) => string,
  lang: string
): Promise<jsPDF> => {
  const doc = new jsPDF({ orientation: 'landscape', unit: 'px', format: 'a4' });
  const titleFontSize = doc.getFontSize();

  // avg/min/max caption per chart page — the on-page charts hide their axes for a
  // clean mini-chart look, so the exported image alone has no scale. Computed from
  // the same filter functions that drive the chart, not re-derived independently.
  const fmt = (v: number, decimals = 0) => v.toFixed(decimals);

  const captionBuilders: Record<string, () => string | null> = {
    sedentary: () =>
      filterSedentaryInRange(store.fitbitData, from, to).some(
        (r) => r.sedentaryMinutes != null && !r.reliable
      )
        ? t('inactivity_unreliable_days_warning')
        : null,
    adherence: () =>
      scalarCaption(
        filterAdherenceInRange(store.adherenceData, from, to),
        'pct',
        (v) => `${fmt(v)}%`,
        {
          label: t('Adherence (%)'),
        }
      ),
    wearTime: () =>
      scalarCaption(
        filterWearTimeInRange(store.fitbitData, from, to),
        'wearTime',
        (v) => `${fmt(v)} ${t('min')}`
      ),
    restingHR: () =>
      scalarCaption(
        filterRestingHRInRange(store.fitbitData, from, to),
        'restingHR',
        (v) => `${fmt(v)} bpm`
      ),
    bloodPressure: () =>
      bloodPressureCaption(filterBloodPressureInRange(store.fitbitData, from, to), t, fmt),
    hrZones: () => {
      const s = statsOf(
        filterHRZonesInRange(store.fitbitData, from, to)
          .map((r) => r.fatBurn + r.cardio + r.peak)
          .filter((v) => v > 0)
      );
      return (
        s &&
        `avg ${fmt(s.avg)} ${t('min')} · min ${fmt(s.min)} ${t('min')} · max ${fmt(s.max)} ${t('min')}`
      );
    },
    steps: () =>
      scalarCaption(filterStepsInRange(store.fitbitData, from, to), 'steps', (v) =>
        Math.round(v).toLocaleString()
      ),
    activeMinutes: () =>
      scalarCaption(
        filterActiveMinutesInRange(store.fitbitData, from, to),
        'activeMinutes',
        (v) => `${fmt(v)} ${t('min')}`
      ),
    weight: () =>
      scalarCaption(
        filterWeightInRange(store.fitbitData, from, to),
        'weight',
        (v) => `${fmt(v, 1)} kg`
      ),
    exercise: () =>
      scalarCaption(
        filterExerciseInRange(store.fitbitData, from, to),
        'total',
        (v) => `${fmt(v)} ${t('min')}`,
        { predicate: (v) => v > 0 }
      ),
    sleep: () =>
      scalarCaption(
        filterSleepInRange(store.fitbitData, from, to),
        'minutesAsleep',
        formatDurationMinutes
      ),
    breathing: () =>
      scalarCaption(
        filterBreathingInRange(store.fitbitData, from, to),
        'breathingRate',
        (v) => `${fmt(v, 1)}/min`
      ),
  };

  // Table view of the same per-day data behind each chart — added as an extra page
  // right after the chart page, using the identical filter functions so the numbers
  // always match what's plotted. `rows` uses the on-screen chart's raw values, not
  // the caption's rounded display strings.
  const tableBuilders: Record<string, () => { head: string[]; rows: string[][] } | null> = {
    adherence: () => {
      const rows = filterAdherenceInRange(store.adherenceData, from, to).filter(
        (r) => r.pct != null
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Adherence (%)')],
        rows: rows.map((r) => [toEuroDate(r.date), `${fmt(r.pct as number)}%`]),
      };
    },
    wearTime: () => {
      const rows = filterWearTimeInRange(store.fitbitData, from, to).filter(
        (r) => r.wearTime != null
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Wear Time (min)')],
        rows: rows.map((r) => [toEuroDate(r.date), fmt(r.wearTime as number)]),
      };
    },
    restingHR: () => {
      const rows = filterRestingHRInRange(store.fitbitData, from, to).filter(
        (r) => r.restingHR != null
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), `${t('Resting Heart Rate')} (bpm)`],
        rows: rows.map((r) => [toEuroDate(r.date), fmt(r.restingHR as number)]),
      };
    },
    bloodPressure: () => {
      const rows = filterBloodPressureInRange(store.fitbitData, from, to).filter(
        (r) => r.sys != null || r.dia != null
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Systolic (mmHg)'), t('Diastolic (mmHg)')],
        rows: rows.map((r) => [
          toEuroDate(r.date),
          r.sys != null ? String(r.sys) : '',
          r.dia != null ? String(r.dia) : '',
        ]),
      };
    },
    hrZones: () => {
      const rows = filterHRZonesInRange(store.fitbitData, from, to).filter(
        (r) => r.fatBurn > 0 || r.cardio > 0 || r.peak > 0
      );
      if (!rows.length) return null;
      return {
        head: [
          t('Date'),
          `${t('Fat Burn')} (${t('min')})`,
          `${t('Cardio')} (${t('min')})`,
          `${t('Peak')} (${t('min')})`,
        ],
        rows: rows.map((r) => [toEuroDate(r.date), fmt(r.fatBurn), fmt(r.cardio), fmt(r.peak)]),
      };
    },
    steps: () => {
      const rows = filterStepsInRange(store.fitbitData, from, to).filter((r) => r.steps != null);
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Steps')],
        rows: rows.map((r) => [toEuroDate(r.date), String(r.steps)]),
      };
    },
    activeMinutes: () => {
      const rows = filterActiveMinutesInRange(store.fitbitData, from, to).filter(
        (r) => r.activeMinutes != null
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Active Minutes')],
        rows: rows.map((r) => [toEuroDate(r.date), String(r.activeMinutes)]),
      };
    },
    weight: () => {
      const rows = filterWeightInRange(store.fitbitData, from, to).filter((r) => r.weight != null);
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Weight (kg)')],
        rows: rows.map((r) => [toEuroDate(r.date), fmt(r.weight as number, 1)]),
      };
    },
    exercise: () => {
      const rows = filterExerciseInRange(store.fitbitData, from, to).filter(
        (r) => r.total != null && r.total > 0
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Duration (min)')],
        rows: rows.map((r) => [toEuroDate(r.date), fmt(r.total as number)]),
      };
    },
    sleep: () => {
      const rows = filterSleepInRange(store.fitbitData, from, to).filter(
        (r) => r.minutesAsleep != null
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Duration (h)')],
        rows: rows.map((r) => [toEuroDate(r.date), (r.minutesAsleep! / 60).toFixed(2)]),
      };
    },
    breathing: () => {
      const rows = filterBreathingInRange(store.fitbitData, from, to).filter(
        (r) => r.breathingRate != null
      );
      if (!rows.length) return null;
      return {
        head: [t('Date'), t('Breathing Rate (breaths/min)')],
        rows: rows.map((r) => [toEuroDate(r.date), fmt(r.breathingRate as number, 1)]),
      };
    },
  };

  const sections: Section[] = [
    { type: 'chart', ref: svgRefs.adherence, key: 'adherence', title: t('Adherence (%)') },
    { type: 'chart', ref: svgRefs.wearTime, key: 'wearTime', title: t('Wear Time (min)') },
    { type: 'questionnaire', key: 'questionnaire', title: t('Questionnaire Results By Date') },
    { type: 'chart', ref: svgRefs.restingHR, key: 'restingHR', title: t('Resting Heart Rate') },
    {
      type: 'chart',
      ref: svgRefs.bloodPressure,
      key: 'bloodPressure',
      title: t('Blood Pressure (SYS/DIA)'),
    },
    { type: 'chart', ref: svgRefs.hrZones, key: 'hrZones', title: t('Heart Rate Zones per Day') },
    { type: 'chart', ref: svgRefs.steps, key: 'steps', title: t('Daily Steps') },
    { type: 'chart', ref: svgRefs.activeMinutes, key: 'activeMinutes', title: t('Active Minutes') },
    { type: 'chart', ref: svgRefs.lightActivity, key: 'lightActivity', title: t('light_activity') },
    { type: 'chart', ref: svgRefs.sedentary, key: 'sedentary', title: t('inactivity') },
    { type: 'chart', ref: svgRefs.weight, key: 'weight', title: t('Weight (kg)') },
    { type: 'chart', ref: svgRefs.exercise, key: 'exercise', title: t('Exercise Summary') },
    { type: 'chart', ref: svgRefs.sleep, key: 'sleep', title: t('Sleep Schedule and Duration') },
    {
      type: 'chart',
      ref: svgRefs.breathing,
      key: 'breathing',
      title: t('Breathing Rate (breaths/min)'),
    },
  ];

  let first = true;

  for (const section of sections) {
    if (!selections[section.key]) continue;

    // Every selected chart gets a page — including ones with no data for the
    // range, so the PDF mirrors the card grid instead of silently dropping pages.
    if (!first) doc.addPage();
    first = false;

    const pageW = doc.internal.pageSize.getWidth();
    const pageH = doc.internal.pageSize.getHeight();
    doc.text(String(section.title), pageW / 2, 30, { align: 'center' });

    if (section.type === 'questionnaire') {
      const qIn = store.questionnaireData
        .filter((d) => isInRange(d.date, from, to))
        .slice()
        .sort((a, b) => a.date.localeCompare(b.date));

      if (!qIn.length) {
        doc.text(t('No data available'), pageW / 2, pageH / 2, { align: 'center' });
        continue;
      }

      const rows = qIn.map((e) => {
        const questionText =
          e.questionTranslations?.find((x) => x.language === lang)?.text ||
          e.questionTranslations?.find((x) => x.language === 'en')?.text ||
          e.questionKey;

        const answers = (e.answers || [])
          .map(
            (a) =>
              a.translations?.find((x) => x.language === lang)?.text ||
              a.translations?.find((x) => x.language === 'en')?.text ||
              a.key
          )
          .filter(Boolean)
          .join(', ');

        return [toEuroDate(e.date.slice(0, 10)), questionText, answers || '—', e.comment || '—'];
      });

      autoTable(doc, {
        startY: 50,
        head: [[t('Date'), t('Question'), t('Answers'), t('Comment')]],
        body: rows,
        styles: { fontSize: 8, cellPadding: 4 },
        headStyles: { fillColor: [0, 149, 108] },
        margin: { left: 30, right: 30 },
      });
      continue;
    }

    // Queried fresh (not cached) — by export time the chart has been on screen long
    // enough for Recharts to have mounted its <svg>, so this reliably finds it.
    const svg = section.ref.current?.querySelector('svg');
    if (!svg) {
      doc.text(t('No data available'), pageW / 2, pageH / 2, { align: 'center' });
      continue;
    }

    // Date-range/stats summary sits right under the title — same position as on the
    // table page — since the chart itself has no axis labels to give it scale.
    const rangeLine = `${formatDateEU(from)} – ${formatDateEU(to)}`;
    const caption = captionBuilders[section.key]?.();
    doc.setFontSize(9);
    doc.text(rangeLine, pageW / 2, 46, { align: 'center' });
    if (caption) doc.text(caption, pageW / 2, 60, { align: 'center' });
    doc.setFontSize(titleFontSize);

    // Chart image fills the space below the summary, down to the bottom margin.
    const imgStartY = caption ? 74 : 60;
    const maxW = pageW - 60;
    const maxH = pageH - imgStartY - 30;

    const vb = (svg as any).viewBox?.baseVal;
    const sW = vb?.width || 800;
    const sH = vb?.height || 300;
    const scale = Math.min(maxW / sW, maxH / sH);

    const imgW = sW * scale;
    const imgH = sH * scale;

    const url = await svgToImageDataUrl(svg);
    doc.addImage(url, 'PNG', (pageW - imgW) / 2, imgStartY, imgW, imgH);

    // Table view of the same data, right after the chart — only added when there's
    // something to show, so a metric with no readings doesn't get a second empty page.
    const table = tableBuilders[section.key]?.();
    if (table) {
      doc.addPage();
      doc.text(String(section.title), pageW / 2, 30, { align: 'center' });
      doc.setFontSize(9);
      doc.text(rangeLine, pageW / 2, 46, { align: 'center' });
      if (caption) doc.text(caption, pageW / 2, 60, { align: 'center' });
      doc.setFontSize(titleFontSize);

      autoTable(doc, {
        startY: caption ? 74 : 60,
        head: [table.head],
        body: table.rows,
        styles: { fontSize: 9, cellPadding: 5 },
        headStyles: { fillColor: [0, 149, 108] },
        margin: { left: 30, right: 30 },
      });
    }
  }

  return doc;
};
