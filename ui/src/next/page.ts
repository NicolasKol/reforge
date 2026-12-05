// The "What's next?" page: what is decided and what is only proposed. No results.
import { h } from "../dom";
import { createStory, loadJson, type StoryPage } from "../story";

const CHAPTERS = [
  { id: "decided", title: "Decided" },
  { id: "proposed", title: "Proposed, not scheduled" },
] as const;
type Group = (typeof CHAPTERS)[number]["id"];

interface NextData {
  frozen: string;
  items: { group: Group; title: string; text: string; state: string; waits: string }[];
}

export function createNext(): StoryPage {
  return createStory({
    view: "next",
    title: "What's next?",
    lede: "What is decided, and what is only an idea so far. Nothing on this page is a result.",
    setup: "The setup: the results on the other pages were frozen on 4 December 2026. The repository and this page have been public since 6 December 2026. This page lists what comes after, and says for each item where it stands and what it waits for. A proposal is an idea that was written down. It is not a commitment.",
    chapters: CHAPTERS,
    source:
      "Each item is taken from a record that supports it: the paper notes and the alignment report for what is decided, " +
      "and the future-work notes for what is proposed. More tools and other compilers are directions the author set on 6 December 2026. Items without such a record are left off.",
    loading: "Loading the list",
    failed: "The list could not be loaded.",

    build() {
      // every chapter is a list, filled once the list is loaded
    },

    async fill({ ch }) {
      const d = await loadJson<NextData>("next.json");
      for (const c of CHAPTERS) {
        const items = d.items.filter((x) => x.group === c.id);
        ch(c.id).fig.replaceChildren(h("ul", { class: "next-list" },
          ...items.map((x) => h("li", {},
            h("p", { class: "next-title", text: x.title }),
            h("p", { class: "next-text", text: x.text }),
            h("dl", { class: "next-meta" },
              h("dt", { text: "where it stands" }), h("dd", { text: x.state }),
              h("dt", { text: "waits for" }), h("dd", { text: x.waits }))))));
      }
    },
  });
}
