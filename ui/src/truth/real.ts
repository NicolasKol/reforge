// Part three of the Truth page: the lab pipeline of part one, run on two real C++ programs.
// Six chapters with fixed figures and one control, the stepper through the six changes.
// Every number is quoted from finished reports or counted from stored records (truth.json, "real").
import { addrLink } from "../address";
import { h } from "../dom";
import { dur, groupHead, metricsBlock, mxHead, mxRow, p, rate, bar, type MxCell } from "../figures";
import { count } from "../format";

type B = "openttd" | "godot";
type Pair = [number, number];
interface Doubt {
  gold: number;
  misread_span: number;
  folded: number;
  cleanup: number;
  macro_sibling: number;
  cant_tell: number;
  spelling: number;
  examined: boolean;
}
export interface RealData {
  steps: Record<B, { of: number; rows: [number, number, number][] }>;
  c: { records: number; code: number; eligible: number; match: number; gate3_first: number; ambiguous: number; shared_start: number; files: number; files_parse_error: number };
  targets: Record<B, number>;
  records: Record<B, number>;
  causes: {
    defs_not_top: Pair;
    names_rejected: Pair;
    header_copies: Pair;
    lambdas_enclosing: Pair;
    macro_line: Pair;
    macro_line_largest: number;
    path_spelling: Pair;
    misread_span_ties: Pair;
    folded: { openttd: Pair; godot_share: number };
    cleanup: Record<B, Pair>;
    inline_lines: Pair;
    parse_files: Record<B, Pair>;
    nofold_own_match: Pair;
    folded_other_source: Pair;
    folded_other_source_own: Pair;
  };
  cost: Record<B, { seconds: number; peak_mb: number }>;
  first_fail: Record<B, { stops: number[]; gold: number; no_lines: number }>;
  tiers: Record<B, { gold: number; silver: number; bronze: number; none: number; bronze_no_lines: number }>;
  gold_groups: Record<B, { key: string; gold: number; of: number }[]>;
  doubt: { openttd: Doubt; godot: Doubt; span: { lines: number; files: number; parse_errors: number; functions: number } };
  examples: { key: string; source: string; at: string; verdict: "right" | "wrong"; like: number; what: string }[];
  plain_disagree: Record<B, Pair>;
  ambiguous_final: Record<B, Pair>;
}
/** What part three reads from the older blocks of truth.json. */
export interface RealContext {
  own: Record<B, number>;
  ownGold: Record<B, Record<"as_written" | "main" | "selection", number>>;
  ghidra: { functions: number; promoted: number; records: number; strong: number; none: number };
}

export const STEP_COUNT = 7;
/** The source step as written, then the six changes in the order they were measured. */
const STEPS: { n: string; label: string; text: string }[] = [
  { n: "", label: "as written for C", text: "Every rule as coded for the C programs. They read a function definition only at the top level of a file, and most C++ definitions sit inside classes and namespaces." },
  { n: "1", label: "C++ names", text: "Names such as Foo::Bar, operators and destructors are read by C++ rules. No function moves, because this step never reads names. The name check further down needs them." },
  { n: "2", label: "definitions at any depth", text: "Definitions are read inside classes, namespaces and templates too. Nearly every function now has a candidate, but many have several: a function in a header is found once for every file that includes it." },
  { n: "3", label: "lambdas", text: "A lambda becomes an entry of its own. For now it ties with the function around it, which covers the same lines." },
  { n: "4", label: "header copies count once", text: "The copies of one header definition in many files count as one candidate. This settles most of the ties that change 2 made." },
  { n: "5", label: "an enclosing definition is no tie", text: "A definition that encloses the best candidate is not a second candidate. This settles the lambdas." },
  { n: "6", label: "a broken candidate is no tie", text: "A candidate with a parse error in it is not a second candidate when the best one parsed cleanly." },
];

const BUILDS: [string, string] = ["OpenTTD 15.3", "Godot 4.7.2"];
const share = (part: number, whole: number) => (whole > 0 ? part / whole : 0);
/** A rate for a cell. An exact zero is written as a word, so it cannot be read as a rounded-off rate. */
const shown = (part: number, whole: number) => (part === 0 ? "none" : rate(part, whole));
const cell = (part: number, whole: number, explain: string, value = shown(part, whole)): MxCell =>
  ({ fills: [{ cls: "neutral", share: share(part, whole) }], value, explain });
/** A bar in two parts: the solid one, then a hatched one. */
const split = (solid: number, hatched: number, whole: number, explain: string): MxCell =>
  ({ fills: [{ cls: "neutral", share: share(solid, whole) }, { cls: "hatch", share: share(hatched, whole) }], value: rate(solid + hatched, whole), explain });
