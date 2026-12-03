"""Collect in memory and emit only organizer-confirmed structured event facts."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from event_feed import JAPAN, MAX_EVENTS, NOTE, STALE_NOTE, clean_text, coordinates, iso_day, validate_feed
from event_sources import (
    CollectionError, DATE_HEADER, KEYWORDS, PLACE_HEADER, Lead, bosai, catalog, dates, fetch,
    government, kawasaki, municipality, norm, overlaps, page, region, team,
)

PREVIOUS = "https://bousai-wx-lab.github.io/bousai-event-map/data/events.json"
ACTIVITY_PATTERNS = {
    "earthquake": r"地震(?:の揺れ)?(?:を|が)?体験|起震車|地震体験車",
    "gear": r"防災(?:グッズ|用品|資機材).{0,9}(?:体験|試用|使い方)|(?:簡易トイレ|段ボールベッド).{0,7}(?:体験|組立|組み立て)",
    "food": r"(?:非常食|防災食|備蓄食|炊き出し).{0,15}(?:試食|提供)|試食.{0,6}(?:非常食|防災食|備蓄食)|給食訓練.{0,30}(?:振る舞い|試食|提供)",
    "vehicleRide": r"(?:消防車|はしご車|梯子車|消防車両).{0,12}(?:搭乗|乗車|試乗)|(?:搭乗|乗車|試乗).{0,9}(?:消防車|はしご車|梯子車)",
    "vehicleShow": r"(?:消防|救急|緊急|防災)車(?:両)?.{0,10}(?:展示|公開)|車両展示|車両の展示",
    "firefighting": r"消火(?:訓練|体験)|消火器.{0,8}(?:体験|訓練)",
    "firstAid": r"救命講習|応急手当|心肺蘇生|AED.{0,7}(?:体験|講習)",
    "drill": r"防災訓練|水防訓練|避難訓練|消防訓練|実動訓練|避難所開設訓練",
    "workshop": r"講演会|ワークショップ|シンポジウム|防災講座|防災研修|防災教室",
}
CONDITIONAL = re.compile(r"場合|可能性|次第|恐れ|おそれ|より、中止すること|前回|昨年|過去|参考|予備日")
PROGRAM = re.compile(r"一部|プログラム|コーナー|体験|種目|展示|ブース|搭乗|乗車|試乗|試食|炊き出し")
CANCELLATION = r"開催を中止|実施を中止|中止(?:となりました|します|しました|のお知らせ|について|決定)|[【\[(]中止[】\])]"
POSTPONED = r"開催を延期|実施を延期|延期(?:となりました|します|しました|のお知らせ|について|決定)|[【\[(]延期[】\])]"
CHANGED = r"(?:日程|開催日|会場|開催場所|開催時間|開始時間|プログラム|内容)\s*(?:を|の|に)?\s*変更|一部変更|変更のお知らせ"
VENUE_KIND = re.compile(r"公園|広場|駐車場|会館|体育館|ホール|センター|学校|施設|庁舎|役所|役場|消防署|消防局|モール|交流館|市民館|公民館|競技場|図書館|会議室|駅|プラザ|緑地|展示場|ドーム|会議場|スタジアム|ユリックス|アリーナ|大学|ガーデン|保健所|エポックなかはら")
CONTACT = re.compile(r"お問い合わせ|問い合わせ|問合せ|このページ|この記事|アンケート|ページトップ|関連リンク")
PRIVATE_TEXT = re.compile(r"(?:氏|さん|さま|様)(?:[（(、,・\s]|$)|(?:氏名|講師|担当|連絡先|電話|FAX|自宅)\s*[:：]|(?:丁目|番地)|[0-9]+[-‐－][0-9]+[-‐－][0-9]+")
EVENT_STOP = re.compile(r"開催しました|実施しました|開催結果|活動報告|開催報告|過去の|お知らせ一覧|イベント一覧|防災情報$")
NOT_PUBLIC = re.compile(r"一般(?:の方の|の|参加は|参加を)?(?:参加|入場|見学)?(?:できません|不可)|関係者のみ|対象は関係者")
TIME = re.compile(r"(午前|午後)?\s*(\d{1,2})(?::(\d{2})|時\s*(?:(\d{1,2})分)?)")
WINDOW = 120
RETENTION = 21
MAX_OFFICIAL = 120
LOCATION_UNKNOWN = "会場は主催者案内へ"


def title_key(value):
    value = re.sub(r"令和\s*\d+\s*年度?|20\d\d\s*年度?|第\s*\d+\s*回", "", norm(value))
    value = re.sub(r"^(?:[【\[(][^】\])]+[】\])])+", "", value)
    value = re.sub(r"(?:を開催します|を実施します|のお知らせ|について|を開催|を実施)$", "", value)
    return re.sub(r"[\W_]", "", value.casefold())


def same_title(first, second):
    a, b = title_key(first), title_key(second)
    if min(len(a), len(b)) < 4:
        return False
    if a == b or (min(len(a), len(b)) >= 6 and (a in b or b in a)):
        return True
    return False


def event_status(title, labels):
    notices = [title]
    notices.extend(text for tag, text in labels if tag in {"h2", "h3", "h4"} or len(text) <= 170)
    status = "scheduled"
    for notice in notices:
        for sentence in re.split(r"[。\n]", notice):
            if not sentence or CONDITIONAL.search(sentence):
                continue
            if re.search(CANCELLATION, sentence):
                if not PROGRAM.search(sentence) or re.search(r"イベント(?:の)?開催|訓練(?:の)?実施|全(?:体|日程)", sentence):
                    return "cancelled"
                status = "changed"
            elif re.search(POSTPONED, sentence):
                if not PROGRAM.search(sentence):
                    return "postponed"
                status = "changed"
            elif re.search(CHANGED, sentence) and not re.search(r"変更(?:あり|になること|なし|ありません|することが)", sentence):
                status = "changed"
    return status


def activities_for(title, blocks, status):
    if status in {"cancelled", "postponed"}:
        return []
    included, unavailable = set(), set()
    for text in [title, *(text for _, text in blocks)]:
        for sentence in re.split(r"[。\n]", text):
            matches = {tag for tag, pattern in ACTIVITY_PATTERNS.items() if re.search(pattern, sentence)}
            if not matches:
                continue
            if re.search(r"中止|延期|取りやめ|取り止め|行いません|できません|実施しません|変更前", sentence):
                unavailable.update(matches)
            elif not re.search(r"過去|昨年|参考|予定していた", sentence):
                included.update(matches)
    return sorted(included - unavailable)


def find_section(blocks, header):
    found = []
    for index, (tag, text) in enumerate(blocks):
        match = header.search(text)
        if not match:
            continue
        remainder = text[match.end():].lstrip(":： ")
        if remainder in {"・会場", "・場所", "・会場等"}:
            remainder = ""
        if remainder:
            found.append(remainder)
        if not remainder or len(remainder) < 5:
            for next_tag, value in blocks[index + 1:index + 4]:
                if next_tag.startswith("h") or DATE_HEADER.search(value) or PLACE_HEADER.search(value) or CONTACT.search(value):
                    break
                found.append(value)
                if tag not in {"h2", "h3", "h4", "dt"}:
                    break
    return found


def found_sessions(blocks, hint, today, end):
    found = set()
    for text in find_section(blocks, DATE_HEADER):
        if not re.search(r"申込締切|申込期限|募集期間|更新日|公開日|掲載日|変更前|当初|予備日", text):
            found.update(dates(text, hint))
    trimmed = []
    for start, finish in sorted(found):
        if not overlaps([(start, finish)], today - timedelta(days=RETENTION), end):
            continue
        if trimmed and start <= trimmed[-1][1]:
            trimmed[-1] = (trimmed[-1][0], max(trimmed[-1][1], finish))
        else:
            trimmed.append((start, finish))
    return tuple(trimmed)


def venue_from(blocks):
    for raw in find_section(blocks, PLACE_HEADER) + find_section(blocks, DATE_HEADER):
        if re.search(r"オンライン(?:のみ|開催)|Zoom(?:のみ|開催)|会場は申込", raw, re.I):
            continue
        raw = re.sub(r"^(?:会場|場所|施設名|ところ)\s*[:：]\s*", "", raw)
        venue = re.split(r"\s*(?:[（(]|\s(?:住所|所在地)[：:]?|〒|住所[：:])", raw, maxsplit=1)[0]
        venue = re.split(r"\s+[一-龯々ぁ-ヶ]{1,8}[市区町村][一-龯々ぁ-ヶ]+[0-9]", venue, maxsplit=1)[0]
        if not re.search(r"開催|日時|[0-9]{1,2}月[0-9]{1,2}日", venue) and not PRIVATE_TEXT.search(venue) and VENUE_KIND.search(venue) and (venue := clean_text(venue, 100)):
            return venue
    return ""


def time_from(blocks):
    for info in find_section(blocks, DATE_HEADER):
        times = []
        for match in TIME.finditer(info):
            period, hour, minutes, ja_minutes = match.groups()
            hour, minute = int(hour), int(minutes or ja_minutes or 0)
            if period == "午後" and hour < 12:
                hour += 12
            elif period == "午前" and hour == 12:
                hour = 0
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                times.append((f"{hour:02d}:{minute:02d}", match.start(), match.end()))
        if times:
            first, _, end = times[0]
            if len(times) == 2 and re.fullmatch(r"\s*(?:から|〜|～|~|－|–)\s*", info[end:times[1][1]]) and first <= times[1][0]:
                return first + "〜" + times[1][0]
            if len(times) == 1 and not re.search(r"開場|受付|集合|締切", info):
                return first
    return "開催時間は主催者案内へ"


def official_content(doc, claimed):
    main = next(doc.walk({"main"}), doc)
    h1s = [element for element in main.walk({"h1"}) if element.text()]
    headline = next((el.text() for el in h1s if same_title(el.text(), claimed)), "")
    if not headline and claimed and KEYWORDS.search(claimed):
        # Some city CMS use an h2 for the main article headline.
        headline = next((el.text() for el in main.walk({"h2"}) if same_title(el.text(), claimed)), "")
    if not headline or not KEYWORDS.search(headline) or EVENT_STOP.search(headline):
        return "", []
    blocks = []
    active = False
    for tag, text in main.text_blocks():
        if tag in {"h1", "h2"} and text == headline:
            active = True
        if not active:
            continue
        if tag.startswith("h") and CONTACT.search(text):
            break
        blocks.append((tag, text))
        if len(blocks) == 140:
            break
    return headline, blocks


def comparable_venue(value):
    value = re.sub(r"及び|および|ならびに|並びに|・|\s", "", norm(value))
    return re.sub(r"(?:駐車場(?:地域|エリア)?|会場周辺)$", "", value)


def confirm(lead, prior, today, end):
    hint = min((start for start, _ in lead.sessions), key=lambda day: abs((day - today).days), default=today)
    doc, final = page(lead.url, government)
    title, blocks = official_content(doc, lead.title)
    if not title:
        return None
    if any(NOT_PUBLIC.search(text) for _, text in blocks):
        return None
    latest_status = event_status(title, blocks)
    status = latest_status
    if prior and prior["status"] in {"cancelled", "postponed", "changed"} and status == "scheduled" and not any(
            re.search(r"予定どおり開催|予定通り開催|延期していた.{0,20}開催|中止を撤回", text)
            for _, text in blocks):
        status = prior["status"]
    if status in {"cancelled", "postponed"} and not prior and not found_sessions(blocks, hint, today, end):
        return None
    sessions = found_sessions(blocks, hint, today, end)
    if not sessions and prior and status in {"cancelled", "postponed"}:
        sessions = lead.sessions
    if not sessions:
        return None
    if not any(a <= d and c <= b for a, b in sessions for c, d in lead.sessions):
        if latest_status not in {"changed", "postponed"}:
            return None
    host = urlsplit(final).hostname
    pref = region("", host) or lead.prefecture
    venue = venue_from(blocks)
    if not pref or (not venue and not prior):
        return None
    town = lead.municipality or municipality(venue, pref)
    town = town if town and clean_text(town, 50) else "市区町村は公式案内"
    if prior:
        town = prior["municipality"]
        if not venue:
            venue = prior["venue"]
    if not venue:
        venue = LOCATION_UNKNOWN
    lat = lng = None
    if prior and coordinates(prior["lat"], prior["lng"]) and (
            comparable_venue(venue) == comparable_venue(prior["venue"]) or
            status in {"cancelled", "postponed"}):
        lat, lng = prior["lat"], prior["lng"]
        venue = prior["venue"]
    elif lead.venue and norm(venue) == norm(lead.venue) and coordinates(lead.lat, lead.lng):
        lat, lng = round(lead.lat, 5), round(lead.lng, 5)
    display_title = prior["title"] if prior else clean_text(title, 140)
    if not display_title or PRIVATE_TEXT.search(display_title):
        return None
    tags = activities_for(title, blocks, status)
    if prior and status == "scheduled" and not tags:
        tags = prior["activities"]
    time = time_from(blocks)
    if time == "開催時間は主催者案内へ" and prior and status == prior["status"] and sessions == lead.sessions:
        time = prior["time"]
    details = prior["details"] if prior and status == prior["status"] == "scheduled" and prior["details"] != STALE_NOTE else NOTE
    if not prior and lat is not None and lead.attribution:
        details = NOTE + " 座標出典 " + lead.attribution
    return {
        "id": prior["id"] if prior else "event-" + hashlib.sha256(final.encode()).hexdigest()[:16],
        "title": display_title, "prefecture": pref, "municipality": town, "venue": venue, "lat": lat, "lng": lng,
        "sessions": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in sessions],
        "time": time, "activities": tags, "details": details, "status": status, "official": final,
        "verifiedOn": today.isoformat(),
    }


def organizer_lead(event):
    sessions = tuple((iso_day(item["start"]), iso_day(item["end"])) for item in event["sessions"])
    return Lead("", event["title"], event["official"], sessions, event["prefecture"],
                event["municipality"], event["venue"], event["lat"], event["lng"])


def collect(previous, now):
    today = now.date()
    end = today + timedelta(days=WINDOW)
    oldest = today - timedelta(days=RETENTION)
    checked_on = today.isoformat()
    if iso_day(previous["checkedOn"]) > today:
        raise CollectionError("previous snapshot is newer")
    tasks = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(function, today, end) for function in (catalog, kawasaki, team, bosai)]
        data_catalog, data_kawasaki, data_team, data_bosai = [job.result() for job in jobs]
    data_catalog.checked += data_kawasaki.checked
    data_catalog.failures += data_kawasaki.failures
    data_catalog.leads.extend(data_kawasaki.leads)
    sources = {"municipalOpenData": data_catalog, "teamBousai": data_team, "bosaiPlus": data_bosai}
    seen_sources = {}
    for event in previous["events"]:
        lead = organizer_lead(event)
        if overlaps(lead.sessions, oldest, end):
            tasks[lead.url] = (lead, event)
    for source, result in sources.items():
        for lead in result.leads:
            seen_sources.setdefault(lead.url, set()).add(source)
            if lead.url not in tasks:
                tasks[lead.url] = (lead, None)
            elif tasks[lead.url][1] and lead.source == "municipalOpenData" and coordinates(lead.lat, lead.lng):
                existing, prior = tasks[lead.url]
                tasks[lead.url] = (replace(existing, lat=lead.lat, lng=lead.lng, attribution=lead.attribution), prior)

    def review(item):
        lead, prior = item
        if prior and max(b for _, b in lead.sessions) < today:
            return {**prior, "verifiedOn": prior.get("verifiedOn", previous["checkedOn"])}, False
        try:
            event = confirm(lead, prior, today, end)
            if event:
                return event, True
        except (CollectionError, ValueError, TypeError, RecursionError):
            pass
        if prior:
            return {**prior, "verifiedOn": prior.get("verifiedOn", previous["checkedOn"]), "details": STALE_NOTE}, False
        return None, False

    if not any(result.checked for result in sources.values()):
        raise CollectionError("all discovery sources unavailable")
    reviewed = {}
    accepted = {source: set() for source in sources}
    with ThreadPoolExecutor(max_workers=5) as pool:
        batch = list(tasks.items())[:MAX_OFFICIAL]
        for (url, _), (event, confirmed) in zip(batch, pool.map(review, (item for _, item in batch))):
            if not event:
                continue
            same = reviewed.get(event["official"])
            if same is None or (same["details"] == STALE_NOTE and confirmed):
                reviewed[event["official"]] = event
            if confirmed:
                for source in seen_sources.get(url, ()):
                    accepted[source].add(event["official"])
    # An oversized discovery run must still carry forward all previously published rows.
    for _, (_, prior) in list(tasks.items())[MAX_OFFICIAL:]:
        if prior:
            reviewed.setdefault(prior["official"], {**prior, "verifiedOn": prior.get("verifiedOn", previous["checkedOn"]), "details": STALE_NOTE})
    if not reviewed and previous["events"] and tasks:
        raise CollectionError("unexpected empty collection")
    events = sorted(reviewed.values(), key=lambda event: (event["sessions"][0]["start"], event["id"]))
    events = events[:MAX_EVENTS]
    published_urls = {event["official"] for event in events}
    metrics = {}
    for source, result in sources.items():
        metrics[source] = {
            "state": result.state,
            "checked": result.checked,
            "candidates": len({lead.url for lead in result.leads}),
            "accepted": len(accepted[source] & published_urls),
        }
    return {"version": 2, "checkedOn": checked_on, "generatedAt": now.isoformat(timespec="seconds"),
            "sources": metrics, "events": events}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous-file", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        output = args.output.resolve()
        if output.is_relative_to(root) or output.exists():
            raise CollectionError("unsafe collection output")
        if args.previous_file:
            old = args.previous_file.read_bytes()
        else:
            old, final, _ = fetch(PREVIOUS, lambda host: host == "bousai-wx-lab.github.io", kinds={"application/json", "text/plain"}, limit=160_000)
            if final != PREVIOUS:
                raise CollectionError("previous published URL changed")
        previous = validate_feed(old, initial=True)
        data = collect(previous, datetime.now(JAPAN))
        payload = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
        validate_feed(payload)
        output.write_bytes(payload)
        print(f"EVENT_FEED_OK events={len(data['events'])} collected={data['checkedOn']}")
        for key, source in data["sources"].items():
            print(f"{key} {source['state']} checked={source['checked']} candidates={source['candidates']} accepted={source['accepted']}")
    except (OSError, ValueError, CollectionError, KeyError, TypeError, RecursionError):
        raise SystemExit("EVENT_FEED_REJECTED: collection or publication data did not pass validation") from None


if __name__ == "__main__":
    main()
