// Small DOM helpers. Text always goes in through textContent, never innerHTML.
type Attrs = Record<string, string | number | boolean | null | undefined>;
type Child = Node | string | null | undefined | false;

export function h<K extends keyof HTMLElementTagNameMap>(tag: K, attrs: Attrs = {}, ...children: Child[]): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = String(v);
    else if (k === "text") el.textContent = String(v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children) {
    if (c == null || c === false) continue;
    el.append(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return el;
}

export const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Motion length for JS transitions; zero under reduced motion. */
export const motion = (ms = 240) => (reducedMotion() ? 0 : ms);

/**
 * Open a newly inserted block by growing its height from zero, so content below is pushed
 * aside rather than covered. The element must be a .grow wrapper with one child.
 */
export function growIn(el: HTMLElement): void {
  if (reducedMotion()) return;
  el.classList.add("grow-start", "animating");
  const done = () => {
    el.classList.remove("animating");
    el.removeEventListener("transitionend", onEnd);
  };
  const onEnd = (e: TransitionEvent) => {
    if (e.target === el && e.propertyName === "grid-template-rows") done();
  };
  el.addEventListener("transitionend", onEnd);
  window.setTimeout(done, 600); // in case the transition never runs (hidden tab, zero duration)
  // start from the collapsed state: a forced layout read instead of requestAnimationFrame,
  // which does not fire in a background tab and would leave the block collapsed there
  void el.offsetHeight;
  el.classList.remove("grow-start");
}
