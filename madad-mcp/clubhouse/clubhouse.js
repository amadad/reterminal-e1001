"use strict";

const $ = (selector) => document.querySelector(selector);
const symbols = {
  go: ["↗", "Go places"],
  make: ["✎", "At home"],
  eat: ["◒", "Food"],
  shared: ["✉", "Shared link"],
};
let view = null;
let category = "all";
let current = null;
let state = null;
let picker = "Together";
try {
  picker = localStorage.getItem("madad-clubhouse-picker") || picker;
} catch {}
let busy = false;
let loading = false;
let offline = false;
let version = 0;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function plain(text) {
  return String(text).toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "");
}

const stopWords = new Set(
  "a an the on of at that those this places place in from for with we saved where is was our something somewhere".split(
    " ",
  ),
);

function matches(idea, query) {
  const words = (plain(query).match(/[\p{L}\d]+/gu) || []).filter(
    (word) => !stopWords.has(word),
  );
  const haystack = plain(
    [
      idea.title,
      idea.hint,
      idea.detail,
      idea.place,
      symbols[idea.group][1],
    ].join(" "),
  );
  return words.every((word) => haystack.includes(word));
}

function openSheet(kind, title, content) {
  $("#sheet-kind").textContent = kind;
  $("#sheet-title").textContent = title;
  $("#sheet-body").replaceChildren(...content);
  if (!$("#sheet").open) $("#sheet").showModal();
}

function link(text, address, secondary) {
  const node = element("a", text, secondary ? "action secondary" : "action");
  node.href = address;
  node.target = "_blank";
  node.rel = "noopener noreferrer";
  return node;
}

function showIdea(idea) {
  const [icon, label] = symbols[idea.group];
  const actions = element("div", "", "actions");
  if (/^https?:\/\//i.test(idea.url))
    actions.append(link("Open saved link ↗", idea.url, false));
  if (idea.place) {
    const map =
      "https://www.google.com/maps/search/?api=1&query=" +
      encodeURIComponent(idea.place);
    actions.append(link("Find on map ↗", map, Boolean(idea.url)));
  }
  openSheet(icon + "  " + label, idea.title, [
    element("p", idea.detail),
    element("p", "From " + idea.source, "source"),
    actions,
  ]);
}

function mixed(ideas) {
  const shelves = ["go", "make", "eat", "shared"].map((group) =>
    ideas.filter((idea) => idea.group === group),
  );
  const result = [];
  for (let i = 0; shelves.some((shelf) => i < shelf.length); i++) {
    for (const shelf of shelves) if (shelf[i]) result.push(shelf[i]);
  }
  return result;
}

function art(idea) {
  const description = idea.title + " " + idea.detail;
  if (idea.group === "go")
    return /virtual reality|indoor play|\bVR\b/i.test(description)
      ? "vr"
      : "forest";
  if (idea.group === "eat")
    return /noodle|Thai|pad see/i.test(description) ? "noodles" : "meal";
  if (idea.group === "shared") return "postcard";
  if (/read|chapter|book you/i.test(description)) return "book";
  if (/draw|writ|paper|sketch|pencil|puzzle/i.test(description))
    return "pencils";
  return "blocks";
}

function resultButton(idea) {
  const button = element("button", "", "result");
  button.type = "button";
  button.append(
    element("strong", symbols[idea.group][0] + "  " + idea.title),
    element("small", idea.hint),
  );
  button.addEventListener("click", () => showIdea(idea));
  return button;
}

function inform(message) {
  $("#message").textContent = message;
  $("#message").hidden = !message;
}

function renderIdeas() {
  if (!view) return;
  const query = $("#query").value.trim();
  const choices = view.ideas.filter(
    (idea) => category === "all" || category === idea.group,
  );
  const ordered = category === "all" ? mixed(choices) : choices;
  const deck = ordered.filter((idea) => {
    const pick = state?.picks[idea.id];
    return (
      !pick ||
      (["later", "ask"].includes(pick.status) && pick.day !== state.day)
    );
  });
  const results = query
    ? choices.filter(
        (idea) =>
          state?.picks[idea.id]?.status !== "hidden" && matches(idea, query),
      )
    : [];
  current = query ? null : deck[0] || null;
  $("#deck-area").hidden = !current;
  $("#ideas").hidden = !query;
  $("#count").hidden = !query;
  $("#ideas").replaceChildren(...results.map(resultButton));
  $("#count").textContent =
    results.length + (results.length === 1 ? " idea found" : " ideas found");
  $("#empty").hidden = query ? Boolean(results.length) : Boolean(current);
  $("#empty-title").textContent = query
    ? "No matches yet"
    : "You’ve explored this deck!";
  $("#empty-text").textContent = query
    ? "Try a place, a food, or just one word."
    : "Open your picks to see what you liked, or come back another day.";
  $("#reset").textContent =
    query || category !== "all" ? "See all ideas" : "Open my picks";
  if (current) {
    $("#card-art").dataset.art = art(current);
    $("#card-type").textContent = symbols[current.group].join("  ");
    $("#card-title").textContent = current.title;
    $("#card-hint").textContent = current.hint;
    $("#card-detail").textContent = current.detail.split(/(?<=[.!?])\s+/)[0];
    // Include the qualification beside food leads, even on the short card.
    if (current.group === "eat") $("#card-detail").textContent = current.detail;
    $("#position").textContent =
      deck.length + (deck.length === 1 ? " idea left" : " ideas left");
    $("#live").textContent = current.title + ". " + $("#position").textContent;
  }
  $("#pass").disabled = $("#like").disabled = busy || !state || offline;
  $("#my-picks").disabled = busy || !state;
  $("#picker").disabled = busy || !state;
  $("#sources").hidden = !view.unavailable.length;
  $("#sources").textContent =
    view.unavailable.join(", ") + " couldn’t be checked this time.";
  document.querySelectorAll("[data-filter]").forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.filter === category),
    );
    if (button.dataset.filter === "shared")
      button.hidden = !view.ideas.some((i) => i.group === "shared");
  });
}

