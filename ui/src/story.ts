// A plain scroll story: a head, numbered chapters (text, then a figure), a source note.
// The chapter in view is kept in the hash, with the scroll position, without adding history entries.
import { addrChapter, replaceAddr } from "./address";
import { h } from "./dom";

export interface StoryChapter {
  id: string;
  title: string;
  /** names the part of the story this chapter opens */
  part?: string;
}

export interface StoryPage {
  el: HTMLElement;
  /** Show the page for the current URL; fills it on first use. */
  show: (scrollY?: number) => Promise<void>;
  hide: () => void;
}

export interface StoryParts {
  ch: (id: string) => { el: HTMLElement; text: HTMLElement; fig: HTMLElement };
}

export function createStory(opts: {
  view: string;
  title: string;
  lede: string;
  setup: string;
  chapters: readonly StoryChapter[];
  source: string;
  loading: string;
  failed: string;
  /** Static text can be added at once; `fill` runs once, on first show, and may load data. */
  build: (parts: StoryParts) => void;
  fill: (parts: StoryParts) => Promise<void>;
}): StoryPage {
  let filled = false;
  let chapter: string | null = null;
  let visible = false;
  let scrollTimer = 0;

  const urlFor = (c: string | null) => `${location.pathname}?view=${opts.view}${c ? `#${c}` : ""}`;
  const status = h("p", { class: "status", text: opts.loading });
  const chapterEls = opts.chapters.map((c, i) => {
    const text = h("div", { class: "ch-text" });
    const fig = h("div", { class: "fig" });
    const el = h("section", { class: "chapter revealed", id: `${opts.view}-${c.id}`, "aria-labelledby": `${opts.view}-h-${c.id}` },
      c.part ? h("p", { class: "part", text: c.part }) : "",
      h("h2", { id: `${opts.view}-h-${c.id}` }, h("span", { class: "ch-no", "aria-hidden": "true", text: String(i + 1) }), c.title),
      text, fig);
    return { id: c.id, el, text, fig };
  });
  const parts: StoryParts = {
    ch(id) {
      const c = chapterEls.find((x) => x.id === id);
      if (!c) throw new Error(`${opts.view}: no chapter ${id}`);
      return c;
    },
  };

  const live = h("div", {}, h("div", { class: "lab-story" }, ...chapterEls.map((c) => c.el)),
    h("footer", { class: "source" }, h("p", { text: opts.source })));
  live.hidden = true;
  const el = h("div", { class: `view ${opts.view}` },
    h("div", { class: "head" },
      h("h1", { text: opts.title }),
      h("p", { class: "lede", text: opts.lede }),
      h("p", { class: "setup", text: opts.setup })),
    status, live);
  opts.build(parts);

  function onScroll(): void {
    if (!visible || !filled) return;
    const vh = window.innerHeight;
    const atEnd = window.scrollY + vh >= document.documentElement.scrollHeight - 4;
    let now: string | null = null;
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
      if (!filled) {
        try {
          await opts.fill(parts);
          filled = true;
        } catch (err) {
          status.textContent = opts.failed;
          console.error(err);
          return;
        }
      }
      if (!visible) return;
      status.hidden = true;
      live.hidden = false;
      const hash = addrChapter();
      if (typeof scrollY === "number") window.scrollTo({ top: scrollY });
      else if (chapterEls.some((c) => c.id === hash)) parts.ch(hash).el.scrollIntoView({ block: "start" });
      onScroll();
    },
    hide() {
      visible = false;
      window.clearTimeout(scrollTimer);
    },
  };
}

export async function loadJson<T>(name: string): Promise<T> {
  const res = await fetch(`${import.meta.env.BASE_URL}${name}`);
  if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
  return (await res.json()) as T;
}
