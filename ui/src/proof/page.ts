// The Proof page: what a solver can say about two compiled functions, and what that rests on.
// Every figure quotes the consolidated results (family D) or the checker's report; no checker runs here.
import { h } from "../dom";
import { bar, frow, groupHead, metricsBlock, p, rate } from "../figures";
import { count } from "../format";
import { createStory, loadJson, type StoryPage } from "../story";

const CHAPTERS = [
  { id: "question", title: "A different question" },
  { id: "verdicts", title: "Five verdicts, and what “proved” means" },
  { id: "reach", title: "How often the checker reaches a verdict" },
  { id: "key", title: "Proof and the key do not say the same thing" },
  { id: "faults", title: "Can the checker be fooled?" },
  { id: "rests", title: "What a proof rests on" },
  { id: "limits", title: "What a proof here cannot carry" },
] as const;

interface Sample {
  key: string;
  label: string;
  pairs: number;
  proved: number;
  bounded: number;
  refuted: number;
  refuted_first: number;
  full_length: number;
  proved_wrong: number;
  proved_graded: number;
  refuted_wrong: number | null;
  refuted_graded: number | null;
}
interface ProofData {
  samples: Sample[];
  refuted_first_openttd: number;
  refuted_audited: [number, number];
  refuted_wrong_pooled: [number, number];
  changed_wrong_pooled: [number, number];
  faults: {
    planted: number;
    not_on_a_path: number;
    stopped: number;
    executed: number;
    refuted: number;
    bounded: number;
    proved: number;
    proved_real: number;
    proved_equivalent: number;
    proved_unsettled: number;
    controls: number;
    controls_refuted: number;
  };
  initial_image: { key: string; label: string; n: number; of: number }[];
  machine: { proved_lost: number; refuted_lost: number; verdicts_flipped: number };
}

