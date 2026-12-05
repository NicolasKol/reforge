import { useMemo, useState } from 'react';
import { PairScatter } from '../components/PairScatter.tsx';
import { LineSwatch, StepChart } from '../components/StepChart.tsx';
import { LEVELS } from '../core/bundle.ts';
import type { Bundle } from '../core/bundle.ts';
import {
  TIER_FILTERS,
  cohortPairs,
  formatF1,
  formatInterval,
  formatP,
  formatShare,
  formatSigned,
  modelLabels,
  modelLevelTable,
  modelOrder,
  pairCells,
  pairResolver,
  pairedAxisExtent,
  pairedByModel,
  programTable,
  scoresFacts,
  upliftSeries,
} from '../core/metrics.ts';
import type { TierFilter } from '../core/metrics.ts';
import type { PairedCohort, PairedResult, ScoresFile, ScoreSummary } from '../core/scores.ts';
import { hrefFor } from '../state/data.ts';
import type { Route } from '../state/route.ts';
import type { ScoresState } from '../state/scoresState.ts';

const COHORT_WORDS: Record<PairedCohort, string> = {
  all_levels: 'predicted at all four levels',
  o0_o3: 'predicted at -O0 and -O3',
};

/** Upper end of the fixed shading scale of the level cells (the thesis heat map's). */
const SHADE_FULL = 0.5;

function CohortSwitch({ cohort, onChange }: { cohort: PairedCohort; onChange: (c: PairedCohort) => void }) {
  return (
    <div className="seg" role="group" aria-label="Functions in the paired comparison">
      {(['all_levels', 'o0_o3'] as const).map((c) => (
        <button key={c} type="button" className={cohort === c ? 'on' : ''} aria-pressed={cohort === c} onClick={() => onChange(c)}>
          {COHORT_WORDS[c]}
        </button>
      ))}
    </div>
  );
}

// ── What these scores are ───────────────────────────────────────────────────

