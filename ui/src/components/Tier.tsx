import type { Tier } from '../core/bundle.ts';
import type { TierCounts } from '../core/stats.ts';

const LABEL: Record<Tier, string> = { GOLD: 'GOLD', SILVER: 'SILVER', BRONZE: 'BRONZE', '': 'none' };

export function tierClass(tier: Tier): string {
  return tier === '' ? 'tier-none' : `tier-${tier.toLowerCase()}`;
}

export function TierChip({ tier }: { tier: Tier }) {
  return <span className={`chip ${tierClass(tier)}`}>{LABEL[tier]}</span>;
}

/** Stacked bar of tier counts; widths are shares of `total` (default: the sum). */
export function TierBar({ counts, total }: { counts: TierCounts; total?: number }) {
  const sum = total ?? counts.GOLD + counts.SILVER + counts.BRONZE + counts.none;
  if (sum === 0) return <span className="tierbar" aria-hidden="true" />;
  const parts: [keyof TierCounts, string][] = [
    ['GOLD', 'tier-gold'],
    ['SILVER', 'tier-silver'],
    ['BRONZE', 'tier-bronze'],
    ['none', 'tier-none'],
  ];
  const label = parts.map(([k]) => `${k} ${counts[k]}`).join(', ');
  return (
    <span className="tierbar" role="img" aria-label={label} title={label}>
      {parts.map(([k, cls]) =>
        counts[k] > 0 ? <span key={k} className={cls} style={{ width: `${(counts[k] / sum) * 100}%` }} /> : null,
      )}
    </span>
  );
}
