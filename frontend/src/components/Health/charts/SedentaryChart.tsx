import { forwardRef, useMemo } from 'react';
import { Bar, BarChart, CartesianGrid, Cell, XAxis, YAxis } from 'recharts';
import { AlertTriangle } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { ChartContainer, ChartTooltip, ChartTooltipContent } from '@/components/ui/chart';
import type { ChartConfig } from '@/components/ui/chart';
import ChartEmptyState from '@/components/Health/charts/ChartEmptyState';
import type { FitbitEntry } from '@/types/health';
import { colors } from '@/lib/colors';
import { cn } from '@/lib/utils';
import {
  averageNonNull,
  buildDailyRows,
  chartXAxisProps,
  chartYAxisProps,
  formatTickInteger,
} from '@/utils/healthCharts';

type Props = {
  data: FitbitEntry[];
  start?: Date | null;
  end?: Date | null;
  className?: string;
};

type SedentaryRow = { date: string; sedentaryMinutes: number | null; reliable: boolean };

// REDCap's wear and sleep thresholds; unlike REDCap's sedentary mean, both must pass.
const MIN_WEAR_MINUTES = 600;
const MIN_WEAR_STEPS_FALLBACK = 1000;
const MIN_SLEEP_MINUTES = 180;

const isValidActivityDay = (d: FitbitEntry): boolean =>
  d.wear_time_minutes == null
    ? (d.steps ?? 0) >= MIN_WEAR_STEPS_FALLBACK
    : d.wear_time_minutes >= MIN_WEAR_MINUTES;

const isValidSleepNight = (d: FitbitEntry): boolean => {
  if (!d.sleep) return false;
  const mins = d.sleep.minutes_asleep ?? (d.sleep.sleep_duration ?? 0) / 60_000;
  return mins >= MIN_SLEEP_MINUTES;
};

// Without a valid night, the formula counts the night as sedentary.
const isReliableSedentaryDay = (d: FitbitEntry | undefined): boolean =>
  !!d && isValidActivityDay(d) && isValidSleepNight(d);

export const filterSedentaryInRange = (
  data: FitbitEntry[],
  start?: Date | null,
  end?: Date | null
): SedentaryRow[] => {
  const dataByDate = new Map(data.map((d) => [d.date, d]));
  return buildDailyRows(
    data,
    start,
    end,
    'sedentaryMinutes',
    (d) => d.inactivity_minutes || null
  ).map((r) => ({ ...r, reliable: isReliableSedentaryDay(dataByDate.get(r.date)) }));
};

export const averageSedentary = (
  data: FitbitEntry[],
  start?: Date | null,
  end?: Date | null
): number | null =>
  averageNonNull(
    filterSedentaryInRange(data, start, end)
      .filter((r) => r.reliable)
      .map((r) => r.sedentaryMinutes)
  );

// The ref points at ChartContainer's wrapping <div>, not the inner <svg> — Recharts only
// mounts its <svg> once it has measured a size, so callers should query for it at read time
// (e.g. `ref.current?.querySelector('svg')`) rather than caching a possibly-stale node.
const SedentaryChart = forwardRef<HTMLDivElement, Props>(({ data, start, end, className }, ref) => {
  const { t } = useTranslation();

  const rows = useMemo(() => filterSedentaryInRange(data, start, end), [data, start, end]);
  const hasReadings = useMemo(() => rows.some((r) => r.sedentaryMinutes != null), [rows]);

  const hasUnreliableDays = useMemo(
    () => rows.some((r) => r.sedentaryMinutes != null && !r.reliable),
    [rows]
  );

  const chartConfig: ChartConfig = useMemo(
    () => ({
      sedentaryMinutes: { label: t('sedentary_minutes'), color: colors.brand },
    }),
    [t]
  );

  if (!hasReadings) {
    return <ChartEmptyState ref={ref} message={t('no_sedentary_data')} className={className} />;
  }

  return (
    <div className={cn('w-full', className)}>
      <ChartContainer ref={ref} config={chartConfig} className="w-full max-h-28">
        <BarChart accessibilityLayer data={rows}>
          <CartesianGrid vertical={false} />
          <YAxis domain={[0, 'auto']} {...chartYAxisProps(formatTickInteger)} />
          <XAxis {...chartXAxisProps} />
          <ChartTooltip content={<ChartTooltipContent hideIndicator />} />
          <Bar dataKey="sedentaryMinutes" fill={colors.brand}>
            {rows.map((r) => (
              <Cell key={r.date} fill={r.reliable ? colors.brand : colors.chartMuted} />
            ))}
          </Bar>
        </BarChart>
      </ChartContainer>
      {hasUnreliableDays && (
        <p className="text-xs text-muted-foreground mt-1 flex items-center gap-1">
          <AlertTriangle className="h-3 w-3 shrink-0" />
          {t('inactivity_unreliable_days_warning')}
        </p>
      )}
    </div>
  );
});

SedentaryChart.displayName = 'SedentaryChart';

export default SedentaryChart;
