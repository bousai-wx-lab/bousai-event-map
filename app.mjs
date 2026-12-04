import {
  activities, areaKeys, calendarDays, dateBounds, filterEvents, hasMapPosition, japanToday,
  matchText, shiftMonth, validateEventData,
} from "./event-model.mjs";
import { calendarHoliday, holidayCoverage } from "./calendar-notes.mjs";

const get = (id) => document.getElementById(id);
const now = new Date();
const today = japanToday(now);
const tomorrow = japanToday(new Date(now.getTime() + 86_400_000));
const initialMonth = today.slice(0, 7);
let lastCalendarMonth = initialMonth;
const mobile = window.matchMedia("(max-width: 780px)");
const state = { calendarMonth: initialMonth, dateMode: "upcoming", selectedId: "" };
const statusLabels = { changed: "変更あり", cancelled: "中止", postponed: "延期" };
const changeDateLabels = { announced: "発表", changed: "変更日", updated: "資料更新", confirmed: "確認" };
let openChangeDetails;
let calendarPreviewAnchor;
let calendarPreviewDate;
let calendarPreviewPinned = false;
let calendarPreviewTimer;
const checkOfficialNote = "参加条件や開催直前の変更は、主催者の案内をご確認ください。";
const generalEventNotes = [
  checkOfficialNote,
  "雨天時の会場や観覧条件は公式日程表をご確認ください。",
  "今回の更新では、主催者の最新告知を再確認できませんでした。",
];
const weekdays = ["月", "火", "水", "木", "金", "土", "日"];
const calendarMonthStarts = new Map();
const japanBounds = [[24.01, 122.94], [45.55, 145.88]];
const openingMap = { center: [38.455, 136.642], zoom: 6, width: 1078, height: 775 };
let events = [];
let currentResults = [];
let calendarScrolledAt = -Infinity;
let markers;
let map;
let mapError = false;
let mapsTilesUnavailable = false;
const markerById = new Map();
const facets = { area: new Map(), activity: new Map() };
const areaGroups = [];
const prefectureOrder = "北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県".split(" ");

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

function fullDate(value) {
  const [year, month, day] = value.split("-");
  const date = node("time", "", year + "年" + Number(month) + "月" + Number(day) + "日");
  date.dateTime = value;
  return date;
}

function positionPopover(trigger, popup) {
  const anchor = trigger.getBoundingClientRect();
  const viewport = document.documentElement;
  const maxLeft = viewport.clientWidth - popup.offsetWidth - 8;
  const bottom = viewport.clientHeight - 8;
  const below = anchor.bottom + 3;
  const above = anchor.top - popup.offsetHeight - 3;
  popup.style.left = Math.max(8, Math.min(anchor.left, maxLeft)) + "px";
  popup.style.top = Math.max(8, Math.min(below + popup.offsetHeight > bottom && above >= 8
    ? above : below, bottom - popup.offsetHeight)) + "px";
}

function eventStatus(event, idPrefix = "") {
  const label = statusLabels[event.status];
  if (event.status !== "changed" && !event.changes) {
    return node("span", "event-cancelled", label);
  }

  const wrap = node("div", "event-status");
  const trigger = button(label, "event-cancelled event-change-trigger");
  const info = node("span", "event-change-icon", "i");
  info.setAttribute("aria-hidden", "true");
  trigger.append(info);
  const popup = node("div", "event-change-popover");
  popup.id = idPrefix + "event-changes-" + event.id;
  popup.setAttribute("popover", "auto");
  trigger.setAttribute("popovertarget", popup.id);
  trigger.setAttribute("aria-controls", popup.id);
  trigger.setAttribute("aria-expanded", "false");
  popup.append(node("strong", "", "変更のお知らせ"));
  if (event.changes) {
    const list = node("ul", "event-change-list");
    for (const change of event.changes) {
      const item = node("li");
      const when = fullDate(change.on);
      const heading = node("p", "event-change-date");
      heading.append(when, " " + changeDateLabels[change.dateBasis]);
      const source = officialLink({ ...event, official: change.source });
      source.textContent = "出典を見る ↗";
      source.setAttribute("aria-label", when.textContent + "の変更の出典（新しいタブ）");
      item.append(heading, node("p", "", change.summary), source);
      list.append(item);
    }
    popup.append(list);
  } else {
    popup.append(node("p", "", "変更日と詳しい内容は公式案内をご確認ください。"), officialLink(event));
  }

  let pinned = false;
  let leaveTimer;
  let positioning;
  const position = () => positionPopover(trigger, popup);
  const close = () => {
    if (popup.matches(":popover-open")) popup.hidePopover();
  };
  const open = () => {
    clearTimeout(leaveTimer);
    if (popup.matches(":popover-open")) return;
    openChangeDetails?.();
    popup.showPopover();
    trigger.setAttribute("aria-expanded", "true");
    openChangeDetails = close;
    position();
    positioning = new AbortController();
    window.addEventListener("resize", position, { signal: positioning.signal });
    window.addEventListener("scroll", position, { capture: true, signal: positioning.signal });
  };
  const leave = (event) => {
    if (event.pointerType !== "mouse") return;
    clearTimeout(leaveTimer);
    leaveTimer = setTimeout(() => {
      if (!pinned && !popup.contains(document.activeElement)) close();
    }, 180);
  };
  popup.addEventListener("beforetoggle", (event) => {
    if (event.newState !== "closed") return;
    clearTimeout(leaveTimer);
    positioning?.abort();
    pinned = false;
    trigger.setAttribute("aria-expanded", "false");
    if (openChangeDetails === close) openChangeDetails = undefined;
  });
  trigger.addEventListener("pointerenter", (event) => {
    if (event.pointerType === "mouse") open();
  });
  trigger.addEventListener("pointerleave", leave);
  popup.addEventListener("pointerenter", () => clearTimeout(leaveTimer));
  popup.addEventListener("pointerleave", leave);
  trigger.addEventListener("click", (event) => {
    event.preventDefault();
    if (pinned) close();
    else {
      open();
      pinned = true;
    }
  });
  wrap.append(trigger, popup);
  return wrap;
}

