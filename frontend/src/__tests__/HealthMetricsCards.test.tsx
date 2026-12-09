import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

// ── Chart sub-components use d3/SVG – replace with testid stubs ───────────────
jest.mock('@/components/Health/charts/AdherenceLine', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-adherence" />),
  averageAdherencePct: jest.fn(() => null),
  filterAdherenceInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/SedentaryChart', () => ({
  ...jest.requireActual('@/components/Health/charts/SedentaryChart'),
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-sedentary" />),
}));
jest.mock('@/components/Health/charts/SleepChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-sleep" />),
  averageSleepMinutes: jest.fn(() => null),
  filterSleepInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/WearTimeChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-weartime" />),
  averageWearTime: jest.fn(() => null),
  filterWearTimeInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/RestingHRChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-restinghr" />),
  averageRestingHR: jest.fn(() => null),
  filterRestingHRInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/BreathingChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-breathing" />),
  averageBreathingRate: jest.fn(() => null),
  filterBreathingInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/HRZonesStacked', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-hrzones" />),
  averageActiveHRZoneMinutes: jest.fn(() => null),
  filterHRZonesInRange: jest.fn(() => []),
  STACK_ZONE_KEYS: ['fatBurn', 'cardio', 'peak'],
  ZONE_COLOR: { fatBurn: '#0a0', cardio: '#aa0', peak: '#a00' },
  ZONE_LABEL_KEY: {
    fatBurn: 'hr_zone_fat_burn',
    cardio: 'hr_zone_cardio',
    peak: 'hr_zone_peak',
  },
}));
jest.mock('@/components/Health/charts/WeightChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-weight" />),
  averageWeight: jest.fn(() => null),
  filterWeightInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/StepsChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-steps" />),
  averageSteps: jest.fn(() => null),
  filterStepsInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/ActiveMinutesChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-activeminutes" />),
  averageActiveMinutes: jest.fn(() => null),
  filterActiveMinutesInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/BloodPressureChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-bloodpressure" />),
  averageBloodPressure: jest.fn(() => ({ sys: null, dia: null })),
  filterBloodPressureInRange: jest.fn(() => []),
}));
jest.mock('@/components/Health/charts/ExerciseSessionsChart', () => ({
  __esModule: true,
  default: React.forwardRef(() => <div data-testid="chart-exercise" />),
  averageExerciseMinutes: jest.fn(() => null),
}));
jest.mock('@/components/Health/QuestionnaireResultsTable', () => ({
  __esModule: true,
  default: () => <div data-testid="table-questionnaire" />,
  countQuestionnaireDays: jest.fn(() => 0),
}));
jest.mock('@/components/common/InfoBubble', () => ({
  __esModule: true,
  default: ({ tooltip }: { tooltip: string }) => (
    <span data-testid="info-bubble-icon" role="button" title={tooltip} />
  ),
}));
// Radix UI tooltip has a package deduplication issue in CI (nested
// @radix-ui/react-context creates two separate context factories, breaking
// the TooltipProvider/Tooltip contract). Mock the whole module so no Radix
// tooltip code runs in this test environment.
jest.mock('@/components/ui/tooltip', () => ({
  __esModule: true,
  TooltipProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: () => null,
}));

import HealthMetricsCards from '@/components/Health/HealthMetricsCards';
import type { HealthPageStore } from '@/stores/healthPageStore';
import type { FitbitEntry } from '@/types/health';
import { colors } from '@/lib/colors';

// ── minimal store stub ────────────────────────────────────────────────────────
const makeStore = (overrides: Partial<HealthPageStore> = {}): HealthPageStore =>
  ({
    fitbitData: [] as FitbitEntry[],
    questionnaireData: [],
    adherenceData: [],
    thresholds: { steps_goal: 10000, active_minutes_green: 30 },
    startDate: new Date('2024-01-08'),
    endDate: new Date('2024-01-15'),
    ...overrides,
  }) as unknown as HealthPageStore;

const t = (key: string) => key;

