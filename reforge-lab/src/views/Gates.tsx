import { useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { Dispatch } from 'react';
import { AlignmentScatter } from '../components/AlignmentScatter.tsx';
import { EcdfChart } from '../components/EcdfChart.tsx';
import { FunnelChart } from '../components/FunnelChart.tsx';
import { formatRatio } from '../components/GateStrip.tsx';
import { LevelLine } from '../components/levels.tsx';
import { TierChip } from '../components/Tier.tsx';
import { YieldChart } from '../components/YieldChart.tsx';
import { LEVELS } from '../core/bundle.ts';
import type { Bundle, Tier } from '../core/bundle.ts';
import { VERDICTS, alignmentPoints, alignmentScatter, confidenceFunnel, overlapEcdfs, sharesBelow } from '../core/charts.ts';
import { GATES } from '../core/gates.ts';
import type { GateId } from '../core/gates.ts';
import { formatPercent, strongJoinSizes, thresholdMargin } from '../core/stats.ts';
import type { LevelYield, Transition } from '../core/stats.ts';
import { hrefFor } from '../state/data.ts';
import {
  THRESHOLDS,
  draftAfterInput,
  formatMargin,
  formatStrongJoinSizes,
  modifications,
  overlapOrderNote,
  resolveTransitionFilter,
  thresholdFieldView,
  transitionGroupId,
} from '../state/gateView.ts';
import type { GateViewAction, GateViewModel, GateViewState, ThresholdSpec } from '../state/gateView.ts';
import type { Route } from '../state/route.ts';

const MAX_TRANSITION_ROWS = 400;

interface Props {
  bundle: Bundle;
  route: Route;
  state: GateViewState;
  dispatch: Dispatch<GateViewAction>;
  model: GateViewModel;
}

// ── Controls ────────────────────────────────────────────────────────────────

function ThresholdField({
  spec,
  state,
  dispatch,
  children,
}: {
  spec: ThresholdSpec;
  state: GateViewState;
  dispatch: Dispatch<GateViewAction>;
  children?: ReactNode;
}) {
  const value = state.params[spec.key];
  const published = state.defaults[spec.key];
  // While typing, keep the text as typed; the state only takes finite numbers.
  const [draft, setDraft] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const id = `threshold-${spec.key}`;
  const changed = value !== published;
  const view = thresholdFieldView(spec.key, draft, value);

  return (
    <div className={changed ? 'field changed' : 'field'}>
      <label htmlFor={id}>{spec.label}</label>
      <span className="source">
        {spec.source} · published {published}
        {changed && (
          <button
            type="button"
            className="link"
            onClick={() => {
              setDraft(null);
              dispatch({ type: 'setThreshold', key: spec.key, value: published });
              input.current?.focus(); // this button disappears once the value is restored
            }}
          >
            restore
          </button>
        )}
      </span>
      <input
        id={id}
        ref={input}
        type="number"
        inputMode="decimal"
        min={spec.min}
        max={spec.max}
        step={spec.step}
        value={view.text}
        aria-invalid={view.invalid}
        aria-describedby={view.invalid ? `${id}-inuse` : undefined}
        onChange={(e) => {
          // Keep the text as typed only while it stands for the value in use;
          // an out-of-range entry shows the clamped value at once.
          setDraft(draftAfterInput(spec.key, e.target.value));
          dispatch({ type: 'setThreshold', key: spec.key, value: Number.parseFloat(e.target.value) });
        }}
        onBlur={() => setDraft(null)}
      />
      <input
        type="range"
        aria-label={`${spec.label} (slider)`}
        min={spec.min}
        max={spec.max}
        step={spec.step}
        value={value}
        onChange={(e) => {
          setDraft(null);
          dispatch({ type: 'setThreshold', key: spec.key, value: Number.parseFloat(e.target.value) });
        }}
      />
      {view.invalid && (
        <span id={`${id}-inuse`} className="inuse" role="status">
          not a number in range; using {view.inUse}
        </span>
      )}
      {children}
    </div>
  );
}

function Controls({ bundle, state, dispatch, model }: Pick<Props, 'bundle' | 'state' | 'dispatch' | 'model'>) {
  const mods = modifications(state);
  const alignMargin = useMemo(() => formatMargin(thresholdMargin(bundle, state.params, 'alignRatioMin')), [bundle, state.params]);
  const strongMargin = useMemo(() => formatMargin(thresholdMargin(bundle, state.params, 'strongOverlap')), [bundle, state.params]);
  const sizes = useMemo(
    () => formatStrongJoinSizes(strongJoinSizes(bundle.functions, model.current, state.scope)),
    [bundle, model.current, state.scope],
  );
  const orderNote = overlapOrderNote(state.params);
  const fails = (id: GateId) => model.matrix.reduce((n, level) => n + level.independent[id], 0);
  return (
    <aside className="panel controls" aria-label="Gate parameters">
      <div className="panel-head">
        <h2>Parameters</h2>
        {/* aria-disabled, not disabled: the button keeps focus after it has been used. */}
        <button type="button" className="btn" aria-disabled={mods.length === 0} onClick={() => dispatch({ type: 'reset' })}>
          Reset to published
        </button>
      </div>
      <p role="status" className={mods.length === 0 ? 'status ok' : 'status changed'}>
        {mods.length === 0 ? 'Published values.' : `${mods.length} setting${mods.length === 1 ? '' : 's'} changed.`}
      </p>

      <h3>Thresholds</h3>
      {THRESHOLDS.map((spec) => (
        <ThresholdField key={spec.key} spec={spec} state={state} dispatch={dispatch}>
          {spec.key === 'alignRatioMin' && <span className="readout">{alignMargin}</span>}
          {spec.key === 'strongOverlap' && (
            <>
              <span className="readout">{strongMargin}</span>
              <span className="readout">{sizes}</span>
            </>
          )}
          {spec.key === 'weakOverlap' && orderNote !== null && <span className="readout warn">{orderNote}</span>}
        </ThresholdField>
      ))}

      <h3>Gates</h3>
      <ul className="switches">
        {GATES.map((g) => {
          const on = state.params.enabled[g.id];
          const changed = on !== state.defaults.enabled[g.id];
          return (
            <li key={g.id} className={changed ? 'changed' : ''}>
              <label>
                <input type="checkbox" checked={on} onChange={() => dispatch({ type: 'toggleGate', id: g.id })} />
                <span className="gate-n">{g.n}</span>
                <span className="gate-label">
                  {g.label}
                  <span className="gate-test">{g.test}</span>
                </span>
              </label>
              <span className="gate-fails" title="Rows in scope on which this gate fails on its own">
                <span className="sr-only">fails on </span>
                {fails(g.id)}
                <span className="sr-only"> rows</span>
              </span>
            </li>
          );
        })}
      </ul>

      <h3>Tier rule</h3>
      <ul className="switches">
        <li className={state.params.tierRequiresName !== state.defaults.tierRequiresName ? 'changed' : ''}>
          <label>
            <input
              type="checkbox"
              checked={state.params.tierRequiresName}
              onChange={(e) => dispatch({ type: 'setTierRequiresName', value: e.target.checked })}
            />
            <span className="gate-label">
              A tier requires a ground-truth name
              <span className="gate-test">joiner v1.3; published v1.2 tiered nameless functions</span>
            </span>
          </label>
        </li>
      </ul>

      <p className="note">
        Not adjustable here, because their inputs are not in the artifacts: the address-join overlap itself and its
        near-tie rule (Ghidra candidates are not stored), and eligibility for gold. The alignment verdict is recomputed
        from the stored candidate list; the candidates and their ratios are taken as stored.
      </p>
    </aside>
  );
}

// ── Yield ───────────────────────────────────────────────────────────────────

function yieldParts(y: LevelYield, inventory: boolean): { gold: number; of: number; share: number | null } {
  return inventory
    ? { gold: y.goldInInventory, of: y.inventory, share: y.yieldInventory }
    : { gold: y.gold, of: y.eligible, share: y.yieldEligible };
}

function Delta({ from, to }: { from: number | null; to: number | null }) {
  if (from === null || to === null) return <td className="num muted">–</td>;
  const d = (to - from) * 100;
  if (Math.abs(d) < 0.05) return <td className="num muted">0.0</td>;
  return <td className={d > 0 ? 'num up' : 'num down'}>{`${d > 0 ? '+' : '−'}${Math.abs(d).toFixed(1)}`}</td>;
}

function YieldPanel({ state, dispatch, model }: Pick<Props, 'state' | 'dispatch' | 'model'>) {
  const inventory = state.denominator === 'inventory';
  const modified = modifications(state).length > 0;
  const outside = model.currentYield.reduce((n, y) => n + y.goldOutsideDenominator, 0);
  const share = (ys: LevelYield[]) => ys.map((y) => yieldParts(y, inventory).share);

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Yield</h2>
        <div className="seg" role="group" aria-label="Yield denominator">
          <button type="button" className={!inventory ? 'on' : ''} aria-pressed={!inventory} onClick={() => dispatch({ type: 'setDenominator', denominator: 'eligible' })}>
            eligible at this level
          </button>
          <button type="button" className={inventory ? 'on' : ''} aria-pressed={inventory} onClick={() => dispatch({ type: 'setDenominator', denominator: 'inventory' })}>
            fixed -O0 inventory
          </button>
        </div>
      </div>
      <div className="grid-chart tight">
        <YieldChart
          caption="GOLD yield per level: published parameters against the current settings"
          series={[
            { id: 'baseline', label: 'published parameters', className: 'series-baseline', values: share(model.baselineYield), annotate: modified ? 'below' : 'above' },
            ...(modified
              ? [{ id: 'current', label: 'current settings', className: 'series-current', values: share(model.currentYield), annotate: 'above' as const }]
              : []),
          ]}
        />
        <table className="data">
          <thead>
            <tr>
              <th rowSpan={2}>Level</th>
              <th colSpan={2} className="group">Published parameters</th>
              <th colSpan={3} className="group">Current settings</th>
            </tr>
            <tr>
              <th className="num group">GOLD / denominator</th>
              <th className="num">yield</th>
              <th className="num group">GOLD / denominator</th>
              <th className="num">yield</th>
              <th className="num">Δ points</th>
            </tr>
          </thead>
          <tbody>
            {LEVELS.map((level, i) => {
              const a = yieldParts(model.baselineYield[i]!, inventory);
              const b = yieldParts(model.currentYield[i]!, inventory);
              return (
                <tr key={level}>
                  <th scope="row">-{level}</th>
                  <td className="num group">{a.gold}/{a.of}</td>
                  <td className="num">{formatPercent(a.share)}</td>
                  <td className="num group">{b.gold}/{b.of}</td>
                  <td className="num strong">{formatPercent(b.share)}</td>
                  <Delta from={a.share} to={b.share} />
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {outside > 0 && (
        <p className="note warn">
          {outside} GOLD row{outside === 1 ? ' is' : 's are'} outside the denominator (not eligible for gold) and not
          counted in the yield. This only happens with gate 1 switched off.
        </p>
      )}
    </section>
  );
}

// ── Tier changes ────────────────────────────────────────────────────────────

function decidedBy(t: Transition, state: GateViewState): string {
  const parts = t.gates.map((id) => {
    const g = GATES.find((x) => x.id === id)!;
    const switched = state.params.enabled[id] !== state.defaults.enabled[id];
    return `gate ${g.n} ${g.label}${switched ? (state.params.enabled[id] ? ' (switched on)' : ' (switched off)') : ''}`;
  });
  if (t.alignVerdict) parts.push(`verdict ${t.alignVerdict[0] ?? '–'} → ${t.alignVerdict[1] ?? '–'}`);
  if (t.matchKind) parts.push(`address-join threshold: ${t.matchKind[0]} → ${t.matchKind[1]}`);
  if (t.nameRule) parts.push('name rule');
  return parts.join(' · ') || '–';
}

const tierName = (tier: Tier) => (tier === '' ? 'none' : tier);

function TransitionsPanel({ route, state, model }: Pick<Props, 'route' | 'state' | 'model'>) {
  const [filter, setFilter] = useState<string | null>(null);
  const groupId = transitionGroupId;
  const active = resolveTransitionFilter(filter, model.transitionGroups);
  // A filter whose group no longer exists is dropped, so it cannot come back unasked later.
  if (filter !== null && active === null) setFilter(null);
  const rows = model.transitions.filter((t) => active === null || groupId(t.from, t.to) === active);
  const shown = rows.slice(0, MAX_TRANSITION_ROWS);

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Tier changes</h2>
        <span className="sub">
          {model.transitions.length} function row{model.transitions.length === 1 ? '' : 's'} against the published parameters
        </span>
      </div>
      {model.transitions.length === 0 ? (
        <p className="empty">No function changes tier under these settings.</p>
      ) : (
        <>
          <div className="groupchips" role="group" aria-label="Filter by tier change">
            <button type="button" className={active === null ? 'on' : ''} aria-pressed={active === null} onClick={() => setFilter(null)}>
              all <b>{model.transitions.length}</b>
            </button>
            {model.transitionGroups.map((g) => {
              const id = groupId(g.from, g.to);
              return (
                <button key={id} type="button" className={active === id ? 'on' : ''} aria-pressed={active === id} onClick={() => setFilter(active === id ? null : id)}>
                  {tierName(g.from)} → {tierName(g.to)} <b>{g.count}</b>
                </button>
              );
            })}
          </div>
          <div className="scroll">
            <table className="data">
              <thead>
                <tr>
                  <th>Program</th>
                  <th>Function</th>
                  <th>Level</th>
                  <th>From</th>
                  <th>To</th>
                  <th>Decided by</th>
                  <th className="num">bytes</th>
                  <th className="num">address overlap</th>
                  <th className="num">align ratio</th>
                  <th className="num">candidates</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((t) => (
                  <tr key={t.row.key}>
                    <td className="muted">{t.row.test_case}</td>
                    <td className="name">
                      <a href={hrefFor({ ...route, view: 'function', program: t.row.test_case, fn: t.row.stable_key ?? `row:${t.row.key}` })}>
                        {t.row.dwarf_function_name ?? <i>no name · {t.row.dwarf_function_id}</i>}
                      </a>
                    </td>
                    <td>-{t.row.opt}</td>
                    <td><TierChip tier={t.from} /></td>
                    <td><TierChip tier={t.to} /></td>
                    <td>{decidedBy(t, state)}</td>
                    <td className="num">{t.row.dwarf_total_range_bytes}</td>
                    <td className="num">{formatRatio(t.row.pc_overlap_ratio)}</td>
                    <td className="num">{formatRatio(t.row.align_overlap_ratio)}</td>
                    <td className="num">{t.row.align_n_candidates ?? '–'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > shown.length && (
            <p className="note">Showing the first {shown.length} of {rows.length} rows; filter by tier change to narrow the list.</p>
          )}
        </>
      )}
    </section>
  );
}

// ── Failure matrix ──────────────────────────────────────────────────────────

function Count({ n, className = '' }: { n: number; className?: string }) {
  return <td className={`num ${className} ${n === 0 ? 'zero' : ''}`}>{n}</td>;
}

function MatrixPanel({ state, dispatch, model }: Pick<Props, 'state' | 'dispatch' | 'model'>) {
  const m = model.matrix;
  const sum = (pick: (l: (typeof m)[number]) => number) => m.reduce((n, l) => n + pick(l), 0);
  const totalRows = sum((l) => l.rows);

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Gate failures</h2>
        <div className="seg" role="group" aria-label="Rows counted">
          <button type="button" className={state.scope === 'eligible' ? 'on' : ''} aria-pressed={state.scope === 'eligible'} onClick={() => dispatch({ type: 'setScope', scope: 'eligible' })}>
            rows eligible for gold
          </button>
          <button type="button" className={state.scope === 'all' ? 'on' : ''} aria-pressed={state.scope === 'all'} onClick={() => dispatch({ type: 'setScope', scope: 'all' })}>
            all rows
          </button>
        </div>
      </div>
      <p className="note legend-note">
        <b>fails</b>: the gate fails when evaluated on its own. <b>alone</b>: it is the only gate that fails on that
        row, so it alone decides. <b>logged</b>: it is the first failing gate in ladder order — the only thing the
        pipeline records, as <code>hc_reject_reason</code>.
      </p>
      <div className="scroll-x">
        <table className="data matrix">
          <thead>
            <tr>
              <th rowSpan={2} colSpan={2}>Gate</th>
              {LEVELS.map((level) => (
                <th key={level} colSpan={3} className="group">-{level}</th>
              ))}
              <th colSpan={3} className="group">All levels</th>
            </tr>
            <tr>
              {[...LEVELS, 'all'].map((level) => [
                <th key={`${level}f`} className="num group">fails</th>,
                <th key={`${level}s`} className="num">alone</th>,
                <th key={`${level}l`} className="num logged">logged</th>,
              ])}
            </tr>
          </thead>
          <tbody>
            {GATES.map((g) => {
              const off = !state.params.enabled[g.id];
              const never = sum((l) => l.independent[g.id]) === 0;
              return (
                <tr key={g.id} className={off ? 'gate-off' : ''}>
                  <td className="num gate-n">{g.n}</td>
                  <th scope="row" className="name">
                    {g.label}
                    {off && <span className="tag off">off</span>}
                    {never && <span className="tag">never fails</span>}
                  </th>
                  {m.map((l) => [
                    <Count key={`${l.level}f`} n={l.independent[g.id]} className="group" />,
                    <Count key={`${l.level}s`} n={l.sole[g.id]} />,
                    <Count key={`${l.level}l`} n={l.firstFailing[g.id]} className="logged" />,
                  ])}
                  <Count n={sum((l) => l.independent[g.id])} className="group strong" />
                  <Count n={sum((l) => l.sole[g.id])} className="strong" />
                  <Count n={sum((l) => l.firstFailing[g.id])} className="logged strong" />
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" colSpan={2}>No gate fails</th>
              {m.map((l) => (
                <td key={l.level} colSpan={3} className="num group">{l.allPass}</td>
              ))}
              <td colSpan={3} className="num group strong">{sum((l) => l.allPass)}</td>
            </tr>
            <tr>
              <th scope="row" colSpan={2}>Rows counted</th>
              {m.map((l) => (
                <td key={l.level} colSpan={3} className="num group">{l.rows}</td>
              ))}
              <td colSpan={3} className="num group strong">{totalRows}</td>
            </tr>
          </tfoot>
        </table>
      </div>

      <h3>Rows by the exact set of gates that fail</h3>
      <table className="data patterns">
        <thead>
          <tr>
            <th>Failing gates</th>
            {LEVELS.map((level) => (
              <th key={level} className="num">-{level}</th>
            ))}
            <th className="num">All levels</th>
          </tr>
        </thead>
        <tbody>
          {model.patterns.map((p) => (
            <tr key={p.gates.join('+') || 'none'}>
              <th scope="row" className="name">
                <span className="gates" aria-hidden="true">
                  {GATES.map((g) => (
                    <span key={g.id} className={p.gates.includes(g.id) ? 'gate fail' : 'gate pass'}>{g.n}</span>
                  ))}
                </span>
                {p.gates.length === 0
                  ? 'none — all eight pass'
                  : p.gates.map((id) => GATES.find((g) => g.id === id)!.label).join(' + ')}
              </th>
              {LEVELS.map((level) => (
                <Count key={level} n={p.byLevel[level]} />
              ))}
              <Count n={p.total} className="strong" />
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

// ── Confidence funnel ───────────────────────────────────────────────────────

function FunnelPanel({ bundle, state, model }: Pick<Props, 'bundle' | 'state' | 'model'>) {
  const rows = bundle.functions;
  // Both funnels are read off gate results the view already holds.
  const funnel = useMemo(() => confidenceFunnel(rows, model.current, state.params.enabled), [rows, model.current, state.params.enabled]);
  const baseline = useMemo(() => confidenceFunnel(rows, model.baseline, state.defaults.enabled), [rows, model.baseline, state.defaults.enabled]);
  const modified = modifications(state).length > 0;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Confidence funnel</h2>
        <span className="sub">rows eligible for gold, in ladder order · {modified ? 'current settings against published' : 'published parameters'}</span>
      </div>
      <FunnelChart funnel={funnel} baseline={baseline} modified={modified} />
    </section>
  );
}

// ── Alignment (stage 3) ─────────────────────────────────────────────────────

/** A signed difference in counts. No colour: more NO_MATCH is not "up". */
function Change({ from, to }: { from: number; to: number }) {
  const d = to - from;
  if (d === 0) return <td className="num muted">0</td>;
  return <td className="num strong">{`${d > 0 ? '+' : '−'}${Math.abs(d)}`}</td>;
}

function AlignmentPanel({ bundle, route, state, model }: Pick<Props, 'bundle' | 'route' | 'state' | 'model'>) {
  // The points and their distribution depend on the bundle only; the verdicts come from the gate results.
  const points = useMemo(() => alignmentPoints(bundle), [bundle]);
  const ecdfs = useMemo(() => overlapEcdfs(points), [points]);
  const scatter = useMemo(() => alignmentScatter(points, model.current, model.baseline), [points, model.current, model.baseline]);
  const threshold = state.params.alignMatchThreshold;
  const published = state.defaults.alignMatchThreshold;
  const moved = threshold !== published;
  const below = sharesBelow(ecdfs, threshold);
  const belowPublished = sharesBelow(ecdfs, published);

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Alignment</h2>
        <span className="sub">
          stage 3 · {points.length} alignment pairs · verdicts recomputed under the current settings
          {scatter.changed > 0 && ` · ${scatter.changed} differ from the published parameters`}
        </span>
      </div>
      <div className="grid-align">
        <div>
          <AlignmentScatter scatter={scatter} rows={bundle.functions} route={route} threshold={threshold} baselineThreshold={published} />
          <table className="data">
            <thead>
              <tr>
                <th>Verdict, current settings</th>
                {LEVELS.map((level) => (
                  <th key={level} className="num">-{level}</th>
                ))}
                <th className="num">All levels</th>
                <th className="num group">published</th>
                <th className="num">Δ</th>
              </tr>
            </thead>
            <tbody>
              {VERDICTS.map((verdict) => (
                <tr key={verdict}>
                  <th scope="row">{verdict}</th>
                  {LEVELS.map((level) => (
                    <td key={level} className={scatter.verdicts[verdict][level] === 0 ? 'num zero' : 'num'}>{scatter.verdicts[verdict][level]}</td>
                  ))}
                  <td className="num strong">{scatter.verdicts[verdict].all}</td>
                  <td className="num group">{scatter.baselineVerdicts[verdict].all}</td>
                  <Change from={scatter.baselineVerdicts[verdict].all} to={scatter.verdicts[verdict].all} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div>
          <EcdfChart
            ecdfs={ecdfs}
            domain={[0, 1]}
            ticks={[0, 0.25, 0.5, 0.75, 1]}
            xLabel="overlap ratio of the best candidate"
            unit="pairs"
            caption="ECDF of the overlap ratio per level, with the MATCH threshold"
            markers={[
              ...(moved ? [{ x: published, label: `published ${published}`, kind: 'baseline' as const }] : []),
              { x: threshold, label: `threshold ${threshold}`, kind: 'current' as const },
            ]}
          />
          <table className="data">
            <thead>
              <tr>
                <th rowSpan={2}>Level</th>
                <th rowSpan={2} className="num">pairs</th>
                <th colSpan={2} className="group">ratio below {threshold}</th>
                {moved && <th colSpan={2} className="group">below published {published}</th>}
              </tr>
              <tr>
                <th className="num group">pairs</th>
                <th className="num">share</th>
                {moved && [
                  <th key="n" className="num group">pairs</th>,
                  <th key="s" className="num">share</th>,
                ]}
              </tr>
            </thead>
            <tbody>
              {below.map((s, i) => (
                <tr key={s.level}>
                  <th scope="row">
                    <LevelLine level={s.level} /> -{s.level}
                  </th>
                  <td className="num">{s.n}</td>
                  <td className="num group">{s.below}</td>
                  <td className="num strong">{formatPercent(s.share)}</td>
                  {moved && [
                    <td key="n" className="num group">{belowPublished[i]!.below}</td>,
                    <td key="s" className="num">{formatPercent(belowPublished[i]!.share)}</td>,
                  ]}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <p className="note">
        Both charts show every alignment pair with its stored best candidate; only the verdict is recomputed. The line is
        the stage-3 MATCH threshold and follows its control. A pair below it is NO_MATCH; one at or above it is MATCH
        unless another candidate lies within the near-tie epsilon, which makes it AMBIGUOUS; a near-tie that is a
        header replication is AMBIGUOUS at any ratio. Near-ties have no line in this plane. Below means strictly below,
        as in the pipeline.
      </p>
    </section>
  );
}

/** Thresholds and switches on the left; what they do to the corpus on the right. */
export function Gates({ bundle, route, state, dispatch, model }: Props) {
  return (
    <div className="view gates-view" data-dataset={bundle.dataset.id}>
      <Controls bundle={bundle} state={state} dispatch={dispatch} model={model} />
      <div className="results">
        <YieldPanel state={state} dispatch={dispatch} model={model} />
        <TransitionsPanel route={route} state={state} model={model} />
        <FunnelPanel bundle={bundle} state={state} model={model} />
        <MatrixPanel state={state} dispatch={dispatch} model={model} />
        <AlignmentPanel bundle={bundle} route={route} state={state} model={model} />
      </div>
    </div>
  );
}