function checkOption(name, value, title) {
  const label = node("label", "facet-option");
  const input = node("input");
  input.type = "checkbox";
  input.name = name;
  input.value = value;
  const count = node("span", "facet-count");
  label.append(input, node("span", "", title), count);
  facets[name].set(value, { label, input, count, title });
  return label;
}

function populateFilters() {
  const prefectures = new Map();
  for (const event of events) {
    const [pref, key] = areaKeys(event);
    const cities = prefectures.get(pref) || new Map();
    prefectures.set(pref, cities);
    if (!key) continue;
    const city = key.split("/")[1];
    const names = cities.get(city) || new Set([city]);
    names.add(event.municipality);
    cities.set(city, names);
  }
  for (const pref of prefectureOrder.filter(key => prefectures.has(key))) {
    const group = node("details", "area-group");
    const heading = node("summary", "", pref);
    const count = node("span", "facet-count");
    heading.append(count);
    const options = node("div", "area-cities");
    options.append(checkOption("area", pref, pref + "全域"));
    const cities = [...prefectures.get(pref)].sort(([a], [b]) => a.localeCompare(b, "ja"));
    for (const [city] of cities) options.append(checkOption("area", pref + "/" + city, city));
    group.append(heading, options);
    areaGroups.push({ pref, cities, group, count });
    get("area-options").append(group);
  }
  const present = new Set(events.flatMap((event) => event.activities));
  for (const [key, label] of Object.entries(activities)) {
    if (present.has(key)) get("type-options").append(checkOption("activity", key, label));
  }
}

function findArea() {
  const query = get("area-query").value.trim();
  let matches = 0;
  for (const { pref, cities, group } of areaGroups) {
    const whole = matchText(pref, query);
    let cityMatches = false;
    for (const [city, names] of cities) {
      const matchesQuery = [...names].some(name => matchText(pref + name, query));
      cityMatches ||= matchesQuery;
      facets.area.get(pref + "/" + city).label.hidden = !whole && !matchesQuery;
    }
    const visible = whole || cityMatches;
    group.hidden = !visible;
    group.open = query ? visible : cities.some(([city]) => facets.area.get(pref + "/" + city).input.checked);
    matches += Number(visible);
  }
  get("area-empty").hidden = matches > 0;
}

function picked(name) {
  return new Set([...facets[name]].filter(([, { input }]) => input.checked).map(([key]) => key));
}

function shortDay(value) {
  return Number(value.slice(5, 7)) + "/" + Number(value.slice(8));
}

function setDates(mode = "upcoming", { start = "", end = "" } = {}) {
  state.dateMode = mode;
  get("date-start").value = start;
  get("date-end").value = end;
}

function readDates() {
  const from = get("date-start");
  const until = get("date-end");
  const start = from.value;
  const end = until.value;
  const bounds = from.validity.valid && until.validity.valid
    ? dateBounds(start || end ? "range" : "upcoming", { start, end }, today) : null;
  return { start, end, bounds };
}

function readFilters() {
  return {
    ...readDates(), areas: picked("area"), tags: picked("activity"), query: get("event-query").value.trim(),
  };
}

function countFacets(matches, field, options) {
  const counts = new Map();
  for (const event of matches) {
    for (const key of field(event)) counts.set(key, (counts.get(key) || 0) + 1);
  }
  for (const [key, { count }] of options) count.textContent = (counts.get(key) || 0) + "件";
  return counts;
}

function dateLabel({ start, end, bounds }) {
  if (!bounds) return "日付を確認";
  const preset = [...get("date-presets").children].find(button => button.dataset.dateMode === state.dateMode);
  if (preset) return preset.textContent;
  const currentYear = today.slice(0, 4);
  const spansYears = start && end && start.slice(0, 4) !== end.slice(0, 4);
  const format = (date) => spansYears || date.slice(0, 4) !== currentYear
    ? date.slice(0, 4) + "/" + shortDay(date) : shortDay(date);
  if (!start) return format(end) + "まで";
  if (!end) return format(start) + "以降";
  if (start === end) return format(start);
  return format(start) + "〜" + format(end);
}

