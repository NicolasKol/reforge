// The Lab page: the original REFORGE gates. Three chapters explain, with fixed figures. Then two
// pictures of one setting: the sieve, where a gate is lifted by clicking it, and the board, where
// every control and every result sits on one screen.
// The setting and the chapter live in the URL. Every number is a recount of stored
// per-function measurements; nothing is re-run.
// The board has three tabs: the 15 C programs, and the two Windows builds the same gates ran on.
// The builds come as counts per gate outcome (scripts/export_lab_builds.py), not as rows.
import { addrChapter, addrHref, addrSearch, pushAddr, replaceAddr } from "../address";
import { h } from "../dom";
import { bar, frow, groupHead, metricsBlock, p, rate } from "../figures";
import { count } from "../format";
import { LEVELS } from "./bundle.ts";
import { GATES, type GateId } from "./gates.ts";
import {
  PUBLISHED_STRONG, SET_IDS, choicesOf, evaluate, evaluateBuild, gate5Reach, isPublished, publishedSetting,
  type BuildDataset, type BuildId, type DataChoice, type Evaluation, type LabDataset, type LevelYield, type Reading, type SetId, type Setting,
} from "./model.ts";

const CHAPTERS = [
  { id: "what", title: "What the gates do" },
  { id: "byte", title: "The missing byte" },
  { id: "gate5", title: "Why gate 5 has so little to do" },
  { id: "sieve", title: "The sieve" },
  { id: "play", title: "Play with the gates" },
] as const;
type ChapterId = (typeof CHAPTERS)[number]["id"];
const isChapter = (v: string): v is ChapterId => CHAPTERS.some((c) => c.id === v);
/** Chapter names of the first version of this page, kept so old links still land. */
const OLD_CHAPTER: Record<string, ChapterId> = { strong: "play", ladder: "play" };

const DATA_LABEL: Record<DataChoice | Reading, string> = {
  published: "as published",
  byte: "last byte restored",
  corrected: "corrected pipeline",
  // the three readings of the source step, named as on the Truth page
  main: "six changes (main)",
  selection: "six changes, copies as one",
  as_written: "as written for C",
};
const SET_LABEL: Record<SetId, string> = { c: "15 C programs", openttd: "OpenTTD 15.3", godot: "Godot 4.7.2" };
const BUILD_IDS: BuildId[] = ["openttd", "godot"];
/** The yield rows of a build: where a function comes from. Short label, then what it holds. */
const ORIGIN: Record<string, [string, string]> = {
  own: ["own", "functions written in the project itself"],
  libraries: ["libraries", "functions of libraries that are built with the project"],
  standard: ["standard", "functions of the C++ standard library and the C runtime"],
  compiler: ["compiler", "functions the compiler generated that still have source lines"],
};
/** What a set's stored result is called, and what its yield is a share of. */
const WORDS: Record<"c" | "build", { ran: string; base: string; by: string }> = {
  c: { ran: "published", base: "eligible functions", by: "by optimisation level" },
  build: { ran: "as run", base: "functions with source lines", by: "by where they come from" },
};
const wordsOf = (set: SetId) => WORDS[set === "c" ? "c" : "build"];

/** Plain names for the gates; the pipeline's own test is in the explanation. */
const GATE_PLAIN: Record<GateId, [string, string]> = {
  ORACLE_NOT_ACCEPT: ["debug record accepted", "The oracle accepted the function's debug record as a usable answer."],
  ALIGN_NOT_MATCH: ["found in the source", "The function was lined up with a place in the source code."],
  ALIGN_NOT_UNIQUE: ["one source candidate", "Exactly one place in the source fits; several candidates would make the answer ambiguous."],
  ALIGN_RATIO_LOW: ["source overlap high", "The function's lines and the source candidate's lines overlap by at least 0.95."],
  NOT_JOINED_STRONG: ["address match strong", "Where the debug information puts the function and where Ghidra found it overlap by at least the threshold."],
  IS_NOISE_FUNCTION: ["not a stub or helper", "The function is not an external block, a thunk, a compiler helper or an import proxy."],
  CFG_LOW: ["control flow recovered", "Ghidra recovered the function's control flow well enough."],
  FATAL_WARNING: ["no fatal warning", "The decompiler did not time out and left no unresolved indirect jump."],
};
const GATE5: GateId = "NOT_JOINED_STRONG";
/** Short names for the sieve, where a gate has an eighth of the width. */
const GATE_SHORT: Record<GateId, string> = {
  ORACLE_NOT_ACCEPT: "record accepted",
  ALIGN_NOT_MATCH: "found in source",
  ALIGN_NOT_UNIQUE: "one candidate",
  ALIGN_RATIO_LOW: "source overlap",
  NOT_JOINED_STRONG: "address match",
  IS_NOISE_FUNCTION: "not a stub",
  CFG_LOW: "control flow",
  FATAL_WARNING: "no fatal warning",
};

const THRESHOLD_MIN = 0.5;
const THRESHOLD_MAX = 1;
const THRESHOLDS = Array.from({ length: 51 }, (_, i) => Math.round((THRESHOLD_MIN + i * 0.01) * 100) / 100);
const clampT = (v: number) => Math.min(THRESHOLD_MAX, Math.max(THRESHOLD_MIN, Math.round(v * 100) / 100));

const list = (items: string[]) =>
  items.length <= 1 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;

// ---------------------------------------------------------------------------
// URL

