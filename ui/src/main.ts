// The Tools view as a scroll story: what was run, in order, and what each run scored.
// One story per experiment (pair of builds). The experiment and the chapter live in the URL.
import "./style.css";
import {
  addrChapter, addrHref, addrLink, addrSearch, onAddrChange, ownScrollRestoration, pushAddr, replaceAddr, savedScroll,
} from "./address";
import {
  ORIGIN_GROUPS, ORIGIN_NAME, STEP_RULE, TOOL_IDS, TOOL_NAME, decided, graded, loadBase,
  type Base, type Grade, type PairData, type StepRow, type ToolId, type ToolTotal,
} from "./data";
import { h, motion } from "./dom";
import { bar, dot, dur, frow, groupHead, labelDot, metricsBlock, p, rate } from "./figures";
import { count, pct } from "./format";
import { createLab } from "./lab/page";
import { createTruth } from "./truth/page";
import { createTargets } from "./targets/page";
import { createJudgement } from "./judgement/page";
import { createProof } from "./proof/page";
import { createNext } from "./next/page";

// ---------------------------------------------------------------------------
// chapters

const CHAPTERS = [
  { id: "task", title: "The task" },
  { id: "ghidra", title: "Ghidra lists the functions" },
  { id: "bindiff", title: "BinDiff" },
  { id: "vt", title: "Version Tracking" },
  { id: "matcher", title: "FuncMatch_msvc, our matcher" },
  { id: "side", title: "Side by side" },
  { id: "seeded", title: "What if Ghidra is given every function?" },
  { id: "godot", title: "A second project: Godot" },
] as const;
type ChapterId = (typeof CHAPTERS)[number]["id"];
const isChapter = (v: string): v is ChapterId => CHAPTERS.some((c) => c.id === v);

// ---------------------------------------------------------------------------
// state: the experiment (query string) and the chapter in view (hash)

type View = "targets" | "truth" | "lab" | "tools" | "judgement" | "proof" | "next";
/** Which station is on screen. Every station carries ?view=; the plain address opens Targets.
 *  Tools used to be the plain address, so an address without a view that names an experiment or a
 *  chapter is still read as Tools. */
const viewOf = (search: string, chapter: string): View => {
  const q = new URLSearchParams(search);
  const v = q.get("view");
  if (v === "lab" || v === "truth" || v === "targets" || v === "tools" || v === "judgement" || v === "proof" || v === "next") return v;
  return q.has("pair") || chapter ? "tools" : "targets";
};
let view: View = viewOf(addrSearch(), addrChapter());
const DEFAULT_PAIR = "gamelike";
let base: Base | null = null;
let pairId = new URLSearchParams(addrSearch()).get("pair") ?? DEFAULT_PAIR;
let current: ChapterId | null = null;
/** chapters whose figure has been shown; a figure stays once it has appeared */
const revealed = new Set<ChapterId>();
/** chapters at or above the reading line right now; the board follows this in both directions */
let reached = new Set<ChapterId>();
let scrollTimer = 0;

/** What else a graded function list holds, as a sentence: jump stubs and entries without a grade. */
function listRest(thunk: number | null, other: number | null): string {
  const parts: string[] = [];
  if (thunk) parts.push(`${count(thunk)} are jump stubs, which are real code but are not counted as functions`);
  if (other) parts.push(`${count(other)} got no grade`);
  return parts.length ? ` ${parts.join("; ")}.` : "";
}

const pairData = (): PairData => base!.byPair.get(pairId)!;
const urlFor = (pair: string, chapter: ChapterId | null) =>
  `${location.pathname}?view=tools${pair === DEFAULT_PAIR ? "" : `&pair=${pair}`}${chapter ? `#${chapter}` : ""}`;

// ---------------------------------------------------------------------------
// theme

const THEME_KEY = "reforge-theme";
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
const storedTheme = (): string | null => {
  try { return localStorage.getItem(THEME_KEY); } catch { return null; }
};
const currentTheme = () => (document.documentElement.dataset.theme === "midnight" ? "midnight" : "noon");
function applyTheme(t: "noon" | "midnight", store: boolean): void {
  document.documentElement.dataset.theme = t;
  if (store) {
    try { localStorage.setItem(THEME_KEY, t); } catch { /* private mode: the toggle still works for this page */ }
  }
  themeButton.setAttribute("aria-checked", t === "midnight" ? "true" : "false");
  themeWord.textContent = t;
}
darkQuery.addEventListener("change", () => {
  const s = storedTheme();
  if (s !== "noon" && s !== "midnight") applyTheme(darkQuery.matches ? "midnight" : "noon", false);
});

// ---------------------------------------------------------------------------
// small builders. Every figure row has the same four columns: label, bar, rate, "of n".

/** A tool's pairs as the grader left them: right, can't tell, wrong. */
function split(g: Grade): HTMLElement {
  const n = Math.max(1, graded(g));
  return bar([
    { cls: "right", share: g.right / n },
    { cls: "cant", share: g.nocp / n },
    { cls: "wrong", share: g.wrong / n },
  ]);
}


const X = {
  wrong: "Pairs that join two different functions, as a share of the pairs the grader could decide: right plus wrong.",
  cant: "Pairs whose newer function has no function of the same name in the older build, so the grader cannot say right or wrong. A share of all graded pairs.",
};

function coverageRows(d: PairData, t: ToolTotal, ownTool: ToolId | null): (HTMLElement | null)[] {
  const own = ownTool ? d.coverage.find((c) => c.tool === ownTool && c.group === "own") : undefined;
  return [
    frow("all of them", bar([{ cls: "right", share: t.pairedRight / d.functions }]), rate(t.pairedRight, d.functions), `of ${count(d.functions)}`,
      `Of the ${count(d.functions)} functions in the newer build that have a counterpart in the older one, the share this tool paired with the right one.`),
    own ? frow("OpenTTD's own code", bar([{ cls: "right", share: own.pairedRight / own.functions }]), rate(own.pairedRight, own.functions), `of ${count(own.functions)}`,
      `The same, counting only the ${count(own.functions)} functions that come from OpenTTD's own source. Compiler-generated and library functions are left out.`) : null,
  ];
}