const legend = (...items: [string, string][]) =>
  h("p", { class: "mx-legend" }, ...items.map(([cls, text]) => h("span", {}, h("span", { class: `mx-key ${cls}`, "aria-hidden": "true" }), text)));
const wide = (el: HTMLElement) => {
  el.classList.add("wide");
  return el;
};

export interface RealParts {
  ch: (id: "changes" | "causes" | "lab" | "gates" | "wrong" | "heldout") => { text: HTMLElement; fig: HTMLElement };
}

export function buildReal(d: RealData, ctx: RealContext, parts: RealParts, opts: { setStep: (n: number) => void; toSieve: () => void }): { renderStep: (n: number) => void } {
  const S = d.steps;
  const C = d.causes;
  const own = ctx.own;
  const last = STEP_COUNT - 1;
  const at = (b: B, s: number, k: 0 | 1 | 2) => S[b].rows[s]![k];

  // ---- the six changes, one at a time
  parts.ch("changes").text.append(
    p("The pipeline of part one was then run on real open-source C++ programs: OpenTTD, and Godot, a project no rule was written on. Run as written, its C-specific rules failed. With a small set of measured changes it lined up most functions, and the errors that remain have causes that can be named. The method carried over. The rules did not."),
    p("It starts with the source step: finding each function in its source, with the PDB in place of DWARF. The figure runs it seven times on one build of each project, once as written for C and then with six changes added one after another. Click a step, or use the arrow keys."),
    p(`As written, ${rate(at("openttd", 0, 0), own.openttd)} of OpenTTD's own functions and ${rate(at("godot", 0, 0), own.godot)} of Godot's are found at one place. ` +
      `With all six changes it is ${rate(at("openttd", last, 0), own.openttd)} and ${rate(at("godot", last, 0), own.godot)}. The six were measured on OpenTTD and applied to Godot as they were.`));

  const cols = [`OpenTTD's own, of ${count(own.openttd)}`, `Godot's own, of ${count(own.godot)}`];
  const stepRows = STEPS.map((st, i) => {
    const b = h("button", { class: "mx-row step-row", type: "button", role: "radio" },
      h("span", { class: "mx-label" }, h("b", { class: "step-no", text: st.n }), st.label),
      ...(["openttd", "godot"] as B[]).map((k, j) =>
        h("span", { class: "mx-cell" },
          h("span", { class: "mx-tag", text: BUILDS[j] }),
          h("span", { class: "mx-bar" }, bar([{ cls: "neutral", share: share(at(k, i, 0), S[k].of) }, { cls: "hatch", share: share(at(k, i, 1), S[k].of) }])),
          h("span", { class: "mx-val", text: rate(at(k, i, 0), S[k].of) }))));
    b.style.setProperty("--mx-n", "2");
    b.addEventListener("click", () => opts.setStep(i));
    return b;
  });
  const stepGroup = h("div", { class: "steps", role: "radiogroup", "aria-label": "The source step as written, and the six changes" }, ...stepRows);
  let now = 0;
  stepGroup.addEventListener("keydown", (e) => {
    let j = now;
    if (e.key === "ArrowDown" || e.key === "ArrowRight") j = Math.min(last, now + 1);
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") j = Math.max(0, now - 1);
    else if (e.key === "Home") j = 0;
    else if (e.key === "End") j = last;
    else return;
    e.preventDefault();
    opts.setStep(j);
    stepRows[j]!.focus();
  });
  const stepNote = h("p", { class: "step-note", "aria-live": "polite" });
  const head = mxHead(cols, "rules of the source step");
  parts.ch("changes").fig.append(wide(h("div", { class: "metrics" },
    groupHead("Found in the source, step by step", "each project's own functions, one build each; the number is the share found at one place"),
    head, stepGroup,
    legend(["neutral", "found at one place"], ["hatch", "several places fit"], ["none", "not found"]),
    stepNote)));

  function renderStep(n: number): void {
    now = Math.max(0, Math.min(last, n));
    stepRows.forEach((b, i) => {
      b.setAttribute("aria-checked", String(i === now));
      b.tabIndex = i === now ? 0 : -1;
      b.classList.toggle("is-later", i > now);
    });
    const r = (b: B, s: number, k: 0 | 1 | 2) => rate(at(b, s, k), S[b].of);
    const moved = now === 0
      ? `Found at one place: OpenTTD ${r("openttd", 0, 0)}, Godot ${r("godot", 0, 0)}. Not found: ${r("openttd", 0, 2)} and ${r("godot", 0, 2)}.`
      : at("openttd", now, 0) === at("openttd", now - 1, 0) && at("godot", now, 0) === at("godot", now - 1, 0)
        ? "Both bars stay as they were."
        : `At one place: OpenTTD ${r("openttd", now - 1, 0)} → ${r("openttd", now, 0)}, Godot ${r("godot", now - 1, 0)} → ${r("godot", now, 0)}. ` +
          `Several places fit: ${r("openttd", now - 1, 1)} → ${r("openttd", now, 1)} and ${r("godot", now - 1, 1)} → ${r("godot", now, 1)}.`;
    stepNote.replaceChildren(h("b", { text: now === 0 ? "As written. " : `Change ${now}. ` }), `${STEPS[now]!.text} ${moved}`);
  }

  // ---- what each problem comes from
  parts.ch("causes").text.append(
    p("Each change answers one thing that differs between the C lab and these builds. So do the problems that no change solved. Sorted by where they come from, they fall into four groups: the language, the compiler and linker, the platform, and how the build was set up."),
    p("All four changed together here. C became C++, GCC became MSVC, Linux became Windows. So the figure says what each problem is tied to. It does not say how much each cause weighs."),
    p("What breaks depends on all of them. Rules that are right for one toolchain are not right for the next."));
  const crow = (label: string, [part, whole]: Pair, where: string, answer: string, explain: string) => {
    const el = h("div", { class: "crow", tabindex: 0 },
      h("span", { class: "c-label", text: label }),
      h("span", { class: "f-bar" }, bar([{ cls: "neutral", share: share(part, whole) }])),
      h("span", { class: "f-val", text: rate(part, whole) }),
      h("span", { class: "f-of", text: `of ${count(whole)} · ${where}` }),
      h("span", { class: "c-answer", text: answer }));
    el.dataset.explain = explain;
    return el;
  };
  parts.ch("causes").fig.append(wide(metricsBlock([
    groupHead("The language", "C became C++"),
    h("div", { class: "crow crow-head" }, h("span", {}), h("span", {}), h("span", {}), h("span", {}), h("span", { class: "c-answer", text: "what was done" })),
    crow("definitions below the top level of a file", C.defs_not_top, "OpenTTD", "change 2",
      `${count(C.defs_not_top[0])} of the ${count(C.defs_not_top[1])} function definitions in OpenTTD's own source are never at the top level of a file: they sit inside classes, namespaces or templates. The C rules read the top level only.`),
    crow("names the C rules cannot read", C.names_rejected, "OpenTTD", "change 1",
      `${count(C.names_rejected[0])} of the ${count(C.names_rejected[1])} source functions the C rules found in OpenTTD were rejected for a missing name, such as Foo::Bar. Change 1 leaves none.`),
    crow("a header function copied into many files", C.header_copies, "OpenTTD", "change 4",
      `Once definitions in headers are read, ${count(C.header_copies[0])} of OpenTTD's ${count(C.header_copies[1])} functions with source lines tie between copies of one header definition.`),
    crow("lambdas tied to the function around them", C.lambdas_enclosing, "OpenTTD", "changes 3 and 5",
      `${count(C.lambdas_enclosing[1])} lambda bodies in OpenTTD have code and source lines. With definitions read at any depth, ${count(C.lambdas_enclosing[0])} of them matched the function around them, which is the wrong function.`),
    crow("one macro line writes many functions", C.macro_line, "Godot", "open, tagged",
      `${count(C.macro_line[0])} of Godot's ${count(C.macro_line[1])} records where several places fit come from a line such as GDCLASS(BoxContainer, Container); that writes many functions at once. That one line alone ties ${count(C.macro_line_largest)} records. The line information cannot tell them apart, and no rule was changed.`),
    groupHead("The compiler and linker", "GCC became MSVC"),
    crow("identical functions folded into one address", C.folded.openttd, "OpenTTD", "tagged, rule kept",
      `${count(C.folded.openttd[0])} of OpenTTD's ${count(C.folded.openttd[1])} function records share their address with others. On the Godot builds it is ${rate(C.folded.godot_share, 1)}. The line information of a folded address belongs to the one function whose code was kept.`),
    crow("exception cleanup pieces as records of their own", C.cleanup.godot, "Godot", "tagged, rule kept",
      `${count(C.cleanup.godot[0])} of Godot's ${count(C.cleanup.godot[1])} function records are pieces that clean up after an exception; on OpenTTD ${count(C.cleanup.openttd[0])} of ${count(C.cleanup.openttd[1])}. Most have no source line. Those that have one point into the function they belong to.`),
    crow("inlined code recorded on the calling line", C.inline_lines, "OpenTTD", "kept as recorded",
      `In a sample of ${count(C.inline_lines[1])} line records for inlined code in OpenTTD's PDB, ${count(C.inline_lines[0])} put the code on the line of the call, where DWARF names the inlined function's own line. The run keeps what the PDB records.`),
    groupHead("The platform", "the Windows headers"),
    crow("source files with a parse error", C.parse_files.godot, "Godot", "change 6, in part",
      `${count(C.parse_files.godot[0])} of Godot's ${count(C.parse_files.godot[1])} source files and ${count(C.parse_files.openttd[0])} of OpenTTD's ${count(C.parse_files.openttd[1])} have at least one parse error after the headers are pulled in. On OpenTTD 99.0 % of the errors lie in the headers of the toolset, the Windows SDK and the packaged libraries.`),
    crow("ties with a misread header", C.misread_span_ties, "Godot", "open, tagged",
      `In ${count(C.misread_span_ties[0])} of Godot's ${count(C.misread_span_ties[1])} records where several places fit, one candidate is a Windows SDK declaration that the parser read as a function running across many files.`),
    groupHead("The build settings", "folding on or off"),
    crow("folded functions tied to another function's source", C.folded_other_source, "OpenTTD", "seen with a second build",
      `A second build of OpenTTD 15.3 with folding switched off shows where each folded function was really written. Of ${count(C.folded_other_source[1])} folded matches that can be compared, ${count(C.folded_other_source[0])} point at the source of the function whose code was kept. Among OpenTTD's own functions it is ${count(C.folded_other_source_own[0])} of ${count(C.folded_other_source_own[1])}, ${rate(C.folded_other_source_own[0], C.folded_other_source_own[1])}. ` +
      `Without folding, ${rate(C.nofold_own_match[0], C.nofold_own_match[1])} of OpenTTD's own functions are found at one place, against ${rate(at("openttd", last, 0), own.openttd)} with it.`),
  ])));

  // ---- what the C lab could not show
  parts.ch("lab").text.append(
    p("The 15 C programs were written to be small and clear. Some conditions of real C++ are rare in them, and some do not occur at all. The figure puts each one next to the two builds."),
    p("None of this says the lab was wrong for C. It says what rules built on it had never met."));
  const L3 = ["15 C programs", ...BUILDS];
  const c = d.c;
  const maxS = Math.max(d.cost.openttd.seconds, d.cost.godot.seconds);
  const maxM = Math.max(d.cost.openttd.peak_mb, d.cost.godot.peak_mb);
  const gb = (mb: number) => `${(mb / 1000).toFixed(1)} GB`;
  const g3 = (b: B) => d.first_fail[b].stops[2]!;
  parts.ch("lab").fig.append(wide(metricsBlock([
    groupHead("The same measure on the lab and on the two builds", "each rate is a share of that set's own functions, records or files"),
    mxHead(L3),
    mxRow("found at one place by the rules as written", L3, [
      cell(c.match, c.code, `${count(c.match)} of the ${count(c.code)} C functions with code match one place in the source, at all four optimisation levels together.`),
      cell(at("openttd", 0, 0), own.openttd, `${count(at("openttd", 0, 0))} of OpenTTD's ${count(own.openttd)} own functions, with every rule as coded for C.`),
      cell(at("godot", 0, 0), own.godot, `${count(at("godot", 0, 0))} of Godot's ${count(own.godot)} own functions, with every rule as coded for C.`),
    ]),
    mxRow("stopped first by gate 3, one source candidate", L3, [
      cell(c.gate3_first, c.eligible, `${count(c.gate3_first)} of the ${count(c.eligible)} eligible C functions fail gate 3 first, as published. A header function compiled into several files is rare in the lab.`),
      cell(g3("openttd"), d.targets.openttd, `${count(g3("openttd"))} of OpenTTD's ${count(d.targets.openttd)} functions with source lines fail gate 3 first, in the main reading.`),
      cell(g3("godot"), d.targets.godot, `${count(g3("godot"))} of Godot's ${count(d.targets.godot)} functions with source lines fail gate 3 first, in the main reading. Gate 3 becomes the main filter.`),
    ]),
    mxRow("tied because one line writes many functions", L3, [
      cell(0, c.code, `None of the ${count(c.code)}. All ${count(c.ambiguous)} C records where several places fit are copies of a header function.`),
      cell(d.ambiguous_final.openttd[0], d.ambiguous_final.openttd[1], `At most ${count(d.ambiguous_final.openttd[0])} of ${count(d.ambiguous_final.openttd[1])}: that is every OpenTTD record where several places still fit after the six changes, whatever the cause.`, `≤ ${rate(...d.ambiguous_final.openttd)}`),
      cell(C.macro_line[0], d.targets.godot, `${count(C.macro_line[0])} of Godot's ${count(d.targets.godot)} functions with source lines. They are ${rate(...C.macro_line)} of its records where several places fit.`),
    ]),
    mxRow("source files with a parse error", L3, [
      cell(c.files_parse_error, c.files, `${count(c.files_parse_error)} of the ${count(c.files)} C source files have a parse error in the stored reports. The written rule of the lab rejects such a file; the code only warns.`),
      cell(...C.parse_files.openttd, `All ${count(C.parse_files.openttd[1])} source files of the OpenTTD build. Under the written rule nothing would be lined up.`),
      cell(...C.parse_files.godot, `${count(C.parse_files.godot[0])} of the ${count(C.parse_files.godot[1])} source files of the Godot build.`),
    ]),
    mxRow("records that share their address with another", L3, [
      cell(c.shared_start, c.code, `None: no two of the ${count(c.code)} C functions with code start at the same address in one binary.`),
      cell(...C.folded.openttd, `${count(C.folded.openttd[0])} of OpenTTD's ${count(C.folded.openttd[1])} function records sit in a group of folded functions.`),
      cell(C.folded.godot_share, 1, `${rate(C.folded.godot_share, 1)} of the function records of the Godot builds sit in a group of folded functions (Godot pilot report; counted on its release pairs).`),
    ]),
    mxRow("records that are exception cleanup pieces", L3, [
      cell(0, c.records, `None of the ${count(c.records)} debug records. C has no exceptions.`),
      cell(...C.cleanup.openttd, `${count(C.cleanup.openttd[0])} of OpenTTD's ${count(C.cleanup.openttd[1])} function records.`),
      cell(...C.cleanup.godot, `${count(C.cleanup.godot[0])} of Godot's ${count(C.cleanup.godot[1])} function records: about three of every four.`),
    ]),
    groupHead("Cost of the last step, the gates, for all three readings", "bars against the larger of the two"),
    mxHead(L3),
    mxRow("time", L3, [
      "Not recorded for the C lab in the files read here.",
      cell(d.cost.openttd.seconds, maxS, `${count(d.cost.openttd.seconds)} seconds for the three readings of the OpenTTD build.`, dur(d.cost.openttd.seconds)),
      cell(d.cost.godot.seconds, maxS, `${count(d.cost.godot.seconds)} seconds for the three readings of the Godot build, close to an hour each.`, dur(d.cost.godot.seconds)),
    ]),
    mxRow("memory at the peak", L3, [
      "Not recorded for the C lab in the files read here.",
      cell(d.cost.openttd.peak_mb, maxM, `${count(d.cost.openttd.peak_mb)} MB for the largest process on the OpenTTD build.`, gb(d.cost.openttd.peak_mb)),
      cell(d.cost.godot.peak_mb, maxM, `${count(d.cost.godot.peak_mb)} MB for the largest process on the Godot build. A first attempt was stopped when it needed more than the machine had.`, gb(d.cost.godot.peak_mb)),
    ]),
  ])));

  // ---- the eight gates: who gets through
  const F = d.first_fail;
  const T = d.tiers;
  const sieveLink = h("a", { class: "quiet-link", href: addrLink("?view=lab&set=godot#sieve"), text: "Lift gate 3 yourself in the Lab's sieve." });
  sieveLink.addEventListener("click", (e) => {
    e.preventDefault();
    opts.toSieve();
  });
  const G = ctx.ghidra;
  parts.ch("gates").text.append(
    p(`The last steps of part one and the Lab's eight gates are one tool, FuncTier_gcc. It ran on the same two builds with its C code unchanged, apart from small adaptations for the Windows file format. ` +
      `On OpenTTD, Ghidra's output is accepted for ${count(G.functions)} functions; ${count(G.promoted)} of them exist only because an earlier run of another tool had marked them, and each carries a tag that says so. ` +
      `Of the ${count(G.records)} key records, ${count(G.strong)} are tied strongly to a Ghidra function and ${count(G.none)} have no Ghidra function at their address.`),
    p(`Then every record meets the gates in order. Most stop at the first, and on both builds these are mainly records without a source line: ${count(F.openttd.no_lines)} of ${count(F.openttd.stops[0]!)} on OpenTTD and ${count(F.godot.no_lines)} of ${count(F.godot.stops[0]!)} on Godot. Nearly all of the rest stop at gate 3, one source candidate.`),
    p(`What reaches GOLD is mostly code that is written once, in one file. Of OpenTTD's own functions ${rate(ctx.ownGold.openttd.main, own.openttd)} reach it, of Godot's ${rate(ctx.ownGold.godot.main, own.godot)}. ` +
      `The gap is mostly gate 3, so it says more about how the two projects are written than about how well they were lined up: with the copies of a header function counted once, it is ${rate(ctx.ownGold.openttd.selection, own.openttd)} and ${rate(ctx.ownGold.godot.selection, own.godot)}.`),
    p("Counting copies once also lets more doubtful records into GOLD, so it is not the main reading. Every number here names its reading and what it is a share of."),
    h("p", {}, sieveLink));
  const gateRow = (label: string, pick: (b: B) => number, what: string) =>
    mxRow(label, BUILDS, (["openttd", "godot"] as B[]).map((b, i) =>
      cell(pick(b), d.records[b], `${count(pick(b))} of the ${count(d.records[b])} function records of ${BUILDS[i]} ${what}`)));
  const later = (b: B) => F[b].stops.slice(3).reduce((a, n) => a + n, 0);
  const GROUP: Record<string, [string, string]> = {
    own: ["the project's own", "functions written in the project itself"],
    libraries: ["libraries built with it", "functions of libraries that are built with the project"],
    standard: ["standard library, C runtime", "functions of the C++ standard library and the C runtime. Their source is not part of the build, so none can be lined up"],
    compiler: ["compiler-generated", "functions the compiler generated that still have source lines"],
  };
  const READ: ["as_written" | "main" | "selection", string, string][] = [
    ["as_written", "as written for C", "every gate as coded for the C programs"],
    ["main", "six changes (main)", "the six changes, with every copy of a header function its own candidate"],
    ["selection", "six changes, copies as one", "the six changes, with the copies of one header function counted once"],
  ];
  const tierRow = (label: string, pick: (b: B) => number, what: string) =>
    mxRow(label, BUILDS, (["openttd", "godot"] as B[]).map((b, i) =>
      cell(pick(b), d.records[b], `${count(pick(b))} of the ${count(d.records[b])} function records of ${BUILDS[i]} ${what}`)));
  parts.ch("gates").fig.append(wide(metricsBlock([
    groupHead("Where records stop first", "share of all function records; main reading"),
    mxHead(BUILDS),
    mxRow("gate 1, debug record accepted", BUILDS, (["openttd", "godot"] as B[]).map((b, i) =>
      split(F[b].stops[0]! - F[b].no_lines, F[b].no_lines, d.records[b],
        `${count(F[b].stops[0]!)} of the ${count(d.records[b])} function records of ${BUILDS[i]} stop at gate 1. The hatched part, ${count(F[b].no_lines)}, has no source line at all: mostly exception cleanup pieces.`))),
    gateRow("gate 2, found in the source", (b) => F[b].stops[1]!, "pass gate 1 and are not found at one place in the source."),
    gateRow("gate 3, one source candidate", (b) => F[b].stops[2]!, "are found, but more than one source candidate is left. In the main reading every copy of a header function is a candidate."),
    gateRow("gates 4 to 8", (b) => later(b), "stop at one of the last five gates: source overlap, address match, stub, control flow, fatal warning."),
    gateRow("pass all eight: GOLD", (b) => F[b].gold, "pass every gate."),
    legend(["neutral", "has source lines"], ["hatch", "no source line"]),
    groupHead("GOLD by where a function comes from", "share of functions with source lines; main reading"),
    mxHead(BUILDS),
    ...d.gold_groups.openttd.map((g, gi) => mxRow(GROUP[g.key]?.[0] ?? g.key, BUILDS, (["openttd", "godot"] as B[]).map((b, i) => {
      const x = d.gold_groups[b][gi]!;
      return cell(x.gold, x.of, `${BUILDS[i]}, ${GROUP[g.key]?.[1] ?? g.key}: ${count(x.gold)} of the ${count(x.of)} with source lines reach GOLD.`);
    }))),
    groupHead("GOLD under each reading of the source step", "share of each project's own functions"),
    mxHead(BUILDS),
    ...READ.map(([key, label, what]) => mxRow(label, BUILDS, (["openttd", "godot"] as B[]).map((b, i) =>
      cell(ctx.ownGold[b][key], own[b], `${BUILDS[i]}, ${what}: ${count(ctx.ownGold[b][key])} of its ${count(own[b])} own functions reach GOLD.`)))),
    groupHead("All records by tier", "share of all function records; main reading"),
    mxHead(BUILDS),
    tierRow("GOLD", (b) => T[b].gold, "pass all eight gates."),
    tierRow("SILVER", (b) => T[b].silver, "are accepted by the key and tied strongly to a Ghidra function, but fail a gate."),
    mxRow("BRONZE", BUILDS, (["openttd", "godot"] as B[]).map((b, i) =>
      split(T[b].bronze - T[b].bronze_no_lines, T[b].bronze_no_lines, d.records[b],
        `${count(T[b].bronze)} of the ${count(d.records[b])} function records of ${BUILDS[i]} are BRONZE. The hatched part, ${count(T[b].bronze_no_lines)}, is records without a source line: the written rule gives them no tier, the code does. The code was kept and the mismatch is on record.`))),
    tierRow("no tier", (b) => T[b].none, "get no tier."),
    legend(["neutral", "as the written rule has it"], ["hatch", "BRONZE only by the code"]),
  ])));

  // ---- all gates passed, wrong source
  const D = d.doubt;
  const doubtful = (x: Doubt) => x.misread_span + x.folded + x.cleanup + x.macro_sibling + x.cant_tell;
  parts.ch("wrong").text.append(
    p("The gates check that the sources agree with each other. They do not check that the answer is right. So a record can pass all eight and still be tied to the wrong place in the source."),
    p(`The clearest case is on Godot. The parser misread one Windows header and took ${count(D.span.lines)} lines, across ${count(D.span.files)} files, for a single function called IUnknown. For ${count(D.span.functions)} template functions it is the only candidate, and it covers every one of their lines. So they pass gate 3 and gate 4 cleanly.`),
    p("In all these records the name the key gives the address is still right. What is wrong is the source function the record is tied to."),
    p(`Together ${rate(doubtful(D.godot), D.godot.gold)} of Godot's GOLD records and ${rate(doubtful(D.openttd), D.openttd.gold)} of OpenTTD's are doubtful in this way. On Godot every disagreement was sorted by its cause. On OpenTTD the folded ones were only counted. The rules were left as they are, and the records carry tags.`));
  const SCALE = 0.1;
  const dcell = (n: number, x: Doubt, what: string): MxCell =>
    ({ fills: [{ cls: "neutral", share: Math.min(1, share(n, x.gold) / SCALE) }], value: shown(n, x.gold), explain: what });
  const drow = (label: string, pick: (x: Doubt) => number, what: (n: number, x: Doubt, name: string) => string) =>
    mxRow(label, BUILDS, ([D.openttd, D.godot]).map((x, i) => dcell(pick(x), x, what(pick(x), x, BUILDS[i]!))));
  parts.ch("wrong").fig.append(wide(metricsBlock([
    groupHead("GOLD records tied to a doubtful source", "share of all GOLD records, main reading; bars on a scale to 10 %"),
    mxHead(BUILDS),
    drow("a misread header is the only candidate", (x) => x.misread_span, (n, x, name) =>
      n ? `${count(n)} of the ${count(x.gold)} GOLD records of ${name}: the source record is a span the parser misread, with the real definition somewhere inside it.`
        : `None found among the ${count(x.gold)} GOLD records of ${name}: its ${count(x.spelling)} plain name disagreements are all spelling.`),
    drow("folded: the address holds another function's code", (x) => x.folded, (n, x, name) =>
      `${count(n)} of the ${count(x.gold)} GOLD records of ${name} are folded and carry ${x.examined ? "the name of another function of their group, whose code the address holds" : "a name that disagrees with the source; these were counted, not sorted by cause"}.`),
    drow("cleanup pieces, tied to their parent's source", (x) => x.cleanup, (n, _x, name) =>
      `All ${count(n)} exception cleanup pieces among the GOLD records of ${name} carry the source of the function they belong to, not a source of their own.`),
    drow("a neighbour written by the same macro", (x) => x.macro_sibling, (n, _x, name) =>
      n ? `${count(n)} GOLD records of ${name} are tied to the function on the next line, which the same macro wrote. These are real wrong picks.` : `None found among the GOLD records of ${name}.`),
    drow("compiler-made wrappers that cannot be told", (x) => x.cant_tell, (n, _x, name) =>
      n ? `${count(n)} GOLD records of ${name} are wrappers the compiler made around a source function. Whether the source is theirs cannot be told.` : `None found among the GOLD records of ${name}.`),
    drow("together", doubtful, (n, x, name) => `${count(n)} of the ${count(x.gold)} GOLD records of ${name} (${rate(n, x.gold)}).`),
    groupHead("Three GOLD records of the Godot build", "all eight gates passed; the two names disagree"),
    h("div", { class: "gx-row gx-head" }, h("span", { text: "name in the key" }), h("span", { text: "source it is tied to" }), h("span", { text: "what it is" })),
    ...d.examples.map((x) => {
      const el = h("div", { class: "gx-row", tabindex: 0 },
        h("span", { class: "gx-name", text: x.key }),
        h("span", { class: "gx-name" }, x.source, h("span", { class: "gx-at", text: x.at })),
        h("span", { class: "with-dot gx-what" }, h("span", { class: `dot ${x.verdict}`, "aria-hidden": "true" }), x.what));
      el.dataset.explain = `${x.what.replace(/^./, (ch) => ch.toUpperCase())}. ${count(x.like)} GOLD records of the Godot build are of this kind.`;
      return el;
    }),
  ])));

  // ---- what only the second project showed
  const A = d.ambiguous_final;
  const PD = d.plain_disagree;
  parts.ch("heldout").text.append(
    p("The six changes were worked out on OpenTTD. Godot was then run with them unchanged, and it showed two things OpenTTD could not."),
    p(`One is the macro line. Godot writes whole families of functions with one line of source, and the line information cannot tell them apart. The other is the misread header as the only candidate. On OpenTTD a misread header only ever tied with a clean candidate, and change 6 drops it. On Godot it stands alone for ${count(D.span.functions)} functions, and no gate looks at it.`),
    p("Rules checked only on OpenTTD would have looked finished. That is the case for building this kind of truth per toolchain, and in a loop: compare what the compiler records with what ends up in the binary, check the rules on a program they were not written on, and tag what cannot be vouched for instead of dropping it silently."));
  const two = (label: string, o: Pair, g: Pair, what: string) =>
    mxRow(label, BUILDS, [
      cell(o[0], o[1], `OpenTTD 15.3: ${count(o[0])} of ${count(o[1])} ${what}`),
      cell(g[0], g[1], `Godot 4.7.2: ${count(g[0])} of ${count(g[1])} ${what}`),
    ]);
  parts.ch("heldout").fig.append(wide(metricsBlock([
    groupHead("Seen on both projects", "the rules were written on OpenTTD; Godot was held out"),
    mxHead(BUILDS),
    two("own functions found at one place, as written", [at("openttd", 0, 0), own.openttd], [at("godot", 0, 0), own.godot], "own functions, with every rule as coded for C."),
    two("own functions found at one place, six changes", [at("openttd", last, 0), own.openttd], [at("godot", last, 0), own.godot], "own functions, with the six changes."),
    two("stopped first by gate 3", [g3("openttd"), d.targets.openttd], [g3("godot"), d.targets.godot], "functions with source lines fail gate 3 first, in the main reading."),
    groupHead("Seen only on Godot", "after the six changes"),
    mxHead(BUILDS),
    two("several places still fit", A.openttd, A.godot, "functions with source lines still fit several places."),
    mxRow("… because one macro line writes many functions", BUILDS, [
      cell(A.openttd[0], A.openttd[1], `OpenTTD 15.3: at most ${count(A.openttd[0])} of ${count(A.openttd[1])}. That is every record where several places still fit, whatever the cause.`, `≤ ${rate(...A.openttd)}`),
      cell(C.macro_line[0], A.godot[1], `Godot 4.7.2: ${count(C.macro_line[0])} of ${count(A.godot[1])} functions with source lines, which is ${rate(...C.macro_line)} of its remaining ties.`),
    ]),
    // 1,781 of 45,085 is 3.95 %: with one decimal it would read 4.0 where the report writes 3.9, so this row has two
    mxRow("plain GOLD records whose name disagrees", BUILDS, (["openttd", "godot"] as B[]).map((b, i) =>
      cell(PD[b][0], PD[b][1], `${BUILDS[i]}: ${count(PD[b][0])} of ${count(PD[b][1])} GOLD records that are neither folded nor cleanup pieces carry a name that disagrees with their source.`,
        `${(share(...PD[b]) * 100).toFixed(2)} %`))),
    two("GOLD tied to a misread header", [D.openttd.misread_span, D.openttd.gold], [D.godot.misread_span, D.godot.gold], "GOLD records have a misread span as their only source candidate."),
  ])));

  return { renderStep };
}