function parse(search: string): Setting {
  const q = new URLSearchParams(search);
  const set = q.get("set") as SetId | null;
  const s = publishedSetting(set && SET_IDS.includes(set) ? set : "c");
  const data = q.get("data") as DataChoice | Reading | null;
  if (data && choicesOf(s.set).includes(data)) s.data = data;
  const strong = q.get("strong");
  if (strong && /^[01](\.\d{1,2})?$/.test(strong)) s.strong = clampT(Number(strong));
  const off = (q.get("off") ?? "").split(",").map((x) => Number(x));
  s.off = GATES.filter((g) => off.includes(g.n)).map((g) => g.id);
  return s;
}

function urlFor(s: Setting, chapter: ChapterId | null): string {
  const q = new URLSearchParams({ view: "lab" });
  if (s.set !== "c") q.set("set", s.set);
  if (s.data !== choicesOf(s.set)[0]) q.set("data", s.data);
  if (s.strong !== PUBLISHED_STRONG) q.set("strong", s.strong.toFixed(2));
  if (s.off.length) q.set("off", GATES.filter((g) => s.off.includes(g.id)).map((g) => g.n).join(","));
  return `${location.pathname}?${q.toString().replace(/%2C/gi, ",")}${chapter ? `#${chapter}` : ""}`;
}

const same = (a: Setting, b: Setting) => urlFor(a, null) === urlFor(b, null);

// ---------------------------------------------------------------------------
// rows that keep their elements, so bars move instead of being redrawn

const share = (part: number, whole: number) => (whole > 0 ? part / whole : 0);
const neutral = (part: number, whole: number) => bar([{ cls: "neutral", share: share(part, whole) }]);

interface YieldFigure {
  rows: HTMLElement[];
  update: (now: LevelYield[], published: LevelYield[], what: boolean, set: SetId, ownLabel: string) => void;
}

/** The label of a yield row and of its line in the chart. */
const yieldLabel = (set: SetId, level: string) => (set === "c" ? `-${level}` : ORIGIN[level]?.[0] ?? level);

/** Yield in four rows (optimisation levels, or where a build's functions come from), with a tick at the stored result. */
function yieldFigure(): YieldFigure {
  const parts = LEVELS.map((_, i) => {
    const fill = h("span", { class: "fill neutral" });
    const tick = h("span", { class: "tick" });
    const val = h("span", { class: "f-val" });
    const of = h("span", { class: "f-of" });
    const name = h("span", {});
    const row = h("div", { class: "frow", tabindex: 0 },
      // the same swatch as the line of this row in the threshold chart
      h("span", { class: "f-label" }, h("span", { class: `line-key lv${i}`, "aria-hidden": "true" }), name),
      h("span", { class: "f-bar" }, h("span", { class: "bar has-tick", "aria-hidden": "true" }, fill, tick)),
      val, of);
    return { row, fill, tick, val, of, name };
  });
  return {
    rows: parts.map((x) => x.row),
    update(now, published, what, set, ownLabel) {
      const w = wordsOf(set);
      parts.forEach((x, i) => {
        const y = now[i]!;
        const pub = published[i]!;
        x.name.textContent = yieldLabel(set, y.level);
        x.fill.style.setProperty("--w", `${share(y.pass, y.eligible) * 100}%`);
        x.tick.style.left = `${share(pub.pass, pub.eligible) * 100}%`;
        x.val.textContent = rate(y.pass, y.eligible);
        x.of.textContent = what ? `of ${count(y.eligible)} · ${w.ran} ${rate(pub.pass, pub.eligible)}` : `of ${count(y.eligible)}`;
        x.row.dataset.explain = set === "c"
          ? `Of the ${count(y.eligible)} functions eligible at ${y.level.replace("O", "-O")}, the share that passes every gate that is switched on. ` +
            `The tick marks the published result, ${rate(pub.pass, pub.eligible)} of ${count(pub.eligible)}.`
          : `${y.level === "own" ? `${ownLabel} functions` : `The ${ORIGIN[y.level]?.[1] ?? y.level}`}: of the ${count(y.eligible)} with source lines, the share that passes every gate that is switched on. ` +
            `The tick marks the result as run, ${rate(pub.pass, pub.eligible)} of ${count(pub.eligible)}.`;
      });
    },
  };
}

// ---------------------------------------------------------------------------

export interface Lab {
  el: HTMLElement;
  /** Show the page for the current URL; loads its data on first use. */
  show: (scrollY?: number) => Promise<void>;
  hide: () => void;
}

