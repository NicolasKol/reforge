import { useEffect, useMemo, useReducer, useRef } from 'react';
import type { ReactNode } from 'react';
import type { Bundle, DatasetIndex } from './core/bundle.ts';
import { publishedParams } from './core/gates.ts';
import { evaluateBundle } from './core/stats.ts';
import { hrefFor, navigate, useBundle, useDatasetIndex, useRoute, useScores } from './state/data.ts';
import { computeGateView, gateViewReducer, initGateView, modifications } from './state/gateView.ts';
import type { Route, ViewId } from './state/route.ts';
import { datasetNotice } from './state/routeNotice.ts';
import type { ScoresState } from './state/scoresState.ts';
import { Corpus } from './views/Corpus.tsx';
import { FunctionView } from './views/FunctionView.tsx';
import { Gates } from './views/Gates.tsx';
import { Metrics } from './views/Metrics.tsx';
import { Provenance } from './views/Provenance.tsx';

const NAV: { id: ViewId; label: string }[] = [
  { id: 'corpus', label: 'Corpus' },
  { id: 'gates', label: 'Gates' },
  { id: 'function', label: 'Function' },
  { id: 'provenance', label: 'Provenance' },
];

const VIEW_TITLES: Record<ViewId, string> = {
  corpus: 'Corpus',
  gates: 'Gates',
  function: 'Function',
  provenance: 'Provenance',
  metrics: 'Metrics',
};

/** `scores`: whether the scores index lists the current dataset; null while that is not known. */
function TopBar({ route, index, kind, scores }: { route: Route; index: DatasetIndex | null; kind: Bundle['dataset']['kind'] | null; scores: boolean | null }) {
  const metricsClass = [route.view === 'metrics' ? 'active' : '', scores === false ? 'pending' : ''].filter(Boolean).join(' ');
  const current = index?.datasets.find((d) => d.id === route.dataset) ?? index?.datasets[0];
  return (
    <header className="topbar">
      <h1 className="brand">
        REFORGE <span>lab</span>
      </h1>
      <nav aria-label="Views">
        {NAV.map((item) => (
          <a key={item.id} href={hrefFor({ ...route, view: item.id })} className={route.view === item.id ? 'active' : ''} aria-current={route.view === item.id ? 'page' : undefined}>
            {item.label}
          </a>
        ))}
        <a href={hrefFor({ ...route, view: 'metrics' })} className={metricsClass} aria-current={route.view === 'metrics' ? 'page' : undefined}>
          Metrics {scores === false && <span className="tag">no scores for this dataset</span>}
        </a>
      </nav>
      <div className="topbar-right">
        <label htmlFor="dataset">Dataset</label>
        <select id="dataset" disabled={!index} value={current?.id ?? ''} onChange={(e) => navigate({ ...route, dataset: e.target.value })}>
          {index?.datasets.map((d) => (
            <option key={d.id} value={d.id}>{d.label}</option>
          ))}
        </select>
        {kind && (
          <span className={kind === 'in-memory-replay' ? 'badge replay' : 'badge published'}>
            {kind === 'in-memory-replay' ? 'in-memory replay' : 'artifact tree'}
          </span>
        )}
        <span className="readonly" title="This interface only reads exported bundles. It cannot upload programs, run the pipeline or reach the network.">
          read-only · local
        </span>
      </div>
    </header>
  );
}

function StateView({ kind, title, children }: { kind: 'loading' | 'error'; title: string; children?: ReactNode }) {
  return (
    <div className={`state ${kind}`} role={kind === 'error' ? 'alert' : 'status'}>
      <h2>{title}</h2>
      {children}
    </div>
  );
}