function setFilter(value) {
  category = value;
  inform("");
  renderIdeas();
}

function actionButton(text, action, secondary = false) {
  const button = element(
    "button",
    text,
    secondary ? "action secondary" : "action",
  );
  button.type = "button";
  button.onclick = action;
  return button;
}

function repeatPass(idea) {
  const label = element("label", "Why? (optional)", "feedback-label");
  const select = element("select");
  for (const reason of [
    "",
    "Not my thing",
    "Too far",
    "Already tried it",
    "Too tricky",
  ]) {
    const option = element("option", reason || "Choose a reason");
    option.value = reason;
    select.append(option);
  }
  label.append(select);
  const actions = element("div", "", "actions");
  actions.append(
    actionButton("Hide this idea", () => vote(idea, "hide", select.value)),
    actionButton("Show another day", () => vote(idea, "later"), true),
  );
  openSheet("Maybe later", "Hide " + idea.title + "?", [
    element(
      "p",
      "You’ve passed on this a couple of times. You can always bring it back from My picks.",
    ),
    label,
    actions,
  ]);
}

function showPicks() {
  if (!state || !view) return;
  const content = [];
  for (const [key, name] of [
    ["liked", "Liked"],
    ["later", "Maybe later"],
    ["hidden", "Hidden"],
  ]) {
    const ideas = view.ideas.filter((idea) => {
      const status = state.picks[idea.id]?.status;
      return status === key || (key === "later" && status === "ask");
    });
    if (!ideas.length) continue;
    content.push(element("h3", name));
    const list = element("ul", "", "review-list");
    for (const idea of ideas) {
      const row = element("li", "", "review-row");
      const title = element("button", idea.title, "text-link");
      title.onclick = () => showIdea(idea);
      const restore = element("button", "Put back");
      restore.setAttribute(
        "aria-label",
        "Put " + idea.title + " back in the deck",
      );
      restore.onclick = () => vote(idea, "reset");
      row.append(title, restore);
      list.append(row);
    }
    content.push(list);
  }
  if (!content.length)
    content.push(
      element("p", "Swipe right on an idea you like. You’ll find it here."),
    );
  openSheet("♥  " + picker, "My picks", content);
}

async function vote(idea, action, reason = "") {
  if (!idea || busy || !state || offline) return;
  busy = true;
  loading = false;
  version++;
  renderIdeas();
  try {
    const response = await fetch("./api/picks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ picker, idea: idea.id, action, reason }),
    });
    if (!response.ok) throw new Error("Could not save");
    const answer = await response.json();
    state = { ...state, day: answer.day, picks: answer.picks };
    if (action === "reset") showPicks();
    else if (answer.status === "ask") repeatPass(idea);
    else {
      if ($("#sheet").open) $("#sheet").close();
      const note = {
        pass: "Set aside until another day.",
        like: "Added to My picks.",
        hide: "Hidden from this deck.",
        later: "You’ll see it another day.",
      }[action];
      inform(idea.title + " · " + note);
    }
  } catch {
    inform("Your pick couldn’t be saved. Try again when you’re connected.");
    if ($("#sheet").open)
      $("#sheet-body").append(element("p", "Couldn’t save. Try again."));
  } finally {
    busy = false;
    renderIdeas();
  }
}