export function createLab(): Lab {
  let published: LabDataset | null = null;
  let corrected: LabDataset | null = null;
  let pubEval: Evaluation | null = null;
  const builds = {} as Record<BuildId, BuildDataset>;
  /** each set at the setting its stored results were made with */
  const ranEval = {} as Record<SetId, Evaluation>;
  let setting: Setting = publishedSetting();
  /** The board's numbers for a setting, whichever set it names. */
  const evalSet = (s: Setting): Evaluation =>
    s.set === "c" ? evaluate(published!, corrected!, s) : evaluateBuild(builds[s.set], s);
  let chapter: ChapterId | null = null;
  let visible = false;
  let burstUntil = 0;
  let dragging = false;
  let scrollTimer = 0;

  // ---- skeleton
  const status = h("p", { class: "status", text: "Loading the function records" });

  const chapterEls = CHAPTERS.map((c, i) => {
    const text = h("div", { class: "ch-text" });
    const fig = h("div", { class: "fig" });
    const el = h("section", { class: "chapter revealed", id: `lab-${c.id}`, "aria-labelledby": `lab-h-${c.id}` },
      h("h2", { id: `lab-h-${c.id}` }, h("span", { class: "ch-no", "aria-hidden": "true", text: String(i + 1) }), c.title),
      text, fig);
    return { id: c.id, el, text, fig };
  });
  const ch = (id: ChapterId) => chapterEls.find((c) => c.id === id)!;

  const live = h("div", { class: "lab-live" }, h("div", { class: "lab-story" }, ...chapterEls.map((c) => c.el)),
    h("footer", { class: "source" }, h("p", { text:
      "Function records: the published artifacts and the corrected replay, as exported by the earlier lab app (15 programs, four optimisation levels). " +
      "The gate logic is that app's engine, which reproduces the stored pipeline result for every record at the published setting. " +
      "\"Last byte restored\" is a simulation on the stored records, not a re-run of the join. " +
      "The two Windows builds: the rows the chain stored for every function record and reading (alignment report, sections 13.3 and 13.8), grouped by what each gate says about them and shipped as counts. " +
      "As run, the counts give the stored tier and the stored first failing gate for every record. " +
      "The sieve and the board are two pictures of the same recount." })));
  live.hidden = true;

  const el = h("div", { class: "view lab" },
    h("div", { class: "head" },
      h("h1", { text: "Lab" }),
      h("p", { class: "lede", text: "The original lab keeps a function only when eight gates agree that its answer key can be trusted. Read what they do, then lift them, move them and see what changes." }),
      h("p", { class: "setup", text: "The setup: 15 small C programs, compiled with GCC at four optimisation levels with debug information. Everything here is a recount of the measurements stored for those functions; nothing is compiled or decompiled again. Only the published setting produced the published results. Every other setting is a what-if." })),
    status, live);

  // ---- chapters 1 to 3 explain. Their figures are fixed; they are filled in once the records are loaded.
  ch("what").text.append(
    p("From the debug information the lab builds an answer key: for each function, its real name and where it sits in the binary. That key is only worth something where the lab can be sure it points at the right code."),
    p("So a function counts only when it passes eight gates in a row. The tool that applies them is FuncTier_gcc. Yield is the share of eligible functions that pass. The harder the compiler optimises, the more it rearranges, and the fewer pass."));

  ch("byte").text.append(
    p("The published pipeline had a defect at gate 5. When it compared where the debug information puts a function with where Ghidra found it, it lost the function's last byte. A function of N bytes could overlap by N minus one at most."),
    p("Gate 5 asks for an overlap of at least 0.90. With one byte gone, no function shorter than ten bytes can reach that, however well it was found."),
    p("Two repairs appear on this page. \"Last byte restored\" puts the byte back on the stored records. \"Corrected pipeline\" is the repaired run, which also follows inlined functions back to their definition, so more functions are eligible."));

  const g5Agree = h("p");
  const g5Short = h("p");
  ch("gate5").text.append(
    p("Gate 5 holds two address ranges for one function against each other: where the debug information says its code is, and where Ghidra found a function. It asks how much of the first lies inside the second."),
    g5Agree, g5Short,
    p("This holds for 15 small C programs. Gate 5 is a guard against functions that Ghidra cuts in a different place than the compiler did, and here that almost never happens."));

  ch("sieve").text.append(
    p("All functions enter on the left and run through the eight gates in order. At each gate the band gets thinner by what that gate is the first to stop; the hatched part is what it stops. What is left at the end is GOLD."),
    p("Click a gate to lift it. Its functions run on, and a later gate may stop them instead. The gates you lift here are the switches of the board in the next chapter: both show the same setting."));

  const idleNote = h("p");
  ch("play").text.append(
    p("Everything in the block below changes together. Gate 5 is on top: switch it off, or drag across its chart to move the threshold (arrow keys work too). Choose what the gates read, and switch the other gates one by one. The tick on a yield bar marks the published result."),
    idleNote,
    p("The tabs on top put the same gates on the two Windows builds from the Truth page, OpenTTD 15.3 and Godot 4.7.2."));

  function buildStatic(): void {
    if (!published || !corrected || !pubEval) return;
    const pub = pubEval;
    const byte = evaluate(published, corrected, { ...publishedSetting(), data: "byte" });
    const cor = evaluate(published, corrected, { ...publishedSetting(), data: "corrected" });

    ch("what").fig.replaceChildren(metricsBlock([
      groupHead("Yield as published", "eligible functions that pass every gate, by optimisation level"),
      ...pub.yields.map((y) => frow(`-${y.level}`, neutral(y.pass, y.eligible), rate(y.pass, y.eligible), `of ${count(y.eligible)}`,
        `Of the ${count(y.eligible)} functions eligible at ${y.level.replace("O", "-O")}, ${count(y.pass)} pass all eight gates in the published results.`)),
    ]));

    const smallRows: [DataChoice, Evaluation][] = [["published", pub], ["byte", byte], ["corrected", cor]];
    ch("byte").fig.replaceChildren(metricsBlock([
      groupHead("Functions shorter than ten bytes", "eligible ones that pass every gate, all levels"),
      ...smallRows.map(([d, ev]) => frow(DATA_LABEL[d], neutral(ev.small.pass, ev.small.eligible), rate(ev.small.pass, ev.small.eligible), `of ${count(ev.small.eligible)}`,
        `${count(ev.small.pass)} of the ${count(ev.small.eligible)} eligible functions shorter than ten bytes pass every gate, ${DATA_LABEL[d]}.` +
        (d === "corrected" ? " The corrected run has more eligible functions because it follows inlined functions back to their definition." : ""))),
    ]));

    const rPub = gate5Reach(published, corrected, "published");
    const rCor = gate5Reach(published, corrected, "corrected");
    const names = [...new Set(rCor.rest.map((r) => `${r.name} in ${r.program}`))];
    const between = rCor.rest.length === 0
      ? ""
      : names.length === 1
        ? ` The exception is ${names[0]}, at ${list(rCor.rest.map((r) => `‑${r.opt}`))}: there Ghidra's function covers ${list(rCor.rest.map((r) => r.ratio.toFixed(2)))} of the range.`
        : ` ${count(rCor.rest.length)} lie in between.`;
    g5Agree.textContent =
      `With the byte in place, the two ranges are the same bytes for ${count(rCor.whole)} of the ${count(rCor.reach)} functions that get as far as gate 5.` +
      `${between} A threshold has nothing to separate: almost every function sits at 1.00, and nothing sits just below it.`;
    g5Short.textContent =
      `In the published measurements ${count(rPub.oneShort)} of the ${count(rPub.reach)} were exactly one byte short, so a function of N bytes had an overlap of (N − 1) / N: ` +
      "0.50 for two bytes, 0.90 for ten, 0.99 for a hundred. The spread that the threshold cut through was function size, not how well Ghidra had found the function. " +
      "That is why the threshold moves the published yield and barely moves the corrected one.";
    ch("gate5").fig.replaceChildren(metricsBlock([
      groupHead("Functions that reach gate 5", "eligible ones that passed gates 1 to 4"),
      frow("one byte short, as published", neutral(rPub.oneShort, rPub.reach), rate(rPub.oneShort, rPub.reach), `of ${count(rPub.reach)}`,
        `As published, ${count(rPub.oneShort)} of the ${count(rPub.reach)} functions that reach gate 5 overlap by exactly their size minus one byte.`),
      frow("the same bytes, corrected", neutral(rCor.whole, rCor.reach), rate(rCor.whole, rCor.reach), `of ${count(rCor.reach)}`,
        `In the corrected run, the debug range of ${count(rCor.whole)} of the ${count(rCor.reach)} functions that reach gate 5 lies wholly inside the function Ghidra found.`),
    ]));

    const idle = GATES.filter((g) => pub.stoppedBy[g.id] === 0).map((g) => String(g.n));
    idleNote.textContent = idle.length
      ? `At the published setting ${idle.length === 1 ? "gate" : "gates"} ${list(idle)} never ${idle.length === 1 ? "stops" : "stop"} an eligible function on the C programs, so ${idle.length === 1 ? "its switch changes" : "their switches change"} nothing there.`
      : "On the C programs every gate stops at least one eligible function at the published setting.";
  }

  // ---- chapter 4: the board
  /** A row of tabs that behaves as one radio group: arrow keys move the choice. */
  function tabs(label: string, n: number, current: () => number, choose: (i: number) => void): { group: HTMLElement; buttons: HTMLButtonElement[] } {
    const group = h("div", { class: "choice", role: "radiogroup", "aria-label": label });
    const buttons = Array.from({ length: n }, (_, i) => {
      const b = h("button", { type: "button", class: "exp-tab", role: "radio" });
      b.addEventListener("click", () => choose(i));
      group.append(b);
      return b;
    });
    group.addEventListener("keydown", (e) => {
      const i = current();
      let j = i;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") j = (i + 1) % n;
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") j = (i + n - 1) % n;
      else return;
      e.preventDefault();
      choose(j);
      buttons[j]!.focus();
    });
    return { group, buttons };
  }
  const setLabel = (b: HTMLButtonElement, text: string) => {
    b.textContent = text;
    b.dataset.label = text;
  };

  /** The two rows of choices above a picture of the setting. The sieve and the board each have their own. */
  function makeControls(): { sets: HTMLElement; top: HTMLElement; update: (whatIf: boolean) => void } {
    // which function records: the tab keeps the threshold and the switches, and starts at the set's own reading
    const setTabs = tabs("Function records", SET_IDS.length, () => SET_IDS.indexOf(setting.set),
      (i) => commit({ ...setting, set: SET_IDS[i]!, data: choicesOf(SET_IDS[i]!)[0]! }, "push"));
    SET_IDS.forEach((id, i) => setLabel(setTabs.buttons[i]!, SET_LABEL[id]));
    const sets = h("div", { class: "board-top board-sets" },
      h("span", { class: "board-label", text: "functions of" }), setTabs.group);

    // what the gates read: three choices in every set
    const dataTabs = tabs("Measurements the gates read", 3, () => choicesOf(setting.set).indexOf(setting.data),
      (i) => commit({ ...setting, data: choicesOf(setting.set)[i]! }, "push"));
    const stateWord = h("span", { class: "board-state" });
    const reset = h("button", { class: "quiet-link", type: "button" });
    reset.addEventListener("click", () => commit(publishedSetting(setting.set), "push"));
    const top = h("div", { class: "board-top" },
      h("span", { class: "board-label", text: "the gates read" }), dataTabs.group,
      h("span", { class: "board-reset" }, stateWord, reset));
    return {
      sets, top,
      update(whatIf) {
        const set = setting.set;
        stateWord.textContent = whatIf ? "what-if" : set === "c" ? "as published" : "as run";
        reset.textContent = set === "c" ? "back to the published setting" : "back to the setting as run";
        reset.style.visibility = whatIf ? "visible" : "hidden";
        SET_IDS.forEach((id, i) => {
          setTabs.buttons[i]!.setAttribute("aria-checked", String(id === set));
          setTabs.buttons[i]!.tabIndex = id === set ? 0 : -1;
        });
        choicesOf(set).forEach((d, i) => {
          const b = dataTabs.buttons[i]!;
          if (b.dataset.label !== DATA_LABEL[d]) setLabel(b, DATA_LABEL[d]);
          b.setAttribute("aria-checked", String(d === setting.data));
          b.tabIndex = d === setting.data ? 0 : -1;
        });
      },
    };
  }
  const boardControls = makeControls();
  const sieveControls = makeControls();

  // ---- the sieve: the same setting as a band that runs through the gates
  const sieveIn = { n: h("span", { class: "sieve-n" }), what: h("span", { class: "sieve-what" }) };
  const sieveGates = GATES.map((g) => {
    const flow = h("span", { class: "sieve-flow" });
    const drop = h("span", { class: "sieve-drop" });
    const stop = h("span", { class: "sieve-rate" });
    const b = h("button", { class: "sieve-col sieve-gate", type: "button", role: "switch", "aria-label": `Gate ${g.n}, ${GATE_PLAIN[g.id][0]}` },
      h("span", { class: "sieve-band", "aria-hidden": "true" }, flow, drop),
      h("span", { class: "sieve-name" }, h("b", { text: String(g.n) }), h("span", { class: "sieve-short", text: GATE_SHORT[g.id] })),
      stop);
    b.addEventListener("click", () => {
      const off = setting.off.includes(g.id) ? setting.off.filter((x) => x !== g.id) : [...setting.off, g.id];
      commit({ ...setting, off }, "push");
    });
    return { id: g.id, n: g.n, test: g.test, b, flow, drop, stop };
  });
  const sieveGold = h("span", { class: "sieve-flow sieve-gold" });
  const sieveTick = h("span", { class: "sieve-tick" });
  const sieveGoldRate = h("span", { class: "sieve-rate" });
  const sieveOut = h("div", { class: "sieve-col sieve-out", tabindex: 0 },
    h("span", { class: "sieve-band", "aria-hidden": "true" }, sieveGold, sieveTick),
    h("span", { class: "sieve-name" }, h("b", { text: "GOLD" })),
    sieveGoldRate);
  const sieveEl = h("div", { class: "sieve" },
    h("div", { class: "sieve-col sieve-in" },
      h("span", { class: "sieve-band" }, sieveIn.n, sieveIn.what),
      h("span", { class: "sieve-name" }),
      h("span", { class: "sieve-rate sieve-cap", text: "stops first" })),
    ...sieveGates.map((g) => g.b), sieveOut);
  const sieveState = h("p", { class: "sieve-state", "aria-live": "polite" });
  const sieveBoard = metricsBlock([sieveControls.sets, sieveControls.top, sieveEl, sieveState], "Point at a gate to see what it stops. Click it to lift it.");
  sieveBoard.classList.add("lab-board", "sieve-board");
  ch("sieve").fig.append(sieveBoard);

  // one switch per gate, with the share of eligible functions the gate is the first to stop
  const gateParts = GATES.map((g) => {
    const sw = h("button", { class: "switch", type: "button", role: "switch", "aria-label": `Gate ${g.n}, ${GATE_PLAIN[g.id][0]}` },
      h("span", { class: "switch-knob", "aria-hidden": "true" }));
    sw.addEventListener("click", () => {
      const off = setting.off.includes(g.id) ? setting.off.filter((x) => x !== g.id) : [...setting.off, g.id];
      commit({ ...setting, off }, "push");
    });
    const fill = h("span", { class: "fill neutral" });
    const val = h("span", { class: "f-val" });
    const of = h("span", { class: "f-of" });
    const label = h("span", { class: "gate-label" }, sw, h("span", { class: "gate-name" }, h("b", { text: `${g.n} ` }), GATE_PLAIN[g.id][0]));
    const barEl = h("span", { class: "f-bar" }, h("span", { class: "bar", "aria-hidden": "true" }, fill));
    const row = g.id === GATE5
      ? h("div", { class: "gate-row g5-head" }, label,
          h("span", { class: "g5-stop" }, h("span", { class: "g5-stop-label", text: "stops first" }), barEl, val, of))
      : h("div", { class: "frow gate-row" }, label, barEl, val, of);
    row.dataset.explain = `${GATE_PLAIN[g.id][1]} Pipeline test: ${g.test}. The bar is the share of eligible functions this gate is the first to stop.`;
    return { id: g.id, sw, fill, val, of, row };
  });
  const g5 = gateParts.find((g) => g.id === GATE5)!;

  // gate 5's threshold. The chart is the control.
  const curveHost = h("div", {
    class: "curve", tabindex: 0, role: "slider", "aria-label": "Gate 5 threshold",
    "aria-valuemin": THRESHOLD_MIN, "aria-valuemax": THRESHOLD_MAX,
  });
  const thresholdWord = h("span", { class: "g5-threshold" });
  const curveKey = h("p", { class: "curve-key" },
    thresholdWord,
    h("span", { class: "curve-levels", "aria-hidden": "true" },
      ...LEVELS.map((_, i) => h("span", {}, h("span", { class: `line-key lv${i}` }), h("span", { class: "curve-level-name" })))));
  const curveNames = [...curveKey.querySelectorAll<HTMLElement>(".curve-level-name")];
  const gate5Block = h("div", { class: "g5" }, g5.row, curveKey, curveHost);

  const boardYield = yieldFigure();
  const smallFill = h("span", { class: "fill neutral" });
  const smallVal = h("span", { class: "f-val" });
  const smallOf = h("span", { class: "f-of" });
  const smallRow = h("div", { class: "frow", tabindex: 0 },
    h("span", { class: "f-label", text: "pass" }),
    h("span", { class: "f-bar" }, h("span", { class: "bar", "aria-hidden": "true" }, smallFill)),
    smallVal, smallOf);

  const yieldHead = groupHead("Yield", "");
  const smallHead = groupHead("Shorter than ten bytes", "");
  const gatesHead = groupHead("Stopped first by the other gates", "");
  const caption = (head: HTMLElement, text: string) => {
    head.querySelector(".m-caption")!.textContent = text;
  };
  const board = metricsBlock([
    boardControls.sets,
    boardControls.top,
    gate5Block,
    h("div", { class: "board-cols" },
      h("div", { class: "board-col board-yield" },
        yieldHead,
        ...boardYield.rows,
        smallHead,
        smallRow),
      h("div", { class: "board-col board-gates" },
        gatesHead,
        ...gateParts.filter((g) => g.id !== GATE5).map((g) => g.row))),
  ]);
  board.classList.add("lab-board");
  // what the chosen tab holds; under the board, so that changing the tab moves nothing above it
  const setNote = h("p", { class: "set-note" });
  ch("play").fig.append(board, setNote);

  let curveWidth = 0;
  new ResizeObserver(() => {
    const w = Math.round(curveHost.clientWidth);
    if (w > 0 && w !== curveWidth && published) layoutCurve();
  }).observe(curveHost);
  window.addEventListener("resize", () => {
    if (visible && published) layoutCurve();
  });
  // text set in the page's own fonts can be a few pixels taller than in the fallback ones
  void document.fonts?.ready.then(() => {
    if (visible && published) layoutCurve();
  });
  const gate5On = () => !setting.off.includes(GATE5);
  const tFromX = (clientX: number) => {
    const r = curveHost.getBoundingClientRect();
    const x0 = r.left + CM.left;
    const w = r.width - CM.left - CM.right;
    return clampT(THRESHOLD_MIN + ((clientX - x0) / Math.max(1, w)) * (THRESHOLD_MAX - THRESHOLD_MIN));
  };
  curveHost.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !gate5On()) return;
    dragging = false; // the first change of this drag is its own history entry
    curveHost.setPointerCapture(e.pointerId);
    curveHost.dataset.drag = "1";
    commit({ ...setting, strong: tFromX(e.clientX) }, "drag");
  });
  curveHost.addEventListener("pointermove", (e) => {
    if (curveHost.dataset.drag) commit({ ...setting, strong: tFromX(e.clientX) }, "drag");
  });
  const endDrag = (e: PointerEvent) => {
    if (!curveHost.dataset.drag) return;
    delete curveHost.dataset.drag;
    dragging = false;
    if (curveHost.hasPointerCapture(e.pointerId)) curveHost.releasePointerCapture(e.pointerId);
  };
  curveHost.addEventListener("pointerup", endDrag);
  curveHost.addEventListener("pointercancel", endDrag);
  curveHost.addEventListener("keydown", (e) => {
    if (!gate5On()) return;
    let t = setting.strong;
    if (e.key === "ArrowRight" || e.key === "ArrowUp") t += 0.01;
    else if (e.key === "ArrowLeft" || e.key === "ArrowDown") t -= 0.01;
    else if (e.key === "PageUp") t += 0.05;
    else if (e.key === "PageDown") t -= 0.05;
    else if (e.key === "Home") t = THRESHOLD_MIN;
    else if (e.key === "End") t = THRESHOLD_MAX;
    else return;
    e.preventDefault();
    commit({ ...setting, strong: clampT(t) }, "burst");
  });

  // ---- history
  type Mode = "push" | "burst" | "drag";
  function commit(next: Setting, mode: Mode): void {
    if (!published || same(next, setting)) return;
    setting = next;
    const now = performance.now();
    const replace = (mode === "burst" && now < burstUntil) || (mode === "drag" && dragging);
    if (mode === "burst") burstUntil = now + 800;
    if (mode === "drag") dragging = true;
    window.clearTimeout(scrollTimer);
    if (replace) replaceAddr(urlFor(setting, chapter));
    else {
      replaceAddr(addrHref());
      pushAddr(urlFor(setting, chapter), window.scrollY);
    }
    render();
  }

  // ---- rendering
  const CM = { left: 40, right: 14, top: 10, bottom: 26 };
  let CH = 200;
  let curve: LevelYield[][] = [];
  let curveKeyOf = "";

  /** As tall as leaves the whole board on one screen, within limits. */
  function chartHeight(): number {
    if (curveWidth < 560) return 200;
    const rest = board.offsetHeight - curveHost.offsetHeight;
    if (!(rest > 0)) return 240;
    return Math.round(Math.max(150, Math.min(300, window.innerHeight - rest - 24)));
  }

  /** Size the chart. Only when the page's shape changes, never on a change of setting, so nothing moves while playing. */
  function layoutCurve(): void {
    curveWidth = Math.max(260, Math.round(curveHost.clientWidth));
    CH = chartHeight();
    drawCurve();
  }

  function drawCurve(): void {
    if (!published || !corrected || !curveWidth) return;
    const W = curveWidth - CM.left - CM.right;
    const H = CH - CM.top - CM.bottom;
    const x = (t: number) => CM.left + ((t - THRESHOLD_MIN) / (THRESHOLD_MAX - THRESHOLD_MIN)) * W;
    const y = (v: number) => CM.top + (1 - v) * H;
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("width", String(curveWidth));
    svg.setAttribute("height", String(CH));
    svg.setAttribute("aria-hidden", "true");
    const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
      const n = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
      if (text != null) n.textContent = text;
      svg.append(n);
      return n;
    };
    for (const v of [0, 0.25, 0.5, 0.75, 1]) {
      add("line", { class: v === 0 ? "grid base" : "grid", x1: CM.left, x2: CM.left + W, y1: y(v) + 0.5, y2: y(v) + 0.5 });
      add("text", { class: "tickt", x: CM.left - 8, y: y(v) + 4, "text-anchor": "end" }, v === 0 ? "0" : `${v * 100} %`);
    }
    for (const t of [0.5, 0.6, 0.7, 0.8, 0.9, 1]) {
      add("text", { class: "tickt", x: x(t), y: CH - 6, "text-anchor": t === 0.5 ? "start" : t === 1 ? "end" : "middle" }, t.toFixed(2));
    }
    // the published threshold, then the current one
    add("line", { class: "pub-line", x1: x(PUBLISHED_STRONG) + 0.5, x2: x(PUBLISHED_STRONG) + 0.5, y1: CM.top, y2: CM.top + H });
    add("text", { class: "tickt", x: x(PUBLISHED_STRONG) - 5, y: CM.top + 10, "text-anchor": "end" }, `${wordsOf(setting.set).ran} 0.90`);
    LEVELS.forEach((_, li) => {
      // yield only changes at a threshold, so the line is a staircase
      let d = "";
      THRESHOLDS.forEach((t, i) => {
        const yl = curve[i]![li]!;
        const yy = y(share(yl.pass, yl.eligible));
        d += i === 0 ? `M${x(t)},${yy}` : `H${x(t)}V${yy}`;
      });
      add("path", { class: `curve-line lv${li}`, d });
    });
    if (gate5On()) {
      const cx = x(setting.strong);
      add("line", { class: "now-line", x1: cx + 0.5, x2: cx + 0.5, y1: CM.top, y2: CM.top + H });
      const idx = THRESHOLDS.indexOf(setting.strong);
      LEVELS.forEach((_, li) => {
        const yl = curve[Math.max(0, idx)]![li]!;
        add("circle", { class: `curve-dot lv${li}`, cx, cy: y(share(yl.pass, yl.eligible)), r: 4 });
      });
    }
    curveHost.replaceChildren(svg);
  }

  /** The band: what reaches each gate, what the gate stops first, and what is left as GOLD. */
  function renderSieve(ev: Evaluation, ran: Evaluation): void {
    const set = setting.set;
    const w = wordsOf(set);
    const base = ev.eligible;
    const gold = (e: Evaluation) => e.yields.reduce((a, y) => a + y.pass, 0);
    const pctOf = (n: number) => share(n, base) * 100;
    sieveIn.n.textContent = count(base);
    sieveIn.what.textContent = set === "c" ? "eligible functions" : "with source lines";
    let left = base;
    for (const g of sieveGates) {
      const on = !setting.off.includes(g.id);
      const n = ev.stoppedBy[g.id];
      left -= n;
      g.b.setAttribute("aria-checked", String(on));
      g.b.classList.toggle("is-off", !on);
      g.flow.style.setProperty("--h", `${pctOf(left)}%`);
      g.drop.style.setProperty("--h", `${pctOf(n)}%`);
      g.stop.textContent = !on ? "lifted" : n === 0 ? "none" : rate(n, base);
      g.stop.classList.toggle("is-big", on && share(n, base) >= 0.1);
      g.b.dataset.explain = `Gate ${g.n}. ${GATE_PLAIN[g.id][1]} ` + (on
        ? `It is the first gate to stop ${count(n)} of the ${count(base)} ${w.base} (${rate(n, base)}). ${count(left)} run on. Click to lift it.`
        : "It is lifted: every function passes it. Click to put it back.") +
        (g.id === GATE5 ? ` The threshold is ${setting.strong.toFixed(2)}; the board below moves it.` : "");
    }
    const g = gold(ev);
    const ranGold = gold(ran);
    sieveGold.style.setProperty("--h", `${pctOf(g)}%`);
    sieveGoldRate.textContent = rate(g, base);
    const whatIf = !isPublished(setting);
    sieveTick.style.top = `${share(ranGold, ran.eligible) * 100}%`;
    sieveTick.hidden = !whatIf;
    sieveOut.dataset.explain = `${count(g)} of the ${count(base)} ${w.base} pass every gate that is on (${rate(g, base)}).` +
      (whatIf ? ` The line marks the result ${set === "c" ? "as published" : "as run"}, ${rate(ranGold, ran.eligible)}.` : "");

    // what lifting did, said in counts; with everything else as it is
    const lifted = sieveGates.filter((x) => setting.off.includes(x.id));
    if (!lifted.length) {
      sieveState.textContent = whatIf
        ? `At this setting ${rate(g, base)} of the ${count(base)} ${w.base} reach GOLD. ${set === "c" ? "As published" : "As run"} it is ${rate(ranGold, ran.eligible)}.`
        : `${set === "c" ? "As published" : "As run"}: ${rate(g, base)} of the ${count(base)} ${w.base} reach GOLD.`;
      return;
    }
    const closed = evalSet({ ...setting, off: [] });
    const had = lifted.reduce((a, x) => a + closed.stoppedBy[x.id], 0);
    const freed = g - gold(closed);
    const one = lifted.length === 1;
    const names = `${one ? "gate" : "gates"} ${list(lifted.map((x) => String(x.n)))}`;
    sieveState.textContent =
      `With ${names} lifted, ${rate(g, base)} reach GOLD instead of ${rate(gold(closed), closed.eligible)}. ` +
      `${one ? "It" : "They"} had stopped ${count(had)}: ${count(freed)} of them now pass, and later gates stop ${count(had - freed)}.`;
  }

  function render(): void {
    if (!published || !corrected || !pubEval) return;
    const ev: Evaluation = evalSet(setting);
    const set = setting.set;
    const pub = ranEval[set];
    const whatIf = !isPublished(setting);
    const w = wordsOf(set);
    const build = set === "c" ? null : builds[set];

    boardControls.update(whatIf);
    sieveControls.update(whatIf);
    board.classList.toggle("is-whatif", whatIf);
    sieveBoard.classList.toggle("is-whatif", whatIf);
    renderSieve(ev, pub);

    caption(yieldHead, `${w.base} that pass, ${w.by}`);
    caption(smallHead, set === "c" ? "eligible functions, all levels" : "functions with source lines, all origins");
    caption(gatesHead, `share of ${w.base}`);
    ev.yields.forEach((y, i) => {
      curveNames[i]!.textContent = yieldLabel(set, y.level);
    });
    setNote.textContent = build
      ? `${build.build}: ${count(build.records)} function records, ${count(ev.eligible)} of them with source lines. Yield is a share of those, by where a function comes from. ` +
        "The first reading is the one the Truth page uses."
      : "15 small C programs at four optimisation levels. Yield is a share of the functions the oracle made eligible.";

    boardYield.update(ev.yields, pub.yields, whatIf, set, build?.own_label ?? "");
    smallFill.style.setProperty("--w", `${share(ev.small.pass, ev.small.eligible) * 100}%`);
    smallVal.textContent = rate(ev.small.pass, ev.small.eligible);
    smallOf.textContent = `of ${count(ev.small.eligible)}`;
    smallRow.dataset.explain = set === "c"
      ? `Eligible functions whose code is shorter than ten bytes, over all four levels: ${count(ev.small.pass)} of ${count(ev.small.eligible)} pass every gate at this setting.`
      : `Functions with source lines whose code is shorter than ten bytes: ${count(ev.small.pass)} of ${count(ev.small.eligible)} pass every gate at this setting. The lost byte of the C pipeline is not in this run.`;

    for (const g of gateParts) {
      const on = !setting.off.includes(g.id);
      g.sw.setAttribute("aria-checked", String(on));
      g.row.classList.toggle("is-off", !on);
      const n = ev.stoppedBy[g.id];
      g.fill.style.setProperty("--w", `${share(n, ev.eligible) * 100}%`);
      g.val.textContent = on ? rate(n, ev.eligible) : "off";
      g.of.textContent = on ? `of ${count(ev.eligible)}` : "";
    }

    // the curve depends on everything but the threshold itself
    const on5 = gate5On();
    const key = urlFor({ ...setting, strong: PUBLISHED_STRONG }, null);
    if (key !== curveKeyOf) {
      curveKeyOf = key;
      curve = THRESHOLDS.map((t) => evalSet({ ...setting, strong: t }).yields);
    }
    thresholdWord.textContent = on5 ? `passes at an overlap of at least ${setting.strong.toFixed(2)}` : "switched off: every function passes";
    curveHost.classList.toggle("is-off", !on5);
    curveHost.setAttribute("aria-disabled", String(!on5));
    curveHost.setAttribute("aria-valuenow", setting.strong.toFixed(2));
    curveHost.setAttribute("aria-valuetext", `${setting.strong.toFixed(2)}; yield ${ev.yields.map((y) => `${yieldLabel(set, y.level)} ${rate(y.pass, y.eligible)}`).join(", ")}`);
    drawCurve();
  }

  // ---- scrolling: keep the chapter in the URL
  function onScroll(): void {
    if (!visible || !published) return;
    const vh = window.innerHeight;
    const atEnd = window.scrollY + vh >= document.documentElement.scrollHeight - 4;
    let now: ChapterId | null = null;
    for (const c of chapterEls) {
      if (c.el.getBoundingClientRect().top < Math.max(120, vh * 0.25)) now = c.id;
    }
    if (atEnd) now = chapterEls[chapterEls.length - 1]!.id;
    if (window.scrollY < 8) now = null;
    chapter = now;
    window.clearTimeout(scrollTimer);
    scrollTimer = window.setTimeout(() => {
      if (visible) replaceAddr(urlFor(setting, chapter));
    }, 150);
  }
  window.addEventListener("scroll", onScroll, { passive: true });

  async function load(): Promise<void> {
    if (published && corrected) return;
    const get = async (name: string): Promise<LabDataset> => {
      const res = await fetch(`${import.meta.env.BASE_URL}${name}.json`);
      if (!res.ok) throw new Error(`${name}.json: HTTP ${res.status}`);
      return (await res.json()) as LabDataset;
    };
    const getBuild = async (id: BuildId): Promise<BuildDataset> => {
      const res = await fetch(`${import.meta.env.BASE_URL}lab_${id}.json`);
      if (!res.ok) throw new Error(`lab_${id}.json: HTTP ${res.status}`);
      return (await res.json()) as BuildDataset;
    };
    const [pubRows, corRows, ...buildSets] = await Promise.all([get("lab_published"), get("lab_corrected"), ...BUILD_IDS.map(getBuild)]);
    published = pubRows;
    corrected = corRows;
    BUILD_IDS.forEach((id, i) => {
      builds[id] = buildSets[i]!;
    });
    pubEval = evaluate(published, corrected, publishedSetting());
    for (const id of SET_IDS) ranEval[id] = evalSet(publishedSetting(id));
    buildStatic();
  }

  return {
    el,
    async show(scrollY) {
      visible = true;
      try {
        await load();
      } catch (err) {
        status.textContent = "The function records could not be loaded.";
        console.error(err);
        return;
      }
      if (!visible) return;
      status.hidden = true;
      live.hidden = false;
      setting = parse(addrSearch());
      render();
      layoutCurve();
      const hash = addrChapter();
      const target = isChapter(hash) ? hash : OLD_CHAPTER[hash];
      if (typeof scrollY === "number") window.scrollTo({ top: scrollY });
      // the board is what a link to the last chapter is about, so it is what lands on screen
      else if (target === "play") board.scrollIntoView({ block: "end" });
      else if (target) ch(target).el.scrollIntoView({ block: "start" });
      onScroll();
    },
    hide() {
      visible = false;
      window.clearTimeout(scrollTimer);
    },
  };
}
