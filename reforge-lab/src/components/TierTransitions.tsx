import { useMemo, useState } from 'react';
import { LEVELS } from '../core/bundle.ts';
import { TIER_STATES, trajectoryId } from '../core/charts.ts';import type { TierState, TierTrajectories, Trajectory, TrajectoryStep } from '../core/charts.ts';
import { hrefFor } from '../state/data.ts';
import type { Route } from '../state/route.ts';

type Selection =
  | { kind: 'cell'; step: number; from: TierState; to: TierState }
  | { kind: 'signature'; id: string };

function stateClass(state: TierState): string {
  return state === 'absent' ? 'tier-none' : `tier-${state.toLowerCase()}`;
}

const STATE_LETTER: Record<TierState, string> = { GOLD: 'G', SILVER: 'S', BRONZE: 'B', absent: '–' };

/** `compact`: one letter, for the four-level strip in the function list (the full word is the label). */
function StateChip({ state, compact = false }: { state: TierState; compact?: boolean }) {
  if (compact) {
    return (
      <span className={`chip compact ${stateClass(state)}`} role="img" aria-label={state} title={state}>
        {STATE_LETTER[state]}
      </span>
    );
  }
  return <span className={`chip ${stateClass(state)}`}>{state}</span>;
}

const percent = (part: number, of: number) => (of === 0 ? '–' : `${Math.round((part / of) * 100)} %`);