function showFilters(filters) {
  const { areas, tags, query } = filters;
  const date = dateLabel(filters);
  const areaText = (key) => key.replace("/", " ");
  const summary = (choices, label, fallback) => choices.size > 1 ? choices.size + "件選択" : choices.size ? label([...choices][0]) : fallback;
  get("area-summary").textContent = summary(areas, areaText, "全国");
  get("type-summary").textContent = summary(tags, key => activities[key], "指定なし");
  get("date-summary").textContent = date;
  for (const preset of get("date-presets").children) {
    preset.setAttribute("aria-pressed", String(preset.dataset.dateMode === state.dateMode));
  }

  const conditions = [
    ...[...areas].map(key => [areaText(key), () => { facets.area.get(key).input.checked = false; }]),
    ...[...tags].map(key => [activities[key], () => { facets.activity.get(key).input.checked = false; }]),
  ];
  if (state.dateMode !== "upcoming") conditions.push([date, () => {
    setDates();
    selectCalendarMonth(initialMonth);
  }]);
  if (query) conditions.unshift([query, () => { get("event-query").value = ""; }]);
  const chips = get("filter-chips");
  chips.replaceChildren(...conditions.map(([label, remove], index) => {
    const chip = button(label + " ×", "filter-chip");
    chip.setAttribute("aria-label", label + "を解除");
    chip.addEventListener("click", () => {
      remove();
      update();
      (chips.children[index] || chips.lastElementChild || get("event-query")).focus();
    });
    return chip;
  }));
  get("active-filters").hidden = !conditions.length;
  return conditions.length > 0;
}

function sessionDates(event) {
  return event.sessions.map(({ start, end }) =>
    start === end ? shortDay(start) : shortDay(start) + "〜" + shortDay(end)
  ).join("・");
}

function eventPlace(event) {
  const area = event.municipality === "市区町村は公式案内" ? event.prefecture : event.prefecture + " " + event.municipality;
  return area + " · " + event.venue;
}

function selectEvent(id) {
  state.selectedId = id;
  for (const result of get("results").children) {
    result.classList.toggle("selected", result.dataset.id === id);
  }
  for (const [key, marker] of markerById) {
    marker.getElement()?.classList.toggle("is-selected", id === key);
  }
}

function showOnMap(event) {
  setView("map");
  if (map) {
    map.setView([event.lat, event.lng], Math.max(map.getZoom(), 12), { animate: false });
    markerById.get(event.id)?.openPopup();
  }
  selectEvent(event.id);
}

function mapEventButton(event) {
  const control = button("地図で見る");
  control.setAttribute("aria-label", event.title + "を地図で見る");
  control.addEventListener("click", () => {
    const fromTable = !get("result-table-panel").hidden;
    showOnMap(event);
    if (mobile.matches) get("map-panel").scrollIntoView({ block: "start" });
    if (fromTable) markerById.get(event.id)?.getElement()?.focus({ preventScroll: true });
  });
  return control;
}

function activityTags(event) {
  const tags = node("ul", "tags");
  event.activities.forEach(kind => tags.append(node("li", "", activities[kind])));
  return tags;
}

function renderList(results) {
  const fragment = document.createDocumentFragment();
  for (const event of results) {
    const item = node("li", "event");
    item.dataset.id = event.id;
    item.classList.toggle("selected", state.selectedId === event.id);
    const date = node("div", "event-date");
    date.append(node("span", "event-session-dates", sessionDates(event)));
    if (statusLabels[event.status]) {
      date.append(eventStatus(event));
    }
    const links = node("div", "event-links");
    links.append(officialLink(event));
    if (hasMapPosition(event)) {
      links.append(mapEventButton(event));
    } else {
      links.append(node("span", "venue-unlocated", "地図上の位置は確認中"));
    }
    if (event.verifiedOn) {
      links.append(node("small", "", "主催者発表の確認 " + event.verifiedOn));
    }
    item.append(date, node("h3", "", event.title), node("p", "event-place", eventPlace(event)));
    if (event.time) item.append(node("p", "event-time", event.time));
    if (event.activities.length) item.append(activityTags(event));
    if (event.details && event.details !== checkOfficialNote) item.append(node("p", "event-note", event.details));
    item.append(links);
    fragment.append(item);
  }
  openChangeDetails?.();
  get("results").replaceChildren(fragment);
  get("empty").hidden = results.length > 0;
}

function resultCount(count) {
  return "全" + events.length + "件中 " + count + "件";
}

