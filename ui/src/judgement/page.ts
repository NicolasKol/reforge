// The Judgement page: how answers were scored, and what those scores can carry.
// Part one is counted from the lab's stored scores; part two quotes the consolidated results.
import { h } from "../dom";
import { bar, frow, groupHead, labelDot, metricsBlock, p, rate } from "../figures";
import { count } from "../format";
import { createStory, loadJson, type StoryPage } from "../story";

const CHAPTERS = [
  { id: "score", title: "How a name is scored", part: "Part one: names for functions" },
  { id: "models", title: "What seven models scored" },
  { id: "levels", title: "Is a harder build harder to name?" },
  { id: "noise", title: "What the score depends on" },
  { id: "pairs", title: "How a pair is graded", part: "Part two: pairs of functions" },
  { id: "predictions", title: "Predictions written down first" },
  { id: "breaks", title: "From the easy pair to the one that breaks it" },
  { id: "field", title: "The field: agreement, not accuracy" },
  { id: "limits", title: "What these judgements cannot carry" },
] as const;

interface Model {
  id: string;
  label: string;
  n: number;
  mean: number;
  ci_lo: number;
  ci_hi: number;
  median: number;
  nonzero: number;
  exact: number;
  shortlist_better: number;
}
interface Paired {
  label: string;
  pairs: number;
  lower_at_o3: number;
  ci_lo: number;
  ci_hi: number;
  better: number;
  worse: number;
  same: number;
  zero_both: number;
  p_corrected: number;
}
interface JudgementData {
  names: {
    predictions: number;
    models: Model[];
    paired: Paired[];
    programs: { label: string; n: number; mean: number; zero: number }[];
    examples: { real: string; model: string; answer: string; score: number }[];
    published_drop: [number, number];
    level_change: [number, number];
  };
  predictions: {
    tests: { key: string; label: string; hit: number; partly: number; miss: number; note: string }[];
    godot_predicted_coverage: number;
    godot_coverage: number;
  };
  matcher: {
    rows: { key: string; label: string; coverage_pct: number; functions: number; not_right_pct: number; not_right_note: string }[];
    bigdiff2_no_counterpart: number;
    bigdiff2_coverage_all_starts: number;
  };
  field: { rows: { key: string; label: string; agree: number; disagree: number; no_answer: number }[] };
}

