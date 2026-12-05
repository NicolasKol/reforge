// Builders shared by every page. A figure row always has the same four columns:
// label, bar, rate, "of n". Text goes in through textContent, never innerHTML.
import { h } from "./dom";
import { pct } from "./format";

export type Meaning = "right" | "cant" | "wrong";
export const dot = (cls: Meaning) => h("span", { class: `dot ${cls}`, "aria-hidden": "true" });
/** A rate in percent. A share just short of the whole is not rounded up to 100 %. */
export function rate(part: number, whole: number): string {
  if (!(whole > 0)) return "–";
  const text = pct(part / whole);
  if (part < whole && text.startsWith("100")) return `${Math.min(99.99, Math.floor((part / whole) * 10000) / 100).toFixed(2)} %`;
  return text;
}
/** A duration: seconds when short, minutes otherwise. */
export const dur = (s: number) =>
  s < 120 ? `${Math.round(s)} s` : s < 5400 ? `${(s / 60).toFixed(1)} min` : `${(s / 3600).toFixed(1)} h`;
export const p = (text: string) => h("p", { text });

/** A bar on a rail: each fill is a share of the whole rail. */
export function bar(fills: { cls: string; share: number }[]): HTMLElement {
  const el = h("span", { class: "bar", "aria-hidden": "true" });
  for (const f of fills) {
    if (!(f.share > 0)) continue; // an empty part draws nothing, not even its gap
    const s = h("span", { class: `fill ${f.cls}` });
    s.style.setProperty("--w", `${Math.max(0, Math.min(1, f.share)) * 100}%`);
    el.append(s);
  }
  return el;
}

export function frow(label: Node | string, barEl: HTMLElement | null, value: string, of: string, explain = ""): HTMLElement {
  const el = h("div", { class: "frow" },
    h("span", { class: "f-label" }, label),
    h("span", { class: "f-bar" }, barEl),
    h("span", { class: "f-val", text: value }),
    h("span", { class: "f-of", text: of }));
  if (explain) {
    el.dataset.explain = explain;
    el.tabIndex = 0;
  }
  return el;
}

export const EXPLAIN_HINT = "Point at a row to see what it counts.";
export const groupHead = (title: string, caption: string) =>
  h("p", { class: "m-head" }, h("span", { class: "m-title", text: title }), h("span", { class: "m-caption", text: caption }));

/** A block of figure rows with one note line that explains the row being pointed at. */
export function metricsBlock(rows: (HTMLElement | null)[], hint = EXPLAIN_HINT): HTMLElement {
  const note = h("p", { class: "explain", "aria-live": "polite", text: hint });
  const block = h("div", { class: "metrics" }, ...rows, note);
  const show = (e: Event) => {
    const row = (e.target as HTMLElement).closest<HTMLElement>("[data-explain]");
    note.textContent = row?.dataset.explain ?? hint;
    note.classList.toggle("is-on", !!row);
  };
  const clear = () => {
    note.textContent = hint;
    note.classList.remove("is-on");
  };
  block.addEventListener("pointerover", show);
  block.addEventListener("focusin", show);
  block.addEventListener("pointerleave", clear);
  block.addEventListener("focusout", clear);
  return block;
}

export const labelDot = (m: Meaning, text: string) => h("span", { class: "with-dot" }, dot(m), text);

/** One cell of a comparison row: a bar on its rail, and the value it stands for. */
export interface MxCell {
  fills: { cls: string; share: number }[];
  value: string;
  explain: string;
}
/** The head of a comparison: one title per column, over the cells below. */
export function mxHead(cols: string[], first = ""): HTMLElement {
  const el = h("div", { class: "mx-row mx-head" }, h("span", { class: "mx-label", text: first }),
    ...cols.map((c) => h("span", { class: "mx-col", text: c })));
  el.style.setProperty("--mx-n", String(cols.length));
  return el;
}
/**
 * One thing measured on several sets, side by side: a label, then one cell per column.
 * The columns are fixed, so a number never moves. A cell that was not measured says so.
 */
export function mxRow(label: Node | string, cols: string[], cells: (MxCell | string)[]): HTMLElement {
  const el = h("div", { class: "mx-row" }, h("span", { class: "mx-label" }, label));
  el.style.setProperty("--mx-n", String(cols.length));
  cells.forEach((c, i) => {
    const tag = h("span", { class: "mx-tag", text: cols[i] ?? "" });
    if (typeof c === "string") {
      const cell = h("span", { class: "mx-cell mx-none", tabindex: 0 }, tag, h("span", { class: "mx-bar" }), h("span", { class: "mx-val", text: "–" }));
      cell.dataset.explain = c;
      el.append(cell);
      return;
    }
    const cell = h("span", { class: "mx-cell", tabindex: 0 }, tag, h("span", { class: "mx-bar" }, bar(c.fills)), h("span", { class: "mx-val", text: c.value }));
    cell.dataset.explain = c.explain;
    el.append(cell);
  });
  return el;
}
