import type { InterventionDate } from '@/types';
import { bookingLimit, guessScheduleFromDates } from '@/utils/scheduleGuess';

// Local times, so the tests read the same in every timezone. January 2027 starts on a Friday.
const local = (day: number, h = 8, m = 0, month = 0) => new Date(2027, month, day, h, m);
const session = (day: number, h = 8, m = 0, month = 0): InterventionDate => ({
  datetime: local(day, h, m, month).toISOString(),
});

const guess = (dates: InterventionDate[], effectiveFrom: Date, planEnd: Date | null = null) =>
  guessScheduleFromDates(dates, { effectiveFrom, planEnd });

// Mon/Wed from Monday 4 Jan to Wednesday 20 Jan
const monWed = () => [4, 6, 11, 13, 18, 20].map((d) => session(d));

describe('guessScheduleFromDates', () => {
  it('guesses a weekly series with its weekdays and time', () => {
    expect(guess(monWed(), local(6))).toEqual({
      unit: 'week',
      interval: 1,
      selectedDays: ['Mon', 'Wed'],
      startTime: '08:00',
    });
  });

  it('guesses every two weeks, grouped from the effective date', () => {
    const dates = [5, 7, 19, 21]
      .map((d) => session(d))
      .concat([session(2, 8, 0, 1), session(4, 8, 0, 1)]);
    expect(guess(dates, local(5))).toMatchObject({
      unit: 'week',
      interval: 2,
      selectedDays: ['Tue', 'Thu'],
    });
  });

  it('guesses a single weekday every week', () => {
    const dates = [5, 12, 19, 26].map((d) => session(d));
    expect(guess(dates, local(5))).toMatchObject({
      unit: 'week',
      interval: 1,
      selectedDays: ['Tue'],
    });
  });

  it('guesses a daily series every k days', () => {
    const dates = [5, 7, 9, 11, 13].map((d) => session(d));
    expect(guess(dates, local(5))).toMatchObject({ unit: 'day', interval: 2 });
  });

  it('leaves the repeat settings out when the therapist moved a session', () => {
    const dates = [4, 6, 11, 14, 18, 20].map((d) => session(d));
    expect(guess(dates, local(6))).toEqual({ startTime: '08:00' });
  });

  it('reads a session the patient moved on its planned day and leaves it out of the time', () => {
    const dates = monWed();
    dates[3] = { ...session(14, 18), moved_from: '2027-01-13' };
    expect(guess(dates, local(6))).toEqual({
      unit: 'week',
      interval: 1,
      selectedDays: ['Mon', 'Wed'],
      startTime: '08:00',
    });
  });

  it('guesses no daily pattern when the effective date is off its cycle', () => {
    const dates = [4, 6, 8, 10, 12].map((d) => session(d));
    dates[0] = { ...session(5), moved_from: '2027-01-04' };
    expect(guess(dates, local(5))).toEqual({ startTime: '08:00' });
  });

  it('guesses no weekly pattern when the effective date is off its cycle', () => {
    // Every 2 weeks on Monday; the patient moved Monday 4 Jan to Thursday 7 Jan.
    const dates = [4, 18]
      .map((d) => session(d))
      .concat([session(1, 8, 0, 1), session(15, 8, 0, 1)]);
    dates[0] = { ...session(7), moved_from: '2027-01-04' };
    expect(guess(dates, local(7))).toEqual({ startTime: '08:00' });
  });

  it('reads the whole series when there is no effective date', () => {
    expect(guessScheduleFromDates(monWed())).toEqual({
      unit: 'week',
      interval: 1,
      selectedDays: ['Mon', 'Wed'],
      startTime: '08:00',
    });
  });

  it('reads the whole series from its planned start when the patient moved the first session', () => {
    const dates = monWed();
    dates[0] = { ...session(5), moved_from: '2027-01-04' };
    expect(guessScheduleFromDates(dates)).toMatchObject({
      unit: 'week',
      selectedDays: ['Mon', 'Wed'],
    });
  });

  it('starts the whole series at its planned start when the patient moved the first session earlier', () => {
    const dates = [4, 6, 8, 10, 12].map((d) => session(d));
    dates[0] = { ...session(3), moved_from: '2027-01-04' };
    expect(guessScheduleFromDates(dates)).toMatchObject({ unit: 'day', interval: 2 });
  });

  it('guesses nothing without dates', () => {
    expect(guessScheduleFromDates([])).toEqual({});
  });

  it('reads completed sessions at their planned time, not their submission', () => {
    // Only two sessions left, so the guess reaches back to Monday's, submitted a day late.
    const completed: InterventionDate = {
      datetime: local(5, 21, 10).toISOString(),
      planned_datetime: local(4).toISOString(),
      status: 'completed',
    };
    expect(guess([completed, session(6), session(11)], local(6))).toEqual({
      unit: 'week',
      interval: 1,
      selectedDays: ['Mon', 'Wed'],
      startTime: '08:00',
    });
  });

  it('starts at the effective date, so sessions completed early on an older schedule are left out', () => {
    // Weekly until 10 Jan and done ahead of time; daily from the 11th on.
    const early = [28, 35, 41].map((d) => ({
      datetime: new Date(2026, 11, 9, 22).toISOString(),
      planned_datetime: new Date(2026, 11, d, 8).toISOString(),
      status: 'completed' as const,
    }));
    const daily = [11, 12, 13, 14, 15, 16, 17, 18].map((d) => session(d));
    expect(guess([...early, ...daily], local(11))).toEqual({
      unit: 'day',
      interval: 1,
      startTime: '08:00',
    });
  });

  it('leaves out the time when the sessions are at different times', () => {
    const dates = monWed();
    dates[2] = session(11, 17);
    const result = guess(dates, local(6));
    expect(result.startTime).toBeUndefined();
    expect(result.unit).toBe('week');
  });

  it('guesses nothing about the pattern from too few sessions', () => {
    expect(guess([session(6), session(8)], local(6))).toEqual({ startTime: '08:00' });
  });

  it('guesses no pattern when two sessions fall on the same day', () => {
    const dates = [...monWed(), session(13, 17)];
    expect(guess(dates, local(6)).unit).toBeUndefined();
  });

  it('ignores dates it cannot read', () => {
    expect(guess([...monWed(), { datetime: 'not a date' }], local(6)).unit).toBe('week');
  });

  it('sets the end to the last session when the series stops well before the plan end', () => {
    const result = guess(monWed(), local(6), local(31, 0, 0, 2));
    expect(result.end).toEqual({ type: 'date', date: local(20, 0).toISOString() });
  });

  it('sets the end when the pattern would add a session on the plan end day', () => {
    // Mon/Wed ends on Wednesday 20 Jan; Monday 25 Jan is the plan end.
    expect(guess(monWed(), local(6), local(25)).end).toEqual({
      type: 'date',
      date: local(20, 0).toISOString(),
    });
  });

  it('sets no end when the next session the pattern would add is after the plan end', () => {
    expect(guess(monWed(), local(6), local(24)).end).toBeUndefined();
  });

  it('finds the next session of an every-2-weeks pattern in its next active week', () => {
    // Every 2 weeks on Tuesday 5 and 19 Jan; the next would be Tuesday 2 Feb.
    const dates = [5, 19].map((d) => session(d)).concat(session(2, 8, 0, 1));
    expect(guess(dates, local(5), local(15, 0, 0, 1)).end).toBeUndefined();
    expect(guess(dates, local(5), local(16, 0, 0, 1)).end).toEqual({
      type: 'date',
      date: local(2, 0, 0, 1).toISOString(),
    });
  });

  it('sets no end before the effective date', () => {
    // Planned 4-20 Jan; the only session left was moved by the patient from the 20th to the 25th.
    const dates = monWed();
    dates[5] = { ...session(25), moved_from: '2027-01-20' };
    const result = guess(dates, local(25), local(31, 0, 0, 2));
    expect(result.unit).toBe('week');
    expect(result.end).toBeUndefined();
  });

  it('sets no end when the pattern is unknown', () => {
    const dates = [4, 6, 11, 14, 18, 20].map((d) => session(d));
    expect(guess(dates, local(6), local(31, 0, 0, 2)).end).toBeUndefined();
  });
});

describe('bookingLimit', () => {
  const now = new Date(2027, 0, 5, 10);

  it('reads an end date without a time zone as UTC', () => {
    expect(bookingLimit('2027-06-09T23:30:00', now)).toEqual(
      new Date(Date.UTC(2027, 5, 9, 23, 30))
    );
  });

  it('keeps a time zone the end date has', () => {
    expect(bookingLimit('2027-06-09T23:30:00+02:00', now)).toEqual(
      new Date(Date.UTC(2027, 5, 9, 21, 30))
    );
  });

  it('keeps the plan end through its last day', () => {
    const end = new Date(2027, 0, 5, 1).toISOString();
    expect(bookingLimit(end, now)).toEqual(new Date(end));
  });

  it('books 183 days ahead once the plan has ended', () => {
    expect(bookingLimit('2026-12-01T10:00:00', now)).toEqual(new Date(2027, 0, 5 + 183));
  });

  it('returns null for a missing or unreadable end date', () => {
    expect(bookingLimit(undefined, now)).toBeNull();
    expect(bookingLimit('', now)).toBeNull();
    expect(bookingLimit('not a date', now)).toBeNull();
  });
});
