// The Truth page: where the two answer keys come from and how far each can be trusted.
// A scroll story in three parts. Part one is counted from the lab's function records; parts two
// and three quote finished reports. Part three (real.ts) has one control, the step through the six
// changes. The chapter and that step live in the URL.
import { addrChapter, addrHref, addrSearch, pushAddr, replaceAddr } from "../address";
import { h } from "../dom";
import { bar, frow, groupHead, metricsBlock, p, rate } from "../figures";
import { count } from "../format";
import { STEP_COUNT, buildReal, type RealData } from "./real";

const CHAPTERS = [
  { id: "key", title: "What an answer key is", part: "" },
  { id: "code", title: "Which functions have code", part: "Part one: 15 small C programs" },
  { id: "source", title: "Finding each function in its source", part: "" },
  { id: "ghidra", title: "Finding it in Ghidra's output", part: "" },
  { id: "pdb", title: "A second key, from PDB files", part: "Part two: a key for Windows builds" },
  { id: "checks", title: "Checking the key before using it", part: "" },
  { id: "changes", title: "The source step, and six changes to it", part: "Part three: the lab pipeline on real C++" },
  { id: "causes", title: "What each problem comes from", part: "" },
  { id: "lab", title: "What 15 small C programs could not show", part: "" },
  { id: "gates", title: "The eight gates: who gets through", part: "" },
  { id: "wrong", title: "All gates passed, wrong source", part: "" },
  { id: "heldout", title: "What only the second project showed", part: "" },
  { id: "limits", title: "What the key cannot say", part: "" },
] as const;
/** Chapter names of the earlier version of this page, kept so old links still land. */
const OLD_CHAPTER: Record<string, ChapterId> = { "openttd-source": "changes", chain: "gates" };
type ChapterId = (typeof CHAPTERS)[number]["id"];
const isChapter = (v: string): v is ChapterId => CHAPTERS.some((c) => c.id === v);
const stepOf = (search: string) => {
  const n = Number(new URLSearchParams(search).get("step"));
  return Number.isInteger(n) && n > 0 && n < STEP_COUNT ? n : 0;
};

interface Level {
  level: string;
  records: number;
  code: number;
  declared: number;
  no_code: number;
  match: number;
  ambiguous: number;
  no_match: number;
}
interface KeyCounts {
  with_code: number;
  named: number;
  strong: number;
  weak: number;
  none: number;
}
interface TruthData {
  c: {
    levels: Level[];
    ambiguous: number;
    ambiguous_functions: number;
    ambiguous_in_header: number;
    ambiguous_low_overlap: number;
    no_match: number;
    no_address: number;
    no_address_found_corrected: number;
    unrecovered_functions: number;
    lost_by_o3_published: number;
    lost_by_o3_with_code: number;
    key: { published: KeyCounts; corrected: KeyCounts };
  };
  pdb: {
    build: string;
    builds_what: string;
    absorbed_end_long: number;
    records: number;
    starts: number;
    origins: { key: string; label: string; n: number }[];
    funclets: number;
    fold_records: number;
    fold_groups: number;
    builds: number;
    open_disagreements: number;
    checks: { key: string; label: string; agree: number; of: number; what: string }[];
    faults: { key: string; label: string; open: number }[];
    absorbed_end_short: number;
  };
  align: {
    targets: number;
    own: number;
    as_written: { match: number; own_match: number };
    changed: { match: number; own_match: number; own_ambiguous: number };
    definitions: number;
    not_top_level: number;
    folded_known: number;
    folded_other_source: number;
    own_folded_same: number;
    own_folded_other: number;
  };
  chain: {
    records: number;
    ghidra_functions: number;
    ghidra_promoted: number;
    join: { strong: number; weak: number; multi: number; none: number };
    own: number;
    own_tiers: Record<"as_written" | "main" | "selection", { gold: number; silver: number; bronze: number; none: number }>;
    not_unique_first: { main: number; selection: number };
    gold_all: number;
    name_check: { key: string; label: string; agree: number; disagree: number }[];
    selection_folded_disagree: number;
    selection_funclets: number;
  };
  /** the same steps on the held-out project, one build */
  godot: {
    build: string;
    records: number;
    own: number;
    align: Record<"as_written" | "changed", { match: number; ambiguous: number; no_match: number }>;
    ghidra_functions: number;
    join: { strong: number; weak: number; multi: number; none: number };
    own_tiers: Record<"as_written" | "main" | "selection", { gold: number; silver: number; bronze: number; none: number }>;
    own_not_unique_first: { main: number; selection: number };
    gold_all: number;
    name_check: { key: string; label: string; agree: number; disagree: number }[];
  };
  /** part three: the lab pipeline on the two Windows builds */
  real: RealData;
}

