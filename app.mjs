import {
  activities, calendarDays, dateBounds, filterEvents, hasMapPosition, japanToday,
  monthBounds, shiftMonth, validateEventData,
} from "./event-model.mjs";

const get = (id) => document.getElementById(id);
const today = japanToday();
const initialMonth = today.slice(0, 7);
const mobile = window.matchMedia("(max-width: 780px)");
const state = { calendarMonth: initialMonth, selectedId: "" };
const statusLabels = { changed: "変更あり", cancelled: "中止", postponed: "延期" };
const weekdays = ["月", "火", "水", "木", "金", "土", "日"];
const japanBounds = [[24.01, 122.94], [45.55, 145.88]];
const mapStart = [36.2, 137.4];
let events = [];
let markers;
let map;
let mapError = false;
let mapsTilesUnavailable = false;
let markerById = new Map();

function node(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function button(label, className = "") {
  const element = node("button", className, label);
  element.type = "button";
  return element;
}

function officialLink(event) {
  const link = node("a", "", "公式案内 ↗");
  link.href = event.official;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.setAttribute("aria-label", event.title + "の公式案内（新しいタブ）");
  return link;
}

function checkOption(name, value, title, className = "") {
  const label = node("label", className);
  const input = node("input");
  input.type = "checkbox";
  input.name = name;
  input.value = value;
  label.append(input, node("span", "", title));
  return label;
}

function populateFilters() {
  const prefectures = new Map();
  for (const event of events) {
    const cities = prefectures.get(event.prefecture) || new Set();
    cities.add(event.municipality);
    prefectures.set(event.prefecture, cities);
  }
  for (const [pref, cities] of prefectures) {
    const group = node("fieldset");
    group.setAttribute("aria-label", pref);
    group.append(checkOption("area", pref, pref + " 全域"));
    for (const city of cities) group.append(checkOption("area", pref + "/" + city, city, "city"));
    get("area-options").append(group);
  }
  const present = new Set(events.flatMap((event) => event.activities));
  for (const [key, label] of Object.entries(activities)) {
    if (present.has(key)) get("type-options").append(checkOption("activity", key, label));
  }
}

function picked(name) {
  return new Set(Array.from(document.querySelectorAll('input[name="' + name + '"]:checked'), (input) => input.value));
}

function shortDay(value) {
  return Number(value.slice(5, 7)) + "/" + Number(value.slice(8));
}

function initializeDates() {
  get("date-mode").value = "upcoming";
  get("date-day").value = today;
  get("date-month").value = initialMonth;
  get("date-start").value = today;
  get("date-end").value = monthBounds(initialMonth).end;
}

function readFilters() {
  const mode = get("date-mode").value;
  get("day-field").hidden = mode !== "day";
  get("month-field").hidden = mode !== "month";
  get("range-field").hidden = mode !== "range";
  const areas = picked("area");
  const tags = picked("activity");
  get("area-summary").textContent = areas.size ? areas.size + "件選択" : "すべて";
  get("type-summary").textContent = tags.size ? tags.size + "件選択" : "すべて";
  return {
    areas, tags,
    bounds: dateBounds(mode, {
      day: get("date-day").value, month: get("date-month").value,
      start: get("date-start").value, end: get("date-end").value,
    }, today),
  };
}

function visibleResults(bounds, areas, tags) {
  const terms = get("event-query").value.normalize("NFKC").toLowerCase().split(/\s+/).filter(Boolean);
  return filterEvents(events, bounds, areas, tags).filter((event) => {
    const searchable = [event.title, event.prefecture, event.municipality, event.venue,
      ...event.activities.map((tag) => activities[tag])].join(" ").normalize("NFKC").toLowerCase();
    return terms.every((term) => searchable.includes(term));
  });
}

function sessionDates(event) {
  return event.sessions.map(({ start, end }) =>
    start === end ? shortDay(start) : shortDay(start) + "〜" + shortDay(end)
  ).join("・");
}

function selectEvent(id) {
  state.selectedId = id;
  for (const result of get("results").children) {
    result.classList.toggle("selected", result.dataset.id === id);
  }
  for (const [key, marker] of markerById) {
    marker.getElement()?.classList.toggle("is-selected", marker._eventGroup ? marker._eventGroup.some((event) => event.id === id) : id === key);
  }
}

function showOnMap(event) {
  setView("map");
  if (map) {
    map.setView([event.lat, event.lng], Math.max(map.getZoom(), 12), { animate: false });
    drawMarkers();
    const marker = markerById.get(event.id);
    if (marker?._eventGroup) {
      showGroup(marker, marker._eventGroup);
    } else {
      marker?.openPopup();
    }
  }
  selectEvent(event.id);
}

function renderList(results) {
  const fragment = document.createDocumentFragment();
  for (const event of results) {
    const item = node("li", "event");
    item.dataset.id = event.id;
    item.classList.toggle("selected", state.selectedId === event.id);
    const date = node("p", "event-date", sessionDates(event));
    if (statusLabels[event.status]) {
      date.append(node("span", "event-cancelled", "　" + statusLabels[event.status]));
    }
    const tags = node("ul", "tags");
    event.activities.forEach((kind) => tags.append(node("li", "", activities[kind])));
    const links = node("div", "event-links");
    links.append(officialLink(event));
    if (hasMapPosition(event)) {
      const findMap = button("地図で見る");
      findMap.setAttribute("aria-label", event.title + "を地図で見る");
      findMap.addEventListener("click", () => {
        showOnMap(event);
        if (mobile.matches) get("map-panel").scrollIntoView({ block: "start" });
      });
      links.append(findMap);
    }
    if (event.verifiedOn) {
      links.append(node("small", "", "主催者発表の確認 " + event.verifiedOn));
    }
    item.append(date, node("h3", "", event.title),
      node("p", "event-place", event.prefecture + event.municipality + " · " + event.venue),
      node("p", "event-time", event.time), tags, node("p", "event-note", event.details), links);
    fragment.append(item);
  }
  get("results").replaceChildren(fragment);
  get("empty").hidden = results.length > 0;
}

function fitMap(results) {
  if (!map || get("map-panel").hidden) return;
  if (results.length) {
    const bounds = results.map(({ lat, lng }) => [lat, lng]);
    map.fitBounds(bounds, { animate: false, padding: [38, 38], maxZoom: 10 });
  } else {
    showJapan();
  }
}

function updateMapHint(hasEvents) {
  const hint = get("map-hint");
  if (mapError || mapsTilesUnavailable) hint.textContent = "地図を読み込めません。イベント一覧をご利用ください。";
  else if (!hasEvents) hint.textContent = "この条件で表示できる会場はありません。";
  else hint.textContent = "";
  hint.hidden = !hint.textContent;
}

let mappedEvents = [];
let rendering = false;

function showJapan() {
  if (!map || get("map-panel").hidden) return;
  map.fitBounds(japanBounds, { animate: false, padding: [24, 23], maxZoom: 6 });
}

function showGroup(marker, group) {
  const bounds = window.L.latLngBounds(group.map(({ lat, lng }) => [lat, lng]));
  const nextZoom = Math.min(map.getBoundsZoom(bounds, false, [90, 90]), map.getZoom() + 3, 16);
  if (nextZoom > map.getZoom() && !bounds.getSouthWest().equals(bounds.getNorthEast())) {
    map.setView(bounds.getCenter(), nextZoom, { animate: false });
    return;
  }
  const panel = node("div", "group-popup");
  panel.append(node("strong", "", group.length + "件のイベント"));
  for (const event of group) {
    const item = node("p");
    item.append(node("span", "", shortDay(event.sessions[0].start) + " " + event.title), officialLink(event));
    panel.append(item);
  }
  marker.bindPopup(panel, { maxWidth: 275 }).openPopup();
}

function drawMarkers() {
  if (!map || rendering || get("map-panel").hidden) return;
  rendering = true;
  try {
    markers.clearLayers();
    markerById = new Map();
    const groups = new Map();
    for (const event of mappedEvents) {
      const pixel = map.project([event.lat, event.lng], map.getZoom());
      const key = Math.round(pixel.x / 47) + ":" + Math.round(pixel.y / 47);
      const group = groups.get(key) || [];
      group.push(event);
      groups.set(key, group);
    }
    for (const group of groups.values()) {
      const first = group[0];
      if (group.length > 1) {
        const lat = group.reduce((sum, e) => sum + e.lat, 0) / group.length;
        const lng = group.reduce((sum, e) => sum + e.lng, 0) / group.length;
        const icon = window.L.divIcon({ className: "event-group", iconSize: [42, 42], iconAnchor: [21, 21], html: node("span", "", String(group.length)) });
        const marker = window.L.marker([lat, lng], { icon, title: group.length + "件の会場を表示", keyboard: true });
        marker._eventGroup = group;
        marker.on("click", () => showGroup(marker, group));
        markers.addLayer(marker);
        for (const event of group) markerById.set(event.id, marker);
        continue;
      }
      const icon = window.L.divIcon({ className: "event-pin", iconSize: [24, 24], iconAnchor: [12, 12], html: node("span", "", "•") });
      const marker = window.L.marker([first.lat, first.lng], { icon, title: first.title, keyboard: true });
      const popup = node("div");
      popup.append(node("strong", "", first.title), node("p", "", sessionDates(first) + " " + first.venue), officialLink(first));
      marker.bindPopup(popup, { maxWidth: 250 });
      marker.on("popupopen", () => selectEvent(first.id));
      markers.addLayer(marker);
      marker.getElement()?.setAttribute("aria-label", first.title);
      markerById.set(first.id, marker);
    }
    selectEvent(state.selectedId);
  } finally {
    rendering = false;
  }
}

function renderMap(results, fit) {
  mappedEvents = results;
  if (fit) fitMap(results);
  drawMarkers();
  updateMapHint(results.length > 0);
}

function initMap() {
  try {
    const library = window.L;
    map = library.map(get("map"), {
      minZoom: 4, maxZoom: 18, zoomControl: true, attributionControl: false,
      maxBounds: [[18, 114], [51, 158]], maxBoundsViscosity: 0.85,
      scrollWheelZoom: true, doubleClickZoom: true, touchZoom: true, zoomSnap: 0.5,
    }).setView(mapStart, 5);
    map.zoomControl.getContainer().querySelector(".leaflet-control-zoom-in").setAttribute("aria-label", "拡大");
    map.zoomControl.getContainer().querySelector(".leaflet-control-zoom-out").setAttribute("aria-label", "縮小");
    const tiles = library.tileLayer("https://cyberjapandata.gsi.go.jp/xyz/pale/{z}/{x}/{y}.png", {
      maxNativeZoom: 18, noWrap: true, referrerPolicy: "no-referrer",
    });
    tiles.on("tileerror", () => {
      if (!get("map").querySelector(".leaflet-tile-loaded")) {
        mapsTilesUnavailable = true;
        updateMapHint(markerById.size > 0);
      }
    });
    tiles.on("tileload", () => {
      if (mapsTilesUnavailable) {
        mapsTilesUnavailable = false;
        updateMapHint(markerById.size > 0);
      }
    });
    tiles.addTo(map);
    markers = library.layerGroup().addTo(map);
    library.control.scale({ imperial: false, position: "bottomleft" }).addTo(map);
    map.on("zoomend", drawMarkers);
    new ResizeObserver(() => {
      if (!get("map-panel").hidden) map?.invalidateSize({ pan: false });
    }).observe(get("map"));
    showJapan();
  } catch {
    mapError = true;
    map = null;
    get("fit-map").hidden = true;
    get("japan-map").hidden = true;
  }
}

function renderCalendar(results, bounds) {
  const month = state.calendarMonth;
  get("calendar-title").textContent = month.slice(0, 4) + "年" + Number(month.slice(5)) + "月";
  get("prev-month").disabled = month <= initialMonth;
  get("next-month").disabled = month === "2199-12";
  const grid = node("div", "calendar-grid");
  weekdays.forEach((day) => grid.append(node("span", "weekday", day)));
  const selectedDay = get("date-mode").value === "day" ? get("date-day").value : "";
  for (const { date, inMonth, count } of calendarDays(month, results, bounds)) {
    const day = button("", inMonth ? "day" : "day outside");
    day.disabled = !inMonth || date < today;
    day.append(node("span", "day-number", date.slice(8).replace(/^0/, "")));
    if (inMonth) {
      day.dataset.date = date;
      day.setAttribute("aria-label", shortDay(date) + "、" + count + "件");
      day.setAttribute("aria-pressed", String(date === selectedDay));
      if (date === today) day.setAttribute("aria-current", "date");
      if (count > 0) day.append(node("span", "day-count", count + "件"));
      day.addEventListener("click", () => {
        get("date-mode").value = "day";
        get("date-day").value = date;
        update();
        get("calendar").querySelector('[data-date="' + date + '"]')?.focus();
      });
    }
    grid.append(day);
  }
  get("calendar").replaceChildren(grid);
}

function update({ fit = true } = {}) {
  const { areas, tags, bounds } = readFilters();
  const results = visibleResults(bounds, areas, tags);
  const error = get("filter-error");
  error.textContent = bounds ? "" : "開催日を入力してください。期間は開始日から終了日の順に指定します。";
  error.hidden = !!bounds;
  const mapped = results.filter(hasMapPosition);
  get("result-count").textContent = results.length + "件" +
    (mapped.length !== results.length ? "（地図に " + mapped.length + "件）" : "");
  get("results-title").textContent = get("date-mode").value === "upcoming" ? "開催予定" : "検索結果";
  if (!results.some(({ id }) => id === state.selectedId)) state.selectedId = "";
  renderList(results);
  renderMap(mapped, fit);
  renderCalendar(results, bounds);
}

function setView(view) {
  get("map-panel").hidden = view !== "map";
  get("calendar-panel").hidden = view !== "calendar";
  get("mode-map").setAttribute("aria-pressed", String(view === "map"));
  get("mode-calendar").setAttribute("aria-pressed", String(view === "calendar"));
  if (view === "map" && map) {
    map.invalidateSize({ pan: false });
    drawMarkers();
  }
}

function moveMonth(offset) {
  state.calendarMonth = shiftMonth(state.calendarMonth, offset);
  if (["day", "month"].includes(get("date-mode").value)) {
    get("date-mode").value = "month";
    get("date-month").value = state.calendarMonth;
  }
  update({ fit: false });
}

function installControls() {
  get("mode-map").addEventListener("click", () => setView("map"));
  get("mode-calendar").addEventListener("click", () => setView("calendar"));
  get("prev-month").addEventListener("click", () => moveMonth(-1));
  get("next-month").addEventListener("click", () => moveMonth(1));
  get("fit-map").addEventListener("click", () => fitMap(mappedEvents));
  get("japan-map").addEventListener("click", showJapan);
  get("event-query").addEventListener("input", () => update({ fit: false }));
  get("mobile-reset").addEventListener("click", () => get("reset").click());
  get("about-open").addEventListener("click", () => get("about-dialog").showModal());
  get("filters-toggle").addEventListener("click", () => {
    const open = get("sidebar").classList.toggle("filters-open");
    get("filters-toggle").setAttribute("aria-expanded", String(open));
  });
  for (const id of ["date-mode", "date-day", "date-month", "date-start", "date-end", "area-options", "type-options"]) {
    get(id).addEventListener("change", () => {
      const { bounds } = readFilters();
      if (bounds && id.startsWith("date-")) state.calendarMonth = bounds.start.slice(0, 7);
      update();
    });
  }
  get("reset").addEventListener("click", () => {
    document.querySelectorAll('input[type="checkbox"]').forEach((input) => { input.checked = false; });
    initializeDates();
    get("event-query").value = "";
    state.calendarMonth = initialMonth;
    state.selectedId = "";
    update();
  });
  for (const details of document.querySelectorAll(".filter-details")) {
    details.addEventListener("toggle", () => {
      if (details.open) {
        document.querySelectorAll(".filter-details[open]").forEach((other) => {
          if (other !== details) other.open = false;
        });
      }
    });
    document.addEventListener("click", (event) => {
      if (!details.contains(event.target)) details.open = false;
    });
    details.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && details.open) {
        details.open = false;
        details.querySelector("summary").focus();
      }
    });
  }
}

