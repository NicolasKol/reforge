import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { CodeBlock } from '../components/CodeBlock.tsx';
import { GateStrip, formatRatio, gateValue } from '../components/GateStrip.tsx';
import { TierChip, tierClass } from '../components/Tier.tsx';
import { LEVELS, asTier, resolveSourceFile } from '../core/bundle.ts';
import type { AlignmentEntry, Bundle, JoinedRow, Level, Program, TsFunction } from '../core/bundle.ts';
import { GATES } from '../core/gates.ts';
import type { GateResult } from '../core/gates.ts';
import { formatF1, kindLabel, modelLabels, scoreIndex } from '../core/metrics.ts';
import { functionIdentities } from '../core/stats.ts';
import type { FunctionIdentity } from '../core/stats.ts';
import { hrefFor, navigate } from '../state/data.ts';
import { modifications } from '../state/gateView.ts';
import type { GateViewModel, GateViewState } from '../state/gateView.ts';
import type { Route } from '../state/route.ts';
import { functionNotice } from '../state/routeNotice.ts';
import type { ScoresState } from '../state/scoresState.ts';

interface Props {
  bundle: Bundle;
  route: Route;
  state: GateViewState;
  model: GateViewModel;
  scores: ScoresState;
}

/** One DWARF entry of the function at one level, or the level's absence. */
interface Column {
  level: Level;
  /** Index into bundle.functions; null when the function has no DWARF entry at this level. */
  index: number | null;
  /** 1-based position among several entries at the same level; 0 when it is the only one. */
  instance: number;
}

function columnsOf(fn: FunctionIdentity): Column[] {
  return LEVELS.flatMap((level): Column[] => {
    const indices = fn.rows[level];
    if (indices.length === 0) return [{ level, index: null, instance: 0 }];
    return indices.map((index, i) => ({ level, index, instance: indices.length > 1 ? i + 1 : 0 }));
  });
}

function baseName(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1);
}

/** The Tree-sitter function whose source span contains the DWARF declaration. */
function sourceFunction(program: Program, fn: FunctionIdentity): TsFunction | null {
  if (fn.declFile === null || fn.declLine === null) return null;
  return (
    program.ts_functions.find(
      (f) => f.origin !== null && f.origin.file === fn.declFile && f.origin.start_line <= fn.declLine! && fn.declLine! <= f.origin.end_line,
    ) ?? null
  );
}

// ── Left: program and function list ─────────────────────────────────────────