function ScoresHead({ scores }: { scores: ScoresFile }) {
  const facts = scoresFacts(scores);
  const rescored = facts.kind === 'rescored';
  return (
    <section className={rescored ? 'panel scores-head rescored' : 'panel scores-head'}>
      <div className="panel-head">
        <h2>Scores</h2>
        <span className={rescored ? 'badge replay' : 'badge published'}>{rescored ? 'rescored' : 'stored, as published'}</span>
        <span className="sub">{facts.method}</span>
      </div>
      <p className="scores-what">{facts.what}</p>
      <ul className="facts">
        {facts.lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
        <li>{facts.missing}</li>
      </ul>
      <details className="file-notes">
        <summary>Notes written into the scores file ({scores.provenance.notes.length})</summary>
        <ul className="limitations">
          {scores.provenance.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      </details>
    </section>
  );
}

// ── A · model × level ───────────────────────────────────────────────────────

function LevelCell({ cell }: { cell: ScoreSummary | null }) {
  if (cell === null) return <td className="absent">–</td>;
  const shade = Math.round((Math.min(cell.f1_mean, SHADE_FULL) / SHADE_FULL) * 32);
  return (
    <td className="num levelcell group" style={{ background: `color-mix(in srgb, var(--accent) ${shade}%, #fff)` }}>
      <span className="big">{formatF1(cell.f1_mean)}</span>
      <span className="small">
        {formatShare(cell.exact_rate)} · {cell.n}
      </span>
    </td>
  );
}

/** Mean and 95 % interval of the paired difference on an axis around 0 shared by all rows. */
function DeltaBar({ result, extent }: { result: PairedResult; extent: number }) {
  const at = (v: number) => `${((v + extent) / (2 * extent)) * 100}%`;
  return (
    <svg className="hbar delta" aria-hidden="true">
      <line className="zero" x1="50%" x2="50%" y1="0" y2="12" />
      {result.ci_lo !== null && result.ci_hi !== null && (
        <>
          <line className="ci" x1={at(result.ci_lo)} x2={at(result.ci_hi)} y1="6" y2="6" />
          <line className="ci" x1={at(result.ci_lo)} x2={at(result.ci_lo)} y1="3" y2="9" />
          <line className="ci" x1={at(result.ci_hi)} x2={at(result.ci_hi)} y1="3" y2="9" />
        </>
      )}
      <circle className="mean" cx={at(result.mean_delta)} cy="6" r="3" />
    </svg>
  );
}

function ModelLevelPanel({ scores, cohort, onCohort }: { scores: ScoresFile; cohort: PairedCohort; onCohort: (c: PairedCohort) => void }) {
  const [tier, setTier] = useState<TierFilter>('all');
  const rows = useMemo(() => modelLevelTable(scores, tier), [scores, tier]);
  const paired = useMemo(() => pairedByModel(scores, cohort), [scores, cohort]);
  const extent = useMemo(() => pairedAxisExtent(scores), [scores]);
  const tierWords = tier === 'all' ? 'all tiers' : `${tier} only`;

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Model × level</h2>
        <span className="sub">top-1 token F1 · {tierWords}</span>
      </div>
      <figure className="chart">
        <div className="model-tables">
          <div className="mt-block">
            <div className="control">
              <span className="sub">Tier, for the means</span>
              <div className="seg" role="group" aria-label="Tier of the scored predictions">
                {TIER_FILTERS.map((t) => (
                  <button key={t} type="button" className={tier === t ? 'on' : ''} aria-pressed={tier === t} onClick={() => setTier(t)}>
                    {t === 'all' ? 'all tiers' : t}
                  </button>
                ))}
              </div>
            </div>
            <div className="scroll-x">
              <table className="data model-level">
                <thead>
                  <tr>
                    <th rowSpan={2}>Model</th>
                    <th colSpan={5} className="group">All levels · {tierWords}</th>
                    <th colSpan={4} className="group">Per level · {tierWords} · mean, then exact-match rate and n</th>
                  </tr>
                  <tr>
                    <th className="num group">n</th>
                    <th className="num">mean</th>
                    <th className="num">median</th>
                    <th className="num">share &gt; 0</th>
                    <th className="num">exact</th>
                    {LEVELS.map((level) => (
                      <th key={level} className="num group">-{level}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.model}>
                      <th scope="row" className="name">{row.label}</th>
                      {row.overall === null ? (
                        <td colSpan={5} className="absent group">no prediction in this tier</td>
                      ) : (
                        <>
                          <td className="num group">{row.overall.n}</td>
                          <td className="num levelcell">
                            <span className="big">{formatF1(row.overall.f1_mean)}</span>
                            <span className="small">{formatInterval(row.overall.f1_ci_lo, row.overall.f1_ci_hi, formatF1)}</span>
                          </td>
                          <td className="num">{formatF1(row.overall.f1_median)}</td>
                          <td className="num">{formatShare(row.overall.f1_nonzero_share)}</td>
                          <td className="num">{formatShare(row.overall.exact_rate)}</td>
                        </>
                      )}
                      {LEVELS.map((level) => (
                        <LevelCell key={level} cell={row.levels[level]} />
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="mt-block">
            <div className="control">
              <span className="sub">Functions in the paired comparison</span>
              <CohortSwitch cohort={cohort} onChange={onCohort} />
            </div>
            <div className="scroll-x">
              <table className="data model-level paired-table">
                <thead>
                  <tr>
                    <th rowSpan={2}>Model</th>
                    <th colSpan={4} className="group">Paired -O0 → -O3 · always all tiers</th>
                  </tr>
                  <tr>
                    <th className="num group">pairs</th>
                    <th className="num">mean Δ</th>
                    <th className="axis-head">
                      <div>
                        <span>−{extent}</span>
                        <span>0</span>
                        <span>+{extent}</span>
                      </div>
                    </th>
                    <th className="num">Holm p</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, i) => {
                    const p = paired[i] ?? null;
                    return (
                      <tr key={row.model}>
                        <th scope="row" className="name">{row.label}</th>
                        {p === null ? (
                          <td colSpan={4} className="absent group">no paired result</td>
                        ) : (
                          <>
                            <td className="num group">{p.n_pairs}</td>
                            <td className="num levelcell">
                              <span className="big">{formatSigned(p.mean_delta)}</span>
                              <span className="small">{formatInterval(p.ci_lo, p.ci_hi, formatSigned)}</span>
                            </td>
                            <td className="bar delta-cell"><DeltaBar result={p} extent={extent} /></td>
                            <td className="num">{formatP(p.p_holm)}</td>
                          </>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
        <figcaption className="note">
          Mean top-1 token F1 per model and optimization level; rows in the order of the all-tier mean, whatever the
          filter. Under an all-level mean: its 95 % bootstrap interval. Under a level mean: the exact-match rate and
          the number of predictions. Level cells are shaded by their mean on one fixed scale, 0 to {SHADE_FULL} (and
          above). <b>Paired table:</b> mean of F1 at -O0 minus F1 at -O3 over the functions {COHORT_WORDS[cohort]},
          with its 95 % interval on a common axis around 0 — <b>positive means worse at -O3</b>. Holm p: one-sided
          Wilcoxon signed-rank (-O0 above -O3), adjusted over the seven models. The paired table always uses all tiers;
          the tier filter does not change it.
        </figcaption>
      </figure>
    </section>
  );
}

// ── B · per-function pairs ──────────────────────────────────────────────────

function PairsPanel({
  scores,
  bundle,
  route,
  cohort,
  onCohort,
}: {
  scores: ScoresFile;
  bundle: Bundle;
  route: Route;
  cohort: PairedCohort;
  onCohort: (c: PairedCohort) => void;
}) {
  const order = useMemo(() => modelOrder(scores), [scores]);
  const labels = useMemo(() => modelLabels(scores), [scores]);
  const cellsByModel = useMemo(
    () => new Map(order.map((model) => [model, pairCells(cohortPairs(scores, cohort, model))])),
    [scores, cohort, order],
  );
  const paired = useMemo(() => pairedByModel(scores, cohort), [scores, cohort]);
  const resolve = useMemo(() => pairResolver(scores, bundle), [scores, bundle]);
  // The listed mark: a model, the cohort it was chosen under, and the mark's index in that model's cells.
  const [picked, setPicked] = useState<{ model: string; cohort: PairedCohort; index: number } | null>(null);
  const selection = picked !== null && picked.cohort === cohort ? picked : null;
  const cell = selection === null ? null : (cellsByModel.get(selection.model)?.[selection.index] ?? null);
  const listed = useMemo(
    () =>
      selection === null || cell === null
        ? []
        : cell.stableKeys
            .map((key) => resolve(selection.model, key))
            .sort((a, b) => (a.row?.test_case ?? '').localeCompare(b.row?.test_case ?? '') || (a.row?.dwarf_function_name ?? '').localeCompare(b.row?.dwarf_function_name ?? '')),
    [selection, cell, resolve],
  );

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Per-function pairs</h2>
        <span className="sub">top-1 F1 of the same function at -O0 and at -O3 · functions {COHORT_WORDS[cohort]}</span>
        <CohortSwitch cohort={cohort} onChange={onCohort} />
      </div>
      <div className="pairs-grid">
        {order.map((model, i) => (
          <PairScatter
            key={model}
            label={labels.get(model) ?? model}
            cells={cellsByModel.get(model) ?? []}
            result={paired[i] ?? null}
            zeroTolerance={scores.provenance.method.zero_tolerance}
            selected={selection !== null && selection.model === model ? selection.index : null}
            onSelect={(index) => setPicked(index === null ? null : { model, cohort, index })}
          />
        ))}
        <div className="pairs-list" aria-live="polite">
          {selection === null || cell === null ? (
            <p className="empty">Choose a mark to list its functions here.</p>
          ) : (
            <>
              <div className="panel-head">
                <h3>
                  {labels.get(selection.model)} · F1 {formatF1(cell.f1_o0)} at -O0, {formatF1(cell.f1_o3)} at -O3
                </h3>
                <span className="sub">
                  {cell.count} function{cell.count === 1 ? '' : 's'}
                </span>
                <button type="button" className="btn" onClick={() => setPicked(null)}>
                  Close list
                </button>
              </div>
              <div className="scroll">
                <table className="data">
                  <thead>
                    <tr>
                      <th>Function · program</th>
                    </tr>
                  </thead>
                  <tbody>
                    {listed.map((fn) => (
                      <tr key={fn.stableKey}>
                        {fn.row === null ? (
                          <td className="name muted">not found in the bundle: {fn.stableKey}</td>
                        ) : (
                          <td className="name">
                            <a className="mono" href={hrefFor({ ...route, view: 'function', program: fn.row.test_case, fn: fn.row.stable_key ?? `row:${fn.row.key}` })}>
                              {fn.row.dwarf_function_name ?? <i>no name · {fn.row.dwarf_function_id}</i>}
                            </a>{' '}
                            <span className="muted">{fn.row.test_case}</span>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
      <p className="note">
        One panel per model. A mark is every function with that pair of scores; its area is the number of functions, and
        counts of five and more are printed. On the diagonal the score is the same at both levels; below it the name is
        worse at -O3, above it better. The hollow mark at the origin is the functions with F1 0 at both levels. The
        counts under a panel are the file's for this cohort. A function with several entries at one level (a header
        function) enters with the mean of their scores. Marks are buttons: arrow keys move between the marks of a panel.
      </p>
    </section>
  );
}

// ── C · top-k uplift ────────────────────────────────────────────────────────

function UpliftPanel({ scores }: { scores: ScoresFile }) {
  const series = useMemo(() => upliftSeries(scores), [scores]);
  const [focus, setFocus] = useState<string | null>(null);
  const focused = series.find((s) => s.model === focus) ?? series[0] ?? null;
  // The share axis starts at 50 % when every line starts above it (most predictions have no uplift at all).
  const yMin = series.every((s) => (s.shares[0] ?? 0) >= 0.5) ? 0.5 : 0;

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Top-k uplift</h2>
        <span className="sub">best token F1 among the three candidates minus F1 of the first</span>
      </div>
      <div className="grid-align uplift">
        <StepChart
          series={series.map((s) => ({
            id: s.model,
            label: s.label,
            className: s.model === focused?.model ? 'series-focus' : 'series-ctx',
            front: s.model === focused?.model,
            n: s.result?.n ?? s.xs.length,
            xs: s.xs,
            shares: s.shares,
          }))}
          domain={[0, 1]}
          ticks={[0, 0.25, 0.5, 0.75, 1]}
          xLabel="uplift (best of 3 − top 1)"
          unit="predictions"
          yMin={yMin}
          caption={`ECDF of the top-k uplift per model${yMin > 0 ? '; the share axis starts at 50 %' : ''}`}
          legend={
            focused === null ? null : (
              <>
                <span className="legend-item">
                  <LineSwatch className="series-focus" />
                  {focused.label}
                </span>
                <span className="legend-item">
                  <LineSwatch className="series-ctx" />
                  the other {series.length - 1} models
                </span>
              </>
            )
          }
        />
        <div className="scroll-x">
          <table className="data">
            <thead>
              <tr>
                <th>Model</th>
                <th className="num">n</th>
                <th className="num">improved</th>
                <th className="num">share</th>
                <th className="num">mean uplift, 95 % interval</th>
                <th className="num">Holm p</th>
              </tr>
            </thead>
            <tbody>
              {series.map((s) => {
                const u = s.result;
                const on = s.model === focused?.model;
                return (
                  <tr key={s.model} className={on ? 'focus-row' : ''}>
                    <th scope="row" className="name">
                      <button type="button" className={on ? 'pick on' : 'pick'} aria-pressed={on} onClick={() => setFocus(s.model)}>
                        {s.label}
                      </button>
                    </th>
                    {u === null ? (
                      <td colSpan={5} className="absent">no uplift result</td>
                    ) : (
                      <>
                        <td className="num">{u.n}</td>
                        <td className="num">{u.n_improved}</td>
                        <td className="num strong">{formatShare(u.improved_share)}</td>
                        <td className="num levelcell">
                          <span className="big">{formatF1(u.mean_uplift)}</span>
                          <span className="small">{formatInterval(u.ci_lo, u.ci_hi, formatF1)}</span>
                        </td>
                        <td className="num">{formatP(u.p_holm)}</td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
      <p className="note">
        Each line is the share of a model's predictions whose uplift is at or below the value on the x axis; a line
        starts at the share with no uplift at all (the first candidate was already the best). Choose a model in the
        table to draw its line in front. Improved: predictions whose best candidate is not the first. Holm p: one-sided
        Wilcoxon signed-rank (best of 3 above top 1), adjusted over the models — near-trivial, since the best of three
        cannot be below the first.
      </p>
    </section>
  );
}

// ── D · per program ─────────────────────────────────────────────────────────

function ProgramPanel({ scores, route }: { scores: ScoresFile; route: Route }) {
  const [model, setModel] = useState<string>('');
  const order = useMemo(() => modelOrder(scores), [scores]);
  const labels = useMemo(() => modelLabels(scores), [scores]);
  const chosen = order.includes(model) ? model : null;
  const rows = useMemo(() => programTable(scores, chosen), [scores, chosen]);

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Per program</h2>
        <span className="sub">{chosen === null ? 'all models pooled' : labels.get(chosen)} · sorted by mean top-1 F1</span>
        <label className="pick-model">
          <span>Model</span>
          <select value={chosen ?? ''} onChange={(e) => setModel(e.target.value)}>
            <option value="">all models pooled</option>
            {order.map((id) => (
              <option key={id} value={id}>{labels.get(id)}</option>
            ))}
          </select>
        </label>
      </div>
      <figure className="chart">
        <div className="scroll-x">
          <table className="data program-scores">
            <thead>
              <tr>
                <th>Program</th>
                <th className="num">predictions</th>
                <th>
                  <span className="sr-only">bars, 0 to 1</span>
                </th>
                <th className="num">
                  <svg className="swatch" width="12" height="10" aria-hidden="true"><rect className="bar-top1" width="12" height="10" /></svg>
                  mean top-1 F1
                </th>
                <th className="num">
                  <svg className="swatch" width="12" height="10" aria-hidden="true"><rect className="bar-topk" x="0.5" y="0.5" width="11" height="9" /></svg>
                  mean best of 3
                </th>
                <th className="num">share with F1 0</th>
                <th className="num">exact</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr key={p.test_case}>
                  <th scope="row" className="name">
                    <a href={hrefFor({ ...route, view: 'function', program: p.test_case, fn: null })}>{p.test_case}</a>
                  </th>
                  <td className="num">{p.n}</td>
                  <td className="bar wide">
                    <svg className="hbar pairbar" aria-hidden="true">
                      <rect className="track" x="0" y="0" width="100%" height="14" />
                      <rect className="bar-top1" x="0" y="1" width={`${p.f1_mean * 100}%`} height="5" />
                      <rect className="bar-topk" x="0" y="8" width={`${p.topk_f1_mean * 100}%`} height="5" />
                    </svg>
                  </td>
                  <td className="num strong">{formatF1(p.f1_mean)}</td>
                  <td className="num">{formatF1(p.topk_f1_mean)}</td>
                  <td className="num">{formatShare(p.f1_zero_share)}</td>
                  <td className="num">{formatShare(p.exact_rate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <figcaption className="note">
          Mean top-1 token F1 (upper, solid bar) and mean best-of-3 F1 (lower, outlined bar) per program, on a scale from
          0 to 1, over {chosen === null ? 'the predictions of all models' : `the predictions of ${labels.get(chosen)}`}.
          The program name opens it in the Function view.
        </figcaption>
      </figure>
    </section>
  );
}

// ── The view ────────────────────────────────────────────────────────────────

function Loaded({ scores, bundle, route }: { scores: ScoresFile; bundle: Bundle; route: Route }) {
  // One cohort for the paired block of the table and for the pair panels.
  const [cohort, setCohort] = useState<PairedCohort>('all_levels');
  return (
    <>
      <ScoresHead scores={scores} />
      <ModelLevelPanel scores={scores} cohort={cohort} onCohort={setCohort} />
      <PairsPanel scores={scores} bundle={bundle} route={route} cohort={cohort} onCohort={setCohort} />
      <UpliftPanel scores={scores} />
      <ProgramPanel scores={scores} route={route} />
    </>
  );
}

/**
 * Model scores, exported by tools/rescore.py. The view selects, formats and
 * draws; every mean, interval, p-value, count and ECDF step is the file's.
 */
export function Metrics({ bundle, route, scores }: { bundle: Bundle; route: Route; scores: ScoresState }) {
  return (
    <div className="view">
      {scores.status === 'loading' && (
        <div className="state loading" role="status">
          <h2>Loading scores…</h2>
        </div>
      )}
      {scores.status === 'none' && (
        <section className="panel placeholder">
          <h2>Metrics</h2>
          <p className="placeholder-state">No scores exported for this dataset</p>
          <p>{scores.message}</p>
          <p className="note">Nothing statistical is computed in the browser, so without a scores file there is nothing to show here.</p>
        </section>
      )}
      {scores.status === 'invalid' && (
        <div className="state error" role="alert">
          <h2>The scores of this dataset cannot be used</h2>
          <p className="mono">{scores.message}</p>
          <p>Nothing is shown from a file that does not pass its check.</p>
        </div>
      )}
      {scores.status === 'ready' && <Loaded key={`${scores.entry.id}@${scores.entry.generated_at}`} scores={scores.scores} bundle={bundle} route={route} />}
    </div>
  );
}