function dateKey(now, zone) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);
  const value = (type) => parts.find((part) => part.type === type).value;
  return [value("year"), value("month"), value("day")].join("-");
}

function dayState() {
  const now = new Date();
  const calendar = view?.calendar;
  const zone = calendar?.zone || "America/New_York";
  const day = dateKey(now, zone);
  const covered = Boolean(
    calendar && calendar.first <= day && day <= calendar.last,
  );
  const events = (covered ? calendar.events : [])
    .filter((event) => event.first <= day && day <= event.last)
    .sort(
      (a, b) =>
        (a.start.includes("T") ? Date.parse(a.start) : 0) -
        (b.start.includes("T") ? Date.parse(b.start) : 0),
    );
  const time = (stamp) =>
    new Date(stamp).toLocaleTimeString("en-US", {
      timeZone: zone,
      hour: "numeric",
      minute: "2-digit",
    });
  return { now, calendar, zone, covered, events, time };
}

function showPlan() {
  const { calendar, covered, events, time, zone } = dayState();
  const rows = element("ul", "", "schedule");
  for (const event of events) {
    const row = element("li");
    row.append(
      element(
        "strong",
        event.start.includes("T") ? time(event.start) : "All day",
      ),
      element("span", event.title + (event.tentative ? " (maybe)" : "")),
    );
    rows.append(row);
  }
  const checked = calendar
    ? new Date(calendar.checked).toLocaleString("en-US", {
        timeZone: zone,
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      })
    : "";
  openSheet("☀  Family calendar", "Today’s plan", [
    events.length
      ? rows
      : element(
          "p",
          covered
            ? "Nothing on the family calendar today."
            : "Today’s calendar isn’t available yet.",
        ),
    element(
      "p",
      checked
        ? "Calendar checked " + checked + " · " + zone.replaceAll("_", " ")
        : "",
      "source",
    ),
  ]);
}

function renderDay() {
  const { now, calendar, zone, covered, events, time } = dayState();
  $("#date").textContent = now.toLocaleDateString("en-US", {
    timeZone: zone,
    weekday: "long",
    month: "long",
    day: "numeric",
  });
  const timed = events.filter(
    (e) => e.start.includes("T") && Date.parse(e.end) > now.getTime(),
  );
  const event = timed[0] || events.find((e) => !e.start.includes("T"));
  let when = "";
  if (event) {
    if (!event.start.includes("T")) when = "All day";
    else if (Date.parse(event.start) <= now.getTime())
      when = "Happening now · until " + time(event.end);
    else when = "Up next · " + time(event.start);
  }
  $("#event-time").textContent = when;
  $("#event-title").textContent = event
    ? (event.title.replace(
        /^[\p{Extended_Pictographic}\p{Emoji_Modifier}\uFE0F\u200D\s]+/u,
        "",
      ) || event.title) + (event.tentative ? " (maybe)" : "")
    : !covered
      ? "Today’s calendar isn’t available yet."
      : events.length
        ? "That’s everything on today’s plan."
        : "Nothing on the family calendar today.";
  const stale =
    calendar &&
    now.getTime() - Date.parse(calendar.checked) > 2 * 60 * 60 * 1000;
  $("#stale").hidden = !(stale || offline);
  $("#stale").textContent = offline
    ? "Showing the last copy we opened."
    : "The calendar may have changed. Check the plan for its update time.";
}

async function refresh() {
  if (busy) return;
  const token = ++version;
  loading = true;
  try {
    const [edition, preferences] = await Promise.all([
      fetch("./edition.json", { cache: "no-store" }),
      fetch("./api/picks?picker=" + encodeURIComponent(picker), {
        cache: "no-store",
      }),
    ]);
    if (token !== version) return;
    if (!edition.ok) throw new Error("No edition");
    if (preferences.status === 400 && picker !== "Together") {
      picker = "Together";
      return refresh();
    }
    if (!preferences.ok) throw new Error("No picks");
    const [data, prefs] = await Promise.all([
      edition.json(),
      preferences.json(),
    ]);
    if (token !== version) return;
    view = data;
    state = prefs;
    offline = false;
    $("#picker").replaceChildren(
      ...prefs.players.map((name) => {
        const option = element("option", name);
        option.value = name;
        option.selected = name === picker;
        return option;
      }),
    );
    renderIdeas();
  } catch {
    if (token !== version) return;
    offline = true;
    inform("Couldn’t connect to the clubhouse. Check Tailscale and try again.");
    if (!view) {
      $("#deck-area").hidden = true;
      $("#card-title").textContent = "Idea box unavailable";
    }
    renderIdeas();
  } finally {
    if (token === version) {
      loading = false;
      renderDay();
    }
  }
}

