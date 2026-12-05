/** Location-hash routing: `#/<view>?ds=…&p=…&f=…`. No router dependency. */

export const VIEW_IDS = ['corpus', 'gates', 'function', 'provenance', 'metrics'] as const;
export type ViewId = (typeof VIEW_IDS)[number];

export interface Route {
  view: ViewId;
  /** Dataset id. */
  dataset: string | null;
  /** Program (test_case) selected in the Function view. */
  program: string | null;
  /** FunctionIdentity.id selected in the Function view. */
  fn: string | null;
}

export const DEFAULT_ROUTE: Route = { view: 'corpus', dataset: null, program: null, fn: null };

export function parseRoute(hash: string): Route {
  const body = hash.replace(/^#\/?/, '');
  const q = body.indexOf('?');
  const viewPart = q < 0 ? body : body.slice(0, q);
  const query = q < 0 ? '' : body.slice(q + 1);
  const params = new URLSearchParams(query);
  const view = (VIEW_IDS as readonly string[]).includes(viewPart) ? (viewPart as ViewId) : DEFAULT_ROUTE.view;
  return {
    view,
    dataset: params.get('ds'),
    program: params.get('p'),
    fn: params.get('f'),
  };
}

export function formatRoute(route: Route): string {
  const params = new URLSearchParams();
  if (route.dataset) params.set('ds', route.dataset);
  if (route.program) params.set('p', route.program);
  if (route.fn) params.set('f', route.fn);
  const query = params.toString();
  return `#/${route.view}${query ? `?${query}` : ''}`;
}
