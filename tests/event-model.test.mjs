import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  calendarDays, dateBounds, filterEvents, japanToday, monthBounds, shiftMonth, validateEventData, validDay,
} from "../event-model.mjs";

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
  assert.equal(calendarDays("2026-12", session)[0].date, "2026-11-30");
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
