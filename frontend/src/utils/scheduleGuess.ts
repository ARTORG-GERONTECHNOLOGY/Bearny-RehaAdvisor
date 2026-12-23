// src/utils/scheduleGuess.ts
// Guesses a patient-plan series' repeat settings from its session dates, for prefilling the repeat form.

import type { InterventionDate } from '@/types';

export type GuessedSchedule = {
  unit?: 'day' | 'week';
  interval?: number;
  selectedDays?: string[];
  startTime?: string;
  end?: { type: 'date'; date: string };
};

type Session = { at: number; storedDay: number; day: number; time: string | null };

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const MIN_SESSIONS = 3;
const MIN_SPAN_DAYS = 7;
const DAY_MS = 86400000;

// Days since 1970-01-01 of the local calendar day, so day arithmetic ignores DST shifts.
const dayNumber = (d: Date) =>
  Math.round(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / DAY_MS);

// 1970-01-01 was a Thursday, index 3 in WEEKDAYS.
const weekdayIndex = (day: number) => (((day + 3) % 7) + 7) % 7;

const localMidnight = (day: number) => {
  const u = new Date(day * DAY_MS);
  return new Date(u.getUTCFullYear(), u.getUTCMonth(), u.getUTCDate());
};

const parseYMD = (s?: string): number | null => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s ?? '');
  return m ? Math.round(Date.UTC(+m[1], +m[2] - 1, +m[3]) / DAY_MS) : null;
};

