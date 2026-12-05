// Number and address formatting. A thin space before % as in the reports.
const int = new Intl.NumberFormat("en-US");

export const count = (n: number) => int.format(n);

/** A rate in percent; one decimal, two below 1 % so small rates do not read as zero. */
export function pct(x: number): string {
  if (!Number.isFinite(x)) return "–";
  const v = x * 100;
  const digits = v !== 0 && Math.abs(v) < 1 ? 2 : 1;
  return `${v.toFixed(digits)}\u202f%`;
}

/** "6.4 % of 20,086" */
export const rateOf = (part: number, whole: number) => (whole > 0 ? `${pct(part / whole)} of ${count(whole)}` : "–");

export const hex = (addr: number) => `0x${addr.toString(16).padStart(6, "0")}`;
