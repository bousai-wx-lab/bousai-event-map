import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  areaKeys, calendarDays, dateBounds, filterEvents, japanToday, matchText, monthBounds, shiftMonth, validateEventData, validDay,
} from "../event-model.mjs";

import { calendarNotes } from "../calendar-notes.mjs";

const source = JSON.parse(readFileSync(new URL("../data/events.json", import.meta.url), "utf8"));
const events = validateEventData(source);

test("Japan dates, leap days, and transitions between years", () => {
  assert.equal(japanToday(new Date("2026-12-31T15:00:00Z")), "2027-01-01");
  assert.deepEqual(monthBounds("2028-02"), { start: "2028-02-01", end: "2028-02-29" });
  assert.equal(validDay("2027-02-29"), false);
  assert.equal(validDay("2026-04-31"), false);
  assert.equal(shiftMonth("2026-12", 1), "2027-01");
});

test("inclusive dates, multi-region OR and any selected activity", () => {
  const bounds = dateBounds("range", { start: "2026-12-05", end: "2026-12-12" });
  const areas = new Set(["千葉県/木更津市", "東京都", "福岡県/宗像市"]);
  const tags = new Set(["food", "drill"]);
  assert.deepEqual(filterEvents(events, bounds, areas, tags).map(({ id }) => id), [
    "kisarazu-festa-20261205", "bunkyo-festa-20261206", "munakata-festa-20261212",
  ]);
  assert.deepEqual(filterEvents(events, dateBounds("range", { start: "2026-12-12", end: "2026-12-05" })), []);
  assert.equal(filterEvents(events, dateBounds("day", { day: "2026-12-12" })).length, 2);
  assert.equal(filterEvents(events, dateBounds("upcoming", {}, "2027-01-01")).length, 2);
});

test("date shortcuts include the expected dates", () => {
  const saturday = { start: "2027-01-02", end: "2027-01-03" };
  assert.deepEqual(dateBounds("weekend", {}, "2026-12-31"), saturday);
  assert.deepEqual(dateBounds("weekend", {}, "2027-01-02"), saturday);
  assert.deepEqual(dateBounds("weekend", {}, "2027-01-03"), { start: "2027-01-03", end: "2027-01-03" });
  assert.deepEqual(dateBounds("thisMonth", {}, "2026-12-04"), { start: "2026-12-04", end: "2026-12-31" });
  assert.equal(matchText("横浜市 防災 ABC", "横浜 ＡＢＣ"), true);
});

test("custom date ranges can be open-ended or exactly one day", () => {
  const day = "2026-12-12";
  assert.deepEqual(dateBounds("range", { start: day, end: "" }), { start: day, end: "2199-12-31" });
  assert.deepEqual(dateBounds("range", { start: "", end: day }), { start: "1900-01-01", end: day });
  assert.deepEqual(dateBounds("range", { start: day, end: day }), { start: day, end: day });
  assert.equal(dateBounds("range", { start: day, end: "2026-12-11" }), null);
  assert.equal(dateBounds("range", { start: "2026-02-30", end: "" }), null);
});

test("area selection rolls city wards up to their city and keeps Tokyo wards selectable", () => {
  const session = [{ start: "2026-12-05", end: "2026-12-05" }];
  const municipalEvents = [
    { prefecture: "千葉県", municipality: "千葉市中央区", sessions: session },
    { prefecture: "千葉県", municipality: "千葉市若葉区", sessions: session },
    { prefecture: "千葉県", municipality: "船橋市", sessions: session },
    { prefecture: "東京都", municipality: "中央区", sessions: session },
  ];
  assert.deepEqual(areaKeys(municipalEvents[0]), ["千葉県", "千葉県/千葉市"]);
  assert.deepEqual(areaKeys(municipalEvents[3]), ["東京都", "東京都/中央区"]);
  assert.deepEqual(areaKeys({ prefecture: "千葉県", municipality: "市区町村は公式案内" }), ["千葉県"]);
  const bounds = dateBounds("day", { day: "2026-12-05" });
  assert.deepEqual(filterEvents(municipalEvents, bounds, new Set(["千葉県/千葉市"])), municipalEvents.slice(0, 2));
  assert.deepEqual(filterEvents(municipalEvents, bounds, new Set(["千葉県/千葉市", "千葉県/船橋市"])), municipalEvents.slice(0, 3));
});

test("calendar clips to the selected window and respects gaps in nonconsecutive dates", () => {
  const session = [{
    sessions: [
      { start: "2026-12-05", end: "2026-12-06" },
      { start: "2026-12-08", end: "2026-12-08" },
    ],
  }];
  const bounds = dateBounds("range", { start: "2026-12-06", end: "2026-12-09" });
  const shown = calendarDays("2026-12", session, bounds).filter(({ count }) => count);
  assert.deepEqual(shown.map(({ date }) => date), ["2026-12-06", "2026-12-08"]);
  assert.deepEqual(shown.map(({ events }) => events), [session, session]);
  assert.equal(calendarDays("2026-12", session)[0].date, "2026-11-30");
});

test("calendar notes distinguish official holidays from recurring observances", () => {
  assert.deepEqual(calendarNotes("2027-03-22"), { holiday: "振替休日", observance: "" });
  assert.deepEqual(calendarNotes("2026-09-22"), { holiday: "国民の休日", observance: "" });
  assert.deepEqual(calendarNotes("2027-01-17"), { holiday: "", observance: "防災とボランティアの日" });
  assert.deepEqual(calendarNotes("2027-01-02"), { holiday: "", observance: "" });
});

test("invalid links, date windows, coordinates, and duplicate IDs cannot load", () => {
  const event = source.events[0];
  for (const change of [
    { official: "http:" + "//example.com/" },
    { official: "https:" + "//sample:sample" + "@" + "example.com/" },
    { lat: null },
    { activities: ["__proto__"] },
    { sessions: [{ start: "2026-12-06", end: "2026-12-05" }] },
  ]) {
    assert.throws(() => validateEventData({ ...source, events: [{ ...event, ...change }] }));
  }
  assert.throws(() => validateEventData({ ...source, events: [event, event] }));
});

test("changes are optional, dated, and linked to a safe source", () => {
  const event = source.events.find(({ status }) => status === "changed");
  const feed = { ...source, events: [event] };
  const change = { on: "2026-12-01", dateBasis: "updated", summary: "応急給水体験を展示に変更。", source: event.official };
  assert.deepEqual(validateEventData(feed), [event]);
  assert.deepEqual(validateEventData({ ...feed, events: [{ ...event, changes: [change] }] })[0].changes, [change]);
  for (const bad of [{ ...change, on: "2026-12-05" }, { ...change, source: "javascript:void(0)" }]) {
    assert.throws(() => validateEventData({ ...feed, events: [{ ...event, changes: [bad] }] }));
  }
});
