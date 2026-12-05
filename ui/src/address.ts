// Where the page keeps its address.
//
// On its own site the station and the settings are in the query string and the chapter is in the
// hash: ?view=lab&strong=0.85#play. The scroll position rides in the history entry.
//
// Inside an artifact only a plain #name passes between the page and the address the reader sees.
// So the artifact build puts the station and the chapter in the hash (#lab, #lab-play) and keeps the
// settings in the history entry. A link then leads to the station and chapter, with default settings.
//
// Every page builds its address as before, as `${path}?query#chapter`, and hands it to this module.

const HASH_ONLY = import.meta.env.MODE === "artifact";

interface Entry {
  scrollY?: number;
  /** artifact build only: the query string this entry stands for */
  search?: string;
}

interface Place {
  search: string;
  chapter: string;
}

function entry(): Entry | null {
  try {
    return (history.state as Entry | null) ?? null;
  } catch {
    return null;
  }
}

/** #lab-play → the Lab at "play"; #tools-ghidra or #ghidra → Tools at "ghidra"; no hash → Targets. */
function placeOfHash(hash: string): Place {
  const name = hash.replace(/^#/, "");
  const cut = name.indexOf("-");
  const head = cut < 0 ? name : name.slice(0, cut);
  const rest = cut < 0 ? "" : name.slice(cut + 1);
  if (VIEWS.includes(head)) return { search: `?view=${head}`, chapter: rest };
  return name ? { search: "?view=tools", chapter: name } : { search: "", chapter: "" };
}
const VIEWS = ["targets", "truth", "lab", "tools", "judgement", "proof", "next"];

function hashOfPlace(p: Place): string {
  const q = new URLSearchParams(p.search);
  const view = q.get("view") ?? (q.has("pair") || p.chapter ? "tools" : "targets");
  if (p.chapter) return `#${view}-${p.chapter}`;
  return view === "targets" ? "" : `#${view}`;
}

function placeOfUrl(url: string): Place {
  const u = new URL(url, location.href);
  return { search: u.search, chapter: u.hash.slice(1) };
}

// artifact build: the place is held here, so the page works even where the history refuses a write
let place: Place = HASH_ONLY ? placeOfHash(location.hash) : { search: "", chapter: "" };
let seenHash = location.hash;
if (HASH_ONLY) {
  const s = entry()?.search;
  if (typeof s === "string" && hashOfPlace({ search: s, chapter: place.chapter }) === location.hash) place.search = s;
}

/** The query string of the current address. */
export const addrSearch = (): string => (HASH_ONLY ? place.search : location.search);
/** The chapter of the current address, without the #. */
export const addrChapter = (): string => (HASH_ONLY ? place.chapter : location.hash.slice(1));
/** The current address in the form the pages build it. */
export const addrHref = (): string =>
  HASH_ONLY ? `${location.pathname}${place.search}${place.chapter ? `#${place.chapter}` : ""}` : location.href;
/** The scroll position stored with the current history entry, if any. */
export const savedScroll = (): number | undefined => {
  const y = entry()?.scrollY;
  return typeof y === "number" ? y : undefined;
};
/** What to put in a link's href for an address built the usual way. */
export const addrLink = (url: string): string => {
  if (!HASH_ONLY) return url;
  return hashOfPlace(placeOfUrl(url)) || "#targets";
};

function write(kind: "push" | "replace", url: string, scrollY: number | undefined): void {
  if (!HASH_ONLY) {
    const state = scrollY === undefined ? null : { scrollY };
    if (kind === "push") history.pushState(state, "", url);
    else history.replaceState(state, "", url);
    return;
  }
  place = placeOfUrl(url);
  const hash = hashOfPlace(place);
  const state: Entry = { search: place.search };
  if (scrollY !== undefined) state.scrollY = scrollY;
  const before = location.href;
  try {
    // an empty hash is written as the page's own address, which clears it
    const target = hash || `${location.pathname}${location.search}`;
    if (kind === "push") history.pushState(state, "", target);
    else history.replaceState(state, "", target);
  } catch {
    return; // the place is still held above; only back and forward lose it
  }
  if (location.hash === seenHash) return;
  seenHash = location.hash;
  // pushState and replaceState raise no hashchange; raise one so the frame around the page can follow
  try {
    window.dispatchEvent(new HashChangeEvent("hashchange", { oldURL: before, newURL: location.href }));
  } catch {
    /* nothing listens, nothing lost */
  }
}

/** Add a history entry for this address. */
export const pushAddr = (url: string, scrollY?: number): void => write("push", url, scrollY);
/** Rewrite the current history entry; by default it keeps the scroll position of right now. */
export const replaceAddr = (url: string, scrollY: number | undefined = window.scrollY): void => write("replace", url, scrollY);

/** Call back when the reader moves through history, or when the hash is changed from outside. */
export function onAddrChange(cb: (scrollY: number | undefined) => void): void {
  window.addEventListener("popstate", () => {
    if (HASH_ONLY) {
      const s = entry()?.search;
      place = placeOfHash(location.hash);
      if (typeof s === "string" && hashOfPlace({ search: s, chapter: place.chapter }) === location.hash) place.search = s;
      seenHash = location.hash;
    }
    cb(savedScroll());
  });
  if (!HASH_ONLY) return;
  window.addEventListener("hashchange", () => {
    if (location.hash === seenHash) return; // our own write, or a history step already handled
    seenHash = location.hash;
    place = placeOfHash(location.hash);
    cb(undefined);
  });
}

/** Scroll positions are restored by the pages themselves. */
export function ownScrollRestoration(): void {
  try {
    history.scrollRestoration = "manual";
  } catch {
    /* the default is good enough */
  }
}
