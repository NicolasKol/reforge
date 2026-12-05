import type { Level } from '../core/bundle.ts';

/**
 * How a level is told apart in a chart: a colour and, never colour alone, a
 * dash pattern for lines and a shape for points. The CSS class sets `--lvl`
 * and `--dash` (styles.css).
 */
export function levelClass(level: Level): string {
  return `lvl-${level}`;
}

export const LEVEL_SHAPE: Record<Level, string> = {
  O0: 'circle',
  O1: 'square',
  O2: 'triangle',
  O3: 'diamond',
};

/** SVG path of the level's point shape, centred on (cx, cy); `r` is the circle's radius. */
export function levelShapePath(level: Level, cx: number, cy: number, r: number): string {
  const f = (n: number) => Number(n.toFixed(2));
  switch (level) {
    case 'O0':
      return `M${f(cx - r)},${f(cy)}a${r},${r} 0 1,0 ${2 * r},0a${r},${r} 0 1,0 ${-2 * r},0z`;
    case 'O1': {
      const s = r * 0.9;
      return `M${f(cx - s)},${f(cy - s)}h${f(2 * s)}v${f(2 * s)}h${f(-2 * s)}z`;
    }
    case 'O2':
      return `M${f(cx)},${f(cy - r * 1.15)}L${f(cx + r * 1.1)},${f(cy + r * 0.8)}L${f(cx - r * 1.1)},${f(cy + r * 0.8)}z`;
    case 'O3':
      return `M${f(cx)},${f(cy - r * 1.3)}L${f(cx + r * 1.05)},${f(cy)}L${f(cx)},${f(cy + r * 1.3)}L${f(cx - r * 1.05)},${f(cy)}z`;
  }
}

/** Legend swatch of a level's line: colour and dash pattern. */
export function LevelLine({ level }: { level: Level }) {
  return (
    <svg className={`swatch ${levelClass(level)}`} width="26" height="8" aria-hidden="true">
      <line className="level-line" x1="0" x2="26" y1="4" y2="4" />
    </svg>
  );
}

/** Legend swatch of a level's point shape, in neutral ink. */
export function LevelPoint({ level }: { level: Level }) {
  return (
    <svg className="swatch" width="12" height="12" aria-hidden="true">
      <path className="level-point" d={levelShapePath(level, 6, 6, 4)} />
    </svg>
  );
}