// Chart container ref stubs
const svgRefs = {
  adherence: React.createRef<HTMLDivElement>(),
  restingHR: React.createRef<HTMLDivElement>(),
  sleep: React.createRef<HTMLDivElement>(),
  wearTime: React.createRef<HTMLDivElement>(),
  hrZones: React.createRef<HTMLDivElement>(),
  steps: React.createRef<HTMLDivElement>(),
  activeMinutes: React.createRef<HTMLDivElement>(),
  lightActivity: React.createRef<HTMLDivElement>(),
  sedentary: React.createRef<HTMLDivElement>(),
  breathing: React.createRef<HTMLDivElement>(),
  weight: React.createRef<HTMLDivElement>(),
  bloodPressure: React.createRef<HTMLDivElement>(),
  exercise: React.createRef<HTMLDivElement>(),
};

// ─────────────────────────────────────────────────────────────────────────────

describe('HealthMetricsCards – card headers', () => {
  const expectedHeaders = [
    'Adherence',
    'Questionnaire Results By Date',
    'Resting HR',
    'Sleep',
    'Wear Time',
    'Active HR Time',
    'Steps',
    'Active Minutes',
    'light_activity',
    'inactivity',
    'Breathing',
    'WeightLabel',
    'Blood pressure',
    'Exercises',
  ];

  it('renders all 14 card section headers', () => {
    render(<HealthMetricsCards store={makeStore()} t={t} lang="en" svgRefs={svgRefs} />);

    expectedHeaders.forEach((header) => {
      expect(screen.getByText(header)).toBeInTheDocument();
    });
  });

  it.each(expectedHeaders)('displays the "%s" card header', (header) => {
    render(<HealthMetricsCards store={makeStore()} t={t} lang="en" svgRefs={svgRefs} />);
    expect(screen.getByText(header)).toBeInTheDocument();
  });

  it('renders exactly 14 cards', () => {
    const { container } = render(
      <HealthMetricsCards store={makeStore()} t={t} lang="en" svgRefs={svgRefs} />
    );
    expect(container.querySelectorAll('.rounded-xl.border.border-accent')).toHaveLength(14);
  });
});

describe('HealthMetricsCards – formatted values when averages are present', () => {
  beforeEach(() => {
    jest
      .requireMock('@/components/Health/charts/AdherenceLine')
      .averageAdherencePct.mockReturnValue(82.4);
    jest
      .requireMock('@/components/Health/charts/WearTimeChart')
      .averageWearTime.mockReturnValue(620.3);
    jest
      .requireMock('@/components/Health/charts/RestingHRChart')
      .averageRestingHR.mockReturnValue(61.7);
    jest
      .requireMock('@/components/Health/charts/BloodPressureChart')
      .averageBloodPressure.mockReturnValue({ sys: 121.2, dia: 79.6 });
    jest
      .requireMock('@/components/Health/charts/HRZonesStacked')
      .averageActiveHRZoneMinutes.mockReturnValue(45.5);
    jest.requireMock('@/components/Health/charts/StepsChart').averageSteps.mockReturnValue(8234);
    jest
      .requireMock('@/components/Health/charts/ActiveMinutesChart')
      .averageActiveMinutes.mockReturnValue(38.2);
    jest.requireMock('@/components/Health/charts/WeightChart').averageWeight.mockReturnValue(72.34);
    jest
      .requireMock('@/components/Health/charts/ExerciseSessionsChart')
      .averageExerciseMinutes.mockReturnValue(52.8);
    jest
      .requireMock('@/components/Health/charts/SleepChart')
      .averageSleepMinutes.mockReturnValue(430);
    jest
      .requireMock('@/components/Health/charts/BreathingChart')
      .averageBreathingRate.mockReturnValue(15.3);
  });

  afterEach(() => {
    jest
      .requireMock('@/components/Health/charts/AdherenceLine')
      .averageAdherencePct.mockReturnValue(null);
    jest
      .requireMock('@/components/Health/charts/WearTimeChart')
      .averageWearTime.mockReturnValue(null);
    jest
      .requireMock('@/components/Health/charts/RestingHRChart')
      .averageRestingHR.mockReturnValue(null);
    jest
      .requireMock('@/components/Health/charts/BloodPressureChart')
      .averageBloodPressure.mockReturnValue({ sys: null, dia: null });
    jest
      .requireMock('@/components/Health/charts/HRZonesStacked')
      .averageActiveHRZoneMinutes.mockReturnValue(null);
    jest.requireMock('@/components/Health/charts/StepsChart').averageSteps.mockReturnValue(null);
    jest
      .requireMock('@/components/Health/charts/ActiveMinutesChart')
      .averageActiveMinutes.mockReturnValue(null);
    jest.requireMock('@/components/Health/charts/WeightChart').averageWeight.mockReturnValue(null);
    jest
      .requireMock('@/components/Health/charts/ExerciseSessionsChart')
      .averageExerciseMinutes.mockReturnValue(null);
    jest
      .requireMock('@/components/Health/charts/SleepChart')
      .averageSleepMinutes.mockReturnValue(null);
    jest
      .requireMock('@/components/Health/charts/BreathingChart')
      .averageBreathingRate.mockReturnValue(null);
  });

  it('formats every metric value instead of showing the "--" placeholder', () => {
    render(<HealthMetricsCards store={makeStore()} t={t} lang="en" svgRefs={svgRefs} />);

    expect(screen.getByText('82%')).toBeInTheDocument();
    expect(screen.getByText('10h 20m')).toBeInTheDocument();
    expect(screen.getByText('62 bpm')).toBeInTheDocument();
    expect(screen.getByText('121/80 mmHg')).toBeInTheDocument();
    expect(screen.getByText('46 min')).toBeInTheDocument();
    expect(screen.getByText('8,234')).toBeInTheDocument();
    expect(screen.getByText('38 min')).toBeInTheDocument();
    expect(screen.getByText('72.3 weightunit')).toBeInTheDocument();
    expect(screen.getByText('53 min')).toBeInTheDocument();
    expect(screen.getByText('7h 10m')).toBeInTheDocument();
    expect(screen.getByText('15.3 / min')).toBeInTheDocument();
  });
});

