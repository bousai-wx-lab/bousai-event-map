export const activities = Object.freeze({
  earthquake: "地震体験",
  gear: "防災グッズ体験",
  food: "非常食・炊き出しの試食",
  vehicleRide: "消防車・はしご車の搭乗",
  vehicleShow: "車両展示",
  firefighting: "消火体験",
  firstAid: "救命・応急手当",
  drill: "防災訓練",
  workshop: "講座・ワークショップ",
});

const dateParts = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit",
});
const firstSupportedDay = "1900-01-01";
const lastSupportedDay = "2199-12-31";

export function japanToday(now = new Date()) {
  const parts = Object.fromEntries(dateParts.formatToParts(now).map(({ type, value }) => [type, value]));
  return [parts.year, parts.month, parts.day].join("-");
}

function utcDate(year, month, day) {
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  return date;
}

function isoDay(date) {
  return date.toISOString().slice(0, 10);
}

export function validDay(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  if (value < firstSupportedDay || value > lastSupportedDay) return false;
  const [year, month, day] = value.split("-").map(Number);
  return isoDay(utcDate(year, month, day)) === value;
}

export function shiftMonth(month, offset) {
  const [year, number] = month.split("-").map(Number);
  return isoDay(utcDate(year, number + offset, 1)).slice(0, 7);
}

export function monthBounds(month) {
  const first = month + "-01";
  if (!validDay(first)) return null;
  const [year, number] = month.split("-").map(Number);
  return { start: first, end: isoDay(utcDate(year, number + 1, 0)) };
}

export function dateBounds(mode, values, today) {
  if (mode === "upcoming") return { start: today, end: lastSupportedDay };
  if (mode === "today") return { start: today, end: today };
  if (mode === "thisMonth") return { start: today, end: monthBounds(today.slice(0, 7)).end };
  if (mode === "weekend") {
    const [year, month, day] = today.split("-").map(Number);
    const date = utcDate(year, month, day);
    const weekday = date.getUTCDay();
    const saturday = weekday === 0 ? date : utcDate(year, month, day + 6 - weekday);
    const sunday = weekday === 0 ? date : utcDate(year, month, day + 7 - weekday);
    return { start: isoDay(saturday), end: isoDay(sunday) };
  }
  if (mode === "day") return validDay(values.day) ? { start: values.day, end: values.day } : null;
  if (mode === "month") return monthBounds(values.month);
  if (mode === "range") {
    const start = values.start === "" ? firstSupportedDay : values.start;
    const end = values.end === "" ? lastSupportedDay : values.end;
    if (validDay(start) && validDay(end) && start <= end) return { start, end };
  }
  return null;
}

export function matchText(value, query) {
  const normalize = (text) => text.normalize("NFKC").toLocaleLowerCase("ja");
  const text = normalize(value);
  return normalize(query).trim().split(/\s+/).every(term => text.includes(term));
}

export function areaKeys(event) {
  const { prefecture, municipality } = event;
  if (municipality === "市区町村は公式案内") return [prefecture];
  const city = municipality.match(/^(.+市).+区$/)?.[1] || municipality;
  return [prefecture, prefecture + "/" + city];
}

function matchesDates(event, bounds) {
  return event.sessions.some(({ start, end }) => start <= bounds.end && end >= bounds.start);
}

export function filterEvents(events, bounds, areas = new Set(), tags = new Set()) {
  if (!bounds) return [];
  return events.filter((event) =>
    matchesDates(event, bounds) &&
    (!areas.size || areaKeys(event).some((item) => areas.has(item))) &&
    (!tags.size || event.activities.some((item) => tags.has(item)))
  );
}

export function calendarDays(month, events, selection = monthBounds(month)) {
  const bounds = monthBounds(month);
  if (!bounds) return [];
  const [year, number] = month.split("-").map(Number);
  const first = utcDate(year, number, 1);
  const weekday = (first.getUTCDay() + 6) % 7;
  const days = Number(bounds.end.slice(-2));
  return Array.from({ length: Math.ceil((days + weekday) / 7) * 7 }, (_, index) => {
    const day = index + 1 - weekday;
    const date = isoDay(utcDate(year, number, day));
    const inMonth = date.startsWith(month);
    const visible = inMonth && selection && date >= selection.start && date <= selection.end;
    const dayEvents = visible ? events.filter((event) => matchesDates(event, { start: date, end: date })) : [];
    return { date, inMonth, count: dayEvents.length, events: dayEvents };
  });
}

function validOfficialUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password &&
      !url.port && !url.search && !url.hash;
  } catch {
    return false;
  }
}

function validSession(session) {
  return session && validDay(session.start) && validDay(session.end) && session.start <= session.end;
}

function validChanges(changes, checkedOn) {
  return Array.isArray(changes) && changes.length >= 1 && changes.length <= 5 &&
    changes.every((change, index) => change && validDay(change.on) && change.on <= checkedOn &&
      (index === 0 || change.on <= changes[index - 1].on) &&
      ["announced", "changed", "confirmed", "updated"].includes(change.dateBasis) &&
      typeof change.summary === "string" && change.summary.trim() && change.summary.length <= 240 &&
      typeof change.source === "string" && validOfficialUrl(change.source));
}

export function hasMapPosition(event) {
  return Number.isFinite(event.lat) && Number.isFinite(event.lng) &&
    event.lat >= 20 && event.lat <= 46 && event.lng >= 122 && event.lng <= 154;
}

export function validateEventData(data) {
  if (![1, 2].includes(data?.version) || !validDay(data.checkedOn) || !Array.isArray(data.events)) {
    throw new Error("Invalid event data");
  }
  if (data.version === 2 && (!Number.isFinite(Date.parse(data.generatedAt)) || !data.sources)) {
    throw new Error("Invalid event data");
  }
  const ids = new Set();
  for (const event of data.events) {
    if (!event || typeof event.id !== "string" || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(event.id) || ids.has(event.id) ||
        !["title", "venue", "prefecture", "municipality", "time", "details"].every(
          (key) => typeof event[key] === "string" && event[key].trim() && event[key].length <= 200
        ) ||
        !Array.isArray(event.sessions) || !event.sessions.length || !event.sessions.every(validSession) ||
        !Array.isArray(event.activities) ||
        !event.activities.every((key) => Object.hasOwn(activities, key)) ||
        !validOfficialUrl(event.official) || !["scheduled", "changed", "cancelled", "postponed"].includes(event.status) ||
        (event.changes !== undefined && (event.status === "scheduled" || !validChanges(event.changes, data.checkedOn))) ||
        (!hasMapPosition(event) && (event.lat !== null || event.lng !== null)) ||
        (data.version === 2 && (!validDay(event.verifiedOn) || event.verifiedOn > data.checkedOn))) {
      throw new Error("Invalid event record");
    }
    ids.add(event.id);
  }
  return data.events.slice().sort((a, b) => a.sessions[0].start.localeCompare(b.sessions[0].start) || a.id.localeCompare(b.id));
}
