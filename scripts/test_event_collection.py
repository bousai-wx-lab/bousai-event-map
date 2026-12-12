"""Regressions for organizer verification and the dynamic publication boundary."""

from datetime import date, datetime
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from collect_events import (
    active_sessions, activities_for, apply_reviewed_changes, apply_reviewed_venues, comparable_venue, deduplicate, event_delta, event_status,
    collect, confirm, found_sessions, geocoded_venue, official_content, organizer_lead, venue_from, time_from, visitor_programs, RestrictedEvent,
)
from ehime_schedule import read_rows
from event_changes import change_entry, pdf_program_rows, program_changes
from event_feed import JAPAN, NOTE, safe_url, validate_feed
from event_sources import Discovery, PageParser, dates, government


TODAY = date(2026, 12, 4)
END = date(2027, 4, 3)


class EventCollectionTests(unittest.TestCase):
    def test_ongoing_display_keeps_its_official_opening_day(self):
        blocks = [("dt", "開催期間"), ("dd", "2026年11月25日(水曜日)から2026年12月16日(水曜日)まで")]
        sessions = ((date(2026, 11, 25), date(2026, 12, 16)),)
        self.assertEqual(found_sessions(blocks, TODAY, TODAY, END), sessions)
        self.assertEqual(dates("11月25日(水曜)から28日", TODAY),
                         [(date(2026, 11, 25), date(2026, 11, 28))])

    def test_period_heading_and_admission_roles(self):
        blocks = [("h2", "期間"), ("li", "2027年1月9日(土曜日)10時00分から2027年1月9日(土曜日)12時15分"),
                  ("p", "※9時00分開場"), ("h2", "申込方法"), ("h3", "期間"), ("p", "2026年12月8日")]
        self.assertEqual(found_sessions(blocks, TODAY, TODAY, END), ((date(2027, 1, 9), date(2027, 1, 9)),))
        self.assertEqual(time_from(blocks), "10:00〜12:15（09:00開場）")
        self.assertEqual(time_from([("h3", "日時"), ("p", "午後1時30分開演(午後1時から入場いただけます)")]),
                         "13:00入場・13:30開演")

    def test_an_attraction_does_not_replace_the_event_opening_time(self):
        fields = [("h2", "開催日時"), ("p", "令和9年1月6日(水曜日)10時から13時まで"),
                  ("p", "(ふれあいコーナーは11時40分から13時まで)")]
        self.assertEqual(time_from(fields), "10:00〜13:00")

    def test_public_itinerary_excludes_restricted_and_historical_venues(self):
        blocks = [("h2", "開催日時・場所"), ("p", "〇屋内式典:9時00分~ 市民会館"),
                  ("p", "※市民の方々は屋内式典会場に入場できません。"),
                  ("p", "〇部隊行進:10時20分~ 保健センター東側道路"),
                  ("p", "〇キッズコーナー:8時30分~10時00分 保健センター"),
                  ("h3", "前回の様子"), ("p", "〇放水訓練:10時00分~ 市民公園")]
        self.assertEqual(visitor_programs(blocks), [
            ("08:30", "キッズコーナー", "08:30〜10:00", "保健センター"),
            ("10:20", "部隊行進", "10:20", "保健センター東側道路")])
        with self.assertRaises(RestrictedEvent):
            visitor_programs(blocks[:3])

    def test_merged_pdf_dates_and_separate_rainy_day_venues(self):
        title = "令和9年出初式日程表 上段:晴天 下段:雨天 愛媛県消防協会"
        table = [["", "日付", "曜日", "市・町", "時間", "場所"],
                 ["1", "3月7日", "日", "新居浜市", "9:00", "山根市民グラウンド"],
                 [None, None, None, None, "10:30", "新居浜市民文化センター"],
                 ["2", None, None, "大洲市", "9:30", "五郎大橋上流河川敷グラウンド"],
                 [None, None, None, None, "10:30", "大洲市民会館"]]
        with patch("ehime_schedule.TOWNS", {"新居浜市", "大洲市"}):
            rows = read_rows(title, table)
            self.assertEqual([r[0] for r in rows], ["2027-03-07", "2027-03-07"])
            self.assertEqual(rows[1][-1], "雨天時 10:30 大洲市民会館")
            with self.assertRaises(ValueError):
                read_rows(title, table[:-1])
            table[1][1] = "3月14日"
            self.assertEqual(read_rows(title, table)[1][0], "2027-03-14")
            table[1][2] = "土"
            with self.assertRaises(ValueError):
                read_rows(title, table)

    def test_geocodes_address_below_venue_in_the_same_official_section(self):
        match = {"properties": {"title": "山形県庄内町余目仲谷地２８０番地"},
                 "geometry": {"coordinates": [139.897797, 38.840111]}}
        examples = (
            '<h3>会場</h3><p>響ホール<br>庄内町余目字仲谷地280</p>',
            '<h3>会場</h3><p>響ホール</p><p>所在地：山形県東田川郡庄内町余目字仲谷地280</p>',
            '<p>会場：響ホール</p><p>住所：庄内町余目字仲谷地280</p>',
            '<p>会場：響ホール（庄内町余目字仲谷地280）</p>',
        )
        for example in examples:
            with self.subTest(example=example):
                doc = PageParser()
                doc.feed('<main>' + example + '</main>')
                with patch("collect_events.fetch", return_value=(json.dumps([match]), "", None)) as fetch:
                    self.assertEqual(geocoded_venue(list(doc.root.text_blocks()), "響ホール", "山形県", "庄内町"),
                                     (38.84011, 139.8978))
                self.assertEqual(parse_qs(urlsplit(fetch.call_args.args[0]).query)["q"],
                                 ["山形県庄内町余目字仲谷地280"])

    def test_nearby_address_requires_a_venue_section_and_an_unambiguous_exact_match(self):
        unrelated = [("h3", "会場"), ("p", "響ホール"), ("h3", "駐車場"), ("p", "庄内町余目字仲谷地280")]
        with patch("collect_events.fetch") as fetch:
            self.assertEqual(geocoded_venue(unrelated, "響ホール", "山形県", "庄内町"), (None, None))
            fetch.assert_not_called()

        match = {"properties": {"title": "山形県庄内町余目仲谷地280番地"},
                 "geometry": {"coordinates": [139.897797, 38.840111]}}
        different = {"properties": {"title": "山形県庄内町余目仲谷地281番地"},
                     "geometry": {"coordinates": [139.898, 38.841]}}
        duplicate = {**match, "geometry": {"coordinates": [139.899, 38.842]}}
        blocks = [("h3", "会場"), ("p", "響ホール 庄内町余目字仲谷地280")]
        for candidates in ([different], [match, duplicate]):
            with patch("collect_events.fetch", return_value=(json.dumps(candidates), "", None)):
                self.assertEqual(geocoded_venue(blocks, "響ホール", "山形県", "庄内町"), (None, None))

    def test_nearby_address_matches_equivalent_chome_and_house_number_not_an_incomplete_result(self):
        blocks = [("h3", "会場"), ("p", "市民会館"), ("p", "川崎市中原区上小田中6丁目22-5")]
        complete = {"properties": {"title": "神奈川県川崎市中原区上小田中六丁目２２番５号"},
                    "geometry": {"coordinates": [139.642227, 35.581436]}}
        incomplete = {"properties": {"title": "神奈川県川崎市中原区上小田中六丁目２２番"},
                      "geometry": {"coordinates": [139.6422, 35.5814]}}
        with patch("collect_events.fetch", return_value=(json.dumps([incomplete, complete]), "", None)):
            self.assertEqual(geocoded_venue(blocks, "市民会館", "神奈川県", "川崎市中原区"), (35.58144, 139.64223))

    def test_daily_collection_publishes_verified_before_after_with_the_announced_date(self):
        url = "https://www.city.fukuoka.lg.jp/example.html"
        event = {
            "id": "example", "title": "市民防災訓練", "official": url, "verifiedOn": "2026-12-03",
            "prefecture": "福岡県", "municipality": "福岡市", "venue": "中央公園", "status": "scheduled",
            "sessions": [{"start": "2026-12-06", "end": "2026-12-06"}], "time": "10:00〜12:00",
            "lat": 33.591, "lng": 130.414, "details": NOTE, "activities": [],
        }
        doc = PageParser()
        doc.feed("""
          <main><h1>市民防災訓練</h1><p>日程・会場変更のお知らせ</p>
          <p>変更発表日：2026年12月3日</p><p>更新日：2026年12月4日</p>
          <p>変更前の開催日時：2026年12月6日 10:00～12:00</p>
          <p>変更後の開催日時：2026年12月13日 13:00～15:00</p>
          <p>変更前の会場：中央公園</p><p>変更後の会場：市民会館</p></main>
        """)
        previous = {"version": 2, "checkedOn": "2026-12-03", "generatedAt": "2026-12-03T10:00:00+09:00", "events": [event]}
        now = datetime(2026, 12, 4, 10, tzinfo=JAPAN)
        with patch.multiple(
            "collect_events", catalog=lambda *_: Discovery(checked=1),
            kawasaki=lambda *_: Discovery(), team=lambda *_: Discovery(),
            bosai=lambda *_: Discovery(), fire_calendar=lambda *_: Discovery(),
            organizer_notices=lambda: Discovery(), regional_calendar=lambda *_: [],
            official_pdf_events=lambda *_: ([], 0, 0), geocoded_venue=lambda *_: (None, None),
            page=lambda *_, **__: (doc.root, url),
        ):
            data = collect(previous, now)
        public = validate_feed(json.dumps(data, ensure_ascii=False).encode())
        current = public["events"][0]
        self.assertEqual(event_delta(previous, public), (0, 1, 0))
        self.assertEqual((current["status"], current["sessions"], current["time"], current["venue"]),
                         ("changed", [{"start": "2026-12-13", "end": "2026-12-13"}], "13:00〜15:00", "市民会館"))
        self.assertEqual([change["summary"] for change in current["changes"]], [
            "開催日程を2026年12月6日から2026年12月13日に変更。",
            "開催時間を10:00〜12:00から13:00〜15:00に変更。",
            "会場を中央公園から市民会館に変更。",
        ])
        self.assertTrue(all((change["on"], change["dateBasis"], change["source"]) == ("2026-12-03", "announced", url)
                            for change in current["changes"]))

    def test_official_cancellation_uses_first_confirmation_when_notice_has_no_date(self):
        doc = PageParser()
        doc.feed("""
          <main><h1>市民防災訓練</h1><p>最終更新日：2026年12月1日</p>
          <p>大雨が見込まれるため、イベントの開催を中止します。</p>
          <p>開催日時：2026年12月6日</p><p>会場：中央公園</p></main>
        """)
        event = {
            "id": "example", "title": "市民防災訓練", "official": "https://www.city.fukuoka.lg.jp/example.html",
            "verifiedOn": "2026-12-03", "prefecture": "福岡県", "municipality": "福岡市",
            "venue": "中央公園", "status": "scheduled", "sessions": [{"start": "2026-12-06", "end": "2026-12-06"}],
            "time": "10:00", "lat": 33.591, "lng": 130.414, "details": NOTE, "activities": [],
        }
        with patch("collect_events.page", return_value=(doc.root, event["official"])):
            cancelled = confirm(organizer_lead(event), event, TODAY, END)
            checked_again = confirm(organizer_lead(cancelled), cancelled, date(2026, 12, 5), END)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["changes"], [{
            "summary": "大雨のため、開催予定から中止に変更。", "on": "2026-12-04", "dateBasis": "confirmed",
            "source": event["official"],
        }])
        self.assertEqual(checked_again["changes"], cancelled["changes"])

    def test_program_facts_use_text_pdf_update_date_and_reject_conditional_cancellations(self):
        rows = [
            "令和 8 年 12 月 1 日更新", "〇応急給水体験",
            "応急給水の展示やパネル展示を実施します。", "渇水の状況を踏まえ、応急給水体験は実施しません。",
            "", "〇地震体験", "荒天の場合は地震体験を中止します。",
        ]
        facts = list(program_changes(pdf_program_rows(rows)).values())
        self.assertEqual(facts, ["応急給水体験を中止し、応急給水・パネルの展示に変更。"])
        pdf = "https://www.city.fukuoka.lg.jp/example.pdf"
        self.assertEqual(change_entry(facts[0], pdf, rows, TODAY, document=True), {
            "on": "2026-12-01", "dateBasis": "updated", "summary": facts[0], "source": pdf,
        })

    def test_same_site_pdf_supplies_details_without_using_unrelated_links(self):
        doc = PageParser()
        doc.feed("""
          <main><h1>市民防災訓練</h1><p>渇水のためプログラムを変更します。</p>
          <p>開催日時：2026年12月6日</p><p>会場：中央公園</p>
          <p><a href="/program.pdf">詳しい実施内容</a></p>
          <p><a href="https://www.city.kawasaki.jp/other.pdf">プログラム変更のお知らせ</a></p></main>
        """)
        official = "https://www.city.fukuoka.lg.jp/example.html"
        pdf = "https://www.city.fukuoka.lg.jp/program.pdf"
        lead = organizer_lead({"title": "市民防災訓練", "official": official, "prefecture": "福岡県",
                               "municipality": "福岡市", "venue": "中央公園", "lat": 33.591,
                               "lng": 130.414, "sessions": [{"start": "2026-12-06", "end": "2026-12-06"}]})
        with (patch("collect_events.page", return_value=(doc.root, official)),
              patch("event_changes.fetch", return_value=(b"PDF", pdf, None)) as fetch,
              patch("event_changes.pdf_pages", return_value=[["令和8年12月1日更新", "足湯体験は実施しません。"]])):
            event = confirm(lead, None, TODAY, END)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.args[0], pdf)
        self.assertEqual(event["changes"], [{"on": "2026-12-01", "dateBasis": "updated",
                                             "summary": "足湯体験を中止。", "source": pdf}])

    def test_reviewed_change_matches_the_occurrence_and_keeps_newer_information(self):
        official = "https://www.city.fukuoka.lg.jp/example.html"
        sessions = [{"start": "2026-12-06", "end": "2026-12-06"}]
        base = {"id": "example", "official": official, "sessions": sessions, "status": "changed",
                "activities": ["drill"], "verifiedOn": "2026-12-04"}
        changes = [{"on": "2026-12-04", "dateBasis": "confirmed", "summary": "大雨のため開催中止です。", "source": official}]
        review = {**base, "previousStatus": "changed", "status": "cancelled", "changes": changes}
        for event in (
            {**base, "verifiedOn": "2026-12-05"},
            {**base, "official": official + "other"},
            {**base, "status": "postponed"},
            {**base, "sessions": [{"start": "2026-12-08", "end": "2026-12-08"}]},
        ):
            original = event.copy()
            apply_reviewed_changes({"events": [event], "checkedOn": "2026-12-05"}, {"example": review})
            self.assertEqual(event, original)
        feed = {"events": [base], "checkedOn": "2026-12-04"}
        apply_reviewed_changes(feed, {"example": review})
        self.assertEqual((base["status"], base["activities"], base["changes"]), ("cancelled", [], changes))
        apply_reviewed_changes(feed, {"example": review})
        self.assertEqual(base["changes"], changes)

    def test_reviewed_venue_requires_the_same_occurrence_and_preserves_live_coordinates(self):
        event = {"id": "sample", "official": "https://www.city.yokohama.lg.jp/sample.html",
                 "sessions": [{"start": "2026-12-05", "end": "2026-12-05"}], "status": "scheduled",
                 "venue": "会場は主催者案内へ", "municipality": "横浜市", "lat": None, "lng": None}
        review = {"official": event["official"], "sessions": event["sessions"], "status": event["status"],
                  "sourceVenue": event["venue"], "venue": "横浜市民防災センター", "municipality": "横浜市神奈川区",
                  "lat": 35.47, "lng": 139.62, "positionSource": "https://maps.gsi.go.jp/"}
        changed = {**event, "status": "changed"}
        located = {**event, "lat": 35.48, "lng": 139.64}
        for existing in (changed, located):
            before = existing.copy()
            apply_reviewed_venues({"events": [existing]}, {"sample": review})
            self.assertEqual(existing, before)
        apply_reviewed_venues({"events": [event]}, {"sample": review})
        self.assertEqual((event["venue"], event["lat"]), ("横浜市民防災センター", 35.47))

    def test_japanese_dates_distinguish_ranges_from_separate_days(self):
        self.assertEqual(dates("令和8年12月12日(土)～13日(日)", TODAY),
                         [(date(2026, 12, 12), date(2026, 12, 13))])
        self.assertEqual(dates("令和8年12月12日(土)～12月13日(日)、1月9日", TODAY),
                         [(date(2026, 12, 12), date(2026, 12, 13)),
                          (date(2027, 1, 9), date(2027, 1, 9))])

    def test_organizer_announcement_ignores_updates_and_contact(self):
        parser = PageParser()
        parser.feed("""
          <main><h1>令和8年度市民防災訓練</h1><p>公開日: 2026年12月4日</p>
          <h2>実施日時・会場</h2><p>令和8年12月12日 10:00～12:00</p>
          <p>会場:市民公園（市内の住所）</p>
          <h2>訓練内容</h2><p>地震体験。消防車は展示します。</p>
          <p>はしご車搭乗は中止します。</p>
          <h2>お問い合わせ先</h2><p>開催日:2027年1月9日</p></main>
        """)
        title, blocks = official_content(parser.root, "令和8年度市民防災訓練")
        self.assertTrue(title)
        self.assertEqual(found_sessions(blocks, TODAY, TODAY, END),
                         ((date(2026, 12, 12), date(2026, 12, 12)),))
        self.assertEqual(venue_from(blocks), "市民公園")
        self.assertEqual(event_status(title, blocks), "changed")
        self.assertEqual(activities_for(title, blocks, "changed"), ["drill", "earthquake", "vehicleShow"])

    def test_current_cancellation_vs_contingency(self):
        self.assertEqual(event_status("市民防災訓練", [("p", "荒天の場合は中止します。")]), "scheduled")
        self.assertEqual(event_status("【中止】市民防災訓練", []), "cancelled")
        self.assertEqual(event_status("市民防災訓練", [("h2", "日程変更のお知らせ")]), "changed")
        self.assertEqual(comparable_venue("博多区役所および藤田公園"), comparable_venue("博多区役所・藤田公園"))
        self.assertIn("vehicleRide", activities_for("", [("li", "小型はしご車試乗整理券配布")], "changed"))

    def test_compact_notice_excludes_press_deadline_and_contingent_cancellation(self):
        blocks = [("p", "1.開催日時 2027年1月10日(日)10時〜11時30分 2.開催場所 メリケンパーク 3.実施内容 消防車両展示 5.取材対応について 2027年1月5日まで")]
        self.assertEqual(found_sessions(blocks, TODAY, TODAY, END), ((date(2027, 1, 10), date(2027, 1, 10)),))
        self.assertEqual(venue_from(blocks), "メリケンパーク")
        self.assertEqual(event_status("市民防災訓練", [("p", "雨天等の場合は中止します。(中止となりましたらお知らせします。)")]), "scheduled")
        self.assertEqual(event_status("市民防災訓練", [("p", "悪天候のため開催を中止します。")]), "cancelled")
        self.assertEqual(venue_from([("p", "● 日時: 2026年12月12日 ● 会場: 市民公園 ● 来場者数: 約500人")]), "市民公園")

    def test_the_organizer_allowlist_is_structural(self):
        base = "https://" + "www.city.kawasaki.jp"
        self.assertEqual(safe_url(base + "/event.html?track=1#anchor", government), base + "/event.html")
        for bad in (base + ".example/event.html", base + "/%2e%2e/event.html", base + ":8443/event.html",
                    base + "/wp-admin/event.html", "https://" + "127.0.0.1/event.html"):
            self.assertFalse(safe_url(bad, government))

    def test_daily_updates_expire_old_sessions_and_ignore_check_only_changes(self):
        sessions = [{"start": "2026-12-02", "end": "2026-12-03"},
                    {"start": "2026-12-03", "end": "2026-12-04"},
                    {"start": "2026-12-06", "end": "2026-12-06"}]
        self.assertEqual(active_sessions(sessions, TODAY),
                         [sessions[1], sessions[2]])
        a = {"id": "a", "status": "scheduled", "verifiedOn": "2026-12-04"}
        b = {"id": "b", "status": "cancelled", "verifiedOn": "2026-12-04"}
        self.assertEqual(event_delta({"events": [a]}, {"events": [{**a, "verifiedOn": "2026-12-05"}]}), (0, 0, 0))
        self.assertEqual(event_delta({"events": [a]}, {"events": [{**a, "status": "cancelled"}, b]}), (1, 1, 0))
        self.assertEqual(event_delta({"events": [a, b]}, {"events": [b]}), (0, 0, 1))

    def test_duplicate_city_and_fire_department_notices_preserve_confirmed_venue(self):
        base = {"id": "city", "title": "令和9年福岡市消防出初式を開催します!", "municipality": "福岡市",
                "prefecture": "福岡県", "sessions": [{"start": "2027-01-09"}],
                "status": "scheduled", "details": "", "venue": "会場は主催者案内へ", "lat": None, "activities": []}
        regional = {**base, "id": "schedule", "title": "福岡市消防出初式", "municipality": "福岡市博多区",
                    "venue": "マリンメッセ福岡A館", "activities": ["vehicleRide"]}
        self.assertEqual(deduplicate([base, regional]), [regional])
        cancelled = {**base, "status": "cancelled"}
        self.assertEqual(deduplicate([regional, cancelled]), [cancelled])

    def test_dynamic_feed_rejects_hidden_fields_and_personal_data(self):
        seed = Path(__file__).resolve().parents[1] / "data" / "events.json"
        initial = validate_feed(seed.read_bytes(), initial=True)
        source = {"state": "ok", "checked": 1, "candidates": 1, "accepted": 0}
        event = {**initial["events"][0], "verifiedOn": "2026-12-04", "lat": None, "lng": None}
        data = {"version": 2, "checkedOn": "2026-12-04", "generatedAt": "2026-12-04T08:37:00+09:00",
                "events": [event], "sources": dict.fromkeys(("municipalOpenData", "teamBousai", "bosaiPlus"), source)}
        encode = lambda: json.dumps(data, ensure_ascii=False).encode()
        self.assertEqual(validate_feed(encode())["events"][0]["lat"], None)
        event["contact"] = "dummy"
        with self.assertRaises(ValueError):
            validate_feed(encode())
        del event["contact"]
        event["venue"] = "連絡先 000-0000-0000"
        with self.assertRaises(ValueError):
            validate_feed(encode())
        event["venue"] = "公園"
        event["lat"] = 35.1
        with self.assertRaises(ValueError):
            validate_feed(encode())


if __name__ == "__main__":
    unittest.main()