describe('HealthMetricsCards – cards with no data are not clickable', () => {
  afterEach(() => {
    jest
      .requireMock('@/components/Health/charts/StepsChart')
      .filterStepsInRange.mockReturnValue([]);
  });

  it('has no clickable cards when every metric has no data', () => {
    render(<HealthMetricsCards store={makeStore()} t={t} lang="en" svgRefs={svgRefs} />);
    const clickableButtons = screen
      .queryAllByRole('button')
      .filter((el) => el.dataset.testid !== 'info-bubble-icon');
    expect(clickableButtons).toHaveLength(0);
  });

  it('makes a card clickable — and its detail dialog reachable — once it has data', async () => {
    const user = userEvent.setup();
    jest
      .requireMock('@/components/Health/charts/StepsChart')
      .filterStepsInRange.mockReturnValue([{ date: '2024-01-08', steps: 8234 }]);

    render(<HealthMetricsCards store={makeStore()} t={t} lang="en" svgRefs={svgRefs} />);

    const buttons = screen
      .getAllByRole('button')
      .filter((el) => el.dataset.testid !== 'info-bubble-icon');
    expect(buttons).toHaveLength(1);

    await user.click(buttons[0]);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    // Card label + dialog title + the detail table's "Steps" column header.
    expect(screen.getAllByText('Steps')).toHaveLength(3);
  });

  it('greys out sedentary days left out of the average in the detail table', async () => {
    const user = userEvent.setup();
    const sleep = { minutes_asleep: 420 };
    const fitbitData: FitbitEntry[] = [
      { date: '2024-01-09', inactivity_minutes: 700, wear_time_minutes: 1400, sleep },
      { date: '2024-01-10', inactivity_minutes: 1300, wear_time_minutes: 1400 },
    ];
    render(
      <HealthMetricsCards store={makeStore({ fitbitData })} t={t} lang="en" svgRefs={svgRefs} />
    );

    await user.click(
      screen.getAllByRole('button').filter((el) => el.dataset.testid !== 'info-bubble-icon')[0]
    );
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByText('700 min')).toHaveStyle({ color: colors.brand });
    expect(dialog.getByText('1300 min')).toHaveStyle({ color: 'hsl(var(--muted-foreground))' });
  });
});
