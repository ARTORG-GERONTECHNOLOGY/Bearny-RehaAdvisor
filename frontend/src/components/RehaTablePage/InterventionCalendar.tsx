import React, { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Calendar, dateFnsLocalizer, Views, type View } from 'react-big-calendar';
import { FaExchangeAlt, FaRegClock } from 'react-icons/fa';
import withDragAndDrop from 'react-big-calendar/lib/addons/dragAndDrop';
import 'react-big-calendar/lib/css/react-big-calendar.css';
import 'react-big-calendar/lib/addons/dragAndDrop/styles.css';
import {
  addDays,
  eachDayOfInterval,
  endOfDay,
  format,
  getDay,
  parse,
  startOfMonth,
  startOfWeek,
  subDays,
} from 'date-fns';

import type { Intervention } from '@/types';
import { getMovedFromDate, getPlannedDateIfOtherDay } from '@/utils/interventions';
import StarRating, { getRatingFromDateEntry } from './StarRating';
import { getDateFnsLocale, LOCALE_MAP } from '@/utils/dateLocale';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';

type TitleMap = Record<string, { title: string; lang: string | null }>;
type PatientPlan = { interventions: Intervention[] } & Record<string, any>;

type DateEntry = {
  datetime: string;
  planned_datetime?: string;
  moved_from?: string;
  status?: 'completed' | 'accessed' | 'missed' | 'today' | 'upcoming' | string;
  feedback?: any[];
  video?: any;
};

type CalendarEvent = {
  id: string;
  title: string;
  start: Date;
  end: Date;
  resource: {
    interventionId: string;
    intervention: any;
    dateEntry: DateEntry;
    status?: string;
    plannedLabel?: string;
    movedLabel?: string;
  };
};

const WEEK_STARTS_ON = 1;

const localizer = dateFnsLocalizer({
  format,
  parse,
  startOfWeek: (date, options) => startOfWeek(date, { weekStartsOn: WEEK_STARTS_ON, ...options }),
  getDay,
  locales: LOCALE_MAP,
});

// Six weeks from the week holding the day before the 1st, so every month shows days of the months on either side.
const firstVisibleDay = (date: Date) =>
  startOfWeek(subDays(startOfMonth(date), 1), { weekStartsOn: WEEK_STARTS_ON });
const lastVisibleDay = (date: Date) => endOfDay(addDays(firstVisibleDay(date), 41));

localizer.firstVisibleDay = firstVisibleDay;
localizer.lastVisibleDay = lastVisibleDay;
localizer.visibleDays = (date: Date) =>
  eachDayOfInterval({ start: firstVisibleDay(date), end: lastVisibleDay(date) });

const safeDate = (v: string): Date | null => {
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
};

const addMinutes = (d: Date, minutes: number) => new Date(d.getTime() + minutes * 60_000);

const DnDCalendar = withDragAndDrop(Calendar);

const hasHint = (event: CalendarEvent) =>
  Boolean(event.resource?.plannedLabel || event.resource?.movedLabel);

// One icon in the room eventPropGetter reserves; its own title wins over the event's, so hovering it shows both hints.
const HintIcon = ({ event, className }: { event: CalendarEvent; className: string }) => {
  const { plannedLabel, movedLabel } = event.resource;
  if (!plannedLabel && !movedLabel) return null;
  const label = [movedLabel, plannedLabel].filter(Boolean).join(' · ');
  const Icon = movedLabel ? FaExchangeAlt : FaRegClock;
  return (
    <span className={className} role="img" aria-label={label} title={label}>
      <Icon className="block h-3 w-3" aria-hidden="true" />
    </span>
  );
};

// Pinned into the padding eventPropGetter reserves, so a truncated title can't hide it.
const MonthEvent = ({ event }: { event: CalendarEvent }) => (
  <>
    <HintIcon event={event} className="absolute left-1.5 top-1/2 -translate-y-1/2" />
    {event.title}
  </>
);

// Short sessions wrap their content out of view, so the icon is pinned into padding eventPropGetter reserves.
const TimeEvent = ({ event }: { event: CalendarEvent }) => (
  <>
    <HintIcon event={event} className="absolute left-1.5 top-[4px]" />
    {event.title}
  </>
);

const CALENDAR_COMPONENTS = {
  month: { event: MonthEvent },
  week: { event: TimeEvent },
  day: { event: TimeEvent },
};

const DRAGGABLE_STATUSES = ['today', 'upcoming', 'accessed'];