function renderResultTable() {
  const fragment = document.createDocumentFragment();
  for (const event of currentResults) {
    const row = node("tr");
    row.setAttribute("role", "row");
    row.dataset.id = event.id;
    const schedule = node("td", "result-table-schedule");
    schedule.setAttribute("role", "cell");
    const dates = node("div", "result-table-dates");
    for (const { start, end } of event.sessions) {
      const date = node("div", "result-table-date");
      date.append(fullDate(start));
      if (end !== start) date.append("〜", fullDate(end));
      dates.append(date);
    }
    schedule.append(dates);
    if (event.time) {
      const time = node("small", "result-table-time");
      const value = event.time === "開催時間は主催者案内へ" ? "時間は公式案内へ" : event.time;
      const parts = value.split(/\s*(?=[（(])/u);
      parts.forEach(part => time.append(node("span", "", part)));
      schedule.append(time);
    }
    if (statusLabels[event.status]) schedule.append(eventStatus(event, "table-"));

    const title = node("th", "result-table-event");
    title.scope = "row";
    title.setAttribute("role", "rowheader");
    title.append(node("strong", "", event.title));

    const place = node("td", "result-table-place");
    place.setAttribute("role", "cell");
    const municipality = event.municipality === "市区町村は公式案内" ? "市区町村は公式案内へ" : event.municipality;
    const region = node("strong", "result-table-region");
    region.append(node("span", "", event.prefecture), " ", node("span", "", municipality));
    const placeLabel = node("span", "result-table-mobile-label", "場所");
    placeLabel.setAttribute("aria-hidden", "true");
    place.append(placeLabel, region, node("small", "", event.venue));

    const content = node("td", "result-table-content");
    content.setAttribute("role", "cell");
    const contentLabel = node("span", "result-table-mobile-label", "内容");
    contentLabel.setAttribute("aria-hidden", "true");
    content.append(contentLabel);
    if (event.activities.length) content.append(activityTags(event));
    const details = event.details && !generalEventNotes.some(note => event.details.startsWith(note));
    if (details) content.append(node("small", "result-table-detail", event.details));
    if (!event.activities.length && !details) content.append(node("small", "", "内容は公式案内へ"));

    const links = node("td", "result-table-links");
    links.setAttribute("role", "cell");
    const actions = node("div", "result-table-actions");
    actions.append(officialLink(event));
    if (hasMapPosition(event)) actions.append(mapEventButton(event));
    links.append(actions);
    row.append(schedule, title, place, content, links);
    fragment.append(row);
  }
  get("result-table-rows").replaceChildren(fragment);
  get("result-table-scroll").scrollTop = 0;
  get("result-table-count").textContent = resultCount(currentResults.length) + "を表示";
  const empty = get("result-table-empty");
  empty.textContent = get("empty-message").textContent;
  const hasResults = currentResults.length > 0;
  empty.hidden = hasResults;
  get("result-table").hidden = !hasResults;
}

function setResultTable(open, restoreFocus = true) {
  const panel = get("result-table-panel");
  if (panel.hidden === !open) return;
  openChangeDetails?.();
  panel.hidden = !open;
  get("show-result-table").setAttribute("aria-expanded", String(open));
  get("map-panel").inert = open;
  get("calendar-panel").inert = open;
  if (open) {
    renderResultTable();
    if (mobile.matches) panel.scrollIntoView({ block: "start" });
    get("close-result-table").focus({ preventScroll: true });
  } else if (restoreFocus) {
    get("show-result-table").focus();
  }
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
  else if (!hasEvents) hint.textContent = "この条件で地図に表示できる会場がありません。";
  else hint.textContent = "";
  hint.hidden = !hint.textContent;
}

let mappedEvents = [];

function showOpeningMap() {
  if (!map || get("map-panel").hidden) return;
  const { x, y } = map.getSize();
  const scale = Math.min(x / openingMap.width, y / openingMap.height, 1);
  map.setView(openingMap.center, map.getScaleZoom(scale, openingMap.zoom), { animate: false });
}

function showJapan() {
  if (!map || get("map-panel").hidden) return;
  map.fitBounds(japanBounds, { animate: false, padding: [24, 23], maxZoom: 6 });
}

function drawMarkers() {
  if (!map || get("map-panel").hidden) return;
  const openId = markerById.get(state.selectedId)?.isPopupOpen() ? state.selectedId : "";
  markers.clearLayers();
  markerById.clear();
  for (const event of mappedEvents) {
    const icon = window.L.divIcon({
      className: "event-pin", iconSize: [24, 24], iconAnchor: [0, 24],
      popupAnchor: [12, -24], html: node("span", "", "•"),
    });
    const marker = window.L.marker([event.lat, event.lng], { icon, title: event.title, keyboard: true });
    const popup = node("div");
    popup.append(node("strong", "", event.title));
    if (statusLabels[event.status]) popup.append(node("p", "event-cancelled", statusLabels[event.status]));
    popup.append(node("p", "", sessionDates(event) + " " + event.venue), officialLink(event));
    marker.bindPopup(popup, { maxWidth: 250 });
    marker.on("popupopen", () => selectEvent(event.id));
    markers.addLayer(marker);
    marker.getElement()?.setAttribute("aria-label", event.title);
    markerById.set(event.id, marker);
  }
  selectEvent(state.selectedId);
  if (openId) markerById.get(openId)?.openPopup();
}

function renderMap(results, fit, filtered) {
  mappedEvents = results;
  if (fit && filtered) fitMap(results);
  else if (fit) showOpeningMap();
  get("fit-map").hidden = !map || !filtered || !results.length;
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
    });
    showOpeningMap();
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
    new ResizeObserver(() => {
      if (!get("map-panel").hidden) map?.invalidateSize({ pan: false });
    }).observe(get("map"));
  } catch {
    mapError = true;
    map = null;
    get("fit-map").hidden = true;
    get("japan-map").hidden = true;
  }
}

