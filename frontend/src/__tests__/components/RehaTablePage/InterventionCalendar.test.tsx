import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import { format } from 'date-fns';
import InterventionCalendar from '@/components/RehaTablePage/InterventionCalendar';
import { getDateFnsLocale } from '@/utils/dateLocale';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));

// react-big-calendar is not configured for Jest; replace with a stub that still
// invokes the props InterventionCalendar passes in (eventPropGetter, dayPropGetter,
// onSelectEvent, onEventDrop, draggableAccessor, onNavigate, onView), exposing
// enough via buttons/data attributes to exercise and assert on that wiring.
jest.mock('react-big-calendar', () => {
  const React = jest.requireActual('react');
  const Views = { MONTH: 'month', WEEK: 'week', DAY: 'day', AGENDA: 'agenda' };
  const Calendar = (props: any) => {
    const firstEvent = props.events?.[0];
    const eventProps = firstEvent ? props.eventPropGetter?.(firstEvent) : undefined;
    const dayProps = props.dayPropGetter?.(new Date());
    // January 2027 ends on a Sunday, March 2027 starts on a Monday.
    const fmt = (d: Date) => `${d.getMonth() + 1}/${d.getDate()}`;
    const grid = (month: Date) => ({
      days: (props.localizer?.visibleDays?.(month, props.localizer) ?? []).map(fmt).join(','),
      end: fmt(props.localizer?.lastVisibleDay?.(month, props.localizer) ?? new Date(NaN)),
    });
    const jan = grid(new Date(2027, 0, 15));
    const mar = grid(new Date(2027, 2, 15));
    return (
      <div data-testid="mock-calendar">
        <div data-testid="jan-grid-days">{jan.days}</div>
        <div data-testid="jan-grid-end">{jan.end}</div>
        <div data-testid="mar-grid-days">{mar.days}</div>
        <div data-testid="mar-grid-end">{mar.end}</div>
        <div data-testid="event-count">{props.events?.length ?? 0}</div>
        <div data-testid="event-classname">{eventProps?.className}</div>
        <div data-testid="day-classname">{dayProps?.className ?? ''}</div>
        <div data-testid="draggable">
          {firstEvent ? String(props.draggableAccessor?.(firstEvent)) : ''}
        </div>
        <div data-testid="resizable">{String(props.resizable)}</div>
        <div data-testid="week-event">
          {props.view === 'week' && firstEvent && props.components?.week?.event
            ? React.createElement(props.components.week.event, { event: firstEvent })
            : null}
        </div>
        <div data-testid="resizable-accessor">{String(props.resizableAccessor?.())}</div>

        {firstEvent && (
          <button onClick={() => props.onSelectEvent?.(firstEvent)}>select event</button>
        )}
        {firstEvent && (
          <button
            onClick={() =>
              props.onEventDrop?.({
                event: firstEvent,
                start: new Date(firstEvent.start.getTime() + 60 * 60_000),
                end: new Date(firstEvent.end.getTime() + 60 * 60_000),
              })
            }
          >
            drop event
          </button>
        )}
        <button onClick={() => props.onNavigate?.(new Date('2030-06-15T00:00:00'))}>
          navigate
        </button>
        <button onClick={() => props.onView?.('month')}>switch to month</button>
        <button onClick={() => props.onView?.('week')}>switch to week</button>
      </div>
    );
  };
  const dateFnsLocalizer = () => ({});
  return { Calendar, dateFnsLocalizer, Views };
});

jest.mock('react-big-calendar/lib/addons/dragAndDrop', () => (Calendar: any) => Calendar);

jest.mock('react-big-calendar/lib/css/react-big-calendar.css', () => {});
jest.mock('react-big-calendar/lib/addons/dragAndDrop/styles.css', () => {});

const starAnswer = (key: number) => ({
  key: String(key),
  translations: [{ language: 'en', text: `${'★'.repeat(key)}${'☆'.repeat(5 - key)} (${key}/5)` }],
});

const openAnswer = () => ({
  key: 'good',
  translations: [{ language: 'en', text: 'Good' }],
});

const TODAY = new Date();
TODAY.setHours(10, 0, 0, 0);
// Sessions can only be dragged while their time is ahead, so drag tests use one in an hour.
const SOON = new Date(Date.now() + 3600_000);

const makeIntervention = (
  datetime: Date,
  withRating: number | null = null,
  overrides: Record<string, any> = {}
) => ({
  _id: 'itv-1',
  title: 'Balance Training',
  duration: 30,
  dates: [
    {
      datetime: datetime.toISOString(),
      status: 'completed',
      feedback: withRating !== null ? [{ answer: [starAnswer(withRating)] }] : [],
      ...overrides,
    },
  ],
});

