// Shows a run as it happens. All text comes from the web or the AI, so it is
// only ever added as plain text, never as HTML.
const $ = (id) => document.getElementById(id);
const make = (tag, cls, text) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text) el.textContent = text;
  return el;
};
const short = (url) => url.replace(/^https?:\/\/(www\.)?/, "");

let pages = 0, facts = 0, rejected = 0, started = 0, over = false;
let current = null;
const groups = new Map();

function feed(title, detail) {
  const li = make("li");
  li.append(make("span", "feed-title", title));
  if (detail) li.append(make("span", "feed-detail", detail));
  $("feed").prepend(li);
  return li;
}

function addFact(f) {
  $("no-notes")?.remove();
  let list = groups.get(f.heading);
  if (!list) {
    list = make("ul");
    groups.set(f.heading, list);
    $("notes").append(make("h3", "", f.heading), list);
  }
  const li = make("li", "fresh", f.fact);
  li.title = `“${f.quote}”`;
  list.append(li);
  $("facts").textContent = ++facts;
}

function end(title, text) {
  over = true;
  $("now").hidden = true;
  $("ended-title").textContent = title;
  $("ended-text").textContent = text;
  $("ended").hidden = false;
  $("ended").scrollIntoView({ block: "nearest" });
}

const handle = {
  status: (e) => { $("now").textContent = e.text; },
  search: (e) => feed(`Searched: ${e.query}`, `${e.found} results`),
  open: (e) => {
    $("now").textContent = "Reading the documentation";
    current = feed(short(e.url), e.why);
    current.classList.add("reading");
  },
  page: (e) => {
    $("pages").textContent = ++pages;
    rejected += e.rejected;
    $("rejected").textContent = rejected;
    current?.classList.remove("reading");
    current?.append(make("span", "feed-result", e.saved ? `${e.saved} new ${e.saved === 1 ? "fact" : "facts"}` : "Nothing new"));
  },
  failed: (e) => {
    current?.classList.remove("reading");
    current?.append(make("span", "feed-result", `Skipped: ${e.error}`));
  },
  fact: (e) => addFact(e.fact),
  stop: (e) => feed(`Stopped reading: ${e.reason}`),
  correction: (e) => feed("Fixed by the final check", e.text),
  done: (e) => { over = true; $("now").textContent = "Done. Opening your guide"; location.replace(`/guides/${e.slug}`); },
  not_found: (e) => end("We couldn’t find that app", e.text),
  error: (e) => end("We couldn’t finish this guide", e.text),
};

const source = new EventSource($("run").dataset.events);
source.onmessage = (message) => {
  const e = JSON.parse(message.data);
  started ||= e.at * 1000;
  handle[e.type]?.(e);
  if (over) source.close();
};
source.onerror = () => { if (!over) $("now").textContent = "Connection lost. Reconnecting"; };

setInterval(() => {
  if (over || !started) return;
  const s = Math.max(0, Math.floor((Date.now() - started) / 1000));
  $("time").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}, 500);