function Matrix({
  step,
  index,
  selection,
  onSelect,
}: {
  step: TrajectoryStep;
  index: number;
  selection: Selection | null;
  onSelect: (s: Selection | null) => void;
}) {
  const title = `-${step.from} → -${step.to}`;
  return (
    <div className="tmatrix">
      <table className="data">
        <caption>{title}</caption>
        <thead>
          <tr>
            <th>
              <span className="sr-only">Tier </span>at -{step.from} ↓ · -{step.to} →
            </th>
            {TIER_STATES.map((to) => (
              <th key={to} className="num">{to}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {TIER_STATES.map((from) => {
            const rowTotal = TIER_STATES.reduce((n, to) => n + step.counts[from][to], 0);
            return (
              <tr key={from}>
                <th scope="row"><StateChip state={from} /></th>
                {TIER_STATES.map((to) => {
                  const n = step.counts[from][to];
                  if (n === 0) return <td key={to} className="num zero">0</td>;
                  const on = selection?.kind === 'cell' && selection.step === index && selection.from === from && selection.to === to;
                  // Shade: share of the row, one hue; the number is always printed.
                  const shade = Math.round((n / rowTotal) * 26);
                  return (
                    <td key={to} className={from === to ? 'num cell same' : 'num cell'} style={{ background: `color-mix(in srgb, var(--accent) ${shade}%, #fff)` }}>
                      <button
                        type="button"
                        className={on ? 'on' : ''}
                        aria-pressed={on}
                        aria-label={`${n} functions ${from} at -${step.from} and ${to} at -${step.to}; list them`}
                        onClick={() => onSelect(on ? null : { kind: 'cell', step: index, from, to })}
                      >
                        {n}
                      </button>
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="tmatrix-sum">
        exits <b>{step.exits}</b>
        {step.exits > 0 && <> ({step.exitsWithRow} keep a DWARF row without a tier)</>} · entries <b>{step.entries}</b> · same tier{' '}
        <b>
          {step.sameTier}/{step.tieredBoth}
        </b>{' '}
        ({percent(step.sameTier, step.tieredBoth)})
      </p>
    </div>
  );
}

function selectedFunctions(data: TierTrajectories, selection: Selection): Trajectory[] {
  if (selection.kind === 'signature') return data.functions.filter((f) => trajectoryId(f.states) === selection.id);
  return data.functions.filter((f) => f.states[selection.step] === selection.from && f.states[selection.step + 1] === selection.to);
}

function selectionTitle(data: TierTrajectories, selection: Selection): string {
  if (selection.kind === 'signature') return selection.id.split('>').join(' → ');
  const step = data.steps[selection.step]!;
  return `${selection.from} at -${step.from} → ${selection.to} at -${step.to}`;
}

/**
 * Tier transitions across levels: three matrices (one per step) and the
 * ranked trajectory signatures. A cell or a signature lists its functions.
 */
export function TierTransitions({ data, route }: { data: TierTrajectories; route: Route }) {
  const [selection, setSelection] = useState<Selection | null>(null);
  const listed = useMemo(() => (selection === null ? [] : selectedFunctions(data, selection)), [data, selection]);
  const maxCount = data.signatures[0]?.count ?? 1;
  const total = data.functions.length;

  return (
    <figure className="chart transitions">
      <div className="transitions-grid">
        <div className="tmatrices">
          {data.steps.map((step, i) => (
            <Matrix key={step.from} step={step} index={i} selection={selection} onSelect={setSelection} />
          ))}
        </div>
        <div className="scroll-x">
          <table className="data signatures">
            <caption>Trajectories, -O0 → -O1 → -O2 → -O3</caption>
            <thead>
              <tr>
                <th>Signature</th>
                <th className="num">functions</th>
                <th className="num">share</th>
                <th><span className="sr-only">bar</span></th>
              </tr>
            </thead>
            <tbody>
              {data.signatures.map((sig) => {
                const on = selection?.kind === 'signature' && selection.id === sig.id;
                return (
                  <tr key={sig.id}>
                    <th scope="row">
                      <button
                        type="button"
                        className={on ? 'sig on' : 'sig'}
                        aria-pressed={on}
                        aria-label={`${sig.states.join(' → ')}: ${sig.count} functions; list them`}
                        onClick={() => setSelection(on ? null : { kind: 'signature', id: sig.id })}
                      >
                        {sig.states.map((state, i) => (
                          <span key={i} className="sig-step">
                            {i > 0 && <span className="arrow" aria-hidden="true">→</span>}
                            <StateChip state={state} />
                          </span>
                        ))}
                      </button>
                    </th>
                    <td className="num strong">{sig.count}</td>
                    <td className="num">{((sig.count / total) * 100).toFixed(1)} %</td>
                    <td className="bar">
                      <svg className="hbar" aria-hidden="true">
                        <rect className="left" x="0" y="1" width={`${(sig.count / maxCount) * 100}%`} height="10" />
                      </svg>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="selection" aria-live="polite">
          {selection === null ? (
            <p className="empty">Choose a matrix cell or a trajectory to list its functions here.</p>
          ) : (
            <>
              <div className="panel-head">
                <h3>{selectionTitle(data, selection)}</h3>
                <span className="sub">
                  {listed.length} function{listed.length === 1 ? '' : 's'}
                </span>
                <button type="button" className="btn" onClick={() => setSelection(null)}>
                  Close list
                </button>
              </div>
              <div className="scroll">
                <table className="data">
                  <thead>
                    <tr>
                      <th>Program</th>
                      <th>Function</th>
                      <th>-O0 … -O3</th>
                    </tr>
                  </thead>
                  <tbody>
                    {listed.map((fn) => (
                      <tr key={fn.stableKey}>
                        <td className="muted">{fn.testCase}</td>
                        <td className="name mono">
                          <a href={hrefFor({ ...route, view: 'function', program: fn.testCase, fn: fn.stableKey })}>{fn.name}</a>
                        </td>
                        <td className="strip">
                          {fn.states.map((state, i) => (
                            <StateChip key={i} state={state} compact />
                          ))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>

      <figcaption className="note">
        Tier transitions of {total} functions across the four levels, from the stored tiers. A function is a stable key
        (program, declaration, name) that carries a tier at one level at least. Its state at a level is the tier of its
        row there; with several rows at one level (a header function with one DWARF entry per translation unit) the
        most frequent tier counts and, on equal counts, the higher one. <b>absent</b>: no row with a tier at that level
        — the function may still have a DWARF row there. {data.multiRowKeys} of the {total} functions have more than
        one tiered row at some level;{' '}
        {data.mixedTierKeys === 0
          ? 'their rows carry the same tier every time, so the rule decides nothing in this dataset.'
          : `for ${data.mixedTierKeys} of them the rows disagree and the rule decides.`}{' '}
        {data.namelessRows === 0
          ? 'No row is without a name.'
          : `${data.namelessRows} rows have no name, hence no stable key, and are left out; ${data.namelessTiered.all} of them carry a tier (${LEVELS.map(
              (level) => `-${level} ${data.namelessTiered[level]}`,
            ).join(', ')}).`}{' '}
        Cell shading is the share of the row.
      </figcaption>
    </figure>
  );
}
