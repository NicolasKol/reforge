import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { LEVELS } from '../core/bundle.ts';
import type { Bundle } from '../core/bundle.ts';
import { checkParity } from '../core/stats.ts';

const int = new Intl.NumberFormat('en-US');

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <tr>
      <th scope="row">{label}</th>
      <td>{children}</td>
    </tr>
  );
}

const COUNT_LABELS: [string, string][] = [
  ['programs', 'Programs'],
  ['functions', 'DWARF function rows'],
  ['eligible_for_gold', 'Rows eligible for gold'],
  ['tier_gold', 'GOLD'],
  ['tier_silver', 'SILVER'],
  ['tier_bronze', 'BRONZE'],
  ['tier_none', 'No tier'],
  ['stable_keys', 'Distinct functions (stable keys)'],
  ['rows_without_name', 'Rows without a ground-truth name'],
  ['tiered_rows_without_name', '… of which tiered'],
  ['stable_keys_with_several_rows_at_one_level', '(Level, function) pairs with several DWARF entries'],
  ['alignment_pairs', 'Rows aligned by stage 3'],
  ['alignment_non_targets', 'Rows stage 3 did not align'],
  ['alignment_candidates', 'Alignment candidates'],
  ['rows_without_alignment_entry', 'Rows without an alignment entry'],
  ['rows_disagreeing_with_alignment_entry', 'Rows disagreeing with their alignment entry'],
  ['decompiled', 'Rows with decompiled C'],
  ['source_files', 'Source files'],
  ['ts_functions', 'Tree-sitter functions'],
  ['ts_functions_with_source_origin', '… mapped back to a source file'],
  ['experiments', 'Stored experiments'],
  ['predictions', 'Predictions'],
  ['prediction_models', 'Models'],
  ['functions_with_predictions', 'Function rows with predictions'],
  ['predictions_with_three_names', 'Predictions with three names'],
  ['predictions_parse_failed', 'Predictions that failed to parse'],
  ['predictions_without_function_row', 'Predictions without a function row'],
  ['predictions_for_other_ghidra_function', 'Predictions made on another Ghidra function'],
];