function FunctionList({
  bundle,
  route,
  program,
  identities,
  selected,
  model,
}: {
  bundle: Bundle;
  route: Route;
  program: Program;
  identities: FunctionIdentity[];
  selected: FunctionIdentity | null;
  model: GateViewModel;
}) {
  const [query, setQuery] = useState('');
  const [showDeclarations, setShowDeclarations] = useState(false);
  const withCode = identities.filter((f) => f.hasCode);
  const pool = showDeclarations ? identities : withCode;
  const q = query.trim().toLowerCase();
  const visible = q === '' ? pool : pool.filter((f) => (f.name ?? '').toLowerCase().includes(q));

  return (
    <aside className="panel fn-list" aria-label="Functions">
      <label className="stack">
        <span>Program</span>
        <select value={program.test_case} onChange={(e) => navigate({ ...route, program: e.target.value, fn: null })}>
          {bundle.programs.map((p) => (
            <option key={p.test_case} value={p.test_case}>{p.test_case}</option>
          ))}
        </select>
      </label>
      <label className="stack">
        <span>Function</span>
        <input type="search" placeholder="filter by name" value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
      <label className="check">
        <input type="checkbox" checked={showDeclarations} onChange={(e) => setShowDeclarations(e.target.checked)} />
        include declarations without code ({identities.length - withCode.length})
      </label>
      <p className="sub">
        {visible.length} of {pool.length} · squares: tier at -O0 … -O3
      </p>
      <ul className="fn-items">
        {visible.map((f) => {
          // Per level: the best tier among the entries, or null when the function is absent.
          const perLevel = LEVELS.map((level) => {
            const indices = f.rows[level];
            if (indices.length === 0) return { level, best: null, entries: 0 };
            const tiers = indices.map((i) => model.current[i]!.tier);
            return { level, best: (['GOLD', 'SILVER', 'BRONZE', ''] as const).find((t) => tiers.includes(t))!, entries: indices.length };
          });
          const describe = (l: (typeof perLevel)[number]) =>
            `-${l.level}: ${l.best === null ? 'no DWARF entry' : l.best || 'no tier'}${l.entries > 1 ? ` (${l.entries} entries)` : ''}`;
          return (
          <li key={f.id}>
            <a
              className={selected?.id === f.id ? 'fn-item active' : 'fn-item'}
              aria-current={selected?.id === f.id ? 'true' : undefined}
              href={hrefFor({ ...route, program: program.test_case, fn: f.id })}
            >
              <span className="fn-name">{f.name ?? <i>no name</i>}</span>
              <span className="dots" aria-hidden="true">
                {perLevel.map((l) => (
                  <span key={l.level} className={l.best === null ? 'dot absent' : `dot ${tierClass(l.best)}`} title={describe(l)}>
                    {l.best === null ? '' : l.best === '' ? '·' : l.best[0]}
                  </span>
                ))}
              </span>
              <span className="sr-only">{perLevel.map(describe).join(', ')}</span>
              <span className="fn-decl">
                {f.declFile ? `${baseName(f.declFile)}:${f.declLine ?? '?'}` : 'no declaration'}
              </span>
            </a>
          </li>
          );
        })}
      </ul>
      {visible.length === 0 && <p className="empty">No function matches.</p>}
    </aside>
  );
}

// ── Right: one function across levels ───────────────────────────────────────

function Mark({ pass, off }: { pass: boolean; off: boolean }) {
  return (
    <span className={`mark ${pass ? 'pass' : 'fail'}${off ? ' off' : ''}`}>
      {pass ? '✓' : '✕'}
      <span className="sr-only">{pass ? 'passes' : 'fails'}{off ? ', gate switched off' : ''}</span>
    </span>
  );
}

