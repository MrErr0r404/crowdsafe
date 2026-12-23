/** Minutes from one clock time to the next, past midnight if needed. */
export const minutesBetween = (from: string, to: string): number => {
  const m = (s: string) => Number(s.slice(0, 2)) * 60 + Number(s.slice(3, 5));
  return (m(to) - m(from) + 1440) % 1440;
};

/** The clock time some minutes after another, to the nearest minute. */
export const clockAfter = (from: string, minutes: number): string => {
  const m = (Number(from.slice(0, 2)) * 60 + Number(from.slice(3, 5)) + Math.round(minutes)) % 1440;
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
};

/** Percentages as shares that total exactly 1, or null if they do not add up to 100. */
export const shares = (percent: number[]): number[] | null => {
  const total = percent.reduce((a, b) => a + b, 0);
  return Math.abs(total - 100) > 0.5 || percent.some((p) => p < 0) ? null : percent.map((p) => p / total);
};

/** Whole percentages that total 100, in the same proportions as the numbers given. */
export const percents = (parts: number[]): number[] => {
  const total = parts.reduce((a, b) => a + b, 0) || 1;
  let left = 100, rest = total;
  return parts.map((p) => { const x = rest ? Math.round((left * p) / rest) : 0; left -= x; rest -= p; return x; });
};