const WORDS: Record<number, string> = { 0: "none", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven" };
const f2 = (v: number) => v.toFixed(2);
const signed = (v: number) => `${v < 0 ? "−" : "+"}${Math.abs(v).toFixed(3)}`;
const pc = (v: number) => `${v < 1 ? v.toFixed(2) : v.toFixed(1)} %`;
const neutral = (share: number) => bar([{ cls: "neutral", share }]);

export function createJudgement(): StoryPage {
  const exampleLead = h("p");
  const modelsText = h("p");
  const levelsText = h("p");
  const noiseText = h("p");
  const shortlist = h("p");
  const predText = h("p");
  const breaksText = h("p");
  const fieldText = h("p");

  return createStory({
    view: "judgement",
    title: "Judgement",
    lede: "An answer has to be judged before it counts. This is how names and pairs were scored, what came out, and how much weight the scores can take.",
    setup: "The setup: two kinds of answer are judged. A model reads one decompiled function and proposes a name, which is held against the real name. A tool says which function in a newer build is which in an older one, and the grader, FuncJudge_msvc, checks each pair against the key. Neither the models nor the tools see the key.",
    chapters: CHAPTERS,
    source:
      "Part one is counted from the stored scores of the corrected run, as exported by the earlier lab app: no model is called and nothing is rescored here. " +
      "Part two quotes the consolidated results: the pre-registered predictions and their outcomes (rows BG01 to BG11, BB02 to BB22), the tuning pair (B01) and the field test (F01 to F14).",
    loading: "Loading the scores",
    failed: "The scores could not be loaded.",

    build({ ch }) {
      ch("score").text.append(
        p("The score is called Token F1, and the tool that computes it NameJudge. Both names are cut into words, and the score is the share of words they have in common: 1 when the words are the same, 0 when none is. The order of the words does not matter, and neither does meaning."),
        exampleLead);

      ch("models").text.append(modelsText);
      ch("levels").text.append(levelsText);
      ch("noise").text.append(noiseText, shortlist,
        p("Whether a name with no word in common can still be a good name was looked at for the published results. It has not been redone on the corrected ones, so no number for it is shown."));

      ch("pairs").text.append(
        p("A pair is right when both functions carry the same name in the key, and wrong when they carry different ones. A third outcome is kept apart: when the key has no counterpart by name for a function, the grader cannot tell."),
        p("Two rates follow. The plain one is wrong among the pairs the grader could decide. The strict one counts every “can't tell” as not right, so it is an upper bound. And coverage says how many of the functions that have a counterpart were paired right at all."));

      ch("predictions").text.append(
        p("A result is easy to explain once it is known. So before a tool ran on a new target, the expected numbers were written down as bands, with the rule that says whether the prediction held. The file was closed before the run."),
        predText);

      ch("breaks").text.append(breaksText);
      ch("field").text.append(fieldText,
        p("The bars are grey on purpose. The list is the work of the game's modding community, it was not checked against a key, and many of its entries were found by byte patterns, which favours a tool that compares bytes."));

      ch("limits").fig.append(h("ul", { class: "limits" },
        h("li", { text: "Nothing here shows that the grader's feedback made the matcher better. There is no matcher built without it to compare with." }),
        h("li", { text: "A tool that ran out of memory or time has a status, not a score. It is never counted as wrong." }),
        h("li", { text: "The tuning pair flatters the matcher, and so does any pair of builds that hardly differ. The numbers that test it are the ones on changed code." }),
        h("li", { text: "Token F1 compares words, not meaning, on fifteen small programs. It says little about how useful a name would be to a person reading the code." }),
        h("li", { text: "Agreement with a community list is not accuracy. The list may be wrong where the tool is right, and the other way round." })));
    },

    async fill({ ch }) {
      const d = await loadJson<JudgementData>("judgement.json");
      const N = d.names;

      // ---- part one
      const exRow = (real: string, model: string, answer: string, score: string) =>
        h("div", { class: "ex-row", role: "row" },
          h("span", { class: "ex-name", role: "cell", text: real }),
          h("span", { class: "sep ex-name", role: "cell", text: answer }),
          h("span", { class: "sep", role: "cell", text: model }),
          h("span", { class: "sep ex-score", role: "cell", text: score }));
      exampleLead.textContent = `Three answers from the ${count(N.predictions)} that were scored show what that means.`;
      ch("score").fig.replaceChildren(h("div", { class: "roles examples", role: "table", "aria-label": "Three scored answers" },
        h("div", { class: "ex-row role-head", role: "row" },
          h("span", { role: "columnheader", text: "real name" }),
          h("span", { class: "sep", role: "columnheader", text: "first answer" }),
          h("span", { class: "sep", role: "columnheader", text: "model" }),
          h("span", { class: "sep ex-score", role: "columnheader", text: "score" })),
        ...N.examples.map((e) => exRow(e.real, e.model, e.answer, f2(e.score)))));

      const means = N.models.map((m) => m.mean);
      const zeroMedian = N.models.filter((m) => m.median === 0).length;
      modelsText.textContent =
        `Seven models each named the same functions, about ${count(N.models[0]!.n)} per model. The mean score runs from ${f2(Math.min(...means))} to ${f2(Math.max(...means))}. ` +
        `For ${WORDS[zeroMedian] ?? zeroMedian} of the seven the median is zero: more than half of their first answers share no word with the real name.`;
      ch("models").fig.replaceChildren(metricsBlock([
        groupHead("Mean score of the first answer", "Token F1, from 0 to 1"),
        ...N.models.map((m) => frow(m.label, neutral(m.mean), f2(m.mean), `of ${count(m.n)} names`,
          `${m.label}: mean Token F1 ${m.mean.toFixed(3)}, 95 % interval ${m.ci_lo.toFixed(3)} to ${m.ci_hi.toFixed(3)}, median ${f2(m.median)}. ${count(m.exact)} of ${count(m.n)} first answers are exactly the real name.`)),
        groupHead("First answers that share a word with the real name", "share of the same names"),
        ...N.models.map((m) => frow(m.label, neutral(m.nonzero / m.n), rate(m.nonzero, m.n), `of ${count(m.n)}`,
          `${m.label}: ${count(m.nonzero)} of ${count(m.n)} first answers score above zero.`)),
      ]));

      const drops = N.paired.map((q) => q.lower_at_o3);
      const clear = N.paired.filter((q) => q.ci_lo > 0 || q.ci_hi < 0);
      levelsText.textContent =
        `In the published numbers every model's mean was lower at ‑O3 than at ‑O0, by ${N.published_drop[0].toFixed(3)} to ${N.published_drop[1].toFixed(3)}. On the corrected scores the same comparison has no common direction: ` +
        `it runs from ${signed(N.level_change[0])} to ${signed(N.level_change[1])}. And the two levels do not hold the same functions. ` +
        `Where the same function is scored at both levels, the mean is between ${Math.min(...drops).toFixed(3)} and ${Math.max(...drops).toFixed(3)} lower at ‑O3, ` +
        `and for ${WORDS[N.paired.length - clear.length] ?? N.paired.length - clear.length} of the ${WORDS[N.paired.length] ?? N.paired.length} models the interval includes no change at all. Most functions do not move, and many of those score zero both times.`;
      ch("levels").fig.replaceChildren(metricsBlock([
        groupHead("Same score at ‑O0 and ‑O3", "functions scored at both levels, per model"),
        ...N.paired.map((q) => frow(q.label, neutral(q.same / q.pairs), rate(q.same, q.pairs), `of ${count(q.pairs)}`,
          `${q.label}: of ${count(q.pairs)} functions scored at both levels, ${count(q.same)} keep their score (${count(q.zero_both)} of them zero both times), ${count(q.worse)} score lower at ‑O3 and ${count(q.better)} higher. ` +
          `Mean change from ‑O0 to ‑O3 ${signed(-q.lower_at_o3)}, 95 % interval ${signed(-q.ci_hi)} to ${signed(-q.ci_lo)}.`)),
      ]));

      const pm = N.programs.map((x) => x.mean);
      noiseText.textContent =
        `Between the best and the weakest model the mean score differs by ${f2(Math.max(...means) - Math.min(...means))}. Between the easiest and the hardest program it differs by ${f2(Math.max(...pm) - Math.min(...pm))}. ` +
        "Which program the function comes from moves the score more than which model answers. In the hardest one the real names describe the shape of the code, as in the third example above, and the models name what the code computes.";
      const better = N.models.map((m) => m.shortlist_better / m.n);
      shortlist.textContent =
        `Each model was asked for three names. For ${pc(Math.min(...better) * 100)} to ${pc(Math.max(...better) * 100)} of the functions, one of the other two scores higher than the first.`;
      ch("noise").fig.replaceChildren(metricsBlock([
        groupHead("Mean score by program", "all seven models together, Token F1 from 0 to 1"),
        ...N.programs.map((x) => frow(x.label, neutral(x.mean), f2(x.mean), `of ${count(x.n)} names`,
          `${x.label}: mean Token F1 ${x.mean.toFixed(3)} over ${count(x.n)} scored names from all seven models; ${count(x.zero)} of them score zero.`)),
      ]));

      // ---- part two
      const tests = d.predictions.tests;
      const godot = tests.find((t) => t.key === "godot")!;
      predText.textContent =
        `On OpenTTD most bands held. On Godot none of the ${godot.miss} did, and every miss is on the good side: the prediction for functions paired right was ${pc(d.predictions.godot_predicted_coverage)}, and it came out at ${pc(d.predictions.godot_coverage)}. ` +
        "The bands had been taken from a pair with a large change, and Godot's two builds hardly differ. A miss on the good side is still a miss: the prediction did not know its target.";
      ch("predictions").fig.replaceChildren(metricsBlock([
        h("p", { class: "m-head" }, h("span", { class: "m-title", text: "Predicted numbers and what happened" }),
          h("span", { class: "m-caption" }, labelDot("right", "held"), " ", labelDot("cant", "partly"), " ", labelDot("wrong", "missed"))),
        ...tests.map((t) => {
          const n = t.hit + t.partly + t.miss;
          return frow(t.label, bar([{ cls: "right", share: t.hit / n }, { cls: "cant", share: t.partly / n }, { cls: "wrong", share: t.miss / n }]),
            rate(t.hit, n), `held, of ${count(n)}`,
            `${t.label}: ${count(t.hit)} of ${count(n)} predicted numbers held, ${count(t.partly)} partly, ${count(t.miss)} missed. ${t.note}`);
        }),
      ]));

      const M = d.matcher.rows;
      const hard = M.find((r) => r.key === "bigdiff2")!;
      breaksText.textContent =
        `FuncMatch_msvc, our matcher, pairs nearly everything on the pair it was developed on, and on Godot. Two releases apart it still pairs ${pc(M.find((r) => r.key === "bigdiff1")!.coverage_pct)}. ` +
        `With an older compiler and no link-time code generation on one side it pairs ${pc(hard.coverage_pct)}, and a fifth of what it does pair is not right. That pair also shows the key's blind spot: ` +
        `${count(d.matcher.bigdiff2_no_counterpart)} functions of the newer build have no counterpart by name, so against all functions the matcher pairs ${pc(d.matcher.bigdiff2_coverage_all_starts)}.`;
      ch("breaks").fig.replaceChildren(metricsBlock([
        groupHead("Functions paired right", "of the functions with a counterpart by name"),
        ...M.map((r) => frow(r.label, neutral(r.coverage_pct / 100), pc(r.coverage_pct), `of ${count(r.functions)}`,
          `${r.label}: the matcher, all steps, pairs ${pc(r.coverage_pct)} of the ${count(r.functions)} functions that have a counterpart by name.`)),
        groupHead("Pairs that are not right", "strict: can't tell counted as not right"),
        ...M.map((r) => frow(r.label, neutral(r.not_right_pct / 100), pc(r.not_right_pct), "",
          `${r.label}: ${pc(r.not_right_pct)} of the graded pairs are not right (${r.not_right_note}).`)),
      ]));

      const F = d.field.rows;
      const near = F.find((r) => r.key === "near")!;
      const far = F.find((r) => r.key === "far")!;
      fieldText.textContent =
        `For the game there is no key, so there is no right or wrong. What can be counted is how often the matcher pairs the same two addresses as the community's list: ` +
        `${rate(near.agree, near.agree + near.disagree + near.no_answer)} one patch apart, ${rate(far.agree, far.agree + far.disagree + far.no_answer)} many patches apart.`;
      ch("field").fig.replaceChildren(metricsBlock([
        groupHead("The matcher gives the same pair as the list", "rows of the community's address list"),
        ...F.map((r) => {
          const n = r.agree + r.disagree + r.no_answer;
          return frow(r.label, neutral(r.agree / n), rate(r.agree, n), `of ${count(n)}`,
            `${r.label}: of ${count(n)} rows, the matcher gives the same pair for ${count(r.agree)}, another pair for ${count(r.disagree)}, and no answer for ${count(r.no_answer)}.`);
        }),
        groupHead("The matcher gives another pair", "of the rows it answers"),
        ...F.map((r) => frow(r.label, neutral(r.disagree / (r.agree + r.disagree)), rate(r.disagree, r.agree + r.disagree), `of ${count(r.agree + r.disagree)}`,
          `${r.label}: of the ${count(r.agree + r.disagree)} rows the matcher answers, it gives another pair than the list for ${count(r.disagree)}.`)),
      ]));
    },
  });
}