function gradeRows(t: Grade, what: string): HTMLElement[] {
  return [
    frow(what, split(t), "", `${count(graded(t))} pairs`, "Every pair made here, as the grader marked it: green right, grey can't tell, red wrong."),
    frow(labelDot("wrong", "wrong"), null, rate(t.wrong, decided(t)), `of ${count(decided(t))} decided`, X.wrong),
    frow(labelDot("cant", "can't tell"), null, rate(t.nocp, graded(t)), `of ${count(graded(t))} graded`, X.cant),
  ];
}

/** What every tool chapter shows: how many functions it pairs right, and how its pairs graded. */
function scoreRows(d: PairData, t: ToolTotal, ownTool: ToolId | null): (HTMLElement | null)[] {
  return [
    groupHead("Functions it pairs right", "of the functions that have a counterpart"),
    ...coverageRows(d, t, ownTool),
    groupHead("How its pairs graded", "every pair the tool made"),
    ...gradeRows(t, "all its pairs"),
  ];
}

// ---------------------------------------------------------------------------
// skeleton

const app = document.getElementById("app")!;

const themeWord = h("span", { class: "theme-word" });
const themeButton = h("button", { class: "theme", type: "button", role: "switch", "aria-label": "Midnight theme" },
  h("span", { class: "theme-icon", "aria-hidden": "true" }), themeWord);
themeButton.addEventListener("click", () => applyTheme(currentTheme() === "midnight" ? "noon" : "midnight", true));

// the timeline: six stations and what comes after them
const STATIONS: { name: string; view: View | null }[] = [
  { name: "Targets", view: "targets" },
  { name: "Truth", view: "truth" },
  { name: "Lab", view: "lab" },
  { name: "Tools", view: "tools" },
  { name: "Judgement", view: "judgement" },
  { name: "Proof", view: "proof" },
  { name: "Next", view: "next" },
];
// one step back or forward along the built stations
const BUILT = STATIONS.flatMap((st) => (st.view ? [st.view] : []));
function stepView(dir: -1 | 1): boolean {
  const next = BUILT[BUILT.indexOf(view) + dir];
  if (!next) return false;
  goToView(next);
  return true;
}

interface Timeline {
  el: HTMLElement;
  prev: HTMLButtonElement;
  next: HTMLButtonElement;
  links: Map<View, { li: HTMLElement; a: HTMLAnchorElement }>;
}
/** The timeline is on the page twice, above the story and below it, so the reader need not scroll back up. */
function makeTimeline(label: string): Timeline {
  const links: Timeline["links"] = new Map();
  const trail = h("nav", { class: "trail", "aria-label": label },
    h("ol", {}, ...STATIONS.map((st) => {
      const pt = h("span", { class: "pt", "aria-hidden": "true" });
      if (!st.view) return h("li", {}, pt, h("span", { class: "later", text: st.name, "aria-label": `${st.name}, not built yet` }));
      const v = st.view;
      const a = h("a", { href: addrLink(`?view=${v}`), text: st.name });
      a.addEventListener("click", (e) => {
        e.preventDefault();
        goToView(v);
      });
      const li = h("li", { class: "live" }, pt, a);
      links.set(v, { li, a });
      return li;
    })));
  const stepButton = (dir: -1 | 1) => {
    // drawn, not typed: a glyph sits on the text baseline and would be off centre in its circle
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 14 14");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(NS, "path");
    path.setAttribute("d", dir < 0 ? "M12 7H2M6 3L2 7l4 4" : "M2 7h10M8 3l4 4-4 4");
    svg.append(path);
    const b = h("button", { class: "trail-step", type: "button", "aria-label": dir < 0 ? "Previous station" : "Next station" }, svg);
    b.addEventListener("click", () => stepView(dir));
    return b;
  };
  const prev = stepButton(-1);
  const next = stepButton(1);
  const el = h("div", { class: "timeline" }, prev, trail, next);
  // with the keyboard: left and right arrows while this timeline has focus.
  // The new station opens at its top, so focus goes to the timeline up there.
  el.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    if (stepView(e.key === "ArrowLeft" ? -1 : 1)) timeline.links.get(view)?.a.focus();
  });
  return { el, prev, next, links };
}
const timeline = makeTimeline("Lab views");
const timelineEnd = makeTimeline("Lab views, at the end of the page");

// the experiments, in full at the top and as a slim switch that stays in view
const expTable = h("div", { class: "exp-table", role: "radiogroup", "aria-label": "Experiment" });
const expSwitch = h("div", { class: "exp-switch", role: "radiogroup", "aria-label": "Experiment" });
const expBar = h("div", { class: "exp-bar" }, h("span", { class: "exp-bar-label", text: "experiment" }), expSwitch);

// chapters
interface ChapterEl { id: ChapterId; el: HTMLElement; text: HTMLElement; fig: HTMLElement }
const chapters: ChapterEl[] = CHAPTERS.map((c, i) => {
  const text = h("div", { class: "ch-text" });
  const fig = h("div", { class: "fig" });
  const el = h("section", { class: "chapter", id: c.id, "aria-labelledby": `h-${c.id}` },
    h("h2", { id: `h-${c.id}` }, h("span", { class: "ch-no", "aria-hidden": "true", text: String(i + 1) }), c.title),
    text, fig);
  return { id: c.id, el, text, fig };
});
const chapterEl = (id: ChapterId) => chapters.find((c) => c.id === id)!;

// the board beside the story: scores appear as their chapter is reached
const toc = h("ol", { class: "toc" });
const tocLinks = new Map<ChapterId, HTMLAnchorElement>();
for (const c of CHAPTERS) {
  const a = h("a", { href: `#${c.id}`, text: c.title });
  a.addEventListener("click", (e) => {
    e.preventDefault();
    goTo(c.id, true);
  });
  tocLinks.set(c.id, a);
  toc.append(h("li", {}, a));
}

interface BoardRow { el: HTMLElement; fills: HTMLElement[]; val: HTMLElement; sub: HTMLElement; after: ChapterId }
function boardRow(label: Node | string, after: ChapterId, fillClasses: string[]): BoardRow {
  const fills = fillClasses.map((c) => h("span", { class: `fill ${c}` }));
  const val = h("span", { class: "b-val" });
  const sub = h("span", { class: "b-sub" });
  const el = h("div", { class: "brow" },
    h("span", { class: "b-label" }, label),
    h("span", { class: "bar", "aria-hidden": "true" }, ...fills),
    val, sub);
  return { el, fills, val, sub, after };
}
const toolLabel = (t: ToolId) => h("span", { class: `tool-${t}` }, h("span", { class: "key-line", "aria-hidden": "true" }), TOOL_NAME[t]);