// Movable until its planned time, matching the backend, which refuses to move a session after that.
const isEventDraggable = (event: CalendarEvent) =>
  DRAGGABLE_STATUSES.includes(event.resource?.status || '') && event.start > new Date();

interface Props {
  patientData: PatientPlan;
  titleMap?: TitleMap;
  onSelectIntervention?: (it: Intervention) => void;
  onSelectFeedback?: (it: Intervention, datetime?: string) => void;
  onRescheduleEvent?: (
    interventionId: string,
    oldDatetime: string,
    newStart: Date
  ) => Promise<boolean> | void;
}

const InterventionCalendar: React.FC<Props> = ({
  patientData,
  titleMap = {},
  onSelectIntervention,
  onSelectFeedback,
  onRescheduleEvent,
}) => {
  const { t, i18n } = useTranslation();
  const dateFnsLocale = getDateFnsLocale(i18n.language);
  const [view, setView] = useState<View>(Views.AGENDA);
  const [date, setDate] = useState<Date>(new Date());
  // Optimistic override for dropped event
  const [pendingMove, setPendingMove] = useState<{ id: string; start: Date; end: Date } | null>(
    null
  );
  // Suppresses the spurious click that fires right after a drag-drop opening the modal
  const lastDropAtRef = useRef(0);

  const events: CalendarEvent[] = useMemo(() => {
    const planItems = Array.isArray(patientData?.interventions) ? patientData.interventions : [];
    const out: CalendarEvent[] = [];

    for (const it of planItems as any[]) {
      const dates: DateEntry[] = Array.isArray(it?.dates) ? it.dates : [];
      const durationMinRaw = Number(it?.duration);
      const durationMin =
        Number.isFinite(durationMinRaw) && durationMinRaw > 0 ? durationMinRaw : 30;

      const displayTitle = titleMap[it._id]?.title || it.title;

      // normalize dates
      for (const d of dates) {
        const start = safeDate(d.datetime);
        if (!start) continue;
        const planned = getPlannedDateIfOtherDay(d);
        const movedFrom = getMovedFromDate(d);

        out.push({
          id: `${it._id}__${d.datetime}`,
          title: displayTitle,
          start,
          end: addMinutes(start, durationMin),
          resource: {
            interventionId: it._id,
            intervention: it,
            dateEntry: d,
            status: d.status,
            plannedLabel: planned
              ? t('planned {{date}}', {
                  date: format(planned, 'EEE, dd.MM.yyyy', { locale: dateFnsLocale }),
                })
              : undefined,
            movedLabel: movedFrom
              ? t('moved by patient from {{date}}', {
                  date: format(movedFrom, 'EEE, dd.MM.yyyy', { locale: dateFnsLocale }),
                })
              : undefined,
          },
        });
      }
    }

    return out;
  }, [patientData, titleMap, t, dateFnsLocale]);

  const displayEvents = useMemo(() => {
    if (!pendingMove) return events;
    return events.map((ev) =>
      ev.id === pendingMove.id ? { ...ev, start: pendingMove.start, end: pendingMove.end } : ev
    );
  }, [events, pendingMove]);

  // Colors mirror the status legend
  const eventPropGetter = (event: CalendarEvent) => {
    const status = event.resource?.status;
    // The pinned icon needs a positioned event; the time grid's own absolute rule outranks `relative`.
    const iconRoom = hasHint(event) && view !== Views.AGENDA ? '!pl-6 relative' : '';
    const base = `!rounded-lg ${iconRoom} ${isEventDraggable(event) ? 'rbc-event--draggable cursor-grab active:cursor-grabbing' : ''}`;
    if (status === 'completed') return { className: `${base} !bg-ok/10 !text-ok` };
    if (status === 'accessed') return { className: `${base} !bg-blue-500/10 !text-blue-500` };
    if (status === 'missed') return { className: `${base} !bg-pink/20 !text-pink` };
    if (status === 'today') return { className: `${base} !bg-yellow/15 !text-yellow` };
    if (status === 'upcoming') return { className: `${base} !bg-chartMuted/50 !text-zinc-500` };
    return { className: base };
  };

  // RBC today's cell/column highlight color
  const dayPropGetter = (day: Date) => {
    const isToday = day.toDateString() === new Date().toDateString();
    return isToday ? { className: '!bg-yellow/10' } : {};
  };

  const sortedEvents = useMemo(() => {
    // Match the built-in agenda: 30-day window starting from `date`
    const start = new Date(date);
    start.setHours(0, 0, 0, 0);
    const end = new Date(start);
    end.setDate(end.getDate() + 30);
    return [...displayEvents]
      .filter((ev) => ev.start >= start && ev.start < end)
      .sort((a, b) => a.start.getTime() - b.start.getTime());
  }, [displayEvents, date]);

  return (
    <div
      className={`rehaCalendar__body${view === Views.AGENDA ? ' rehaCalendar__body--agenda' : ''}`}
    >
      <DnDCalendar
        localizer={localizer}
        events={displayEvents}
        startAccessor="start"
        endAccessor="end"
        view={view}
        onView={(v) => setView(v)}
        date={date}
        onNavigate={(d) => setDate(d)}
        views={[Views.MONTH, Views.WEEK, Views.DAY, Views.AGENDA]}
        popup
        eventPropGetter={eventPropGetter}
        components={CALENDAR_COMPONENTS}
        dayPropGetter={dayPropGetter}
        onSelectEvent={(ev) => {
          if (Date.now() - lastDropAtRef.current < 300) return;
          if (onSelectIntervention) onSelectIntervention(ev.resource.intervention);
        }}
        draggableAccessor={isEventDraggable}
        resizable={false}
        resizableAccessor={() => false}
        onEventDrop={async ({ event, start }: { event: CalendarEvent; start: Date; end: Date }) => {
          if (!isEventDraggable(event) || !onRescheduleEvent) return;

          lastDropAtRef.current = Date.now();
          const durationMs = event.end.getTime() - event.start.getTime();
          setPendingMove({ id: event.id, start, end: new Date(start.getTime() + durationMs) });

          try {
            const ok = await onRescheduleEvent(
              event.resource.interventionId,
              event.resource.dateEntry.datetime,
              start
            );
            if (ok === false) return;
          } catch (err) {
            console.error('Failed to reschedule intervention:', err);
          } finally {
            setPendingMove(null);
          }
        }}
      />

      {view === Views.AGENDA && (
        <div className="overflow-y-auto max-h-full">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('Date')}</TableHead>
                <TableHead>{t('Time')}</TableHead>
                <TableHead>{t('Event')}</TableHead>
                <TableHead>{t('Rating')}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sortedEvents.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-center text-zinc-500">
                    {t('No entries found.')}
                  </TableCell>
                </TableRow>
              )}
              {sortedEvents.map((ev) => {
                const rating = getRatingFromDateEntry(ev.resource.dateEntry);
                const planned = ev.resource.plannedLabel;
                const moved = ev.resource.movedLabel;
                const status = ev.resource.status || '';
                const rowBg =
                  status === 'completed'
                    ? 'bg-ok/5 text-ok'
                    : status === 'accessed'
                      ? 'bg-blue-500/5 text-blue-500'
                      : status === 'missed'
                        ? 'bg-pink/5 text-pink'
                        : status === 'today'
                          ? 'bg-yellow/5 text-yellow'
                          : '';
                return (
                  <TableRow
                    key={ev.id}
                    role="button"
                    tabIndex={0}
                    className={`cursor-pointer ${rowBg}`}
                    onClick={() => onSelectIntervention?.(ev.resource.intervention)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelectIntervention?.(ev.resource.intervention);
                      }
                    }}
                  >
                    <TableCell>
                      {(() => {
                        const s = format(ev.start, 'EEE, dd.MM.yyyy', { locale: dateFnsLocale });
                        return s.charAt(0).toUpperCase() + s.slice(1);
                      })()}
                      {moved && (
                        <div className="flex items-start gap-1 text-xs opacity-70">
                          <FaExchangeAlt className="mt-0.5 shrink-0" aria-hidden="true" />
                          {moved}
                        </div>
                      )}
                      {planned && (
                        <div className="flex items-start gap-1 text-xs opacity-70">
                          <FaRegClock className="mt-0.5 shrink-0" aria-hidden="true" />
                          {planned}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="whitespace-nowrap tabular-nums">
                      {format(ev.start, 'HH:mm')} – {format(ev.end, 'HH:mm')}
                    </TableCell>
                    <TableCell>{ev.title}</TableCell>
                    <TableCell
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectFeedback?.(
                          ev.resource.intervention,
                          ev.resource.dateEntry.datetime
                        );
                      }}
                    >
                      {rating !== null ? (
                        <StarRating value={rating} />
                      ) : (ev.resource.dateEntry.feedback?.length ?? 0) > 0 ? (
                        <span
                          className="inline-block w-2 h-2 rounded-full bg-zinc-400"
                          title={t('Open feedback')}
                        />
                      ) : (
                        <span className="text-chartMuted">—</span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
};

export default InterventionCalendar;