function closeCalendarPreview() {
  const preview = get("calendar-preview");
  if (preview.matches(":popover-open")) preview.hidePopover();
}

function moveCalendarPreview() {
  if (!calendarPreviewAnchor) return;
  const { top, bottom } = calendarPreviewAnchor.getBoundingClientRect();
  const visibleTop = get("calendar-weekdays").getBoundingClientRect().bottom;
  const visibleBottom = get("calendar-scroll").getBoundingClientRect().bottom;
  if (bottom <= Math.max(0, visibleTop) || top >= Math.min(window.innerHeight, visibleBottom)) closeCalendarPreview();
  else positionPopover(calendarPreviewAnchor, get("calendar-preview"));
}

function openCalendarPreview(anchor, date, entries, holiday, pin = false) {
  if (!pin && performance.now() - calendarScrolledAt < 160) return;
  clearTimeout(calendarPreviewTimer);
  if (calendarPreviewAnchor === anchor) {
    calendarPreviewPinned ||= pin;
    return;
  }
  openChangeDetails?.();
  const preview = get("calendar-preview");
  calendarPreviewAnchor?.setAttribute("aria-expanded", "false");
  calendarPreviewAnchor = anchor;
  calendarPreviewDate = date;
  calendarPreviewPinned = pin;
  anchor.setAttribute("aria-expanded", "true");
  get("calendar-preview-date").replaceChildren(fullDate(date));
  get("calendar-preview-count").textContent = entries.length + "件";
  const holidayLabel = get("calendar-preview-holiday");
  holidayLabel.textContent = holiday;
  holidayLabel.hidden = !holiday;
  get("calendar-preview-events").replaceChildren(...entries.map(event => {
    const item = node("li");
    item.append(node("strong", "", event.title));
    if (statusLabels[event.status]) item.append(node("span", "event-cancelled", statusLabels[event.status]));
    if (event.time) item.append(node("small", "", event.time));
    item.append(node("small", "", eventPlace(event)));
    return item;
  }));
  get("calendar-preview-empty").hidden = entries.length > 0;
  get("calendar-preview-filter").hidden = !entries.length;
  if (!preview.matches(":popover-open")) preview.showPopover();
  moveCalendarPreview();
}

function scheduleCalendarPreviewClose(event) {
  if (event.pointerType !== "mouse") return;
  clearTimeout(calendarPreviewTimer);
  calendarPreviewTimer = setTimeout(() => {
    if (!calendarPreviewPinned) closeCalendarPreview();
  }, 180);
}

function calendarWeekdayClass(index) {
  return index % 7 === 5 ? " saturday" : index % 7 === 6 ? " sunday" : "";
}

function calendarDayCell(date, entries, index, selectedDay) {
  const holiday = calendarHoliday(date);
  const day = button("", "day" + calendarWeekdayClass(index));
  const isToday = date === today;
  const count = entries.length;
  day.disabled = date < today || (!isToday && !count && !holiday);
  day.dataset.date = date;
  day.setAttribute("aria-label", [shortDay(date) + "（" + weekdays[index % 7] + "）", isToday ? "今日" : "", count + "件", holiday].filter(Boolean).join("、"));
  day.classList.toggle("day-tomorrow", date === tomorrow);
  day.classList.toggle("day-holiday", Boolean(holiday));
  day.classList.toggle("day-selected", date === selectedDay);

  const dateLabel = node("span", "day-date");
  dateLabel.append(node("span", "day-number", String(Number(date.slice(8)))));
  if (isToday) {
    day.setAttribute("aria-current", "date");
    dateLabel.append(node("span", "day-today-label", "今日"));
  }
  day.append(dateLabel);
  if (holiday) day.append(node("span", "calendar-holiday", holiday));
  if (count > 0) {
    const label = node("span", "day-count", String(count));
    label.append(node("span", "day-count-unit", "件"));
    day.append(label);
  }
  if (!day.disabled) {
    day.setAttribute("popovertarget", "calendar-preview");
    day.setAttribute("aria-controls", "calendar-preview");
    day.setAttribute("aria-expanded", "false");
    day.setAttribute("aria-haspopup", "dialog");
    day.addEventListener("pointerenter", event => {
      if (event.pointerType === "mouse" && !calendarPreviewPinned) {
        openCalendarPreview(day, date, entries, holiday);
      }
    });
    day.addEventListener("pointerleave", scheduleCalendarPreviewClose);
    day.addEventListener("click", event => {
      event.preventDefault();
      if (calendarPreviewAnchor === day && calendarPreviewPinned) closeCalendarPreview();
      else {
        openCalendarPreview(day, date, entries, holiday, true);
        if (event.detail === 0 && entries.length) get("calendar-preview-filter").focus();
      }
    });
  }
  return day;
}