const board = {
  listedHead: h("p", { class: "b-head" }),
  ghidra: boardRow("Ghidra", "ghidra", ["neutral"]),
  matcherList: boardRow(toolLabel("matcher"), "matcher", ["neutral"]),
  pairedHead: h("p", { class: "b-head" }),
  paired: {
    bindiff: boardRow(toolLabel("bindiff"), "bindiff", ["right"]),
    vt: boardRow(toolLabel("vt"), "vt", ["right"]),
    matcher: boardRow(toolLabel("matcher"), "matcher", ["right"]),
  } as Record<ToolId, BoardRow>,
  timeHead: h("p", { class: "b-head", text: "time, from two binaries to pairs" }),
  timeBox: h("div", { class: "timebox" }),
};
const boardRows: BoardRow[] = [board.ghidra, board.matcherList, ...Object.values(board.paired)];
/** time rows are rebuilt with the experiment; each appears with its tool's chapter */
let timeRows: { el: HTMLElement; after: ChapterId }[] = [];
const boardEl = h("div", { class: "board" },
  board.listedHead, board.ghidra.el, board.matcherList.el,
  board.pairedHead, board.paired.bindiff.el, board.paired.vt.el, board.paired.matcher.el,
  board.timeHead,
  h("p", { class: "t-key", "aria-hidden": "true" },
    h("span", {}, h("span", { class: "swatch soft" }), "Ghidra's analysis of both builds"),
    h("span", {}, h("span", { class: "swatch neutral" }), "the tool itself")),
  board.timeBox);
const aside = h("aside", { class: "rail", "aria-label": "Scores so far" }, h("div", { class: "rail-inner" }, toc, boardEl));

const status = h("p", { class: "status", text: "Loading the snapshot" });
const footer = h("footer", { class: "source" });
// everything that needs data stays hidden until the snapshot is loaded
const live = h("div", { class: "live" },
  h("section", { class: "experiments", "aria-labelledby": "h-exp" },
    h("h2", { id: "h-exp", class: "small-head", text: "Experiments" }),
    h("p", { class: "exp-lede", text: "The same run was done on three pairs of builds. In each, the older build is OpenTTD 15.3 and the newer is 16.0-RC1, with assertions off. The story below follows the one you pick." }),
    expTable),
  expBar,
  h("div", { class: "story" }, ...chapters.slice(0, 5).map((c) => c.el), aside, chapterEl("side").el, chapterEl("seeded").el, chapterEl("godot").el),
  footer);
live.hidden = true;

const lab = createLab();
const truth = createTruth({ lab: () => goToView("lab"), labAt: (search, chapter) => goToLabAt(search, chapter) });
const targets = createTargets();
const judgement = createJudgement();
const proof = createProof();
const next = createNext();
const toolsRoot = h("div", { class: "view tools" });
app.append(
  h("header", { class: "top" }, timeline.el, themeButton),
  h("main", { class: "page" }, targets.el, truth.el, lab.el, toolsRoot, judgement.el, proof.el, next.el),
  h("footer", { class: "bottom" }, timelineEnd.el));
toolsRoot.append(
    h("div", { class: "head" },
      h("h1", { text: "Tools" }),
      h("p", { class: "lede", text: "Three tools were given the same two builds and asked which function in the newer one is which in the older: BinDiff, Ghidra's Version Tracking, and FuncMatch_msvc, our own matcher. This is what each did, in order." }),
      h("p", { class: "setup", text: "The setup: every build was compiled together with its debug file, which holds each function's real name. The tools get only the executable, stripped: no debug file and no function names. The debug files stay with the grader, FuncJudge_msvc, which calls a pair right when both functions carry the same name. A little naming does survive inside an MSVC executable, such as the class names kept for run-time type information, and any tool may use that." })),
    status,
    live);
applyTheme(currentTheme(), false);

let lastLabSearch = "?view=lab";

/** Put one station on screen. `scrollY` restores a remembered position. */
function showView(scrollY?: number): void {
  toolsRoot.hidden = view !== "tools";
  lab.el.hidden = view !== "lab";
  truth.el.hidden = view !== "truth";
  targets.el.hidden = view !== "targets";
  judgement.el.hidden = view !== "judgement";
  proof.el.hidden = view !== "proof";
  next.el.hidden = view !== "next";
  const at = BUILT.indexOf(view);
  for (const t of [timeline, timelineEnd]) {
    t.prev.disabled = at <= 0;
    t.next.disabled = at >= BUILT.length - 1;
    for (const [v, x] of t.links) {
      x.li.classList.toggle("current", v === view);
      if (v === view) x.a.setAttribute("aria-current", "page");
      else x.a.removeAttribute("aria-current");
    }
  }
  document.title = `REFORGE lab · ${STATIONS.find((st) => st.view === view)?.name ?? "Tools"}`;
  if (view === "lab") void lab.show(scrollY);
  else lab.hide();
  if (view === "truth") void truth.show(scrollY);
  else truth.hide();
  if (view === "targets") void targets.show(scrollY);
  else targets.hide();
  if (view === "judgement") void judgement.show(scrollY);
  else judgement.hide();
  if (view === "proof") void proof.show(scrollY);
  else proof.hide();
  if (view === "next") void next.show(scrollY);
  else next.hide();
}

/** To the Lab at a given setting and chapter, as a new history entry. */
function goToLabAt(search: string, chapter: string): void {
  window.clearTimeout(scrollTimer);
  replaceAddr(addrHref());
  lastLabSearch = search;
  view = "lab";
  pushAddr(`${location.pathname}${search}#${chapter}`);
  showView();
}

/** A click on the station line: go there as a new history entry, or to its top if already there. */
function goToView(next: View): void {
  if (next === view) {
    window.scrollTo({ top: 0, behavior: motion() ? "smooth" : "auto" });
    return;
  }
  window.clearTimeout(scrollTimer);
  replaceAddr(addrHref());
  if (view === "lab") lastLabSearch = addrSearch(); // the Lab keeps its setting for the way back
  view = next;
  pushAddr(next === "lab" ? `${location.pathname}${lastLabSearch}` : next === "tools" ? urlFor(pairId, null) : `${location.pathname}?view=${next}`);
  showView();
  window.scrollTo({ top: 0 });
  if (next === "tools") onScroll();
}