const share = (part: number, whole: number) => (whole > 0 ? part / whole : 0);
const neutral = (part: number, whole: number) => bar([{ cls: "neutral", share: share(part, whole) }]);
const WORDS: Record<number, string> = { 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten" };
const lv = (level: string) => `‑${level}`;

export interface Truth {
  el: HTMLElement;
  show: (scrollY?: number) => Promise<void>;
  hide: () => void;
}

export function createTruth(go: { lab: () => void; labAt: (search: string, chapter: string) => void }): Truth {
  let data: TruthData | null = null;
  let chapter: ChapterId | null = null;
  let visible = false;
  let scrollTimer = 0;
  /** which of the seven runs of the source step is picked out in part three */
  let step = 0;
  let renderStep: (n: number) => void = () => {};

  const urlFor = (c: ChapterId | null) => `${location.pathname}?view=truth${step ? `&step=${step}` : ""}${c ? `#${c}` : ""}`;
  function setStep(n: number): void {
    if (n === step) return;
    step = n;
    window.clearTimeout(scrollTimer);
    replaceAddr(addrHref());
    pushAddr(urlFor(chapter), window.scrollY);
    renderStep(step);
  }

  const status = h("p", { class: "status", text: "Loading the counts" });
  const chapterEls = CHAPTERS.map((c, i) => {
    const text = h("div", { class: "ch-text" });
    const fig = h("div", { class: "fig" });
    const el = h("section", { class: "chapter revealed", id: `truth-${c.id}`, "aria-labelledby": `truth-h-${c.id}` },
      c.part ? h("p", { class: "part", text: c.part }) : "",
      h("h2", { id: `truth-h-${c.id}` }, h("span", { class: "ch-no", "aria-hidden": "true", text: String(i + 1) }), c.title),
      text, fig);
    return { id: c.id, el, text, fig };
  });
  const ch = (id: ChapterId) => chapterEls.find((c) => c.id === id)!;

  const live = h("div", { class: "truth-live" }, h("div", { class: "lab-story" }, ...chapterEls.map((c) => c.el)),
    h("footer", { class: "source" }, h("p", { text:
      "Part one is counted from the function records of the earlier lab app, as published and as corrected. " +
      "Part two quotes the per-build tables and the build report of the OpenTTD pilot. " +
      "Part three quotes the consolidated results for the source alignment on MSVC (version 13, rows I01 to I103) and sections 3 to 8, 12 and 13 of the alignment report; OpenTTD's steps are read from that report's analysis file. " +
      "The C side of its comparisons is counted from the lab's function records and the stored parse reports of the 15 programs. GOLD by origin comes from the Lab's count tables. " +
      "No debug file is read to draw this page." })));
  live.hidden = true;

  const el = h("div", { class: "view truth" },
    h("div", { class: "head" },
      h("h1", { text: "Truth" }),
      h("p", { class: "lede", text: "To grade a tool you need the right answer for every function. This is where the answers come from, and how far they can be trusted." }),
      h("p", { class: "setup", text: "The setup: a compiler can write debug information next to a binary, which says for each function what it is called and where its code sits. The tools and models in this work never see it. They get the binary without names, and the grader keeps the key." })),
    status, live);

  ch("key").text.append(
    p("A key entry says: the code from this address to that one is the function with this name, written at this place in the source. Two keys are used here. One, oracle_dwarf, is built from DWARF debug information for 15 small C programs compiled with GCC. The other, oracle_pdb, is built from the PDB files of Windows builds compiled with MSVC."),
    p("Each key has its own grader. Claims about the C programs are graded by FuncJudge_gcc, claims about the Windows builds by FuncJudge_msvc."),
    p("A key is only worth something where it is right. So each key is built in steps, each step drops or marks what it cannot vouch for, and each chapter shows how much is left."));

  const noAddress = h("p");
  const noAddressFound = h("p");
  ch("code").text.append(
    p("The debug information of a program lists every function the compiler heard of, not only the ones it compiled. Many records only declare a function that lives elsewhere, such as printf. They have no code in the binary, so there is nothing to key."),
    noAddress, noAddressFound);

  const sourceCounts = h("p");
  ch("source").text.append(
    p("The key should also say where a function was written, so that an answer can be held against the source. The debug information maps each instruction to a source line. A parser, Tree-sitter, says which lines belong to which function. The function whose lines cover the instructions is the match."),
    sourceCounts);

  const audit = h("p");
  const toLab = h("a", { class: "quiet-link", href: "?view=lab", text: "The Lab shows what that did to the results." });
  toLab.addEventListener("click", (e) => {
    e.preventDefault();
    go.lab();
  });
  ch("ghidra").text.append(
    p("The models are shown what the decompiler Ghidra makes of the binary. So each key entry has to be tied to the function Ghidra found at the same address. This is the step that the audit after publication corrected."),
    audit, h("p", {}, toLab));

  const pdbRecords = h("p");
  const pdbFold = h("p");
  ch("pdb").text.append(pdbRecords, pdbFold);

  const checksOpen = h("p");
  const checksFault = h("p");
  const checksLimit = h("p");
  ch("checks").text.append(checksOpen, checksFault, checksLimit);

  ch("limits").fig.append(h("ul", { class: "limits" },
    h("li", { text: "The key says what the compiler recorded. The cross-checks catch a disagreement between sources. They do not catch a mistake that all sources share." }),
    h("li", { text: "Across two releases the key pairs functions by name. A function that was renamed, or whose signature changed, has no counterpart by name. A pair with it is graded “can't tell”, not wrong." }),
    h("li", { text: "Where several functions are folded into one address, the key holds several names for the same code. Which of them a tool meant cannot be told from the address." }),
    h("li", { text: "The gates check that the sources agree. A record that passes all eight can still be tied to the wrong source, and only a second check, such as comparing names, shows it." }),
    h("li", { text: "The C key covers 15 small programs written for the purpose. The Windows key covers OpenTTD and Godot, one compiler and one platform. Neither says how a tool does on other software, or what the rules would meet on another toolchain." })));

  function build(d: TruthData): void {
    const L = d.c.levels;

    ch("code").fig.replaceChildren(metricsBlock([
      groupHead("Debug records with code of their own", "by optimisation level"),
      ...L.map((l) => frow(lv(l.level), neutral(l.code, l.records), rate(l.code, l.records), `of ${count(l.records)}`,
        `At ${lv(l.level)} the 15 programs have ${count(l.records)} debug records for functions. ${count(l.code)} have code of their own, ` +
        `${count(l.declared)} only declare a function, and ${count(l.no_code)} are written in the program but carry no address.`)),
      groupHead("Written in the program, no address in the record", "share of the same records"),
      ...L.map((l) => frow(lv(l.level), neutral(l.no_code, l.records), rate(l.no_code, l.records), `of ${count(l.records)}`,
        `${count(l.no_code)} of the ${count(l.records)} records at ${lv(l.level)} describe a function that is defined, not only declared, and has no address range in the binary.`)),
    ]));

    noAddress.textContent =
      `With optimisation a second group appears: functions that are written in the program but whose record carries no address. At ${lv("O0")} there are none. ` +
      `Many were worked into their callers or left out by the compiler. Others still have code: the compiler then describes a function in two records, one with the name and one with the address.`;
    noAddressFound.textContent =
      `As published, the key did not connect the two. By ${lv("O3")}, ${count(d.c.lost_by_o3_with_code)} of the ${count(d.c.lost_by_o3_published)} functions that had dropped out were still in the binary. ` +
      `The corrected run connects them: ${count(d.c.no_address_found_corrected)} of the ${count(d.c.no_address)} no-address records belong to a function it finds, named, under its second record. ` +
      `${WORDS[d.c.unrecovered_functions] ?? d.c.unrecovered_functions} functions have code that no record gives an address for, and neither run recovers them.`.replace(/^./, (c) => c.toUpperCase());
    sourceCounts.textContent =
      `A match counts only when one place fits clearly. In ${count(d.c.ambiguous)} records, which are ${count(d.c.ambiguous_functions)} functions, several places fit. ` +
      `${count(d.c.ambiguous_in_header)} of the records are header functions compiled into several files; the other ${count(d.c.ambiguous - d.c.ambiguous_in_header)} also fit poorly. ` +
      `${count(d.c.no_match)} records fit no place well enough.`;
    ch("source").fig.replaceChildren(metricsBlock([
      groupHead("Found at exactly one place in the source", "functions with code, by optimisation level"),
      ...L.map((l) => frow(lv(l.level), neutral(l.match, l.code), rate(l.match, l.code), `of ${count(l.code)}`,
        `Of the ${count(l.code)} functions with code at ${lv(l.level)}, ${count(l.match)} match one place in the source, ` +
        `${count(l.ambiguous)} fit several places and ${count(l.no_match)} fit none well enough.`)),
    ]));

    const kp = d.c.key.published;
    const kc = d.c.key.corrected;
    audit.textContent =
      `As published, the comparison lost each function's last byte, and ${count(kp.with_code - kp.named)} functions with code had no name in the key. The corrected run repairs both.`;
    ch("ghidra").fig.replaceChildren(metricsBlock([
      groupHead("Tied to a Ghidra function with a strong address match", "functions with code, all levels"),
      frow("as published", neutral(kp.strong, kp.with_code), rate(kp.strong, kp.with_code), `of ${count(kp.with_code)}`,
        `As published, ${count(kp.strong)} of ${count(kp.with_code)} functions overlap a Ghidra function by at least 0.90; ${count(kp.weak)} overlap less and ${count(kp.none)} not at all.`),
      frow("corrected", neutral(kc.strong, kc.with_code), rate(kc.strong, kc.with_code), `of ${count(kc.with_code)}`,
        `In the corrected run, ${count(kc.strong)} of ${count(kc.with_code)} functions overlap a Ghidra function by at least 0.90; ${count(kc.weak)} overlap less and ${count(kc.none)} not at all.`),
      groupHead("With a name in the key", "functions with code, all levels"),
      frow("as published", neutral(kp.named, kp.with_code), rate(kp.named, kp.with_code), `of ${count(kp.with_code)}`,
        `As published, ${count(kp.with_code - kp.named)} of the ${count(kp.with_code)} functions with code carry no name: their record points to a definition elsewhere, and the pipeline did not follow it.`),
      frow("corrected", neutral(kc.named, kc.with_code), rate(kc.named, kc.with_code), `of ${count(kc.with_code)}`,
        `The corrected run follows such records to their definition; ${count(kc.named)} of ${count(kc.with_code)} functions with code carry a name.`),
    ]));

    const P = d.pdb;
    const origin = (key: string) => P.origins.find((o) => o.key === key)!.n;
    pdbRecords.textContent =
      `For the Windows builds the key comes from the PDB file that MSVC writes. OpenTTD 15.3 built with release settings has ${count(P.records)} function records. ` +
      `${rate(origin("own"), P.records)} are functions written in OpenTTD. ${rate(origin("compiler"), P.records)} are generated by the compiler, ` +
      `most of them small pieces that clean up after an exception (${count(P.funclets)}).`;
    pdbFold.textContent =
      `The linker folds functions with identical code into one address. Here ${count(P.fold_records)} records sit in ${count(P.fold_groups)} such groups, ` +
      `and the ${count(P.records)} records start at ${count(P.starts)} different addresses. So the key keeps every name an address has.`;
    ch("pdb").fig.replaceChildren(metricsBlock([
      groupHead("Function records by where they come from", P.build),
      ...P.origins.map((o) => frow(o.label, neutral(o.n, P.records), rate(o.n, P.records), `of ${count(P.records)}`,
        `${count(o.n)} of the ${count(P.records)} function records of ${P.build}: ${o.label}.`)),
    ]));

    const fault = (key: string) => P.faults.find((f) => f.key === key)!.open;
    const worst = Math.max(...P.faults.map((f) => f.open));
    checksOpen.textContent =
      "Before any tool was graded, the key was held against five sources that do not come through the same PDB reader. They are the executable itself (its exception table and code bytes), " +
      "the linker's map file, the compiler's class layout report, a second PDB reader, and control totals. Every kind of disagreement was traced to its cause on examples and then written down as a rule. " +
      `Under those rules ${P.open_disagreements === 0 ? "none is" : `${count(P.open_disagreements)} are`} left open in the ${WORDS[P.builds] ?? P.builds} builds checked (${P.builds_what}).`;
    checksFault.textContent =
      `A check that finds nothing has to show that it can find something. So faults were planted in the key. With every function's end one byte short, ${count(fault("end_short"))} disagreements are left. ` +
      "An end that is off by one is the fault the C pipeline carried unnoticed.";
    checksLimit.textContent =
      `Three limits. The rules were written while looking at one build, then applied unchanged to the other seven. They let ${count(P.absorbed_end_short)} of the ranges that were one byte short and ${count(P.absorbed_end_long)} of those one byte long pass. ` +
      "And two findings from the first trial stay open: some records carry no decorated name, and the class layout check compares names, not addresses.";
    ch("checks").fig.replaceChildren(metricsBlock([
      groupHead("Other sources that agree with the key", `share of entries that are equal; ${P.build}`),
      ...P.checks.map((c) => frow(c.label, neutral(c.agree, c.of), rate(c.agree, c.of), `of ${count(c.of)}`,
        `${count(c.agree)} of ${count(c.of)}: ${c.what}.`)),
      groupHead("Disagreements left after a planted fault", `${P.build}; bar against the largest`),
      ...P.faults.map((f) => frow(f.label, neutral(f.open, worst), count(f.open), "",
        f.open === 0
          ? "With no fault planted, the checks leave no disagreement unexplained."
          : `With this fault planted in every function's range, ${count(f.open)} disagreements with the executable and the map file are left unexplained.`)),
    ]));

    const R = buildReal(d.real, {
      own: { openttd: d.chain.own, godot: d.godot.own },
      ownGold: {
        openttd: { as_written: d.chain.own_tiers.as_written.gold, main: d.chain.own_tiers.main.gold, selection: d.chain.own_tiers.selection.gold },
        godot: { as_written: d.godot.own_tiers.as_written.gold, main: d.godot.own_tiers.main.gold, selection: d.godot.own_tiers.selection.gold },
      },
      ghidra: { functions: d.chain.ghidra_functions, promoted: d.chain.ghidra_promoted, records: d.chain.records, strong: d.chain.join.strong, none: d.chain.join.none },
    }, { ch: (id) => ch(id) }, { setStep, toSieve: () => go.labAt("?view=lab&set=godot", "sieve") });
    renderStep = R.renderStep;
    renderStep(step);
  }

  function onScroll(): void {
    if (!visible || !data) return;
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
      if (visible) replaceAddr(urlFor(chapter));
    }, 150);
  }
  window.addEventListener("scroll", onScroll, { passive: true });

  return {
    el,
    async show(scrollY) {
      visible = true;
      if (!data) {
        try {
          const res = await fetch(`${import.meta.env.BASE_URL}truth.json`);
          if (!res.ok) throw new Error(`truth.json: HTTP ${res.status}`);
          data = (await res.json()) as TruthData;
          step = stepOf(addrSearch());
          build(data);
        } catch (err) {
          status.textContent = "The counts could not be loaded.";
          console.error(err);
          return;
        }
      }
      if (!visible) return;
      status.hidden = true;
      live.hidden = false;
      step = stepOf(addrSearch());
      renderStep(step);
      const hash = addrChapter();
      const target = isChapter(hash) ? hash : OLD_CHAPTER[hash];
      if (typeof scrollY === "number") window.scrollTo({ top: scrollY });
      else if (target) ch(target).el.scrollIntoView({ block: "start" });
      onScroll();
    },
    hide() {
      visible = false;
      window.clearTimeout(scrollTimer);
    },
  };
}
