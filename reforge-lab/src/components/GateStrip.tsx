import type { JoinedRow } from '../core/bundle.ts';
import { GATES } from '../core/gates.ts';
import type { GateId, GateParams, GateResult } from '../core/gates.ts';

export function formatRatio(value: number | null | undefined): string {
  if (value === null || value === undefined) return '–';
  if (value === 0 || value === 1) return value.toFixed(1);
  return value.toFixed(3);
}

/** The value a gate looked at, for one row. */
export function gateValue(row: JoinedRow, result: GateResult, params: GateParams, id: GateId): string {
  switch (id) {
    case 'ORACLE_NOT_ACCEPT':
      return row.dwarf_oracle_verdict;
    case 'ALIGN_NOT_MATCH':
      return result.alignVerdict ?? '–';
    case 'ALIGN_NOT_UNIQUE':
      return row.align_n_candidates === null ? '–' : `${row.align_n_candidates} candidate${row.align_n_candidates === 1 ? '' : 's'}`;
    case 'ALIGN_RATIO_LOW':
      return formatRatio(row.align_overlap_ratio);
    case 'NOT_JOINED_STRONG':
      return `${result.matchKind} · ${formatRatio(row.pc_overlap_ratio)}`;
    case 'IS_NOISE_FUNCTION': {
      const flags = [
        row.is_external_block && 'external',
        row.is_thunk && 'thunk',
        row.is_aux_function && 'aux',
        row.is_import_proxy && 'import proxy',
      ].filter(Boolean);
      return flags.length > 0 ? flags.join(', ') : 'none';
    }
    case 'CFG_LOW':
      return row.cfg_completeness ?? '–';
    case 'FATAL_WARNING': {
      const fatal = row.warning_tags.filter((w) => params.fatalWarnings.includes(w));
      return fatal.length > 0 ? fatal.join(', ') : 'none';
    }
  }
}

/**
 * Eight cells, one per gate, each evaluated on its own. The first failing
 * enabled gate — the one the pipeline logs — carries a heavier outline.
 */
export function GateStrip({ row, result, params }: { row: JoinedRow; result: GateResult; params: GateParams }) {
  const failing = GATES.filter((g) => !result.pass[g.id]).map((g) => g.n);
  const summary =
    failing.length === 0
      ? 'all eight gates pass'
      : `gates failing: ${failing.join(', ')}` +
        (result.rejectReason ? `; logged: ${GATES.find((g) => g.id === result.rejectReason)!.n}` : '; none logged');
  return (
    <span className="gates" role="img" aria-label={summary}>
      {GATES.map((g) => {
        const pass = result.pass[g.id];
        const off = !params.enabled[g.id];
        const first = result.rejectReason === g.id;
        const cls = ['gate', pass ? 'pass' : 'fail', off ? 'off' : '', first ? 'first' : ''].filter(Boolean).join(' ');
        const title =
          `Gate ${g.n} · ${g.label}: ${pass ? 'passes' : 'fails'} (${gateValue(row, result, params, g.id)})` +
          (off ? ' — switched off' : '') +
          (first ? ' — first failing gate, the one the pipeline logs' : '');
        return (
          <span key={g.id} className={cls} title={title}>
            {g.n}
          </span>
        );
      })}
    </span>
  );
}
