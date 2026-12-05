// The Targets page: what was taken apart, and which role each target has.
// The C programs are counted from the lab's bundle; the pairs of builds quote finished reports.
import { h } from "../dom";
import { bar, frow, groupHead, metricsBlock, p, rate } from "../figures";
import { count } from "../format";
import { createStory, loadJson, type StoryPage } from "../story";

const CHAPTERS = [
  { id: "programs", title: "Fifteen small C programs", part: "Part one: written for the lab" },
  { id: "openttd", title: "OpenTTD, the stand-in", part: "Part two: real software, in pairs" },
  { id: "pairs", title: "How much changes between two builds" },
  { id: "godot", title: "Godot, held out" },
  { id: "field", title: "The field: a commercial game" },
  { id: "apart", title: "Kept apart" },
] as const;

const LEVELS = ["O0", "O1", "O2", "O3"] as const;

interface Program {
  id: string;
  label: string;
  files: number;
  lines: number;
  with_code: Record<(typeof LEVELS)[number], number>;
}
interface PairRow {
  key: string;
  group: string;
  /** the two builds, in words */
  builds: string;
  label: string;
  same_length_pct: number;
  of: number;
}
interface TargetsData {
  c: { gcc: string; ghidra: string; programs: Program[] };
  pairs: {
    rows: PairRow[];
    fold: { key: string; label: string; share: number }[];
    tuning_consultations: number;
    frozen: string;
  };
  field: { near_rows: number; far_rows: number };
}

/** Pair groups in reading order: what the group is, and its role. */
const GROUPS: [string, string, string][] = [
  ["tuning", "Tuning pair: OpenTTD 15.2 → 15.3", "the matcher was developed on it"],
  ["heldback", "Held back: 15.2 → 15.3 in other build settings", "tools frozen"],
  ["next", "The next release: 15.3 → 16.0‑RC1", "the three experiments on the Tools page"],
  ["compiler", "Same source, another compiler: 15.3", "a control"],
  ["heldout", "A second project: Godot 4.7.1 → 4.7.2", "held out"],
];

const lv = (level: string) => `‑${level}`;
const pct2 = (v: number) => `${v.toFixed(2)} %`;
const neutral = (share: number) => bar([{ cls: "neutral", share }]);
const day = (iso: string) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