function renderCalendar(results, bounds, selectedDay) {
  closeCalendarPreview();
  const scroll = get("calendar-scroll");
  const previousTop = scroll.scrollTop;
  const days = document.createDocumentFragment();
  calendarMonthStarts.clear();
  const monthMarkers = [];
  let lastMonthStartRow = 0;
  for (let month = initialMonth; month <= lastCalendarMonth; month = shiftMonth(month, 1)) {
    const dates = calendarDays(month, results, bounds);
    const firstIndex = dates.findIndex(({ inMonth }) => inMonth);
    for (const [index, { date, inMonth, events: entries }] of dates.entries()) {
      if (!inMonth) {
        const leading = month === initialMonth && date < month + "-01";
        const trailing = month === lastCalendarMonth && date > month + "-01";
        if (leading || trailing) {
          const outside = node("span", "day day-outside");
          outside.setAttribute("aria-hidden", "true");
          days.append(outside);
        }
        continue;
      }
      const cell = calendarDayCell(date, entries, index, selectedDay);
      if (month !== initialMonth && index < firstIndex + 7) {
        cell.classList.add("day-month-edge-top");
        if (index === firstIndex && firstIndex > 0) cell.classList.add("day-month-edge-left");
      }
      if (index === firstIndex) {
        lastMonthStartRow = Math.floor(days.childElementCount / 7);
        if (month === initialMonth) {
          calendarMonthStarts.set(month, cell);
        } else {
          const marker = node("div", "calendar-month-marker");
          marker.setAttribute("aria-hidden", "true");
          const label = node("span", "", Number(month.slice(5)) + "月");
          label.style.gridColumn = String(firstIndex + 1);
          marker.append(label);
          monthMarkers.push({ marker, row: lastMonthStartRow });
          calendarMonthStarts.set(month, marker);
        }
      }
      days.append(cell);
    }
  }
  const cells = [...days.children];
  for (const { marker, row } of monthMarkers) days.insertBefore(marker, cells[row * 7]);
  get("calendar").replaceChildren(days);
  const sheet = get("calendar-sheet");
  sheet.style.setProperty("--last-month-start-row", lastMonthStartRow);
  sheet.style.setProperty("--earlier-month-markers", Math.max(0, monthMarkers.length - 1));
  scroll.scrollTop = previousTop;
  syncCalendarMonthSelect();
}

function update({ fit = true } = {}) {
  const filters = readFilters();
  const { areas, tags, start, end, bounds, query } = filters;
  const searchable = query ? events.filter(event => matchText(event.searchText, query)) : events;
  const results = filterEvents(searchable, bounds, areas, tags);
  currentResults = results;
  const areaCounts = countFacets(filterEvents(searchable, bounds, undefined, tags), areaKeys, facets.area);
  countFacets(filterEvents(searchable, bounds, areas), event => event.activities, facets.activity);
  for (const { pref, count } of areaGroups) count.textContent = (areaCounts.get(pref) || 0) + "件";
  const error = get("filter-error");
  if (!bounds) {
    error.textContent = start && end && start > end
      ? "終了日は開始日以降を選んでください。" : "有効な日付を入力してください。";
  }
  error.hidden = !!bounds;
  const filtered = showFilters(filters);
  const count = resultCount(results.length);
  get("result-count").textContent = count + "を表示";
  get("preview-count").textContent = count;
  get("filter-done").disabled = !bounds;
  get("empty-message").textContent = bounds ? "条件に合うイベントがありません。" : "開催日の条件を確認してください。";
  get("empty-reset").hidden = !filtered;
  const mapped = results.filter(hasMapPosition);
  const unlocated = results.length - mapped.length;
  get("map-unlocated").textContent = "会場位置を確認中 " + unlocated + "件 · 一覧へ";
  get("map-unlocated").hidden = !unlocated;
  if (!results.some(({ id }) => id === state.selectedId)) state.selectedId = "";
  renderList(results);
  if (!get("result-table-panel").hidden) renderResultTable();
  renderMap(mapped, fit, filtered);
  const selectedDay = bounds && bounds.start === bounds.end ? bounds.start : "";
  const calendarBounds = state.dateMode === "day" ? dateBounds("upcoming", {}, today) : bounds;
  const calendarResults = state.dateMode === "day" ? filterEvents(searchable, calendarBounds, areas, tags) : results;
  renderCalendar(calendarResults, calendarBounds, selectedDay);
}