const WORDS: Record<number, string> = { 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten" };
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const neutral = (part: number, whole: number) => bar([{ cls: "neutral", share: whole > 0 ? part / whole : 0 }]);
const key = (cls: string, text: string) => h("span", { class: "with-dot" }, h("span", { class: `line-key ${cls}`, "aria-hidden": "true" }), text);

export function createProof(): StoryPage {
  const reachText = h("p");
  const auditText = h("p");
  const keyText = h("p");
  const keyPooled = h("p");
  const faultsText = h("p");
  const faultsEscape = h("p");
  const restsText = h("p");
  const machine = h("li");

  return createStory({
    view: "proof",
    title: "Proof",
    lede: "A key says which function is which. It cannot say whether two functions do the same thing. For that, a solver compares their behaviour directly, and needs no key at all.",
    setup: "The setup: the checker, FuncProve_x64, takes two compiled functions, one from each build, and runs both on the same symbolic inputs: values that stand for every possible input at once. If it can show that no input makes them differ, the pair is proved. It works on the stripped executables alone, so it also works where no key exists.",
    chapters: CHAPTERS,
    source:
      "Every figure quotes the consolidated results (family D: rows D01 to D53) or section 6.3 of the checker's report. Samples are 500 of the matcher's pairs each. " +
      "Counts of pairs shown different are the lower bound after the audit of refutations. No checker is run to draw this page.",
    loading: "Loading the verdicts",
    failed: "The verdicts could not be loaded.",

    build({ ch }) {
      ch("question").text.append(
        p("Whether two functions are the same function, and whether they behave the same, are two questions. A function can keep its name and change what it does: that is what a new release is for. Two functions with different names can do exactly the same thing, and the linker may even fold them into one."),
        p("The matcher, FuncMatch_msvc, answers the first question, and the key grades it. The checker answers the second. Read together they say more than either does alone: a pair the key calls right and the checker shows different is a function that changed."));

      ch("verdicts").text.append(
        p("“Proved” has a fixed meaning here: equal for all inputs, with the program's writable globals at their initial values, and a fault on both sides counted as equal. It also depends on the model of the processor the checker uses. Outside those terms nothing is claimed."));
      const verdict = (name: string, what: string) =>
        h("div", { class: "role-row", role: "row" }, h("span", { role: "cell", text: name }), h("span", { class: "sep", role: "cell", text: what }));
      ch("verdicts").fig.append(h("div", { class: "roles verdicts", role: "table", "aria-label": "The checker's verdicts" },
        verdict("proved equal", "No input makes the two functions differ, under the terms above."),
        verdict("equal as far as compared", "No difference found, but something was left out: writes to the program's own data, or values that are addresses inside it."),
        verdict("shown different", "The checker found an input on which the two functions differ."),
        verdict("gave up", "Out of time or memory: 60 seconds and 2 GB per pair."),
        verdict("out of reach", "The function calls into a library, or through a pointer the checker cannot follow.")));

      ch("reach").text.append(reachText, auditText);
      ch("key").text.append(keyText, keyPooled);
      ch("faults").text.append(
        p("A checker that never objects would prove everything. So faults were planted in one side of 79 pairs: a changed jump condition, a changed constant, a changed arithmetic step, a changed address. Each is a real change to the code."),
        faultsText, faultsEscape);
      ch("rests").text.append(restsText);

      ch("limits").fig.append(h("ul", { class: "limits" },
        h("li", { text: "A proof holds under its terms: globals at their initial values, the checker's model of the processor, float results not compared. Change the terms and the count changes." }),
        h("li", { text: "For about two pairs in three the checker has no verdict. What it proves is mostly small functions; large and changed ones are where it gives up." }),
        machine,
        h("li", { text: "The grades of pairs shown different were not recomputed after the audit of refutations, and the samples are 500 pairs each." }),
        h("li", { text: "A name can never be proved. Proof speaks about behaviour, and only where two functions can be put side by side." })));
    },

    async fill({ ch }) {
      const d = await loadJson<ProofData>("proof.json");
      const S = d.samples;
      const decided = (s: Sample) => s.proved + s.bounded + s.refuted;
      const shares = S.map((s) => decided(s) / s.pairs);

      reachText.textContent =
        `Each sample is ${count(S[0]!.pairs)} pairs drawn from the matcher's output. The checker reaches a verdict for ${rate(Math.min(...shares), 1)} to ${rate(Math.max(...shares), 1)} of them. ` +
        "The rest call into libraries or through virtual functions, or run out of time. C++ leans on both, so this was expected and written down before the first run.";
      auditText.textContent =
        `The pairs shown different were audited one by one after the first report. Of ${count(d.refuted_first_openttd)} on OpenTTD, ${count(d.refuted_audited[0])} to ${count(d.refuted_audited[1])} stand; ` +
        "the others compared an address that differs between two builds for no reason of behaviour. On Godot all five fell that way. The bars show what stands.";
      ch("reach").fig.replaceChildren(metricsBlock([
        h("p", { class: "m-head" }, h("span", { class: "m-title", text: "Verdicts reached" }),
          h("span", { class: "m-caption verdict-key" }, key("v-proved", "proved equal"), key("v-bounded", "equal as far as compared"), key("v-refuted", "shown different"))),
        ...S.map((s) => frow(s.label,
          bar([{ cls: "v-proved", share: s.proved / s.pairs }, { cls: "v-bounded", share: s.bounded / s.pairs }, { cls: "v-refuted", share: s.refuted / s.pairs }]),
          rate(decided(s), s.pairs), `of ${count(s.pairs)}`,
          `${s.label}: of ${count(s.pairs)} pairs, ${count(s.proved)} proved equal, ${count(s.bounded)} equal as far as compared, ${count(s.refuted)} shown different (${count(s.refuted_first)} first reported). ` +
          `The other ${count(s.pairs - s.proved - s.bounded - s.refuted_first)} have no verdict.`)),
      ]));

      const worst = S.reduce((a, b) => (b.proved_wrong / b.proved_graded > a.proved_wrong / a.proved_graded ? b : a));
      keyText.textContent =
        `Hold the two against each other. Among pairs the checker proves equal, the key calls up to ${rate(worst.proved_wrong, worst.proved_graded)} wrong. That can be a mistake of the checker, or two different functions that behave alike: the report names both and does not settle it. ` +
        "On the pair that hardly changed, and on Godot, there are none.";
      keyPooled.textContent =
        `In the other direction, a pair shown different is not a wrong pair. Pooled over the samples with a grade, ${count(d.refuted_wrong_pooled[0])} of ${count(d.refuted_wrong_pooled[1])} pairs shown different are wrong by the key, ` +
        `against ${count(d.changed_wrong_pooled[0])} of ${count(d.changed_wrong_pooled[1])} for all pairs on changed code. The checker finds functions that changed, not functions that were paired wrongly.`;
      const graded = S.filter((s) => s.refuted_graded != null);
      ch("key").fig.replaceChildren(metricsBlock([
        groupHead("Proved equal, and wrong by the key", "of the proved pairs the grader could decide"),
        ...S.map((s) => frow(s.label, bar([{ cls: "wrong", share: s.proved_wrong / s.proved_graded }]), rate(s.proved_wrong, s.proved_graded), `of ${count(s.proved_graded)}`,
          `${s.label}: ${count(s.proved_wrong)} of the ${count(s.proved_graded)} proved pairs with a decided grade carry different names in the key.`)),
        groupHead("Shown different, and wrong by the key", "samples where the grader gave this group a grade"),
        ...graded.map((s) => frow(s.label, bar([{ cls: "wrong", share: s.refuted_wrong! / s.refuted_graded! }]), rate(s.refuted_wrong!, s.refuted_graded!), `of ${count(s.refuted_graded!)}`,
          `${s.label}: ${count(s.refuted_wrong!)} of the ${count(s.refuted_graded!)} graded pairs shown different carry different names in the key. Counted before the audit of refutations.`)),
      ]));

      const F = d.faults;
      faultsText.textContent =
        `Of ${count(F.planted)} faults, ${count(F.executed)} sit on a path the checker runs to its end. It shows ${count(F.refuted)} of those different, and none of the ${count(F.controls)} untouched controls. ` +
        `For ${count(F.bounded)} it finds no difference in what it compares, and says only that.`;
      faultsEscape.textContent =
        `That leaves ${count(F.proved)} faults that it proves equal. Each was then examined on its own. ${cap(WORDS[F.proved_equivalent] ?? String(F.proved_equivalent))} change nothing the function can show. ` +
        `${cap(WORDS[F.proved_real] ?? String(F.proved_real))} are real changes of behaviour, and every one hides behind the same term: a global that the checker holds at its initial value. ${F.proved_unsettled === 1 ? "One is" : `${count(F.proved_unsettled)} are`} unsettled.`;
      ch("faults").fig.replaceChildren(metricsBlock([
        groupHead("Planted faults on a path the checker completes", "what it says about them"),
        frow("shown different", neutral(F.refuted, F.executed), rate(F.refuted, F.executed), `of ${count(F.executed)}`,
          `${count(F.refuted)} of the ${count(F.executed)} faults that are executed on a completed path are shown different. ${count(F.not_on_a_path)} more faults lie on no completed path, and for ${count(F.stopped)} the exploration stopped.`),
        frow("equal as far as compared", neutral(F.bounded, F.executed), rate(F.bounded, F.executed), `of ${count(F.executed)}`,
          `${count(F.bounded)} of ${count(F.executed)}: mostly a changed address, which the checker reduces to the section it points into.`),
        frow("proved equal", neutral(F.proved, F.executed), rate(F.proved, F.executed), `of ${count(F.executed)}`,
          `${count(F.proved)} of ${count(F.executed)} are proved equal: ${count(F.proved_equivalent)} equivalent, ${count(F.proved_real)} real changes hidden by initial globals, ${count(F.proved_unsettled)} unsettled.`),
        groupHead("Where it should not object, and where it should have", "controls, and real changes it proved equal"),
        frow("controls shown different", bar([{ cls: "wrong", share: F.controls_refuted / F.controls }]), rate(F.controls_refuted, F.controls), `of ${count(F.controls)}`,
          `None of the ${count(F.controls)} pairs without a fault is shown different.`),
        frow("real changes proved equal", bar([{ cls: "wrong", share: F.proved_real / F.executed }]), rate(F.proved_real, F.executed), `of ${count(F.executed)}`,
          `${count(F.proved_real)} of the ${count(F.executed)} executed faults change behaviour and are still proved equal, all through writable globals held at their initial values.`),
      ]));

      const img = d.initial_image;
      restsText.textContent =
        `Two measurements say how far a proof here reaches. First, ${rate(img[0]!.n, img[0]!.of)} of the proofs on OpenTTD read a global the program can write, so they hold only while that global has its initial value. ` +
        "Second, few proofs are of a function of any size: the bars count functions of ten instructions or more that were proved along every path.";
      ch("rests").fig.replaceChildren(metricsBlock([
        groupHead("Proofs that hold only with globals at their initial values", "of all pairs proved equal"),
        ...img.map((x) => frow(x.label, neutral(x.n, x.of), rate(x.n, x.of), `of ${count(x.of)}`,
          `${x.label}: ${count(x.n)} of ${count(x.of)} proved pairs read a writable global of the program.`)),
        groupHead("Functions of ten instructions or more, proved in full", "of the pairs in each sample"),
        ...S.map((s) => frow(s.label, neutral(s.full_length, s.pairs), rate(s.full_length, s.pairs), `of ${count(s.pairs)}`,
          `${s.label}: ${count(s.full_length)} of ${count(s.pairs)} pairs are functions of at least ten instructions proved equal along every path.`)),
      ]));

      machine.textContent =
        `The counts depend on the machine. On a second, busier one no verdict turned into another, but ${count(d.machine.proved_lost)} proofs and ${count(d.machine.refuted_lost)} refutations were lost to giving up. Every count here is a lower bound.`;
    },
  });
}