export function createTargets(): StoryPage {
  const versions = h("p");
  const pairsTest = h("p");
  const godotSize = h("p");
  const godotAlike = h("p");
  const fieldRows = h("p");
  const frozen = h("p");

  return createStory({
    view: "targets",
    title: "Targets",
    lede: "What was taken apart: fifteen small programs written for the lab, two open-source projects built the way a commercial game is built, and the game itself.",
    setup: "The setup: a target is a binary, or two builds of the same program. The lab compiled every target but one itself and kept the debug information, so the right answers are known. The exception is the game, which comes without them.",
    chapters: CHAPTERS,
    source:
      "The C programs are counted from the earlier lab app's bundle. The pairs of builds quote the resemblance table of the Godot pilot report; their roles come from the tool loop's report; " +
      "the field rows from the consolidated results (rows F01, F07). No debug file is read to draw this page.",
    loading: "Loading the targets",
    failed: "The targets could not be loaded.",

    build({ ch }) {
      ch("programs").text.append(
        p("Each program is a few hundred lines of C in four or five files, written to put one difficulty in front of the pipeline: calls across files, functions that live in headers, the same static name in several files, function pointers, recursion, a parser built on a switch, loops, string formatting, goto, deep nesting."),
        versions);

      ch("openttd").text.append(
        p("The second question of this work is which function in a newer build is which in an older one. That takes two builds of real software with the answers known. OpenTTD is an open-source game in C++ that can be built the way a commercial Windows game is built: MSVC, full optimisation, link-time code generation, identical functions folded together. The lab builds it that way and keeps the PDB."),
        p("Three releases are used, 15.2, 15.3 and 16.0‑RC1, each in several build settings. Two builds make a pair. How hard a pair is depends on how much changed between its two builds."));

      ch("pairs").text.append(
        p("One measure separates the pairs: the share of functions that keep their length from the older build to the newer. Where nearly all do, the two builds hold nearly the same code, and pairing them is easy."),
        pairsTest);

      ch("godot").text.append(godotSize, godotAlike,
        p("One tool was changed after its first run on Godot. The identity keys, not the matcher, crashed there, and a one-line guard was added before any Godot grade was seen. On the OpenTTD pair that was checked, both versions give identical output."));

      ch("field").text.append(
        p("The reason for all of this is a game that ships without debug information. There is no answer key for it, and there cannot be one."),
        fieldRows);

      ch("apart").text.append(frozen);
    },

    async fill({ ch }) {
      const d = await loadJson<TargetsData>("targets.json");

      // part one
      const progs = d.c.programs;
      const lines = progs.map((x) => x.lines);
      versions.textContent =
        `They run from ${count(Math.min(...lines))} to ${count(Math.max(...lines))} lines. Each is compiled with GCC ${d.c.gcc.split(" ").pop()} at four optimisation levels, with debug information: ${progs.length * LEVELS.length} binaries. ` +
        `Ghidra ${d.c.ghidra} decompiles each one. The figure shows how many functions still have code of their own at ‑O3, against ‑O0. Where most functions sit in a header, hardly any are left.`;
      ch("programs").fig.replaceChildren(metricsBlock([
        groupHead("Functions with code at ‑O3", "against the number at ‑O0, per program"),
        ...progs.map((x) => frow(x.label, neutral(x.with_code.O0 > 0 ? x.with_code.O3 / x.with_code.O0 : 0), rate(x.with_code.O3, x.with_code.O0), `of ${count(x.with_code.O0)}`,
          `${x.label}: ${x.files} files, ${count(x.lines)} lines. Functions with code of their own: ` +
          `${LEVELS.map((l) => `${count(x.with_code[l])} at ${lv(l)}`).join(", ")}.`)),
      ]));

      // part two
      const rows = d.pairs.rows;
      const row = (key: string) => rows.find((r) => r.key === key)!;
      const next = rows.filter((r) => r.group === "next").map((r) => 100 - r.same_length_pct);
      pairsTest.textContent =
        `FuncMatch_msvc, our matcher, was developed on the first pair, where ${pct2(row("tune").same_length_pct)} keep their length. That pair flatters any tool. ` +
        `The tools are tested on the next release, where ${Math.round(Math.min(...next))} to ${Math.round(Math.max(...next))} % of functions changed length. ` +
        `A changed length shows that the code was generated anew, not that the function means something else: swapping the compiler alone changes ${Math.round(100 - row("compiler").same_length_pct)} % of lengths.`;
      ch("pairs").fig.replaceChildren(metricsBlock(GROUPS.flatMap(([group, title, caption]) => [
        groupHead(title, caption),
        ...rows.filter((r) => r.group === group).map((r) => frow(r.label, neutral(r.same_length_pct / 100), pct2(r.same_length_pct), `of ${count(r.of)}`,
          `${r.builds}, ${r.label}: of the ${count(r.of)} addresses of the older build that have one counterpart in the newer, ${pct2(r.same_length_pct)} hold a function of unchanged length.`)),
      ])));

      const godot = row("godot");
      const tune = row("tune");
      godotSize.textContent =
        `A tool can look good on the project it was built on. Godot is a second project, a game engine, that nobody developed or tuned a tool on. It is about ${Math.round(godot.of / tune.of)} times the size: ` +
        `${count(godot.of)} addresses with a counterpart in the other build, against ${count(tune.of)} for OpenTTD.`;
      const fold = (key: string) => d.pairs.fold.find((f) => f.key === key)!.share;
      godotAlike.textContent =
        `Its two builds are a patch release, 4.7.1 to 4.7.2, and as alike as the tuning pair. So Godot tests whether the tools carry over to other code, not whether they survive a large change. ` +
        `It also folds far more: ${fold("godot").toFixed(1)} % of its function records share an address with another.`;
      ch("godot").fig.replaceChildren(metricsBlock([
        groupHead("Function records that share an address", "share of all function records in the build"),
        ...d.pairs.fold.map((f) => frow(f.label, neutral(f.share / 100), `${f.share.toFixed(1)} %`, "",
          `${f.label}: ${f.share.toFixed(1)} % of the function records sit in a group of functions with identical code that the linker folded into one address.`)),
      ]));

      fieldRows.textContent =
        `What exists is a list of addresses kept by the game's modding community, many of them found again by byte patterns. The matcher's pairs can be held against that list for two pairs of game builds: ` +
        `one patch apart (${count(d.field.near_rows)} rows) and many patches apart (${count(d.field.far_rows)} rows). That measures agreement with the list, not accuracy. ` +
        "The game's name, addresses and identifiers are not shown.";

      frozen.textContent =
        `A result means something only if the tool had not seen the answer first. So each target has one role, and the tools were frozen on ${day(d.pairs.frozen)}, ` +
        `after ${d.pairs.tuning_consultations} consultations of the grader, FuncJudge_msvc, on the tuning pair. Everything after that ran unchanged, apart from the one-line guard.`;
      const role = (target: string, what: string, key: string, tuned: string) =>
        h("div", { class: "role-row", role: "row" },
          h("span", { class: "r-target", role: "cell", text: target }),
          h("span", { class: "sep", role: "cell", text: what }),
          h("span", { class: "sep", role: "cell", text: key }),
          h("span", { class: "sep", role: "cell", text: tuned }));
      ch("apart").fig.replaceChildren(h("div", { class: "roles", role: "table", "aria-label": "Targets and their roles" },
        h("div", { class: "role-row role-head", role: "row" },
          h("span", { role: "columnheader", text: "target" }),
          h("span", { class: "sep", role: "columnheader", text: "role" }),
          h("span", { class: "sep", role: "columnheader", text: "answer key" }),
          h("span", { class: "sep", role: "columnheader", text: "tools developed on it" })),
        role(`${progs.length} C programs`, "lab for the gates and the model test", "from DWARF", "–"),
        role("OpenTTD 15.2 → 15.3, release build", "tuning pair", "from PDB", "yes"),
        role("OpenTTD, every other pair", "test, tools frozen", "from PDB", "no"),
        role("Godot 4.7.1 → 4.7.2", "held-out project", "from PDB", "no"),
        role("the game", "field, agreement only", "none", "no")));
    },
  });
}