// ---------------------------------------------------------------------------
// rendering

function renderExperiments(): void {
  const mk = (d: PairData, slim: boolean) => {
    const on = d.pair === pairId;
    const b = slim
      ? h("button", { type: "button", class: "exp-tab", role: "radio", "aria-checked": String(on), "data-focus": `tab:${d.pair}`, text: d.name })
      : h("button", { type: "button", class: "exp-row", role: "radio", "aria-checked": String(on), "data-focus": `row:${d.pair}` },
        h("span", { class: "exp-mark", "aria-hidden": "true" }),
        h("span", { class: "exp-name", text: d.name }),
        h("span", { class: "exp-builds", text: `${d.older} → ${d.newer}` }),
        h("span", { class: "exp-settings", text: d.settings }));
    b.tabIndex = on ? 0 : -1;
    b.addEventListener("click", () => setPair(d.pair));
    return b;
  };
  swap(expTable, base!.pairs.map((d) => mk(d, false)));
  swap(expSwitch, base!.pairs.map((d) => mk(d, true)));
}
for (const group of [expTable, expSwitch]) {
  group.addEventListener("keydown", (e) => {
    const list = base?.pairs ?? [];
    const i = list.findIndex((d) => d.pair === pairId);
    let j = i;
    if (e.key === "ArrowDown" || e.key === "ArrowRight") j = (i + 1) % list.length;
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") j = (i + list.length - 1) % list.length;
    else return;
    e.preventDefault();
    if (list[j]) setPair(list[j]!.pair);
  });
}