async function start() {
  let data;
  try {
    const response = await fetch("./data/events.json", {
      credentials: "omit", referrerPolicy: "no-referrer", redirect: "error",
      signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) throw new Error("Event data unavailable");
    data = await response.json();
    events = validateEventData(data).map((event) => ({
      ...event,
      sessions: event.sessions.filter(({ end }) => end >= today)
        .map(({ start, end }) => ({ start: start < today ? today : start, end })),
    })).filter((event) => event.sessions.length)
      .sort((a, b) => a.sessions[0].start.localeCompare(b.sessions[0].start));
  } catch {
    get("load-status").textContent = "イベント情報を読み込めません。ページを再読み込みしてください。";
    return;
  }
  const regions = [...new Set(events.map(({ prefecture }) => prefecture))];
  const coverage = regions.length ? regions.join("・") : "掲載イベントなし";
  if (data.version === 2) {
    const updated = new Intl.DateTimeFormat("ja-JP", {
      timeZone: "Asia/Tokyo", dateStyle: "medium", timeStyle: "short",
    }).format(new Date(data.generatedAt));
    get("coverage").textContent = "掲載更新 " + updated + "（日本時間） ｜ 掲載地域 " + coverage;
    const names = { municipalOpenData: "自治体オープンデータ", teamBousai: "TEAM防災ジャパン", bosaiPlus: "Bosai+", organizerNotices: "主催者の公式案内", fireEventCalendar: "消防イベント一覧" };
    const states = { ok: "確認済み", partial: "一部を確認", unavailable: "取得できず" };
    const checked = Object.entries(names).map(([key, label]) =>
      label + " " + (states[data.sources[key]?.state] || "未確認")
    );
    get("source-status").textContent = checked.join(" ｜ ") + "。掲載範囲は取得・確認できた地域とイベントです。";
    get("source-status").hidden = false;
    get("sidebar-updated").textContent = "掲載更新 " + updated;
  } else {
    get("coverage").textContent = "掲載地域 " + coverage + " ｜ 主催者発表の確認日 " + data.checkedOn;
  }
  initializeDates();
  populateFilters();
  installControls();
  get("tool").hidden = false;
  get("load-status").hidden = true;
  initMap();
  update({ fit: false });
}

start();