const makePatientData = (
  datetime: Date,
  withRating: number | null = null,
  overrides: Record<string, any> = {}
) => ({
  interventions: [makeIntervention(datetime, withRating, overrides)],
});

describe('InterventionCalendar agenda table', () => {
  it('renders the event row in the agenda table', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByText('Balance Training')).toBeInTheDocument();
  });

  it('shows "—" in the rating cell when there is no star feedback', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, null) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByText('—')).toBeInTheDocument();
  });

  it('shows a dot indicator (not "—") when open/text feedback is present without a star rating', () => {
    const { container } = render(
      <InterventionCalendar
        patientData={
          makePatientData(TODAY, null, { feedback: [{ answer: [openAnswer()] }] }) as any
        }
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.queryByText('—')).not.toBeInTheDocument();
    expect(container.querySelector('.rounded-full.bg-zinc-400')).toBeInTheDocument();
  });

  it('renders SVG stars when star feedback is present', () => {
    const { container } = render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, 4) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    // StarRating renders `max` (5) SVG stars
    expect(container.querySelectorAll('svg').length).toBeGreaterThanOrEqual(5);
  });

  it('calls onSelectFeedback with the intervention and datetime when the rating cell is clicked', () => {
    const onSelectFeedback = jest.fn();
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, 3) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={onSelectFeedback}
      />
    );

    // The rating cell contains the star rating aria-label
    const ratingCell = screen.getByLabelText('3/5').closest('td')!;
    fireEvent.click(ratingCell);

    expect(onSelectFeedback).toHaveBeenCalledTimes(1);
    const [intervention, datetime] = onSelectFeedback.mock.calls[0];
    expect(intervention._id).toBe('itv-1');
    expect(datetime).toBe(TODAY.toISOString());
  });

  it('does not call onSelectFeedback when the row (not rating cell) is clicked', () => {
    const onSelectFeedback = jest.fn();
    const onSelectIntervention = jest.fn();
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, 3) as any}
        onSelectIntervention={onSelectIntervention}
        onSelectFeedback={onSelectFeedback}
      />
    );

    fireEvent.click(screen.getByText('Balance Training'));

    expect(onSelectIntervention).toHaveBeenCalledTimes(1);
    expect(onSelectFeedback).not.toHaveBeenCalled();
  });

  it('shows the empty state message when no events fall in the 30-day window', () => {
    const past = new Date('2020-01-01T10:00:00');
    render(
      <InterventionCalendar
        patientData={makePatientData(past) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByText('No entries found.')).toBeInTheDocument();
  });

  it('selects the intervention via Enter/Space on the row', () => {
    const onSelectIntervention = jest.fn();
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={onSelectIntervention}
        onSelectFeedback={jest.fn()}
      />
    );
    const row = screen.getByText('Balance Training').closest('[role="button"]')!;
    fireEvent.keyDown(row, { key: 'Enter' });
    expect(onSelectIntervention).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(row, { key: ' ' });
    expect(onSelectIntervention).toHaveBeenCalledTimes(2);
  });

  it('ignores unrelated keys on the row', () => {
    const onSelectIntervention = jest.fn();
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={onSelectIntervention}
        onSelectFeedback={jest.fn()}
      />
    );
    const row = screen.getByText('Balance Training').closest('[role="button"]')!;
    fireEvent.keyDown(row, { key: 'Tab' });
    expect(onSelectIntervention).not.toHaveBeenCalled();
  });

  it('ignores an intervention whose dates entry has an unparsable datetime', () => {
    render(
      <InterventionCalendar
        patientData={
          {
            interventions: [
              { _id: 'itv-2', title: 'Bad Date', dates: [{ datetime: 'not-a-date' }] },
            ],
          } as any
        }
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.queryByText('Bad Date')).not.toBeInTheDocument();
    expect(screen.getByText('No entries found.')).toBeInTheDocument();
  });

  it('falls back gracefully when patientData.interventions is missing', () => {
    render(
      <InterventionCalendar
        patientData={{} as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByText('No entries found.')).toBeInTheDocument();
  });

  it('uses the translated title from titleMap when available', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        titleMap={{ 'itv-1': { title: 'Gleichgewichtstraining', lang: 'de' } }}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByText('Gleichgewichtstraining')).toBeInTheDocument();
  });
});