/** Replace a container's children; if focus was inside, put it back on the element with the same key. */
function swap(container: HTMLElement, nodes: Node[]): void {
  const active = document.activeElement as HTMLElement | null;
  const key = active && container.contains(active) ? active.dataset.focus ?? null : null;
  container.replaceChildren(...nodes);
  if (key) container.querySelector<HTMLElement>(`[data-focus="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
}

function largestStep(steps: StepRow[]): StepRow | undefined {
  return steps.reduce<StepRow | undefined>((a, s) => (!a || graded(s) > graded(a) ? s : a), undefined);
}


function renderStory(): void {
  const d = pairData();
  const s = d.story;
  const N = d.functions;

  // 1 the task
  const task = chapterEl("task");
  task.text.replaceChildren(
    p(`The newer build, ${d.newer}, has ${count(s.starts)} functions. For ${count(N)} of them the older build, ${d.older}, has a function of the same name, going by the debug files. Those have a counterpart, and pairing them is the task.`),
    p("The rest are new, renamed, or generated differently by the compiler; no pair for them can be confirmed."));
  task.fig.replaceChildren(metricsBlock([
    frow("have a counterpart", bar([{ cls: "neutral", share: N / s.starts }]), rate(N, s.starts), `of ${count(s.starts)}`,
      `Functions of the newer build whose name also occurs in the older build. These ${count(N)} are what every share of functions on this page is counted against.`)]));

  // 2 Ghidra
  const gh = chapterEl("ghidra");
  const gradedList = s.ghidraRight != null;
  gh.text.replaceChildren(
    p("In this setup BinDiff and Version Tracking do not read the binaries themselves. Both work on Ghidra's analysis: BinDiff through a BinExport file, Version Tracking directly. A function Ghidra does not list cannot be paired by either."),
    p(gradedList
      ? `For the newer build Ghidra and BinExport list ${count(s.ghidraListed)} entries. ${count(s.ghidraRight!)} are real function starts and ${count(s.ghidraInside ?? 0)} are addresses inside another function.${listRest(s.ghidraThunk, s.ghidraOther)}`
      : `For the newer build Ghidra and BinExport list ${count(s.ghidraListed)} entries. This list was graded for the game-like experiment only, so the bar shows how many are listed, not how many of them are real.`),
    p(`Analysing and exporting the two builds took ${dur(s.analysisOldS)} and ${dur(s.analysisNewS)}.`));
  gh.fig.replaceChildren(metricsBlock([gradedList
    ? frow("functions found", bar([{ cls: "neutral", share: s.ghidraRight! / s.starts }]), rate(s.ghidraRight!, s.starts), `of ${count(s.starts)}`,
      "Real function starts in Ghidra's list, as a share of all functions in the newer build. The grader checked each listed address against the debug file.")
    : frow("entries listed", bar([{ cls: "soft", share: Math.min(1, s.ghidraListed / s.starts) }]), count(s.ghidraListed), "not graded",
      `Entries in Ghidra's list, drawn against the ${count(s.starts)} functions of the newer build. No rate is given: the list was not graded, and some entries are not functions.`)]));

  // 3 BinDiff
  const bd = chapterEl("bindiff");
  const big = largestStep(d.steps.bindiff);
  bd.text.replaceChildren(
    p("BinDiff compares the two exports and pairs as many functions as it can, each with a similarity score. It is made to hand an analyst candidates to filter, not to decide alone."),
    p("One thing had to be fixed first. Ghidra gives unnamed functions placeholder names that contain their address, and BinDiff's name matching paired functions by them. The placeholder names were neutralised before the run."),
    p(`After the analyses, BinDiff itself took ${dur(s.bindiffS)}.`));
  bd.fig.replaceChildren(metricsBlock([
    ...scoreRows(d, d.totals.bindiff, "bindiff"),
    ...(big ? [groupHead("Its largest step", big.label), ...gradeRows(big, "pairs from this step")] : []),
  ]));

  // 4 Version Tracking
  const vt = chapterEl("vt");
  vt.text.replaceChildren(
    p("Version Tracking is Ghidra's own comparison. Run automatically, it accepts the pairs it trusts and leaves the rest alone."),
    p(s.vtDefaultOom
      ? `With Ghidra's default 2 GB of memory it ran out after ${dur(s.vtDefaultS)} and returned no pairs. The result here is a second run with ${s.vtHeapGb} GB.`
      : "It finished with Ghidra's default 2 GB of memory."),
    p(`After the analyses, Version Tracking took ${dur(s.vtS)}.`));
  vt.fig.replaceChildren(metricsBlock(scoreRows(d, d.totals.vt, "vt")));

  // 5 the matcher
  const mt = chapterEl("matcher");
  const last = d.steps.matcher[d.steps.matcher.length - 1];
  const scale = Math.max(1, ...d.steps.matcher.map(graded));
  mt.text.replaceChildren(
    p("FuncMatch_msvc was written for this task and for MSVC builds. It finds the functions itself and pairs them in ten steps. The first steps need strong evidence: the same class name and virtual-function slot, read from the type information MSVC leaves in a stripped binary, or identical code. The last step only goes by position in the address order."),
    s.matcherRight != null
      ? p(s.matcherRight === s.starts
        ? `Its own list has ${count(s.matcherListed)} entries. All ${count(s.starts)} real function starts of the newer build are among them, and ${count(s.matcherInside ?? 0)} addresses inside another function.${listRest(s.matcherThunk, s.matcherOther)}`
        : `Its own list holds ${count(s.matcherRight)} of the ${count(s.starts)} real function starts of the newer build.`)
      : p(`Its own list has ${count(s.matcherListed)} entries for the newer build, which has ${count(s.starts)} functions. A list can be longer than the build has functions, because it also holds jump stubs and a few wrong addresses. This list was graded for the game-like experiment only, so no share is given here.`),
    p("Its last step, address order, is where most of its errors are. Without that step it pairs fewer functions, and far fewer wrongly."),
    p(`From two binaries to pairs it took ${dur(s.matcherS)}. BinDiff took ${dur(s.analysisOldS + s.analysisNewS + s.bindiffS)} and Version Tracking ${dur(s.analysisOldS + s.analysisNewS + s.vtS)}, most of it Ghidra's analysis.`),
    p("It was developed on OpenTTD builds. The other two were not."));
  mt.fig.replaceChildren(
    metricsBlock([
      ...scoreRows(d, d.totals.matcher, "matcher"),
      ...(last ? [groupHead("Its last step", last.label), ...gradeRows(last, "pairs from this step")] : []),
      groupHead("Without the last step", "the first nine steps only"),
      ...coverageRows(d, s.noOrder, null),
      frow(labelDot("wrong", "wrong"), null, rate(s.noOrder.wrong, decided(s.noOrder)), `of ${count(decided(s.noOrder))} decided`, X.wrong),
    ]),
    h("p", { class: "fig-head", text: "its ten steps, in order" }),
    h("div", { class: "srow scols", "aria-hidden": "true" },
      h("span", { text: "step" }), h("span", { class: "sep", text: "graded pairs" }), h("span"),
      h("span", { class: "sep", text: "how they graded" }), h("span", { class: "sep with-dot" }, dot("wrong"), "wrong"), h("span", { class: "sep with-dot" }, dot("cant"), "can't tell")),
    ...d.steps.matcher.map((st) => {
      const mag = h("span", { class: "magbar" });
      mag.style.setProperty("--w", `${(graded(st) / scale) * 100}%`);
      return h("div", { class: "srow", title: STEP_RULE[st.key] ?? "" },
        h("span", { class: "s-name" }, h("b", { text: st.key }), ` ${st.label}`),
        h("span", { class: "sep s-mag" }, mag),
        h("span", { class: "s-num", text: count(graded(st)) }),
        h("span", { class: "sep" }, split(st)),
        h("span", { class: "sep s-num", text: rate(st.wrong, decided(st)) }),
        h("span", { class: "sep s-num", text: rate(st.nocp, graded(st)) }));
    }));

  // 6 side by side
  const side = chapterEl("side");
  side.text.replaceChildren(p("One grader, the same two builds, three tools."));
  side.fig.replaceChildren(
    h("p", { class: "fig-head", text: "functions paired right, by where the function comes from" }),
    ...originRows(d),
    h("p", { class: "fig-note", text: "The grader does not split wrong pairs by origin." }),
    h("p", { class: "fig-head", text: "what this does not show" }),
    h("ul", { class: "limits" },
      h("li", { text: "The three do not aim at the same thing. BinDiff offers every candidate, Version Tracking keeps only what it trusts, and the matcher was tuned on OpenTTD. Their full outputs are three different answers to how sure a pair must be." }),
      h("li", { text: "They start from different function lists: Ghidra's for two of them, its own for the matcher." }),
      h("li", { text: "This is one project and one compiler. It compares three tools under one grader; it does not rank them in general." })),
    h("p", { class: "fig-note", text: "Per-step and per-function data are in the repository." }));

  renderSeeded();
  renderGodot();
  renderBoard();
  footer.replaceChildren(h("p", { text:
    `Stored grader outputs for ${d.older} → ${d.newer}: ` +
    TOOL_IDS.map((t) => `${TOOL_NAME[t]} ${d.tools[t].consultation}`).join(", ") +
    `, matcher without its last step ${s.noOrderCons}` +
    (s.ghidraCons ? `, function lists ${s.ghidraCons} and ${s.matcherInvCons}` : "") +
    `. Matcher time from CONSOLIDATED_RESULTS ${s.matcherSSource}; other times from the run records. ` +
    "Wrong is a share of the pairs the grader could decide; can't tell is a share of all graded pairs. No grader runs in this page." }));
}

/** The seeded configuration. One pair only, so it does not change with the experiment picked above. */
function renderSeeded(): void {
  const S = base!.seeded;
  const ch = chapterEl("seeded");
  const pb = S.plain.bindiff;
  const sb = S.seeded.bindiff;
  ch.text.replaceChildren(
    p(`BinDiff and Version Tracking work from Ghidra's function list, and in the game-like build Ghidra finds ${rate(S.plain.ghidra_right, S.starts)} of the function starts. Is that why the two fall short? ` +
      "To test it, Ghidra was handed the matcher's list of function starts before its analysis. The test and its predictions were written down first. It was run on the game-like experiment only."),
    p(`Ghidra then finds every start. Of the ${count(S.seeded.seeds)} starts it was handed, ${count(S.seeded.seeds_not_starts)} are not real ones.`),
    p(`BinDiff on the fuller list pairs a little more and gets more wrong. ${count(S.seeded.top.wrong)} of its ${count(sb.wrong)} wrong pairs carry BinDiff's top similarity of 1.0, against ${count(S.plain.top_wrong)} in the plain run. ` +
      "Why was not tested; one reading is that many small functions look alike and the wrong twin gets picked."),
    p(`Version Tracking ran out of memory at an ${S.vt.heap_gb} GB heap after about ${Math.round(S.vt.wall_s / 60)} minutes and gave no result. It was not run again with more. ` +
      `On a second pair (${S.second_pair.label}) there is no result either: BinDiff stopped with an internal error whose cause was not found, and Version Tracking was not run.`),
    p("So handing Ghidra every function start fixes finding functions. It does not fix matching them. The plain runs above stand as they are; this is a second configuration beside them."));

  const cov = (label: string, part: number, whole: number, what: string) =>
    frow(label, bar([{ cls: "right", share: whole > 0 ? part / whole : 0 }]), rate(part, whole), `of ${count(whole)}`, what);
  const wrongRow = (label: string, g: { right: number; wrong: number }, what: string) =>
    frow(label, bar([{ cls: "wrong", share: decided({ ...g, nocp: 0 }) > 0 ? g.wrong / (g.right + g.wrong) : 0 }]), rate(g.wrong, g.right + g.wrong), `of ${count(g.right + g.wrong)} decided`, what);
  ch.fig.replaceChildren(metricsBlock([
    groupHead("Function starts Ghidra finds", "of the starts in the newer build"),
    frow("plain", bar([{ cls: "neutral", share: S.plain.ghidra_right / S.starts }]), rate(S.plain.ghidra_right, S.starts), `of ${count(S.starts)}`,
      `Ghidra's own analysis lists ${count(S.plain.ghidra_right)} of the ${count(S.starts)} function starts in the newer build.`),
    frow("seeded", bar([{ cls: "neutral", share: S.seeded.ghidra_right / S.starts }]), rate(S.seeded.ghidra_right, S.starts), `of ${count(S.starts)}`,
      `Handed the matcher's list first, Ghidra lists ${count(S.seeded.ghidra_right)} of the ${count(S.starts)} function starts.`),
    groupHead("BinDiff: functions it pairs right", "of the functions that have a counterpart"),
    cov("all, plain", pb.paired_right, pb.functions, "BinDiff on Ghidra's own function list, names neutralised: all functions with a counterpart."),
    cov("all, seeded", sb.paired_right, sb.functions, "BinDiff on the seeded function list, names neutralised: all functions with a counterpart."),
    cov("OpenTTD's own, plain", pb.own_right, pb.own_functions, "Plain run, counting only functions from OpenTTD's own source."),
    cov("OpenTTD's own, seeded", sb.own_right, sb.own_functions, "Seeded run, counting only functions from OpenTTD's own source."),
    cov("compiler-generated, plain", pb.cg_right, pb.cg_functions, "Plain run, counting only compiler-generated functions."),
    cov("compiler-generated, seeded", sb.cg_right, sb.cg_functions, "Seeded run, counting only compiler-generated functions."),
    h("p", { class: "m-head" }, h("span", { class: "m-title", text: "Pairs that are wrong" }),
      h("span", { class: "m-caption" }, labelDot("wrong", "of the pairs the grader could decide"))),
    wrongRow("BinDiff, plain", pb, `Plain run: ${count(pb.wrong)} of BinDiff's ${count(pb.right + pb.wrong)} decided pairs are wrong. Counting can't tell as wrong too, it is ${rate(pb.wrong + pb.nocp, graded(pb))}.`),
    wrongRow("BinDiff, seeded", sb, `Seeded run: ${count(sb.wrong)} of BinDiff's ${count(sb.right + sb.wrong)} decided pairs are wrong. Counting can't tell as wrong too, it is ${rate(sb.wrong + sb.nocp, graded(sb))}.`),
    wrongRow("FuncMatch_msvc, same pair", S.matcher, `The matcher on the same two builds, for comparison: ${count(S.matcher.wrong)} of ${count(S.matcher.right + S.matcher.wrong)} decided pairs are wrong.`),
  ]));
}

/** The second project. It does not change with the experiment picked above. */
function renderGodot(): void {
  const { rows, run } = base!.godot;
  const ch = chapterEl("godot");
  const first = rows.find((r) => r.graded)!;
  const bd = rows.find((r) => r.key === "bindiff");
  const vt = rows.find((r) => r.key === "vt");
  ch.text.replaceChildren(
    p(`The same run on a second, much larger project: the Godot editor, 4.7.1 to 4.7.2. ${count(first.functions)} functions of the newer build have a counterpart.`),
    p("It is a patch release, and little changed between the two builds. That makes it an easy pair: it shows scale and speed, not where the matcher's limits are."),
    p("With the memory limits used for OpenTTD, none of the diff tools' steps ran through. Their results here are from a larger machine with no time limit."),
    p(`Version Tracking ${vt?.note ?? "did not finish"}.`),
    bd ? p(`${rate(run.topWrong, run.breakdownWrong)} of BinDiff's wrong pairs come from one step, ${run.topWrongStep}. Pairing each address with the same address in the other build gets no pair right, because the code moved between the releases.`) : "");

  const cover = (part: number, whole: number) => [
    h("span", { class: "sep g-bar" }, bar([{ cls: "right", share: whole > 0 ? part / whole : 0 }])),
    h("span", { class: "g-num", text: rate(part, whole) }),
  ];
  const table: HTMLElement[] = [
    h("div", { class: "grow-row gcols", "aria-hidden": "true" },
      h("span", { text: "functions paired right" }),
      h("span", { class: "sep g-head", text: `all, of ${count(first.functions)}` }),
      h("span", { class: "sep g-head", text: `Godot's own, of ${count(first.ownFunctions)}` }),
      h("span", { class: "sep g-head", text: `compiler-generated, of ${count(first.cgFunctions)}` }),
      h("span", { class: "sep g-head with-dot" }, dot("wrong"), "wrong, of decided pairs")),
  ];
  for (const r of rows) {
    if (!r.graded) {
      table.push(h("div", { class: "grow-row" },
        h("span", { class: "g-name", text: r.label }),
        h("span", { class: "sep g-status", text: r.note ?? "no result" })));
      continue;
    }
    table.push(h("div", { class: "grow-row", "aria-label": `${r.label}: ${rate(r.pairedRight, r.functions)} of all functions paired right, ${rate(r.wrong, decided(r))} of decided pairs wrong` },
      h("span", { class: "g-name", text: r.label }),
      ...cover(r.pairedRight, r.functions),
      ...cover(r.ownRight, r.ownFunctions),
      ...cover(r.cgRight, r.cgFunctions),
      // the wrong share gets its own bar, so a row with nothing right and everything wrong reads as such
      h("span", { class: "sep g-bar" }, bar([{ cls: "wrong", share: decided(r) > 0 ? r.wrong / decided(r) : 0 }])),
      h("span", { class: "g-num", text: rate(r.wrong, decided(r)) }),
      h("span", { class: "g-of of", text: `of ${count(decided(r))}` })));
  }

  // run times, as recorded; not one machine, so the caption says where each ran
  const times: { label: string; s: number; text: string; where: string; cls: string }[] = [
    { label: "Version Tracking", s: run.vtStoppedS, text: `stopped at ${dur(run.vtStoppedS)}, unfinished`, where: "larger machine", cls: "soft" },
    { label: "BinDiff, as shipped", s: run.bindiffShippedS, text: dur(run.bindiffShippedS), where: "larger machine", cls: "neutral" },
    { label: "BinDiff, names neutralised", s: run.bindiffS, text: dur(run.bindiffS), where: "larger machine", cls: "neutral" },
    { label: "FuncMatch_msvc (Python)", s: run.matcherPyHiS, text: `${(run.matcherPyLoS / 60).toFixed(0)} to ${(run.matcherPyHiS / 60).toFixed(0)} min`, where: "desktop PC", cls: "neutral" },
    { label: "FuncMatch_msvc (Rust port)", s: run.matcherRustS, text: dur(run.matcherRustS), where: "desktop PC", cls: "neutral" },
  ];
  const maxT = Math.max(...times.map((t) => t.s));
  const timeRows = times.map((t) => {
    const f = h("span", { class: `fill ${t.cls}` });
    f.style.setProperty("--w", `${(t.s / maxT) * 70}%`);
    return h("div", { class: "time-row" },
      h("span", { class: "g-name", text: t.label }),
      h("span", { class: "tbar", "aria-hidden": "true" }, f, h("span", { class: "t-val", text: t.text })),
      h("span", { class: "of", text: t.where }));
  });
  const lo = Math.min(run.analysisOldS, run.analysisNewS);
  const hi = Math.max(run.analysisOldS, run.analysisNewS);

  ch.fig.replaceChildren(
    ...table,
    h("p", { class: "fig-head", text: "time for the pairing step" }),
    ...timeRows,
    h("p", { class: "fig-note wide", text:
      `The machines differ, so this is not a like-for-like race. Preparation comes on top: Ghidra's analysis of each build took ${(lo / 3600).toFixed(1)} to ${(hi / 3600).toFixed(1)} h, the matcher's own reading of each build about ${((run.extractOldS + run.extractNewS) / 120).toFixed(1)} min. ` +
      "The Rust version is a pilot port of the matching step; it writes the same output as the Python version." }),
    h("p", { class: "fig-note", text: `Stored grader outputs: ${rows.filter((r) => r.cons).map((r) => `${r.label} ${r.cons}`).join(", ")}; BinDiff's steps D110. Wrong is a share of the pairs the grader could decide.` }));
}

function originRows(d: PairData): HTMLElement[] {
  const out: HTMLElement[] = [
    // the tools are named once, above; in the rows a coloured line marks whose number it is
    h("p", { class: "origin-key" }, ...TOOL_IDS.map((t) => h("span", { class: `tool-${t}` }, h("span", { class: "key-line", "aria-hidden": "true" }), TOOL_NAME[t]))),
    h("div", { class: "origin-row origin-head", "aria-hidden": "true" }, h("span"),
      h("span", { class: "origin-axis" }, ...[0, 0.25, 0.5, 0.75, 1].map((v) => {
        const s = h("span", { text: v === 0 ? "0" : `${v * 100} %` });
        s.style.left = `${v * 100}%`;
        return s;
      })),
      h("span")),
  ];
  for (const g of ORIGIN_GROUPS) {
    const rows = TOOL_IDS.map((t) => d.coverage.find((c) => c.tool === t && c.group === g)).filter((c): c is NonNullable<typeof c> => !!c);
    const functions = rows[0]?.functions ?? 0;
    out.push(h("div", { class: "origin-row" },
      h("span", { class: "origin-name" }, h("span", { text: ORIGIN_NAME[g] }), h("span", { class: "of", text: ` of ${count(functions)}` })),
      h("span", { class: "origin-strip", "aria-hidden": "true" }, h("span", { class: "origin-rail" }),
        ...rows.map((c) => {
          const mark = h("span", { class: `odot tool-${c.tool}` });
          mark.style.left = `${(c.pairedRight / c.functions) * 100}%`;
          return mark;
        })),
      h("span", { class: "origin-rates" }, ...rows.map((c) =>
        h("span", { class: `num tool-${c.tool}`, "aria-label": `${TOOL_NAME[c.tool]} ${pct(c.pairedRight / c.functions)}` },
          h("span", { class: "key-line", "aria-hidden": "true" }), pct(c.pairedRight / c.functions))))));
  }
  return out;
}

function renderBoard(): void {
  const d = pairData();
  const s = d.story;
  const N = d.functions;
  const setFill = (r: BoardRow, shares: number[]) => r.fills.forEach((f, i) => f.style.setProperty("--w", `${Math.max(0, Math.min(1, shares[i] ?? 0)) * 100}%`));

  board.listedHead.textContent = `functions listed, of ${count(s.starts)} in the newer build`;
  const gShare = (s.ghidraRight ?? s.ghidraListed) / s.starts;
  setFill(board.ghidra, [gShare]);
  board.ghidra.fills[0]!.className = `fill ${s.ghidraRight != null ? "neutral" : "soft"}`;
  // a rate only where the list was graded; an ungraded list is a number of entries, which can pass the number of functions
  board.ghidra.val.textContent = s.ghidraRight != null ? pct(gShare) : count(s.ghidraListed);
  board.ghidra.sub.textContent = s.ghidraRight != null ? "real function starts" : "entries listed, not graded";
  const mShare = Math.min(1, (s.matcherRight ?? s.matcherListed) / s.starts);
  setFill(board.matcherList, [mShare]);
  board.matcherList.fills[0]!.className = `fill ${s.matcherRight != null ? "neutral" : "soft"}`;
  board.matcherList.val.textContent = s.matcherRight != null ? pct(mShare) : count(s.matcherListed);
  board.matcherList.sub.textContent = s.matcherRight != null ? "real function starts" : "entries listed, not graded";

  board.pairedHead.textContent = `functions paired right, of ${count(N)}`;
  for (const t of TOOL_IDS) {
    const tot = d.totals[t];
    const r = board.paired[t];
    setFill(r, [tot.pairedRight / N]);
    r.val.textContent = rate(tot.pairedRight, N);
    r.sub.replaceChildren(dot("wrong"), `${rate(tot.wrong, decided(tot))} of its decided pairs wrong`);
  }

  // run time: one bar per tool on a shared scale, no rail (time has no 100 %), value at the bar's end
  const analyses = s.analysisOldS + s.analysisNewS;
  const parts: { tool: ToolId; ghidra: number; own: number; note: string }[] = [
    { tool: "bindiff", ghidra: analyses, own: s.bindiffS, note: `${dur(analyses)} Ghidra, ${dur(s.bindiffS)} BinDiff` },
    { tool: "vt", ghidra: analyses, own: s.vtS, note: `${dur(analyses)} Ghidra, ${dur(s.vtS)} Version Tracking` },
    { tool: "matcher", ghidra: 0, own: s.matcherS, note: "reads the two binaries itself" },
  ];
  const maxT = Math.max(...parts.map((x) => x.ghidra + x.own));
  timeRows = parts.map((x) => {
    const seg = (cls: string, v: number) => {
      const f = h("span", { class: `fill ${cls}` });
      f.style.setProperty("--w", `${(v / maxT) * 74}%`); // the longest bar leaves room for its value
      return f;
    };
    const el = h("div", { class: "brow trow" },
      h("span", { class: "b-label" }, toolLabel(x.tool)),
      h("span", { class: "tbar", "aria-hidden": "true" },
        x.ghidra > 0 ? seg("soft", x.ghidra) : null, seg("neutral", x.own),
        h("span", { class: "t-val", text: dur(x.ghidra + x.own) })),
      h("span", { class: "b-sub", text: x.note }));
    return { el, after: x.tool };
  });
  board.timeBox.replaceChildren(...timeRows.map((r) => r.el));
  renderReveal();
}

function renderReveal(): void {
  for (const c of chapters) c.el.classList.toggle("revealed", revealed.has(c.id));
  for (const r of [...boardRows, ...timeRows]) r.el.classList.toggle("revealed", reached.has(r.after));
  for (const [id, a] of tocLinks) {
    if (id === current) a.setAttribute("aria-current", "true");
    else a.removeAttribute("aria-current");
  }
}

// ---------------------------------------------------------------------------
// scrolling: reveal chapters as they are reached, keep the chapter in the URL

function onScroll(): void {
  if (!base || view !== "tools") return;
  const vh = window.innerHeight;
  const atEnd = window.scrollY + vh >= document.documentElement.scrollHeight - 4;
  let now: ChapterId | null = null;
  let changed = false;
  const here = new Set<ChapterId>();
  for (const c of chapters) {
    const top = c.el.getBoundingClientRect().top;
    if (top < vh * 0.82 || atEnd) {
      here.add(c.id);
      if (!revealed.has(c.id)) {
        revealed.add(c.id);
        changed = true;
      }
    }
    if (top < Math.max(120, vh * 0.25)) now = c.id; // the chapter whose heading has reached the upper quarter
  }
  if (atEnd) now = chapters[chapters.length - 1]!.id; // the last chapter cannot reach the upper quarter
  if (window.scrollY < 8) now = null; // at the very top the link is the plain page
  if (now !== current) {
    current = now;
    changed = true;
  }
  // scrolling back up takes a tool's scores off the board again, so it always shows the story so far
  if (here.size !== reached.size || [...here].some((id) => !reached.has(id))) {
    reached = here;
    changed = true;
  }
  if (changed) renderReveal();
  // the chapter and the scroll position belong to the current history entry
  window.clearTimeout(scrollTimer);
  scrollTimer = window.setTimeout(() => replaceAddr(urlFor(pairId, current)), 150);
}
window.addEventListener("scroll", onScroll, { passive: true });
window.addEventListener("resize", onScroll, { passive: true });
ownScrollRestoration();

function goTo(id: ChapterId, push: boolean): void {
  if (push) {
    window.clearTimeout(scrollTimer);
    replaceAddr(urlFor(pairId, current));
    pushAddr(urlFor(pairId, id));
  }
  chapterEl(id).el.scrollIntoView({ block: "start", behavior: motion() ? "smooth" : "auto" });
}

/** Switch experiment in place: the reader stays at the same chapter, the numbers change. */
function setPair(next: string): void {
  if (!base || next === pairId || !base.byPair.has(next)) return;
  window.clearTimeout(scrollTimer);
  replaceAddr(urlFor(pairId, current));
  const anchor = current ? chapterEl(current).el : null;
  const before = anchor ? anchor.getBoundingClientRect().top : 0;
  pairId = next;
  pushAddr(urlFor(pairId, current), window.scrollY);
  renderExperiments();
  renderStory();
  // texts differ a little in length between experiments; keep the chapter where it was on screen
  if (anchor) window.scrollBy({ top: anchor.getBoundingClientRect().top - before });
}

onAddrChange((y) => {
  const q = new URLSearchParams(addrSearch());
  view = viewOf(addrSearch(), addrChapter());
  if (view !== "tools") {
    showView(y);
    return;
  }
  showView();
  if (!base) return;
  const want = q.get("pair") ?? DEFAULT_PAIR;
  pairId = base.byPair.has(want) ? want : DEFAULT_PAIR;
  renderExperiments();
  renderStory();
  const hash = addrChapter();
  if (typeof y === "number") window.scrollTo({ top: y });
  else if (isChapter(hash)) chapterEl(hash).el.scrollIntoView({ block: "start" });
  onScroll();
});

// ---------------------------------------------------------------------------
// start

async function start(): Promise<void> {
  showView(savedScroll());
  try {
    base = await loadBase();
  } catch (err) {
    status.textContent = "The data snapshot could not be loaded.";
    console.error(err);
    return;
  }
  status.remove();
  live.hidden = false;
  if (!base.byPair.has(pairId)) pairId = base.byPair.has(DEFAULT_PAIR) ? DEFAULT_PAIR : base.pairs[0]!.pair;
  renderExperiments();
  renderStory();
  if (view !== "tools") return; // the Tools story is ready for when the reader goes there
  const y = savedScroll();
  const hash = addrChapter();
  if (typeof y === "number") window.scrollTo({ top: y });
  else if (isChapter(hash)) chapterEl(hash).el.scrollIntoView({ block: "start" });
  onScroll();
}

void start();