function SummaryTable({ bundle, columns, state, model }: { bundle: Bundle; columns: Column[]; state: GateViewState; model: GateViewModel }) {
  const modified = modifications(state).length > 0;
  const cell = (render: (row: JoinedRow, result: GateResult, baseline: GateResult) => ReactNode) =>
    columns.map((c, i) => {
      if (c.index === null) return <td key={i} className="absent">–</td>;
      return <td key={i}>{render(bundle.functions[c.index]!, model.current[c.index]!, model.baseline[c.index]!)}</td>;
    });
  const line = (label: ReactNode, render: (row: JoinedRow, result: GateResult, baseline: GateResult) => ReactNode, cls = '', key?: string) => (
    <tr key={key} className={cls}>
      <th scope="row">{label}</th>
      {cell(render)}
    </tr>
  );
  const tags = (list: string[]) => (list.length === 0 ? <span className="muted">none</span> : list.join(', '));

  return (
    <div className="scroll-x">
      <table className="data summary">
        <thead>
          <tr>
            <th><span className="sr-only">Property</span></th>
            {columns.map((c, i) => (
              <th key={i} className={c.index === null ? 'absent' : ''}>
                -{c.level}
                {c.instance > 0 && <span className="sub"> · entry {c.instance}</span>}
                {c.index === null && <span className="sub"> · no DWARF entry</span>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {line('Tier (stored)', (row) => <TierChip tier={asTier(row.confidence_tier)} />)}
          {modified && line('Tier (current settings)', (_row, res) => <TierChip tier={res.tier} />, 'modified')}
          {line('Gates', (row, res) => <GateStrip row={row} result={res} params={state.params} />)}
          {line('Logged reason (stored)', (row) => row.hc_reject_reason ?? <span className="muted">none</span>)}
          {modified && line('Logged reason (current)', (_row, res) => res.rejectReason ?? <span className="muted">none</span>, 'modified')}
          <tr className="section"><th colSpan={columns.length + 1}>Each gate on its own{modified ? ' (current settings)' : ''}</th></tr>
          {GATES.map((g) =>
            line(
              <>
                <span className="gate-n">{g.n}</span> {g.label}
                {!state.params.enabled[g.id] && <span className="tag off">off</span>}
              </>,
              (row, res) => (
                <>
                  <Mark pass={res.pass[g.id]} off={!state.params.enabled[g.id]} /> {gateValue(row, res, state.params, g.id)}
                </>
              ),
              'gate-row',
              g.id,
            ),
          )}
          <tr className="section"><th colSpan={columns.length + 1}>Ground truth and join</th></tr>
          {line('Eligible for gold', (row) => (row.eligible_for_gold ? 'yes' : <span className="muted">no</span>))}
          {line('DWARF entry', (row) => <code>{row.dwarf_function_id}</code>)}
          {line('Size in DWARF', (row) => (row.dwarf_total_range_bytes > 0 ? `${row.dwarf_total_range_bytes} bytes` : <span className="muted">no address range</span>))}
          {line('Address overlap', (row) =>
            row.ghidra_func_id === null ? <span className="muted">{row.ghidra_match_kind}</span> : `${row.pc_overlap_bytes}/${row.dwarf_total_range_bytes} bytes · ${formatRatio(row.pc_overlap_ratio)}`,
          )}
          {line('Ghidra function', (row) => (row.ghidra_name ? <code>{row.ghidra_name}</code> : <span className="muted">none</span>))}
          {line('Alignment reasons', (row) => tags(row.align_reason_tags))}
          <tr className="section"><th colSpan={columns.length + 1}>Size and complexity of the decompiled function</th></tr>
          {line('Instructions', (row) => (row.ghidra_func_id ? row.asm_insn_count : <span className="muted">–</span>))}
          {line('Decompiled lines', (row) => (row.ghidra_func_id ? row.loc_decompiled : <span className="muted">–</span>))}
          {line('Cyclomatic complexity', (row) => (row.ghidra_func_id ? row.cyclomatic : <span className="muted">–</span>))}
          {line('Basic blocks · edges', (row) => (row.bb_count === null ? <span className="muted">–</span> : `${row.bb_count} · ${row.edge_count ?? '–'}`))}
          {line('Variables · temporaries', (row) => (row.ghidra_func_id ? `${row.total_vars_in_func} · ${row.temp_var_count}` : <span className="muted">–</span>))}
          {line('Decompiler warnings', (row) => tags(row.warning_tags))}
          {line('Quality flags', (row) => tags(row.decompiler_quality_flags))}
        </tbody>
      </table>
    </div>
  );
}

function SourcePanel({ program, fn }: { program: Program; fn: FunctionIdentity }) {
  const [asParsed, setAsParsed] = useState(false);
  const ts = sourceFunction(program, fn);
  const declared = fn.declFile ? `${fn.declFile}:${fn.declLine ?? '?'}` : null;

  let body: ReactNode;
  if (ts !== null && ts.origin !== null) {
    const file = resolveSourceFile(program, ts.origin.file);
    if (asParsed || file === null) {
      body = <CodeBlock label="Function text as parsed by Tree-sitter" text={ts.text} firstLine={ts.start_line + 1} />;
    } else {
      const lines = file.text.split('\n');
      const from = Math.max(1, ts.origin.start_line - 2);
      const to = Math.min(lines.length, ts.origin.end_line + 2);
      body = (
        <CodeBlock
          label={`Source of ${fn.name ?? 'function'} in ${file.path}`}
          text={lines.slice(from - 1, to).join('\n')}
          firstLine={from}
          highlight={[ts.origin.start_line, ts.origin.end_line]}
        />
      );
    }
  } else {
    const file = resolveSourceFile(program, fn.declFile);
    if (file !== null && fn.declLine !== null) {
      const lines = file.text.split('\n');
      const from = Math.max(1, fn.declLine - 3);
      const to = Math.min(lines.length, fn.declLine + 8);
      body = (
        <>
          <p className="note">No Tree-sitter function contains this declaration; showing the lines around it.</p>
          <CodeBlock label={`Lines around the declaration in ${file.path}`} text={lines.slice(from - 1, to).join('\n')} firstLine={from} highlight={[fn.declLine, fn.declLine]} />
        </>
      );
    } else {
      body = (
        <p className="empty">
          {declared ? `Declared at ${declared}, outside this program's sources.` : 'No declaration is recorded for this DWARF entry, so there is no source to show.'}
        </p>
      );
    }
  }

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Source</h2>
        {ts !== null && ts.origin !== null && (
          <div className="seg" role="group" aria-label="Source form">
            <button type="button" className={!asParsed ? 'on' : ''} aria-pressed={!asParsed} onClick={() => setAsParsed(false)}>
              source file
            </button>
            <button type="button" className={asParsed ? 'on' : ''} aria-pressed={asParsed} onClick={() => setAsParsed(true)}>
              as parsed (.i)
            </button>
          </div>
        )}
      </div>
      {ts !== null && ts.origin !== null && (
        <p className="sub">
          {asParsed
            ? `${baseName(ts.tu_path)} lines ${ts.start_line + 1}–${ts.end_line + 1}, bytes ${ts.start_byte}–${ts.end_byte} (macros expanded)`
            : `${ts.origin.file.slice(ts.origin.file.lastIndexOf('/src/') + 5)} lines ${ts.origin.start_line}–${ts.origin.end_line} · Tree-sitter verdict ${ts.verdict}`}
        </p>
      )}
      {body}
    </section>
  );
}

function CandidateTable({ row, entry }: { row: JoinedRow; entry: AlignmentEntry | undefined }) {
  if (entry === undefined) return <p className="empty">No stage-3 alignment entry.</p>;
  if (entry.kind === 'non_target') {
    return (
      <p className="empty">
        Not aligned: oracle verdict {entry.dwarf_verdict}
        {entry.dwarf_reasons.length > 0 ? ` (${entry.dwarf_reasons.join(', ')})` : ''}.
      </p>
    );
  }
  if (entry.candidates.length === 0) return <p className="empty">No source function shares a line with this function.</p>;
  const best = entry.candidates[0]!;
  const otherName = row.dwarf_function_name !== null && best.function_name !== row.dwarf_function_name;
  return (
    <>
      <table className="data candidates">
        <thead>
          <tr>
            <th>#</th>
            <th>Source function</th>
            <th>Translation unit</th>
            <th className="num">overlap ratio</th>
            <th className="num">lines</th>
          </tr>
        </thead>
        <tbody>
          {entry.candidates.map((c, i) => (
            <tr key={c.ts_func_id} className={i === 0 ? 'best' : ''}>
              <td className="num">{i + 1}</td>
              <td className="name">
                {c.function_name ?? <i>unnamed</i>}
                {i === 0 && <span className="tag">best</span>}
              </td>
              <td className="muted">{baseName(c.tu_path)}</td>
              <td className="num">{formatRatio(c.overlap_ratio)}</td>
              <td className="num">{c.overlap_count}/{entry.total_count}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {otherName && (
        <p className="note warn">
          The best candidate is <code>{best.function_name ?? 'unnamed'}</code>, not <code>{row.dwarf_function_name}</code>.
        </p>
      )}
    </>
  );
}

function ColumnHead({ c }: { c: Column }) {
  return (
    <h3>
      -{c.level}
      {c.instance > 0 && <span className="sub"> · entry {c.instance}</span>}
    </h3>
  );
}

function Detail({
  bundle,
  program,
  fn,
  state,
  model,
  scores,
}: {
  bundle: Bundle;
  program: Program;
  fn: FunctionIdentity;
  state: GateViewState;
  model: GateViewModel;
  scores: ScoresState;
}) {
  // Scores are joined to rows by (key, model), never by stable key.
  const loadedScores = scores.status === 'ready' ? scores.scores : null;
  const scoreOf = useMemo(() => (loadedScores === null ? null : scoreIndex(loadedScores)), [loadedScores]);
  const labels = useMemo(() => (loadedScores === null ? null : modelLabels(loadedScores)), [loadedScores]);
  const columns = columnsOf(fn);
  const present = columns.filter((c): c is Column & { index: number } => c.index !== null);
  const models = bundle.predictions.models;
  const anyPrediction = present.some((c) => bundle.predictions.by_key[bundle.functions[c.index]!.key] !== undefined);

  return (
    <div className="fn-detail">
      <section className="panel">
        <div className="panel-head">
          <h2 className="fn-title">{fn.name ?? 'Function without a ground-truth name'}</h2>
          <span className="sub">
            {fn.declFile ? `${fn.declFile}:${fn.declLine ?? '?'}` : 'no declaration recorded'} · {present.length} DWARF{' '}
            {present.length === 1 ? 'entry' : 'entries'} across {new Set(present.map((c) => c.level)).size} of {LEVELS.length} levels
          </span>
        </div>
        {fn.name === null && (
          <p className="note warn">
            This DWARF entry has no name and no declaration, so it cannot be matched to entries at other levels and is
            shown on its own.
          </p>
        )}
        <SummaryTable bundle={bundle} columns={columns} state={state} model={model} />
      </section>

      <div className="grid-2">
        <SourcePanel key={fn.id} program={program} fn={fn} />
        <section className="panel">
          <div className="panel-head">
            <h2>Alignment candidates</h2>
            <span className="sub">source functions sharing line-table rows with the binary function, best first</span>
          </div>
          {present.map((c) => {
            const row = bundle.functions[c.index]!;
            const entry = bundle.alignment[row.key];
            return (
              <div key={row.key} className="candidate-block">
                <ColumnHead c={c} />
                <p className="sub">
                  verdict {model.current[c.index]!.alignVerdict ?? '–'}
                  {entry?.kind === 'pair' && entry.reasons.length > 0 ? ` · ${entry.reasons.join(', ')}` : ''}
                </p>
                <CandidateTable row={row} entry={entry} />
              </div>
            );
          })}
        </section>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>Decompiled C</h2>
          <span className="sub">Ghidra output on the stripped binary, as the models saw it</span>
        </div>
        <div className="code-columns" style={{ gridTemplateColumns: `repeat(${columns.length}, minmax(250px, 1fr))` }}>
          {columns.map((c, i) => {
            if (c.index === null) {
              return (
                <div key={i} className="code-column">
                  <ColumnHead c={c} />
                  <p className="empty">No DWARF entry at this level.</p>
                </div>
              );
            }
            const row = bundle.functions[c.index]!;
            const d = bundle.decompiled[row.key];
            return (
              <div key={i} className="code-column">
                <ColumnHead c={c} />
                {d === undefined ? (
                  <p className="empty">No Ghidra function joined ({row.ghidra_match_kind}).</p>
                ) : (
                  <>
                    <p className="sub">
                      <code>{d.name}</code> at {d.entry_hex} · {d.size_bytes ?? '–'} bytes · {d.c_line_count ?? '–'} lines
                    </p>
                    {d.c_raw === null ? (
                      <p className="empty">Ghidra produced no C for this function ({d.verdict}).</p>
                    ) : (
                      <CodeBlock label={`Decompiled C at -${c.level}`} text={d.c_raw.replace(/^\n+/, '')} />
                    )}
                  </>
                )}
              </div>
            );
          })}
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Names proposed by the models</h2>
          <span className="sub">
            true name: <code>{fn.name ?? 'unknown'}</code> · three candidates per model, in the model's order
          </span>
        </div>
        {scores.status === 'ready' ? (
          <p className="note score-note">
            <span className={scores.scores.kind === 'rescored' ? 'badge replay' : 'badge published'}>{kindLabel(scores.scores.kind)}</span>{' '}
            Under each answer: token F1 of the first name, and the best F1 among the three (its name in bold).{' '}
            {scores.scores.kind === 'rescored'
              ? 'Scored again against the true name above; no model was called.'
              : 'As the pipeline stored them, uncorrected: where a score was taken against an empty name or another function\'s name, the cell says so.'}
          </p>
        ) : (
          <p className="note pending">
            {scores.status === 'loading' && 'Scores: loading…'}
            {scores.status === 'none' && `Scores: none. ${scores.message}`}
            {scores.status === 'invalid' && `Scores: not shown, the scores file cannot be used. ${scores.message}`}
          </p>
        )}
        {!anyPrediction ? (
          <p className="empty">No model was asked about this function. {bundle.dataset.kind === 'in-memory-replay' ? 'Predictions were collected against the published tiers, not the replay tiers.' : 'Only functions with a published tier were sent to the models.'}</p>
        ) : (
          <div className="scroll-x">
            <table className="data predictions">
              <thead>
                <tr>
                  <th>Model</th>
                  {columns.map((c, i) => (
                    <th key={i}>
                      -{c.level}
                      {c.instance > 0 && <span className="sub"> · entry {c.instance}</span>}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {models.map((m) => (
                  <tr key={m}>
                    <th scope="row" className="name" title={m}>{labels?.get(m) ?? m}</th>
                    {columns.map((c, i) => {
                      if (c.index === null) return <td key={i} className="absent">–</td>;
                      const row = bundle.functions[c.index]!;
                      const p = bundle.predictions.by_key[row.key]?.[m];
                      if (p === undefined) return <td key={i} className="muted">not asked</td>;
                      const s = scoreOf?.(row.key, m);
                      const scoreLine = s === undefined ? null : (
                        <span className="score">
                          F1 {formatF1(s.f1_top1)} · best of 3 {formatF1(s.f1_topk)}
                          {s.exact_top1 && <span className="tag">exact</span>}
                          {s.ground_truth === '' && <span className="tag off">scored against an empty name</span>}
                          {s.ground_truth !== '' && s.ground_truth !== row.dwarf_function_name && (
                            <span className="tag off">scored against {s.ground_truth}</span>
                          )}
                        </span>
                      );
                      if (p.names.every((n) => n === '')) {
                        return (
                          <td key={i} className="muted">
                            no usable answer{p.parse_error ? ` (${p.parse_error})` : ''}
                            {scoreLine}
                          </td>
                        );
                      }
                      return (
                        <td key={i}>
                          <ol className="names">
                            {p.names.map((n, j) => (
                              <li key={j} className={s !== undefined && s.f1_topk > 0 && j === s.best_index ? 'best' : undefined}>
                                {n === '' ? <span className="muted">(empty)</span> : n}
                              </li>
                            ))}
                          </ol>
                          {scoreLine}
                          {p.ghidra_func_id !== row.ghidra_func_id && <span className="tag off">asked on another Ghidra function</span>}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

/** Choose a program and a function; follow it from -O0 to -O3. */
export function FunctionView({ bundle, route, state, model, scores }: Props) {
  const program = bundle.programs.find((p) => p.test_case === route.program) ?? bundle.programs[0];
  const identities = useMemo(
    () => (program ? functionIdentities(bundle.functions, program.test_case) : []),
    [bundle, program],
  );
  if (!program) return <p className="empty">This dataset contains no programs.</p>;

  const selected =
    identities.find((f) => f.id === route.fn) ?? identities.find((f) => f.everEligible) ?? identities.find((f) => f.hasCode) ?? identities[0] ?? null;

  const notice = functionNotice(
    route.program,
    route.fn,
    bundle.programs.map((p) => p.test_case),
    identities.map((f) => f.id),
    program.test_case,
  );

  return (
    <div className="view fn-layout">
      {notice !== null && (
        <p className="note warn route-notice" role="status">
          {notice}
        </p>
      )}
      <FunctionList key={program.test_case} bundle={bundle} route={route} program={program} identities={identities} selected={selected} model={model} />
      {selected === null ? (
        <p className="empty">This program has no DWARF function entries.</p>
      ) : (
        <Detail key={selected.id} bundle={bundle} program={program} fn={selected} state={state} model={model} scores={scores} />
      )}
    </div>
  );
}