const hhmm = (d: Date) =>
  `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;

const toSession = (entry: InterventionDate): Session | null => {
  // A completed session's datetime is its submission; planned_datetime is its slot.
  const stored = new Date(entry.planned_datetime ?? entry.datetime);
  if (Number.isNaN(stored.getTime())) return null;
  const movedFrom = parseYMD(entry.moved_from);
  return {
    at: stored.getTime(),
    storedDay: dayNumber(stored),
    day: movedFrom ?? dayNumber(stored),
    // moved_from has no time, so a session the patient moved says nothing about it.
    time: movedFrom === null ? hhmm(stored) : null,
  };
};

const span = (sessions: Session[]) =>
  sessions.length
    ? Math.max(...sessions.map((s) => s.day)) - Math.min(...sessions.map((s) => s.day))
    : 0;

/** The sessions Modify replaces, topped up with the latest earlier ones until there are enough to read a pattern. */
const pickSample = (sessions: Session[], fromDay: number): Session[] => {
  const sorted = [...sessions].sort((a, b) => a.at - b.at);
  const sample = sorted.filter((s) => s.storedDay >= fromDay);
  const earlier = sorted.filter((s) => s.storedDay < fromDay);
  while ((sample.length < MIN_SESSIONS || span(sample) < MIN_SPAN_DAYS) && earlier.length) {
    sample.unshift(earlier.pop()!);
  }
  return sample.sort((a, b) => a.day - b.day);
};

const mod = (n: number, m: number) => ((n % m) + m) % m;

// The backend restarts the cycle at the effective date, so a series off that cycle can't be kept.
const guessDaily = (days: number[], anchor: number): { interval: number } | null => {
  const gaps = days.slice(1).map((d, i) => d - days[i]);
  const k = gaps[0];
  // Equal gaps that are whole weeks are a weekly series.
  if (!gaps.every((g) => g === k) || k % 7 === 0) return null;
  return mod(days[0] - anchor, k) === 0 ? { interval: k } : null;
};

// Grouped in 7-day blocks from the effective date, as the backend generates weekly series.
const guessWeekly = (
  days: number[],
  anchor: number
): { interval: number; offsets: number[] } | null => {
  const blocks = new Map<number, number[]>();
  days.forEach((d) => {
    const idx = Math.floor((d - anchor) / 7);
    blocks.set(idx, [...(blocks.get(idx) ?? []), d - anchor - idx * 7]);
  });
  const idxs = [...blocks.keys()].sort((a, b) => a - b);
  if (idxs.length < 2) return null;

  const interval = idxs[1] - idxs[0];
  if (idxs.some((idx, i) => i > 0 && idx - idxs[i - 1] !== interval)) return null;
  if (mod(idxs[0], interval) !== 0) return null;

  const offsets = [...new Set(days.map((d) => d - anchor - Math.floor((d - anchor) / 7) * 7))].sort(
    (a, b) => a - b
  );
  // The first and last block may be cut off by where the sample starts and the series ends.
  const fits = idxs.every((idx, i) => {
    const got = blocks.get(idx)!;
    const lo = i === 0 ? Math.min(...got) : 0;
    const hi = i === idxs.length - 1 ? Math.max(...got) : 6;
    const expected = offsets.filter((o) => o >= lo && o <= hi);
    return expected.length === got.length && expected.every((o, j) => o === got[j]);
  });
  return fits ? { interval, offsets } : null;
};

// Matches the backend's EXPIRED_PLAN_BOOKING_WINDOW.
const EXPIRED_PLAN_BOOKING_DAYS = 183;

/**
 * The last day the backend books sessions on, as its _booking_limit does: the plan end's local day,
 * or 183 days ahead once that day has passed. `endDate` comes without a time zone and means UTC.
 */
export const bookingLimit = (endDate: unknown, now: Date = new Date()): Date | null => {
  if (typeof endDate !== 'string' || !endDate) return null;
  const end = new Date(/(Z|[+-]\d\d:?\d\d)$/i.test(endDate) ? endDate : `${endDate}Z`);
  if (Number.isNaN(end.getTime())) return null;
  if (dayNumber(end) >= dayNumber(now)) return end;
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() + EXPIRED_PLAN_BOOKING_DAYS);
};

/**
 * Guesses what it can; anything that doesn't fit cleanly stays out of the result.
 * `effectiveFrom` must be the date the modify form will regenerate from. Without it the whole
 * series is read, for scheduling it again from a new start.
 */
export const guessScheduleFromDates = (
  dates: InterventionDate[],
  opts: { effectiveFrom?: Date; planEnd?: Date | null } = {}
): GuessedSchedule => {
  const sessions = dates.map(toSession).filter((s): s is Session => s !== null);
  if (!sessions.length) return {};
  const anchor = opts.effectiveFrom
    ? dayNumber(opts.effectiveFrom)
    : Math.min(...sessions.map((s) => s.day));
  const sample = opts.effectiveFrom
    ? pickSample(sessions, anchor)
    : [...sessions].sort((a, b) => a.day - b.day);
  const guess: GuessedSchedule = {};

  const times = sample.map((s) => s.time).filter((t): t is string => t !== null);
  if (times.length && times.every((t) => t === times[0])) guess.startTime = times[0];

  const days = sample.map((s) => s.day);
  const enough = days.length >= MIN_SESSIONS && span(sample) >= MIN_SPAN_DAYS;
  if (!enough || new Set(days).size !== days.length) return guess;

  // The day of the first session the pattern would add after `from`.
  let nextAfter: (from: number) => number;
  const daily = guessDaily(days, anchor);
  if (daily) {
    Object.assign(guess, { unit: 'day', interval: daily.interval });
    nextAfter = (from) => from + daily.interval;
  } else {
    const weekly = guessWeekly(days, anchor);
    if (!weekly) return guess;
    const selectedDays = weekly.offsets
      .map((o) => weekdayIndex(anchor + o))
      .sort((a, b) => a - b)
      .map((i) => WEEKDAYS[i]);
    Object.assign(guess, { unit: 'week', interval: weekly.interval, selectedDays });
    nextAfter = (from) => {
      let d = from + 1;
      while (
        mod(Math.floor((d - anchor) / 7), weekly.interval) !== 0 ||
        !weekly.offsets.includes(mod(d - anchor, 7))
      ) {
        d += 1;
      }
      return d;
    };
  }

  if (opts.planEnd && !Number.isNaN(opts.planEnd.getTime())) {
    const last = Math.max(...sessions.map((s) => s.day));
    // An end before the effective date would leave Modify nothing to schedule.
    // Without an end, saving would add every session the pattern fits in before the plan end.
    if (last >= anchor && nextAfter(last) <= dayNumber(opts.planEnd)) {
      guess.end = { type: 'date', date: localMidnight(last).toISOString() };
    }
  }
  return guess;
};