/** Which dataset is loaded, where it came from, what it cannot tell you. */
export function Provenance({ bundle }: { bundle: Bundle }) {
  const p = bundle.provenance;
  const parity = useMemo(() => checkParity(bundle), [bundle]);
  const replay = bundle.dataset.kind === 'in-memory-replay';
  const knownCounts = new Set(COUNT_LABELS.map(([k]) => k));
  const otherCounts = Object.keys(p.counts).filter((k) => !knownCounts.has(k)).sort();

  return (
    <div className="view provenance">
      <section className={replay ? 'panel dataset replay' : 'panel dataset'}>
        <div className="panel-head">
          <h2>{bundle.dataset.label}</h2>
          <span className={replay ? 'badge replay' : 'badge published'}>
            {replay ? 'in-memory replay — not regenerated artifacts' : 'published artifact tree'}
          </span>
        </div>
        <h3>Known limitations</h3>
        <ul className="limitations">
          {bundle.dataset.limitations.map((text, i) => (
            <li key={i}>{text}</li>
          ))}
        </ul>
      </section>

      <div className="grid-2">
        <section className="panel">
          <div className="panel-head"><h2>Where it came from</h2></div>
          <table className="data kv">
            <tbody>
              <Row label="Dataset id"><code>{bundle.dataset.id}</code></Row>
              <Row label="Bundle generated">{p.generated_at}</Row>
              <Row label="Exporter">reforge-lab exporter {p.exporter_version} · bundle schema {bundle.schema_version}</Row>
              <Row label="Artifact root"><code>{p.artifact_root}</code></Row>
              <Row label="Artifacts written">
                {p.artifact_timestamps.earliest ? `${p.artifact_timestamps.earliest} – ${p.artifact_timestamps.latest}` : 'no timestamps found'}
              </Row>
              {p.pipeline_repo ? (
                <>
                  <Row label="Pipeline repo"><code>{p.pipeline_repo.path}</code></Row>
                  <Row label="Commit at export"><code>{p.pipeline_repo.commit}</code></Row>
                  <Row label="Branch at export"><code>{p.pipeline_repo.branch}</code></Row>
                  <Row label="Uncommitted paths">
                    {p.pipeline_repo.dirty_paths === 0
                      ? 'none'
                      : `${p.pipeline_repo.dirty_paths} — the commit names the checkout, not necessarily the code behind these rows`}
                  </Row>
                </>
              ) : (
                <Row label="Pipeline repo">not recorded (see exporter notes)</Row>
              )}
              <Row label="Joiner version"><code>{bundle.policy.joiner_version}</code></Row>
              <Row label="Tier rule">
                {bundle.policy.tier_requires_name
                  ? 'a tier requires a ground-truth name'
                  : 'functions without a ground-truth name can be tiered'}
              </Row>
            </tbody>
          </table>

          {p.replay && (
            <>
              <h3>Replay</h3>
              <table className="data kv">
                <tbody>
                  <Row label="Overlay file"><code>{p.replay.overlay_file}</code></Row>
                  <Row label="Overlay SHA-256"><code>{p.replay.overlay_sha256}</code></Row>
                  <Row label="Converted">{p.replay.converted_at}</Row>
                  <Row label="Source pickle"><code>{p.replay.pickle_path}</code></Row>
                  <Row label="Pickle SHA-256"><code>{p.replay.pickle_sha256}</code></Row>
                  {Object.entries(p.replay.replay_meta).map(([k, v]) => (
                    <Row key={k} label={`replay · ${k}`}><code>{String(v)}</code></Row>
                  ))}
                </tbody>
              </table>
            </>
          )}

          <h3>Versions recorded in the inputs</h3>
          <table className="data kv">
            <tbody>
              {Object.entries(p.versions).map(([k, v]) => (
                <Row key={k} label={k}>{v.join(' · ')}</Row>
              ))}
            </tbody>
          </table>
        </section>

        <section className="panel">
          <div className="panel-head"><h2>Gate module check</h2></div>
          {parity.mismatches.length === 0 ? (
            <p className="status ok">
              The TypeScript gate module reproduces the stored tier, high-confidence flag, reject reason and match kind
              on {int.format(parity.rows)} of {int.format(parity.rows)} rows, and the alignment verdict recomputed from
              the stored candidates on {int.format(parity.alignedRows)} of {int.format(parity.alignedRows)} aligned rows.
            </p>
          ) : (
            <>
              <p className="status changed">
                {parity.mismatches.length} stored values are not reproduced by the gate module. The Gates view is not
                trustworthy for this dataset until these are explained.
              </p>
              <table className="data">
                <thead>
                  <tr><th>Row</th><th>Field</th><th>Stored</th><th>Computed</th><th>Pass</th></tr>
                </thead>
                <tbody>
                  {parity.mismatches.slice(0, 50).map((m, i) => (
                    <tr key={i}>
                      <td><code>{m.key}</code></td>
                      <td>{m.field}</td>
                      <td>{String(m.stored)}</td>
                      <td>{String(m.computed)}</td>
                      <td>{m.path}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          <p className="note">Computed in the browser on load; the same check runs in the test suite.</p>

          <h3>Rows by level</h3>
          <table className="data">
            <thead>
              <tr>
                <th>Level</th>
                <th className="num">rows</th>
                <th className="num">eligible</th>
                <th className="num">GOLD</th>
                <th className="num">SILVER</th>
                <th className="num">BRONZE</th>
                <th className="num">none</th>
              </tr>
            </thead>
            <tbody>
              {LEVELS.map((level) => {
                const c = p.counts_by_level[level] ?? {};
                return (
                  <tr key={level}>
                    <th scope="row">-{level}</th>
                    <td className="num">{c.functions ?? 0}</td>
                    <td className="num">{c.eligible_for_gold ?? 0}</td>
                    <td className="num">{c.GOLD ?? 0}</td>
                    <td className="num">{c.SILVER ?? 0}</td>
                    <td className="num">{c.BRONZE ?? 0}</td>
                    <td className="num muted">{c.none ?? 0}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          <h3>Counts</h3>
          <table className="data kv counts">
            <tbody>
              {COUNT_LABELS.filter(([k]) => p.counts[k] !== undefined).map(([k, label]) => (
                <tr key={k}>
                  <th scope="row">{label}</th>
                  <td className="num">{int.format(p.counts[k]!)}</td>
                </tr>
              ))}
              {otherCounts.map((k) => (
                <tr key={k}>
                  <th scope="row"><code>{k}</code></th>
                  <td className="num">{int.format(p.counts[k]!)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <h3>Exporter notes</h3>
          {p.notes.length === 0 ? (
            <p className="empty">The exporter had nothing to remark.</p>
          ) : (
            <ul className="limitations">
              {p.notes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