describe('InterventionCalendar planned time of a completed session', () => {
  const TWO_DAYS_AGO = new Date(TODAY.getTime() - 2 * 86_400_000);
  const plannedText = `planned ${format(TWO_DAYS_AGO, 'EEE, dd.MM.yyyy', { locale: getDateFnsLocale('en') })}`;

  it('shows the planned day under the date when it was done on another day', () => {
    render(
      <InterventionCalendar
        patientData={
          makePatientData(TODAY, null, { planned_datetime: TWO_DAYS_AGO.toISOString() }) as any
        }
      />
    );
    expect(screen.getByText(plannedText, { selector: 'div' })).toBeInTheDocument();

    expect(screen.getByTestId('event-classname').textContent).not.toContain('!pl-6');

    fireEvent.click(screen.getByText('switch to week'));
    expect(screen.getByTestId('week-event')).toHaveTextContent('Balance Training');
    expect(screen.getByLabelText(plannedText)).toHaveAttribute('title', plannedText);
    // Also positioned here: a session past midnight lands in the all-day row, which isn't.
    expect(screen.getByTestId('event-classname').textContent).toContain('!pl-6 relative');

    fireEvent.click(screen.getByText('switch to month'));
    expect(screen.getByTestId('event-classname').textContent).toContain('!pl-6 relative');
  });

  it('shows no planned day when it was done on the planned day', () => {
    const earlierToday = new Date(TODAY);
    earlierToday.setHours(8);
    render(
      <InterventionCalendar
        patientData={
          makePatientData(TODAY, null, { planned_datetime: earlierToday.toISOString() }) as any
        }
      />
    );
    expect(screen.queryByText(/^planned /)).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('switch to week'));
    expect(screen.getByTestId('week-event')).toHaveTextContent('Balance Training');
    expect(screen.queryByLabelText(/^planned /)).not.toBeInTheDocument();
  });
});

