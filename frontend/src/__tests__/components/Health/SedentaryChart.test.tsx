import React from 'react';
import { render, screen } from '@testing-library/react';

// D3 is ESM-only — mock before any import that pulls in utils/healthCharts.
jest.mock('d3', () => ({ timeParse: () => (s: string) => new Date(s) }));

jest.mock('recharts', () => ({
  Bar: () => null,
  BarChart: ({ children }: { children: React.ReactNode }) => <svg>{children}</svg>,
  CartesianGrid: () => null,
  Cell: () => null,
  XAxis: () => null,
  YAxis: () => null,
}));

jest.mock('@/components/ui/chart', () => {
  const ChartContainer = React.forwardRef<HTMLDivElement, { children: React.ReactNode }>(
    ({ children }, ref) => <div ref={ref}>{children}</div>
  );
  ChartContainer.displayName = 'ChartContainer';
  return {
    ChartContainer,
    ChartTooltip: () => null,
    ChartTooltipContent: () => null,
  };
});

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));

import SedentaryChart, {
  averageSedentary,
  filterSedentaryInRange,
} from '@/components/Health/charts/SedentaryChart';
import type { FitbitEntry } from '@/types/health';

const makeEntry = (
  date: string,
  inactivity: number | null,
  opts: {
    sleepMinutes?: number | null;
    sleepDurationMs?: number;
    wear?: number;
    steps?: number;
  } = {}
): FitbitEntry => {
  const sleepMinutes = opts.sleepMinutes === undefined ? 420 : opts.sleepMinutes;
  return {
    date,
    inactivity_minutes: inactivity ?? undefined,
    sleep:
      sleepMinutes === null && opts.sleepDurationMs === undefined
        ? undefined
        : { minutes_asleep: sleepMinutes ?? undefined, sleep_duration: opts.sleepDurationMs },
    wear_time_minutes: opts.wear ?? 1400,
    steps: opts.steps,
  };
};

const WARNING = 'inactivity_unreliable_days_warning';

describe('SedentaryChart', () => {
  it('shows the empty state when no day has sedentary minutes', () => {
    render(<SedentaryChart data={[makeEntry('2026-01-01', null)]} />);
    expect(screen.getByText('no_sedentary_data')).toBeInTheDocument();
  });

  it('renders without a warning when every day is valid', () => {
    const data = [makeEntry('2026-01-01', 700), makeEntry('2026-01-02', 800)];
    const { container } = render(<SedentaryChart data={data} />);
    expect(container.querySelector('svg')).toBeInTheDocument();
    expect(screen.queryByText(WARNING)).not.toBeInTheDocument();
  });

  it('warns when a day is not valid', () => {
    render(<SedentaryChart data={[makeEntry('2026-01-01', 1300, { sleepMinutes: null })]} />);
    expect(screen.getByText(WARNING)).toBeInTheDocument();
  });

  it('applies the REDCap wear rule: 600 min of wear, or 1000 steps when wear is missing', () => {
    const data = [
      makeEntry('2026-01-01', 700, { wear: 600 }),
      makeEntry('2026-01-02', 1100, { wear: 599 }),
      { ...makeEntry('2026-01-03', 750, { steps: 1000 }), wear_time_minutes: undefined },
      { ...makeEntry('2026-01-04', 1200, { steps: 999 }), wear_time_minutes: undefined },
    ];
    expect(filterSedentaryInRange(data).map((r) => r.reliable)).toEqual([true, false, true, false]);
    expect(averageSedentary(data)).toBe(725);
  });

  it('applies the REDCap sleep rule: at least 180 min, from minutes asleep or the duration', () => {
    const data = [
      makeEntry('2026-01-01', 700, { sleepMinutes: 180 }),
      makeEntry('2026-01-02', 1300, { sleepMinutes: 179 }),
      makeEntry('2026-01-03', 800, { sleepMinutes: null, sleepDurationMs: 180 * 60_000 }),
      makeEntry('2026-01-04', 1350, { sleepMinutes: null }),
    ];
    expect(filterSedentaryInRange(data).map((r) => r.reliable)).toEqual([true, false, true, false]);
    expect(averageSedentary(data)).toBe(750);
  });

  it('has no average when no day is reliable', () => {
    expect(averageSedentary([makeEntry('2026-01-01', 1300, { sleepMinutes: null })])).toBeNull();
  });
});