function setView(view) {
  closeCalendarPreview();
  setResultTable(false, false);
  const mapWasHidden = get("map-panel").hidden;
  const calendarWasHidden = get("calendar-panel").hidden;
  get("map-panel").hidden = view !== "map";
  get("calendar-panel").hidden = view !== "calendar";
  get("mode-map").setAttribute("aria-pressed", String(view === "map"));
  get("mode-calendar").setAttribute("aria-pressed", String(view === "calendar"));
  if (view === "calendar" && calendarWasHidden) scrollToCalendarMonth(state.calendarMonth);
  if (view === "map" && map) {
    map.invalidateSize({ pan: false });
    if (mapWasHidden) {
      if (get("active-filters").hidden) showOpeningMap();
      else fitMap(mappedEvents);
      drawMarkers();
    }
  }
}

function moveMonth(offset) {
  selectCalendarMonth(shiftMonth(state.calendarMonth, offset));
}

function clampCalendarMonth(month) {
  if (month < initialMonth) return initialMonth;
  return month > lastCalendarMonth ? lastCalendarMonth : month;
}

function calendarMonthOffset(start) {
  return start.offsetTop - get("calendar").offsetTop;
}

function scrollToCalendarMonth(month) {
  if (get("calendar-panel").hidden) return;
  const start = calendarMonthStarts.get(month);
  if (start) get("calendar-scroll").scrollTop = calendarMonthOffset(start);
}

function selectCalendarMonth(month) {
  closeCalendarPreview();
  state.calendarMonth = clampCalendarMonth(month);
  syncCalendarMonthSelect();
  scrollToCalendarMonth(state.calendarMonth);
}

function syncCalendarMonthSelect() {
  const month = state.calendarMonth;
  const [year, number] = month.split("-");
  get("calendar-title-year").textContent = year + "年";
  get("calendar-title-month").textContent = Number(number) + "月";
  for (const day of get("calendar").children) {
    if (day.dataset.date) day.classList.toggle("day-other-month", !day.dataset.date.startsWith(month));
  }
  const coverage = get("calendar-holiday-availability");
  coverage.hidden = month >= holidayCoverage.first && month <= holidayCoverage.last;
  coverage.textContent = year + "年の祝日・休日は未収録です。";
  get("calendar-year-select").value = year;
  const picker = get("calendar-month-select");
  for (const item of picker.options) {
    const value = year + "-" + item.value;
    item.disabled = value < initialMonth || value > lastCalendarMonth;
  }
  picker.value = number;
  picker.disabled = [...picker.options].every(item => item.disabled || item.selected);
  get("prev-month").disabled = month === initialMonth;
  get("next-month").disabled = month === lastCalendarMonth;
}

function trackCalendarScroll() {
  calendarScrolledAt = performance.now();
  if (calendarPreviewPinned) moveCalendarPreview();
  else closeCalendarPreview();
  const top = get("calendar-scroll").scrollTop;
  let current = initialMonth;
  for (const [month, start] of calendarMonthStarts) {
    if (calendarMonthOffset(start) > top + 1) break;
    current = month;
  }
  if (current !== state.calendarMonth) {
    state.calendarMonth = current;
    syncCalendarMonthSelect();
  }
}

function installCalendarControls() {
  get("calendar-scroll").addEventListener("scroll", trackCalendarScroll, { passive: true });
  get("calendar-weekday-labels").append(...weekdays.map((label, index) => node("span", "weekday" + calendarWeekdayClass(index), label)));
  lastCalendarMonth = holidayCoverage.last > initialMonth ? holidayCoverage.last : initialMonth;
  for (const event of events) {
    const last = event.sessions.at(-1).end.slice(0, 7);
    if (last > lastCalendarMonth) lastCalendarMonth = last;
  }
  const yearPicker = get("calendar-year-select");
  const monthPicker = get("calendar-month-select");
  for (let year = Number(initialMonth.slice(0, 4)); year <= Number(lastCalendarMonth.slice(0, 4)); year++) {
    yearPicker.add(new Option(year + "年", String(year)));
  }
  yearPicker.disabled = yearPicker.length === 1;
  for (let number = 1; number <= 12; number++) {
    monthPicker.add(new Option(number + "月", String(number).padStart(2, "0")));
  }
  const jump = () => selectCalendarMonth(yearPicker.value + "-" + monthPicker.value);
  yearPicker.addEventListener("change", jump);
  monthPicker.addEventListener("change", jump);

  const focusDay = date => {
    const day = get("calendar").querySelector('[data-date="' + date + '"]');
    if (!day) return;
    day.focus({ preventScroll: true });
    const scroll = get("calendar-scroll");
    const view = scroll.getBoundingClientRect();
    const cell = day.getBoundingClientRect();
    if (cell.bottom > view.bottom) scroll.scrollTop += cell.bottom - view.bottom;
    else {
      const visibleTop = get("calendar-weekdays").getBoundingClientRect().bottom;
      if (cell.top < visibleTop) scroll.scrollTop -= visibleTop - cell.top;
    }
  };
  get("calendar-today").addEventListener("click", () => {
    selectCalendarMonth(initialMonth);
    focusDay(today);
  });
  const preview = get("calendar-preview");
  preview.addEventListener("pointerenter", () => clearTimeout(calendarPreviewTimer));
  preview.addEventListener("pointerleave", scheduleCalendarPreviewClose);
  preview.addEventListener("beforetoggle", event => {
    if (event.newState !== "closed") return;
    clearTimeout(calendarPreviewTimer);
    calendarPreviewAnchor?.setAttribute("aria-expanded", "false");
    calendarPreviewAnchor = calendarPreviewDate = undefined;
    calendarPreviewPinned = false;
  });
  get("calendar-preview-filter").addEventListener("click", () => {
    const date = calendarPreviewDate;
    setDates("day", { start: date, end: date });
    update();
    focusDay(date);
  });
  window.addEventListener("resize", moveCalendarPreview);
  window.addEventListener("scroll", moveCalendarPreview, true);
}