describe('InterventionCalendar session moved by the patient', () => {
  const dayText = (d: Date) => format(d, 'EEE, dd.MM.yyyy', { locale: getDateFnsLocale('en') });

  it('shows the day it was moved from, and both hints on one icon with the planned day', () => {
    const movedFrom = new Date(2026, 11, 7);
    const twoDaysAgo = new Date(TODAY.getTime() - 2 * 86_400_000);
    const movedText = `moved by patient from ${dayText(movedFrom)}`;
    const plannedText = `planned ${dayText(twoDaysAgo)}`;
    render(
      <InterventionCalendar
        patientData={
          makePatientData(TODAY, null, {
            moved_from: '2026-12-07',
            planned_datetime: twoDaysAgo.toISOString(),
          }) as any
        }
      />
    );
    expect(screen.getByText(movedText, { selector: 'div' })).toBeInTheDocument();
    expect(screen.getByText(plannedText, { selector: 'div' })).toBeInTheDocument();

    fireEvent.click(screen.getByText('switch to week'));
    expect(screen.getAllByRole('img', { name: `${movedText} · ${plannedText}` })).toHaveLength(1);
    expect(screen.getByTestId('event-classname').textContent).toContain('!pl-6 relative');
  });

  it('shows no moved hint for a session that was not moved', () => {
    render(<InterventionCalendar patientData={makePatientData(TODAY, null) as any} />);
    expect(screen.queryByText(/^moved by patient/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('switch to week'));
    expect(screen.queryByLabelText(/moved by patient/)).not.toBeInTheDocument();
    expect(screen.getByTestId('event-classname').textContent).not.toContain('!pl-6');
  });
});

describe('InterventionCalendar big-calendar wiring', () => {
  it('colors a completed event and marks it non-draggable', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, null, { status: 'completed' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('event-classname')).toHaveTextContent('!bg-ok/10 !text-ok');
    expect(screen.getByTestId('draggable')).toHaveTextContent('false');
  });

  it('colors an accessed event, draggable until its planned time but not after', () => {
    // The backend refuses to move an occurrence whose time has passed, even earlier today.
    const inAnHour = new Date(Date.now() + 3600_000);
    const anHourAgo = new Date(Date.now() - 3600_000);
    const { rerender } = render(
      <InterventionCalendar
        patientData={makePatientData(inAnHour, null, { status: 'accessed' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('event-classname')).toHaveTextContent(
      '!bg-blue-500/10 !text-blue-500'
    );
    expect(screen.getByTestId('draggable')).toHaveTextContent('true');

    rerender(
      <InterventionCalendar
        patientData={makePatientData(anHourAgo, null, { status: 'accessed' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('draggable')).toHaveTextContent('false');
  });

  it('colors a missed event', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, null, { status: 'missed' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('event-classname')).toHaveTextContent('!bg-pink/20 !text-pink');
  });

  it('colors a today event and marks it draggable', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(SOON, null, { status: 'today' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('event-classname')).toHaveTextContent('!bg-yellow/15 !text-yellow');
    expect(screen.getByTestId('draggable')).toHaveTextContent('true');
  });

  it('does not let a today session be dragged once its time has passed', () => {
    // The backend refuses to move a past occurrence, even earlier the same day.
    render(
      <InterventionCalendar
        patientData={
          makePatientData(new Date(Date.now() - 3600_000), null, { status: 'today' }) as any
        }
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('draggable')).toHaveTextContent('false');
  });

  it('colors an upcoming event and marks it draggable', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(SOON, null, { status: 'upcoming' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('event-classname')).toHaveTextContent(
      '!bg-chartMuted/50 !text-zinc-500'
    );
    expect(screen.getByTestId('draggable')).toHaveTextContent('true');
  });

  it('applies no status color for an unknown status', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, null, { status: 'weird' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('event-classname')).not.toHaveTextContent('!bg-');
  });

  it('highlights the current day via dayPropGetter', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('day-classname')).toHaveTextContent('!bg-yellow/10');
  });

  it('always shows six weeks in month view, with days of the previous and next month', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    const jan = screen.getByTestId('jan-grid-days').textContent!.split(',');
    expect(jan).toHaveLength(42);
    expect(jan[0]).toBe('12/28');
    expect(jan.slice(-7)).toEqual(['2/1', '2/2', '2/3', '2/4', '2/5', '2/6', '2/7']);
    expect(screen.getByTestId('jan-grid-end')).toHaveTextContent('2/7');

    const mar = screen.getByTestId('mar-grid-days').textContent!.split(',');
    expect(mar).toHaveLength(42);
    expect(mar[0]).toBe('2/22');
    expect(mar.at(-1)).toBe('4/4');
    expect(screen.getByTestId('mar-grid-end')).toHaveTextContent('4/4');
  });

  it('disables resizing entirely', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByTestId('resizable')).toHaveTextContent('false');
    expect(screen.getByTestId('resizable-accessor')).toHaveTextContent('false');
  });

  it('calls onSelectIntervention when an event is selected on the calendar', () => {
    const onSelectIntervention = jest.fn();
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={onSelectIntervention}
        onSelectFeedback={jest.fn()}
      />
    );
    fireEvent.click(screen.getByText('select event'));
    expect(onSelectIntervention).toHaveBeenCalledWith(expect.objectContaining({ _id: 'itv-1' }));
  });

  it('reschedules a draggable event via onRescheduleEvent and clears the pending move', async () => {
    const onRescheduleEvent = jest.fn().mockResolvedValue(true);
    render(
      <InterventionCalendar
        patientData={makePatientData(SOON, null, { status: 'today' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
        onRescheduleEvent={onRescheduleEvent}
      />
    );

    fireEvent.click(screen.getByText('drop event'));

    await screen.findByTestId('mock-calendar');
    expect(onRescheduleEvent).toHaveBeenCalledWith('itv-1', SOON.toISOString(), expect.any(Date));
  });

  it('does not reschedule a non-draggable (completed) event on drop', () => {
    const onRescheduleEvent = jest.fn();
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY, null, { status: 'completed' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
        onRescheduleEvent={onRescheduleEvent}
      />
    );

    fireEvent.click(screen.getByText('drop event'));
    expect(onRescheduleEvent).not.toHaveBeenCalled();
  });

  it('swallows an error from onRescheduleEvent without crashing', async () => {
    const consoleSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    const onRescheduleEvent = jest.fn().mockRejectedValue(new Error('network down'));
    render(
      <InterventionCalendar
        patientData={makePatientData(SOON, null, { status: 'today' }) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
        onRescheduleEvent={onRescheduleEvent}
      />
    );

    fireEvent.click(screen.getByText('drop event'));
    await screen.findByTestId('mock-calendar');

    expect(consoleSpy).toHaveBeenCalledWith(
      'Failed to reschedule intervention:',
      expect.any(Error)
    );
    consoleSpy.mockRestore();
  });

  it('navigating changes the agenda window (event moves out of view)', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByText('Balance Training')).toBeInTheDocument();

    fireEvent.click(screen.getByText('navigate'));

    expect(screen.queryByText('Balance Training')).not.toBeInTheDocument();
    expect(screen.getByText('No entries found.')).toBeInTheDocument();
  });

  it('switching the view away from Agenda hides the agenda table', () => {
    render(
      <InterventionCalendar
        patientData={makePatientData(TODAY) as any}
        onSelectIntervention={jest.fn()}
        onSelectFeedback={jest.fn()}
      />
    );
    expect(screen.getByText('Balance Training')).toBeInTheDocument();

    fireEvent.click(screen.getByText('switch to month'));

    expect(screen.queryByText('Balance Training')).not.toBeInTheDocument();
  });
});