$("#plan-button").addEventListener("click", showPlan);
$("#my-picks").addEventListener("click", showPicks);
$("#details").addEventListener("click", () => {
  if (current) showIdea(current);
});
$(".close").addEventListener("click", () => $("#sheet").close());
$("#sheet").addEventListener("click", (event) => {
  if (event.target === event.currentTarget) {
    const r = event.currentTarget.getBoundingClientRect();
    if (
      event.clientX < r.left ||
      event.clientX > r.right ||
      event.clientY < r.top ||
      event.clientY > r.bottom
    )
      $("#sheet").close();
  }
});
$("#picker").addEventListener("change", (event) => {
  picker = event.target.value;
  try {
    localStorage.setItem("madad-clubhouse-picker", picker);
  } catch {}
  state = null;
  inform("");
  renderIdeas();
  refresh();
});
$("#query").addEventListener("input", () => setFilter(category));
$("#search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  $("#query").blur();
});
document.querySelectorAll("[data-filter]").forEach((btn) =>
  btn.addEventListener("click", () => {
    $("#query").value = "";
    setFilter(btn.dataset.filter);
  }),
);
$("#reset").addEventListener("click", () => {
  if (!$("#query").value && category === "all") return showPicks();
  $("#query").value = "";
  setFilter("all");
});
$("#pass").addEventListener("click", () => vote(current, "pass"));
$("#like").addEventListener("click", () => vote(current, "like"));
const surface = $("#current");
let drag = null;
surface.addEventListener("pointerdown", (event) => {
  if (
    !event.isPrimary ||
    event.button !== 0 ||
    event.target.closest("button") ||
    busy ||
    !state ||
    offline
  )
    return;
  drag = {
    id: event.pointerId,
    x: event.clientX,
    y: event.clientY,
    idea: current,
  };
  surface.setPointerCapture(event.pointerId);
});
surface.addEventListener("pointermove", (event) => {
  if (drag?.id !== event.pointerId) return;
  const dx = event.clientX - drag.x;
  const dy = event.clientY - drag.y;
  if (Math.abs(dy) > 15 && Math.abs(dy) > Math.abs(dx))
    return endDrag(event, false);
  if (Math.abs(dx) < 8) return;
  const offset = Math.max(-65, Math.min(65, dx * 0.5));
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    surface.style.transform =
      "translateX(" + offset + "px) rotate(" + offset / 18 + "deg)";
  }
  $("#gesture-hint").textContent = dx > 0 ? "♥ Like" : "↶ Later";
});
function endDrag(event, commit) {
  if (drag?.id !== event.pointerId) return;
  const { x, y, idea } = drag;
  drag = null;
  const dx = event.clientX - x;
  if (surface.hasPointerCapture(event.pointerId))
    surface.releasePointerCapture(event.pointerId);
  surface.style.transform = "";
  $("#gesture-hint").textContent = "";
  if (
    commit &&
    Math.abs(dx) >= 48 &&
    Math.abs(dx) > Math.abs(event.clientY - y) * 1.3 &&
    current?.id === idea?.id
  ) {
    vote(idea, dx > 0 ? "like" : "pass");
  }
}
surface.addEventListener("pointerup", (event) => endDrag(event, true));
surface.addEventListener("pointercancel", (event) => endDrag(event, false));
surface.addEventListener("lostpointercapture", (event) =>
  endDrag(event, false),
);
surface.addEventListener("keydown", (event) => {
  if (
    event.target !== surface ||
    !["ArrowLeft", "ArrowRight"].includes(event.key)
  )
    return;
  event.preventDefault();
  vote(current, event.key === "ArrowLeft" ? "pass" : "like");
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !loading) refresh();
});
window.addEventListener("online", refresh);
setInterval(() => {
  if (!loading && !document.hidden) refresh();
}, 60000);
$("#pass").disabled = $("#like").disabled = $("#my-picks").disabled = true;
refresh();