function showFilterSection(id) {
  for (const tab of get("filter-tabs").children) {
    const selected = tab.dataset.filterSection === id;
    tab.setAttribute("aria-pressed", String(selected));
    get(tab.dataset.filterSection).hidden = !selected;
  }
  get("filter-dialog").querySelector(".filter-dialog-body").scrollTop = 0;
}

function changeDate({ start, end, bounds } = readDates()) {
  if (bounds) {
    const month = (start || end || today).slice(0, 7);
    selectCalendarMonth(month);
  }
  update();
}

function resetFilters() {
  for (const options of Object.values(facets)) {
    for (const { input } of options.values()) input.checked = false;
  }
  setDates();
  get("event-query").value = "";
  get("area-query").value = "";
  selectCalendarMonth(initialMonth);
  state.selectedId = "";
  findArea();
  update();
  if (!get("filter-dialog").open) get("event-query").focus({ preventScroll: true });
}

function jumpToUnlocated() {
  const target = get("results").querySelector(".venue-unlocated")?.closest(".event").querySelector("h3") || get("results-title");
  target.tabIndex = -1;
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: "start" });
}

function installControls() {
  installCalendarControls();
  get("mode-map").addEventListener("click", () => setView("map"));
  get("mode-calendar").addEventListener("click", () => setView("calendar"));
  get("prev-month").addEventListener("click", () => moveMonth(-1));
  get("next-month").addEventListener("click", () => moveMonth(1));
  get("fit-map").addEventListener("click", () => fitMap(mappedEvents));
  get("japan-map").addEventListener("click", showJapan);
  get("event-query").addEventListener("input", event => { if (!event.isComposing) update(); });
  get("event-query").addEventListener("compositionend", () => update());
  get("area-query").addEventListener("input", findArea);
  get("about-open").addEventListener("click", () => get("about-dialog").showModal());
  const dialog = get("filter-dialog");
  for (const control of document.querySelectorAll("[data-filter-section]")) {
    control.addEventListener("click", () => {
      const id = control.dataset.filterSection;
      showFilterSection(id);
      if (!dialog.open) {
        dialog.showModal();
        get("filter-tabs").querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
      }
    });
  }
  get("filter-close").addEventListener("click", () => dialog.close());
  get("filter-done").addEventListener("click", () => dialog.close());
  get("show-result-table").addEventListener("click", () => setResultTable(get("result-table-panel").hidden));
  get("close-result-table").addEventListener("click", () => setResultTable(false));
  get("result-table-panel").addEventListener("keydown", event => {
    if (event.key === "Escape" && !openChangeDetails) setResultTable(false);
  });
  get("map-unlocated").addEventListener("click", jumpToUnlocated);
  for (const id of ["reset", "empty-reset", "dialog-reset"]) get(id).addEventListener("click", resetFilters);
  for (const id of ["date-start", "date-end"]) {
    get(id).addEventListener("change", () => {
      const dates = readDates();
      const { start, end, bounds } = dates;
      state.dateMode = start || end || !bounds ? "range" : "upcoming";
      changeDate(dates);
    });
  }
  for (const preset of get("date-presets").children) {
    preset.addEventListener("click", () => {
      const mode = preset.dataset.dateMode;
      setDates(mode, mode === "upcoming" ? undefined : dateBounds(mode, {}, today));
      changeDate();
    });
  }
  get("area-options").addEventListener("change", ({ target }) => {
    const [pref, city] = target.value.split("/");
    if (target.checked && city) {
      facets.area.get(pref).input.checked = false;
    } else if (target.checked) {
      for (const [key, { input }] of facets.area) if (key.startsWith(pref + "/")) input.checked = false;
    }
    update();
  });
  get("type-options").addEventListener("change", () => update());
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
      searchText: [event.title, event.prefecture + event.municipality, event.venue, event.details,
        ...event.activities.map(tag => activities[tag])].join(" "),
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
  } else {
    get("coverage").textContent = "掲載地域 " + coverage + " ｜ 主催者発表の確認日 " + data.checkedOn;
  }
  setDates();
  populateFilters();
  installControls();
  get("tool").hidden = false;
  get("load-status").hidden = true;
  initMap();
  update({ fit: false });
}

start();