/** One loaded dataset. Remounted (key) when the dataset changes, so gate settings start at its own parameters. */
function Lab({ bundle, route, scores }: { bundle: Bundle; route: Route; scores: ScoresState }) {
  const defaults = useMemo(() => publishedParams({ tierRequiresName: bundle.policy.tier_requires_name }), [bundle]);
  const [gateState, dispatch] = useReducer(gateViewReducer, defaults, initGateView);
  const baseline = useMemo(() => evaluateBundle(bundle, defaults), [bundle, defaults]);
  const model = useMemo(() => computeGateView(bundle, gateState, baseline), [bundle, gateState, baseline]);
  const mods = modifications(gateState);
  const replay = bundle.dataset.kind === 'in-memory-replay';
  const main = useRef<HTMLElement>(null);
  const shownView = useRef(route.view);

  // A new view or a new function starts at its top, not at the old scroll position.
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [route.view, route.program, route.fn]);

  // The link that led to a new view is gone after the switch; put focus on the view.
  useEffect(() => {
    if (shownView.current === route.view) return;
    shownView.current = route.view;
    // preventScroll: focusing would otherwise scroll <main> under the sticky top bar.
    main.current?.focus({ preventScroll: true });
  }, [route.view]);

  useEffect(() => {
    document.title = `${VIEW_TITLES[route.view]} · ${bundle.dataset.label} — REFORGE lab`;
  }, [route.view, bundle]);

  return (
    <>
      {replay && (
        <p className="banner replay">
          <b>In-memory replay of the uncommitted fix branch.</b> These rows are not regenerated artifacts and exist in no
          file under <code>artifacts/</code>. <a href={hrefFor({ ...route, view: 'provenance' })}>Provenance</a>
        </p>
      )}
      {mods.length > 0 && (
        <p className="banner modified" role="status">
          <b>
            {mods.length} gate setting{mods.length === 1 ? '' : 's'} changed
          </b>{' '}
          from the published values ({mods.map((m) => `${m.label}: ${m.from} → ${m.to}`).join('; ')}). Gates and Function show
          the result; Corpus and Provenance show the stored values.
          <button
            type="button"
            className="btn"
            onClick={() => {
              dispatch({ type: 'reset' });
              main.current?.focus({ preventScroll: true }); // this button disappears with the banner
            }}
          >
            Reset
          </button>
        </p>
      )}
      <main ref={main} tabIndex={-1} aria-label={VIEW_TITLES[route.view]}>
        {route.view === 'corpus' && <Corpus bundle={bundle} route={route} />}
        {route.view === 'gates' && <Gates bundle={bundle} route={route} state={gateState} dispatch={dispatch} model={model} />}
        {route.view === 'function' && <FunctionView bundle={bundle} route={route} state={gateState} model={model} scores={scores} />}
        {route.view === 'provenance' && <Provenance bundle={bundle} />}
        {route.view === 'metrics' && <Metrics bundle={bundle} route={route} scores={scores} />}
      </main>
    </>
  );
}

export function App() {
  const route = useRoute();
  const index = useDatasetIndex();
  const entry = index.status === 'ready' ? (index.value.datasets.find((d) => d.id === route.dataset) ?? index.value.datasets[0]!) : null;
  const bundle = useBundle(entry);
  // The scores file is read only where it is shown; the small scores index always, for the navigation.
  const scores = useScores(
    bundle.status === 'ready'
      ? { id: bundle.value.dataset.id, label: bundle.value.dataset.label, bundleGeneratedAt: bundle.value.provenance.generated_at }
      : null,
    route.view === 'metrics' || route.view === 'function',
  );

  let body: ReactNode;
  if (index.status === 'error') {
    body = (
      <StateView kind="error" title="No datasets to show">
        <p>{index.message}</p>
      </StateView>
    );
  } else if (index.status === 'loading' || entry === null) {
    body = <StateView kind="loading" title="Loading datasets…" />;
  } else if (bundle.status === 'error') {
    body = (
      <StateView kind="error" title={`"${entry.label}" could not be loaded`}>
        <p>{bundle.message}</p>
        <p>Other datasets can still be chosen above.</p>
      </StateView>
    );
  } else if (bundle.status === 'loading') {
    body = (
      <StateView kind="loading" title={`Loading ${entry.label}…`}>
        <p>{entry.functions.toLocaleString('en-US')} function rows</p>
      </StateView>
    );
  } else {
    body = <Lab key={`${bundle.value.dataset.id}@${bundle.value.provenance.generated_at}`} bundle={bundle.value} route={route} scores={scores.state} />;
  }

  // The top bar stays mounted across loading states, so the dataset select keeps focus.
  const notice = index.status === 'ready' && entry !== null ? datasetNotice(route.dataset, index.value.datasets.map((d) => d.id), entry.label) : null;

  return (
    <div className="app">
      <TopBar
        route={route}
        index={index.status === 'ready' ? index.value : null}
        kind={bundle.status === 'ready' ? bundle.value.dataset.kind : null}
        scores={scores.listed}
      />
      {notice !== null && (
        <p className="banner modified" role="status">
          {notice}
        </p>
      )}
      {body}
    </div>
  );
}
