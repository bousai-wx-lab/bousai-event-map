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
from urllib.parse import parse_qs, urlencode, urlsplit

from ehime_schedule import schedule_entries
from event_changes import (
    PROGRAMS, change_documents, change_entry, compared_changes, merge_changes, pdf_program_rows, program_changes, status_change,
)
from event_feed import JAPAN, MAX_BYTES, MAX_EVENTS, NOTE, STALE_NOTE, clean_text, coordinates, iso_day, official_host, safe_url, validate_feed
from event_sources import (
    CollectionError, DATE_HEADER, KEYWORDS, PLACE_HEADER, Lead, NotModified, bosai, catalog, dates, fetch,
    fire_calendar, government, kawasaki, links, municipality, norm, organizer_notices, overlaps, page, region, team,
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
CONDITIONAL = re.compile(r"場合|可能性|次第|恐れ|おそれ|より、中止すること|前回|昨年|過去|参考|予備日|となりましたら|になりますと|雨天等?中止|荒天等?中止|中止の際")
PROGRAM = re.compile(r"一部|プログラム|コーナー|体験|種目|展示|ブース|搭乗|乗車|試乗|試食|炊き出し")
CANCELLATION = r"開催を中止|実施を中止|中止(?:となりました|します|しました|のお知らせ|について|決定)|[【\[(]中止[】\])]"
POSTPONED = r"開催を延期|実施を延期|延期(?:となりました|します|しました|のお知らせ|について|決定)|[【\[(]延期[】\])]"
CHANGED = r"(?:日程|開催日|会場|開催場所|開催時間|開始時間|プログラム|内容)\s*(?:(?:を|の|に)?\s*変更|(?:は|を).{1,45}に変更)|一部変更|変更のお知らせ|変更後の(?:開催日|会場|日程|開催時間)"
VENUE_KIND = re.compile(r"パーク|訓練場|公園|広場|駐車場|会館|体育館|ホール|センター|学校|施設|庁舎|役所|役場|消防署|消防局|モール|交流館|市民館|公民館|競技場|図書館|会議室|駅|プラザ|緑地|展示場|ドーム|会議場|スタジアム|ユリックス|アリーナ|大学|ガーデン|保健所|エポックなかはら|小学校|中学校|岸壁|カピオ|フォーラム|運動場|ふ頭|ふれあい|ガレージ|公会堂|ターミナル|会場|神社|地区センター|防災館")
CONTACT = re.compile(r"お問い合わせ|問い合わせ|問合せ|お問合せ|このページ|この記事|アンケート|ページトップ|関連リンク")
PRIVATE_TEXT = re.compile(r"(?:氏|さん|さま|様)(?:[（(、,・\s]|$)|(?:氏名|講師|担当|連絡先|電話|FAX|自宅)\s*[:：]|(?:丁目|番地)|[0-9]+[-‐－][0-9]+[-‐－][0-9]+")
EVENT_STOP = re.compile(r"開催しました|実施しました|開催結果|活動報告|開催報告|過去の|お知らせ一覧|イベント一覧|防災情報$")
NOT_PUBLIC = re.compile(r"一般(?:の方の|の|参加は|参加を)?(?:参加|入場|見学)?(?:できません|不可)|関係者のみ|対象は関係者")
TIME = re.compile(r"(午前|午後)?\s*(\d{1,2})(?::(\d{2})|時\s*(?:(\d{1,2})分)?)")
WINDOW = 400
MAX_OFFICIAL = 1400
LOCATION_UNKNOWN = "会場は主催者案内へ"
REVIEWED_VENUES = Path(__file__).with_name("reviewed_event_venues.json")
REVIEWED_CHANGES = Path(__file__).with_name("reviewed_event_changes.json")
VENUE_POSITION_HOSTS = {"www.city.imabari.ehime.jp", "www.city.noda.chiba.jp", "www.city.yawatahama.ehime.jp", "www.openstreetmap.org"}


def title_key(value):
    value = re.sub(r"令和\s*\d+\s*年度?|20\d\d\s*年度?|第\s*\d+\s*回", "", norm(value))
    value = re.sub(r"^(?:[【\[(][^】\])]+[】\])])+", "", value)
    value = re.sub(r"(?:の開催について|を開催します|を実施します|を挙行いたします|を挙行します|のお知らせ|について|の開催|を開催|を実施)[!！。]*$", "", value)
    value = value.replace("出初め式", "出初式")
    return re.sub(r"[\W_]", "", value.casefold())


def same_title(first, second):
    a, b = title_key(first), title_key(second)
    if min(len(a), len(b)) < 4:
        return False
    if a == b or (min(len(a), len(b)) >= 6 and (a in b or b in a)):
        return True
    return False


def event_status(title, labels):
    if re.search(r"^[【\[(]中止[】\])]", title):
        return "cancelled"
    if re.search(r"^[【\[(]延期[】\])]", title):
        return "postponed"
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
            if re.search(r"中止|延期|取りやめ|取り止め|行いません|できません|実施しません|ありません|変更前", sentence):
                if not CONDITIONAL.search(sentence):
                    unavailable.update(matches)
            elif not re.search(r"過去|昨年|参考|予定していた", sentence):
                included.update(matches)
    return sorted(included - unavailable)


def labeled_fields(text):
    # City notices sometimes wrap numbered sections or several bullet labels
    # in one paragraph. Keep the event date apart from press and signup dates.
    parts = re.split(r"\s+(?=(?:[・●○■◆▪]\s*[^:： ]+\s*[:： ]|[0-9]+[.、]\s*(?:開催|実施|内容|取材|日時|場所)|(?:日時|月日|開催日時|会場|場所|開催場所|内容|申込|開場|受付)[:：]))", text)
    for part in parts:
        part = re.sub(r"^[・●○■◆▪]+\s*", "", part)
        part = re.sub(r"^【([^】]+)】\s*", r"\1:", part)
        part = re.sub(r"^\([0-9]+\)\s*", "", part)
        yield part


def section_fields(blocks, header, *, follow_inline=False):
    for index, (tag, text) in enumerate(blocks):
        for field in labeled_fields(text):
            if field.rstrip(":：") == "期間":
                # Ignore a generic period nested under a registration or application heading.
                parent = next((value for kind, value in reversed(blocks[:index])
                               if kind in {"h1", "h2", "h3", "h4", "dt", "th"}
                               and (not tag.startswith("h") or kind.startswith("h") and kind < tag)), "")
                if re.search(r"申込|申し込|募集|受付|応募", parent):
                    continue
            match = header.search(field)
            if not match:
                continue
            remainder = field[match.end():].lstrip(":： ")
            if remainder in {"・会場", "・場所", "・会場等", "・開催場所"}:
                remainder = ""
            fields = [remainder] if remainder else []
            if not remainder or len(remainder) < 5 or follow_inline:
                for next_tag, value in blocks[index + 1:index + 9]:
                    if next_tag.startswith("h") or DATE_HEADER.search(value) or PLACE_HEADER.search(value) or CONTACT.search(value):
                        break
                    if re.search(r"^取材|^中止(?:判断|決定)|^受付締切|^申込|^資料提供", value):
                        break
                    fields.append(value)
                    if (follow_inline and len(remainder) >= 5) or tag not in {"h2", "h3", "h4", "dt"}:
                        break
            yield fields


def find_section(blocks, header):
    return [value for fields in section_fields(blocks, header) for value in fields]


def found_sessions(blocks, hint, today, end):
    found = set()
    for text in find_section(blocks, DATE_HEADER):
        if not re.search(r"申込締切|申込期限|募集期間|更新日|公開日|掲載日|変更前|当初|予備日|^取材|^中止決定", text):
            found.update(dates(text, hint))
    trimmed = []
    for start, finish in sorted(found):
        if not overlaps([(start, finish)], today, end):
            continue
        if trimmed and start <= trimmed[-1][1]:
            trimmed[-1] = (trimmed[-1][0], max(trimmed[-1][1], finish))
        else:
            trimmed.append((start, finish))
    return tuple(trimmed)


def venue_strings(blocks):
    labeled = find_section(blocks, PLACE_HEADER)
    return labeled + find_section(blocks, DATE_HEADER)


def venue_from(blocks):
    for raw in venue_strings(blocks):
        raw = re.sub(r"^[・●◯○　 ]+", "", raw)
        raw = re.split(r"[※*]", raw, maxsplit=1)[0].strip()
        if re.search(r"オンライン(?:のみ|開催)|Zoom(?:のみ|開催)|会場は申込", raw, re.I):
            continue
        raw = re.sub(r"^(?:会場|場所|施設名|ところ|式典)\s*[:：]\s*", "", raw)
        bracket = re.search(r"【([^】]+)】", raw)
        if bracket and VENUE_KIND.search(bracket.group(1)):
            raw = bracket.group(1)
        venue = re.split(r"\s*(?:[（(]|\s(?:住所|所在地)[：:]?|〒|住所[：:])", raw, maxsplit=1)[0]
        venue = re.split(r"\s+[一-龯々ぁ-ヶ]{1,8}[市区町村][一-龯々ぁ-ヶ]+[0-9]", venue, maxsplit=1)[0]
        if not re.search(r"開催|日時|駐車可能|アクセス|交通|会場は|会場に|フェスタ|参加|集合|訓練を|[0-9]{1,2}月[0-9]{1,2}日|^[0-9]+階\s", venue) and not PRIVATE_TEXT.search(venue) and VENUE_KIND.search(venue) and (venue := clean_text(venue, 100)):
            return venue
    return ""


def clock_time(match):
    period, hour, minutes, ja_minutes = match.groups()
    hour, minute = int(hour), int(minutes or ja_minutes or 0)
    if period and not 1 <= hour <= 12:
        return None
    if period:
        hour = hour % 12 + (12 if period == "午後" else 0)
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


def time_from(blocks):
    for fields in section_fields(blocks, DATE_HEADER):
        times_by_role = {}
        interval = single = ""
        for info in dict.fromkeys(fields):
            matches = list(TIME.finditer(info))
            values = [clock_time(match) for match in matches]
            if not values or not all(values):
                continue
            for index, match in enumerate(matches):
                after = info[match.end():matches[index + 1].start() if index + 1 < len(matches) else len(info)]
                role = re.match(r"(?:から)?(入場|開場|開演)", after.strip())
                if role and role[1]:
                    times_by_role.setdefault(role[1], set()).add(values[index])
            if len(values) == 2 and values[0] <= values[1]:
                between = info[matches[0].end():matches[1].start()].strip()
                # Some notices repeat the same full date before the closing time.
                between = re.sub(r"(?<=から)\s*(?:20\d{2}年|令和\d+年)\d+月\d+日(?:\([^)]{1,5}\))?\s*$", "", between)
                if between in {"から", "〜", "～", "~", "－", "–"}:
                    interval = interval or (values[0] + "〜" + values[1])
            elif len(values) == 1 and not re.search(r"入場|開場|受付|集合|締切", info):
                single = single or values[0]
        if all(len(options) == 1 for options in times_by_role.values()):
            roles = {role: next(iter(values)) for role, values in times_by_role.items()}
            admission = roles.get("入場") or roles.get("開場")
            if admission and roles.get("開演") and admission <= roles["開演"]:
                return f"{admission}入場・{roles['開演']}開演"
            if interval and roles.get("開場"):
                return interval + "（" + roles["開場"] + "開場）"
        if interval or single:
            return interval or single
    return "開催時間は主催者案内へ"


def amended_fields(blocks, header):
    selected = []
    for tag, text in blocks:
        if "変更後" not in text:
            continue
        prefix, _, current = text.partition("変更後")
        current = current.lstrip("】] ）):： の")
        if header.search(current):
            selected.append((tag, current))
        elif match := header.search(prefix):
            selected.append((tag, match.group() + " " + current))
    return selected


def official_content(doc, claimed):
    main = next(doc.walk({"main"}), doc)
    candidates = list(dict.fromkeys(el.text() for el in main.walk({"h1", "h2", "h3"})))
    headline = next((text for text in candidates if same_title(text, claimed)), "")
    if not headline and not claimed:
        headline = next((text for text in candidates if KEYWORDS.search(text)
                         and re.search(r"フェア|フェスタ|出初|シンポ|訓練|講座|研修|ワークショップ|防災のつどい|開催|イベント", text)
                         and not re.search(r"募集|の様子|展示様子|同時開催|報告|昨年|過去|一覧|受付のみ", text)), "")
    if not headline:
        outside = [el.text() for el in doc.walk({"h1"})]
        headline = next((text for text in outside if KEYWORDS.search(text) and
                         (same_title(text, claimed) or not claimed) and not EVENT_STOP.search(text)), "")
    if not headline:
        # A few official CMS render the headline only in the document title or breadcrumb.
        heads = [el.text().split("｜")[0].split("|")[0].removesuffix(" - 松原市").strip()
                 for el in doc.walk({"title"})]
        headline = next((text for text in heads if KEYWORDS.search(text) and
                         (same_title(text, claimed) or not claimed)), "")
    if not headline or not KEYWORDS.search(headline) or EVENT_STOP.search(headline):
        return "", []
    rows = list(main.text_blocks())
    anchor = next((i for i, (tag, text) in enumerate(rows) if tag in {"h1", "h2", "h3"} and text == headline), 0)
    if not claimed and "お台場" in headline:
        anchor = 0
    blocks = []
    date_started = False
    for tag, text in rows[anchor:anchor + 260]:
        if tag.startswith("h") and CONTACT.search(text) and date_started:
            break
        if CONTACT.search(text) or re.search(r"掲載日|更新日|公開日|資料提供日|最終更新|申込締切", text):
            continue
        date_started |= bool(DATE_HEADER.search(text))
        blocks.append((tag, text))
    return headline, blocks


def comparable_venue(value):
    value = re.sub(r"及び|および|ならびに|並びに|・|\s", "", norm(value))
    return re.sub(r"(?:駐車場(?:地域|エリア)?|会場周辺)$", "", value)


def map_coordinates(doc, base, venue):
    main = next(doc.walk({"main"}), doc)
    matches = set()
    for label, url in links(main, base):
        parts = urlsplit(url)
        if parts.hostname not in {"maps.google.com", "maps.google.co.jp", "www.google.com"}:
            continue
        if comparable_venue(venue) not in comparable_venue(label) and not re.search(r"(?:地図を見る|地図を表示|地図で見る)$", label):
            continue
        values = parse_qs(parts.query)
        raw = values.get("q", values.get("ll", [""]))[0]
        match = re.fullmatch(r"(-?\d{1,3}\.\d{3,}),\s*(-?\d{1,3}\.\d{3,})", raw)
        if match:
            pair = tuple(round(float(n), 5) for n in match.groups())
            if coordinates(*pair):
                matches.add(pair)
    return next(iter(matches)) if len(matches) == 1 else (None, None)


def venue_address(value, pref, municipality):
    value = re.sub(r"^(?:(?:住所|所在地)\s*[:：]?\s*|〒\s*[0-9]{3}-[0-9]{4}\s*)+", "", norm(value))
    address = value.removeprefix(pref)
    county_and_town = re.match(r"[一-龯ぁ-ヶ々]+郡(?=" + re.escape(municipality) + r")", address)
    if county_and_town:
        address = address[county_and_town.end():]
    if (address.startswith(municipality) and re.fullmatch(r"[一-龯ぁ-ヶ々0-9ー−-]{5,65}", address)
            and re.search(r"(?:[0-9]+-[0-9]+|[0-9]+番|[0-9]+$)", address)
            and not re.search(r"お問い合わせ|自宅|個人宅|消防署内", address)):
        return pref + address
    return ""


def address_key(address):
    def chome(match):
        tens, units = divmod(int(match[0]), 10)
        digits = "一二三四五六七八九"
        prefix = ((digits[tens - 1] if tens > 1 else "") + "十") if tens else ""
        return prefix + (digits[units - 1] if units else "")

    address = re.sub(r"(?<!\d)[1-9]\d?(?=丁目)", chome, address)
    address = re.sub(r"(?<=\d)番地?(?=\d)", "-", address).replace("−", "-")
    return re.sub(r"大字|字|(?<=\d)(?:番地?|号)$", "", address)


def geocoded_venue(blocks, name, pref, town):
    municipality_name = re.match(r"[^市]+市", town)
    municipality_name = municipality_name.group() if municipality_name else town
    if not municipality_name or municipality_name == "市区町村は公式案内":
        return None, None

    # A line break inside a paragraph becomes a space. Separate paragraphs
    # remain adjacent fields, and only within the same venue section.
    name = norm(name)
    adjacent = set()
    for fields in section_fields(blocks, PLACE_HEADER, follow_inline=True):
        for index, text in enumerate(fields):
            if text.startswith(name + " "):
                adjacent.add(text[len(name):].strip())
            elif text == name and index + 1 < len(fields):
                adjacent.add(fields[index + 1])
    addresses = {address_key(address): address for value in sorted(adjacent)
                 if (address := venue_address(value, pref, municipality_name))}
    if len(addresses) > 1:
        return None, None
    endpoint = "https://msearch.gsi.go.jp/address-search/AddressSearch"
    exact = bool(addresses)
    if not exact:
        values = (value for text in venue_strings(blocks) if comparable_venue(name) in comparable_venue(text)
                  for value in re.findall(r"\(([^()]+)\)", norm(text)))
        addresses = {address_key(address): address for value in values
                     if (address := venue_address(value, pref, municipality_name))}
    for key, address in addresses.items():
        try:
            payload, _, _ = fetch(endpoint + "?" + urlencode({"q": address}), government, query=True, limit=60_000)
            positions = set()
            for item in json.loads(payload):
                title = norm(item["properties"]["title"])
                if not title.startswith(pref):
                    continue
                lng, lat = item["geometry"]["coordinates"]
                if not coordinates(lat, lng):
                    continue
                position = (round(lat, 5), round(lng, 5))
                if not exact:
                    if title.startswith(pref + municipality_name) and re.search(r"[0-9]+番", title):
                        return position
                elif address_key(venue_address(title, pref, municipality_name)) == key:
                    positions.add(position)
            return positions.pop() if len(positions) == 1 else (None, None)
        except (CollectionError, KeyError, ValueError, TypeError):
            continue
    return None, None


REGIONAL_LIST = "https://www.pref.chiba.lg.jp/kc-toukatsu/toukatsu/dezomeshiki.html"


# A published PDF often supplies the only official venue and date. These rows
# are tied to the exact reviewed editions, so new bytes never inherit old facts.
EHIME_SCHEDULE = "https://www.ehime-syokyou119.jp/renew/wp-content/themes/ehime119/common/docs/schedule/dezome-list.pdf"
FUKUOKA_NOTICE = "https://www.city.fukuoka.lg.jp/shisei/kouhou-hodo/hodo-happyo/2026/documents/261117reiwa9nenshobodezomeshiki.pdf"
OFFICIAL_PDFS = {
    FUKUOKA_NOTICE: ("93b5bb821aac15c9d9a042bcd7a2160c7e60e82811e44f294121210b6c513135", "福岡県", (
        ("2027-01-09", "福岡市博多区", "マリンメッセ福岡A館", "10:00〜15:00"),
    )),
}


def official_pdf_events(today, end, previous):
    events, checked, failures = [], 0, 0
    for url in (EHIME_SCHEDULE, *OFFICIAL_PDFS):
        if url == EHIME_SCHEDULE:
            pref, active = "愛媛県", []
        else:
            digest, pref, entries = OFFICIAL_PDFS[url]
            active = [(*row, "消防車・はしご車などの試乗は事前申込。参加条件は主催者の案内をご確認ください。")
                      for row in entries if today <= iso_day(row[0]) <= end]
            if not active:
                continue
        try:
            payload, final, _ = fetch(url, government, kinds={"application/pdf"}, limit=3_500_000)
            if final != url:
                raise CollectionError("unexpected schedule URL")
            if url != EHIME_SCHEDULE and hashlib.sha256(payload).hexdigest() != digest:
                raise CollectionError("official PDF edition needs review")
        except CollectionError:
            failures += 1
            events.extend({**event, "sessions": sessions, "details": STALE_NOTE} for event in previous["events"]
                          if event["official"] == url and (sessions := active_sessions(event["sessions"], today)))
            continue
        if url == EHIME_SCHEDULE:
            try:
                active = [row for row in schedule_entries(payload) if today <= iso_day(row[0]) <= end]
            except CollectionError:
                print("::warning::Ehime schedule layout needs review. Unverified rows withheld.")
                failures += 1
                continue
        checked += 1
        for day, town, venue, time, details in active:
            title = ("福岡市" if url == FUKUOKA_NOTICE else town) + "消防出初式"
            events.append({
                "id": "pdf-" + hashlib.sha256((url + town).encode()).hexdigest()[:16],
                "title": title, "municipality": town, "prefecture": pref, "venue": venue, "time": time,
                "lat": None, "lng": None, "status": "scheduled",
                "sessions": [{"start": day, "end": day}], "official": url, "verifiedOn": today.isoformat(),
                "details": details,
                "activities": ["vehicleRide"] if url == FUKUOKA_NOTICE else [],
            })
    return events, checked, failures


def regional_calendar(today, end):
    doc, final = page(REGIONAL_LIST, government)
    year_header = next((el.text() for el in doc.walk({"h2", "h3"}) if re.search(r"令和[0-9]+年消防出初式日程", el.text())), "")
    if not year_header:
        raise CollectionError("unrecognized regional schedule")
    result = []
    for row in doc.walk({"tr"}):
        cells = [el.text() for el in row.children if getattr(el, "tag", None) in {"td", "th"}]
        if len(cells) < 4:
            continue
        town, datetime_label, time, venue = cells[:4]
        if not re.fullmatch(r"[一-龯ぁ-ヶ々]{1,16}市", town):
            continue
        day = dates(re.search(r"令和[0-9]+年", year_header).group() + datetime_label, today)
        if not overlaps(day, today, end):
            continue
        status = event_status(town, [("p", datetime_label), ("p", venue)])
        venue = clean_text(re.split(r"[(（※]", venue, maxsplit=1)[0], 100)
        if not venue or PRIVATE_TEXT.search(venue):
            continue
        time = time_from([("p", "開催日時:" + time)])
        result.append({
            "id": "regional-" + hashlib.sha256((final + town).encode()).hexdigest()[:16],
            "title": town + "消防出初式", "municipality": town, "prefecture": "千葉県",
            "venue": venue, "time": time, "lat": None, "lng": None, "status": status,
            "sessions": [{"start": start.isoformat(), "end": finish.isoformat()} for start, finish in day],
            "details": NOTE, "activities": [], "official": final, "verifiedOn": today.isoformat(),
        })
    return result


def active_sessions(sessions, today):
    return [dict(session)
            for session in sessions if iso_day(session["end"]) >= today]


def record_changes(doc, title, blocks, latest_status, event, prior, today, *, venue, time):
    source = event["official"]
    previous = prior if prior and prior["official"] == source else None
    history = previous.get("changes", []) if previous else []
    main = next(doc.walk({"main"}), doc)
    date_rows = [text for _, text in main.text_blocks() if not CONTACT.search(text)][:260]
    texts = [text for _, text in blocks]
    schedule_facts = []
    if previous and previous["time"] != time and latest_status == "scheduled":
        # Two programs listed together do not establish an organizer time change.
        # Discard only a same-day inferred reversal corroborated by both current slots.
        slots = {time_from([("h2", "日時"), ("p", field)]) for field in find_section(blocks, DATE_HEADER)}
        if {time, previous["time"]} <= slots:
            reversal = f"開催時間を{time}から{previous['time']}に変更。"
            retained = [entry for entry in history
                        if (entry["source"], entry["dateBasis"], entry["on"], entry["summary"])
                        != (source, "confirmed", today.isoformat(), reversal)]
            if history and not retained and event["status"] == "changed":
                event["status"] = "scheduled"
            history = retained
            time = ""
    if event["status"] != "cancelled":
        changed_venue = venue if previous and comparable_venue(venue) != comparable_venue(previous["venue"]) else ""
        schedule_facts = compared_changes(previous, event, venue=changed_venue, time=time)
    facts = list(program_changes(texts).values())
    new_status = latest_status in {"cancelled", "postponed"} and (
        not previous or previous["status"] != latest_status or not history
    )
    if new_status:
        facts.insert(0, status_change(latest_status, title, texts))
    elif event["status"] == "scheduled" and previous and previous["status"] in {"cancelled", "postponed"}:
        facts.insert(0, "主催者が開催を案内。")
    entries = [change_entry(fact, source, date_rows, today) for fact in facts + schedule_facts]
    # The primary page may leave the specifics to a program document. Use its
    # own date, and keep already confirmed history if it cannot be read again.
    program_notice = latest_status == "changed" or any(re.search(r"(?:実施内容|プログラム).{0,12}変更", text) for text in texts)
    for final, rows, is_pdf in change_documents(doc, source, program_notice=program_notice):
        if not is_pdf and not any(same_title(text, title) for text in rows if len(text) <= 140):
            continue
        paragraphs = pdf_program_rows(rows) if is_pdf else rows
        for program, fact in program_changes(paragraphs).items():
            entry = change_entry(fact, final, rows, today, document=is_pdf)
            # An earlier reviewed summary can combine several programs from
            # the same edition. Keep the reviewed wording for those items.
            if any(record["source"] == final and record["on"] == entry["on"] and program in record["summary"]
                   and sum(label in record["summary"] for label in PROGRAMS) > 1 for record in history):
                continue
            entries.append(entry)
    if entries and event["status"] == "scheduled":
        event["status"] = "changed"
    if event["status"] != "scheduled":
        changes = merge_changes(history, entries)
        if changes:
            event["changes"] = changes


class RestrictedEvent(CollectionError):
    """The notice excludes visitors and supplies no identifiable public program."""


def visitor_programs(blocks):
    # Only program-specific restrictions can coexist with a public itinerary.
    restricted = r"(?:屋内式典|式典会場|式典).{0,18}(?:入場できません|入場不可|関係者のみ|団員のみ)"
    if not any(re.search(restricted, text) for _, text in blocks):
        return []
    programs = []
    current = False
    for index, (tag, text) in enumerate(blocks):
        if tag.startswith("h"):
            current = bool(DATE_HEADER.match(text.strip("<>")))
        elif DATE_HEADER.match(text):
            current = True
        if not current:
            continue
        row = re.fullmatch(r"[〇○●・]?\s*(キッズコーナー|部隊行進|車両行進|放水訓練|一斉放水|一般観覧|一般公開|車両展示):\s*(.+)", text)
        if not row:
            continue
        label, value = row.groups()
        match = TIME.match(value)
        if not match or not (start := clock_time(match)):
            continue
        remainder = re.sub(r"^\s*(?:頃)?\s*(?:~|〜|から)?\s*", "", value[match.end():])
        finish = TIME.match(remainder)
        when = start
        if finish:
            until = clock_time(finish)
            if not until or until < start:
                continue
            when += "〜" + until
            remainder = remainder[finish.end():].strip()
        venue = clean_text(remainder, 60)
        if not venue or PRIVATE_TEXT.search(venue) or not re.search(VENUE_KIND.pattern + "|道路|市道|河川敷", venue):
            continue
        following = blocks[index + 1][1] if index + 1 < len(blocks) else ""
        if re.search(r"中止|延期|入場不可|入場できません|関係者のみ", value) or (
                following.startswith("※") and re.search(r"中止|延期|入場不可|入場できません|関係者のみ", following)):
            continue
        programs.append((start, label, when, venue))
    if not programs:
        raise RestrictedEvent("no confirmed visitor venue")
    return sorted(set(programs))


def confirm(lead, prior, today, end, since=None):
    hint = min((start for start, _ in lead.sessions), key=lambda day: abs((day - today).days), default=today)
    doc, final = page(lead.url, government, since=since)
    title, blocks = official_content(doc, lead.title)
    if not title:
        return None
    programs = visitor_programs(blocks)
    if any(NOT_PUBLIC.search(text) and not (programs and "式典" in text) for _, text in blocks):
        raise RestrictedEvent("visitors excluded")
    latest_status = event_status(title, blocks)
    status = latest_status
    if (prior and prior["status"] in {"cancelled", "postponed", "changed"} and status == "scheduled"
            and not (prior["status"] == "cancelled" and re.search(r"を開催します|を実施します|を挙行", title))
            and not any(
            re.search(r"予定どおり開催|予定通り開催|延期していた.{0,20}開催|中止を撤回", text)
            for _, text in blocks)):
        status = prior["status"]
    revised_dates = amended_fields(blocks, DATE_HEADER)
    sessions = found_sessions(revised_dates or blocks, hint, today, end)
    if not sessions and lead.source == "organizerNotices" and "出初式2027" in title:
        # The organizer's hero text places this year's date directly alongside
        # the event title, on the same block as the written venue.
        fallback = {(a, b) for _, text in blocks if title_key(title) in title_key(text) and "会場:" in text
                    for a, b in dates(text, hint, allow_partial=False) if today <= a <= b <= end}
        sessions = tuple(sorted(fallback))
    if not sessions and prior and status in {"cancelled", "postponed"}:
        sessions = lead.sessions
    if not sessions:
        return None
    if lead.sessions and not any(a <= d and c <= b for a, b in sessions for c, d in lead.sessions):
        if latest_status not in {"changed", "postponed"}:
            return None
    host = urlsplit(final).hostname
    pref = region("", host) or lead.prefecture
    official_venue = venue = venue_from(amended_fields(blocks, PLACE_HEADER) or blocks)
    if not pref:
        return None
    if programs:
        official_venue = venue = "／".join(label + "：" + place for _, label, _, place in programs)
    town = lead.municipality
    if not town or town == "市区町村は公式案内":
        town = municipality(programs[0][3] if programs else venue, pref)
    town = town if town and clean_text(town, 50) else "市区町村は公式案内"
    if prior:
        if prior["municipality"] != "市区町村は公式案内":
            town = prior["municipality"]
        if not venue:
            venue = prior["venue"]
    if not venue:
        # Keep the event discoverable when its official notice confirms the event
        # but only the flyer or linked venue page provides a reliable public venue.
        venue = LOCATION_UNKNOWN
    lat = lng = None
    if prior and coordinates(prior["lat"], prior["lng"]) and (
            comparable_venue(venue) == comparable_venue(prior["venue"]) or
            status in {"cancelled", "postponed"}):
        lat, lng = prior["lat"], prior["lng"]
        venue = prior["venue"]
    elif lead.venue and comparable_venue(venue) == comparable_venue(lead.venue) and coordinates(lead.lat, lead.lng):
        lat, lng = round(lead.lat, 5), round(lead.lng, 5)
    elif venue != LOCATION_UNKNOWN and not programs:
        lat, lng = map_coordinates(doc, final, venue)
        if lat is None:
            lat, lng = geocoded_venue(blocks, venue, pref, town)
    display_title = prior["title"] if prior else clean_text(title, 140)
    if not display_title or PRIVATE_TEXT.search(display_title):
        return None
    tags = activities_for(title, blocks, status)
    if prior and status == "scheduled" and not tags:
        tags = prior["activities"]
    official_time = time = time_from(revised_dates or blocks)
    if programs:
        official_time = time = "・".join(when + label for _, label, when, _ in programs)
    if time == "開催時間は主催者案内へ" and prior and status == prior["status"] and sessions == lead.sessions:
        time = prior["time"]
    details = prior["details"] if prior and status == prior["status"] == "scheduled" and prior["details"] != STALE_NOTE else NOTE
    if lat is not None and lead.attribution and coordinates(lead.lat, lead.lng):
        details = NOTE + " 座標出典 " + lead.attribution
    event = {
        "id": prior["id"] if prior else "event-" + hashlib.sha256(final.encode()).hexdigest()[:16],
        "title": display_title, "prefecture": pref, "municipality": town, "venue": venue, "lat": lat, "lng": lng,
        "sessions": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in sessions],
        "time": time, "activities": tags, "details": details, "status": status, "official": final,
        "verifiedOn": today.isoformat(),
    }
    comparison = prior
    if prior and latest_status == "scheduled":
        # Recovering a restricted ceremony or the clipped start of an ongoing
        # exhibition corrects our listing, not the organizer's announcement.
        extended = (len(event["sessions"]) == len(prior["sessions"]) == 1
                    and event["sessions"][0]["end"] == prior["sessions"][0]["end"]
                    and event["sessions"][0]["start"] < prior["sessions"][0]["start"] <= today.isoformat())
        recovered_range = (len(event["sessions"]) == len(prior["sessions"]) == 1
                           and event["sessions"][0]["start"] <= today.isoformat()
                           and event["sessions"][0]["end"] == prior["sessions"][0]["start"] == prior["sessions"][0]["end"])
        if extended or recovered_range:
            comparison = {**prior, "sessions": event["sessions"]}
        if programs:
            old_place = prior["venue"].replace("（地図のピン）", "")
            if old_place in {venue_from(blocks), venue}:
                official_venue = ""
    record_changes(doc, title, blocks, latest_status, event, comparison, today, venue=official_venue, time=official_time)
    return event


def organizer_lead(event):
    sessions = tuple((iso_day(item["start"]), iso_day(item["end"])) for item in event["sessions"])
    return Lead("", event["title"], event["official"], sessions, event["prefecture"],
                event["municipality"], event["venue"], event["lat"], event["lng"])


def collect(previous, now, *, full=False):
    today = now.date()
    end = today + timedelta(days=WINDOW)
    checked_on = today.isoformat()
    if iso_day(previous["checkedOn"]) > today:
        raise CollectionError("previous snapshot is newer")
    tasks = {}
    since = datetime.fromisoformat(previous["generatedAt"]) if not full and previous["version"] == 2 else None
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(catalog, today, end, since)]
        jobs += [pool.submit(function, today, end) for function in (kawasaki, team, bosai, fire_calendar)]
        organizer_job = pool.submit(organizer_notices)
        data_catalog, data_kawasaki, data_team, data_bosai, fire_events = [job.result() for job in jobs]
        organizer_events = organizer_job.result()
    data_catalog.checked += data_kawasaki.checked
    data_catalog.failures += data_kawasaki.failures
    data_catalog.leads.extend(data_kawasaki.leads)
    sources = {"municipalOpenData": data_catalog, "teamBousai": data_team, "bosaiPlus": data_bosai,
               "organizerNotices": organizer_events, "fireEventCalendar": fire_events}
    seen_sources = {}
    for event in previous["events"]:
        if event["official"] in {REGIONAL_LIST, EHIME_SCHEDULE, *OFFICIAL_PDFS}:
            continue
        lead = organizer_lead(event)
        if overlaps(lead.sessions, today, end):
            tasks[lead.url] = (lead, {**event, "sessions": active_sessions(event["sessions"], today)})
    for source, result in sources.items():
        for lead in result.leads:
            seen_sources.setdefault(lead.url, set()).add(source)
            if lead.url not in tasks:
                tasks[lead.url] = (lead, None)
            else:
                existing, prior = tasks[lead.url]
                if lead.source == "municipalOpenData" and coordinates(lead.lat, lead.lng):
                    existing = replace(existing, venue=lead.venue, lat=lead.lat, lng=lead.lng, attribution=lead.attribution)
                if not existing.prefecture and lead.prefecture:
                    existing = replace(existing, prefecture=lead.prefecture)
                if not existing.municipality and lead.municipality:
                    existing = replace(existing, municipality=lead.municipality)
                tasks[lead.url] = (existing, prior)

    def review(item):
        lead, prior = item
        # Re-read unlocated venues even if the notice has not changed, so an
        # improved address parser can fill a pin for an already listed event.
        conditional = since if (prior and prior["status"] == "scheduled"
                                and coordinates(prior["lat"], prior["lng"])
                                and not ("展示" in prior["title"] and len(lead.sessions) == 1
                                         and lead.sessions[0][0] == lead.sessions[0][1])
                                and prior["time"] != "開催時間は主催者案内へ"
                                and prior.get("verifiedOn") == previous["checkedOn"] and prior["details"] != STALE_NOTE) else None
        try:
            event = confirm(lead, prior, today, end, conditional)
            if event:
                return event, True
        except RestrictedEvent:
            return None, False
        except NotModified:
            return prior, True
        except (CollectionError, ValueError, TypeError, RecursionError):
            pass
        if prior:
            return {**prior, "verifiedOn": prior.get("verifiedOn", previous["checkedOn"]), "details": STALE_NOTE}, False
        return None, False

    if not any(result.checked for name, result in sources.items() if name != "organizerNotices"):
        raise CollectionError("all discovery sources unavailable")
    reviewed = {}
    accepted = {source: set() for source in sources}
    if len(tasks) > MAX_OFFICIAL:
        raise CollectionError("source review exceeds the supported collection size")
    with ThreadPoolExecutor(max_workers=8) as pool:
        batch = list(tasks.items())
        for (url, _), (event, confirmed) in zip(batch, pool.map(review, (item for _, item in batch))):
            if not event:
                continue
            same = reviewed.get(event["official"])
            if same is None or (same["details"] == STALE_NOTE and confirmed):
                reviewed[event["official"]] = event
            if confirmed:
                for source in seen_sources.get(url, ()):
                    accepted[source].add(event["official"])
    if not reviewed and any(active_sessions(event["sessions"], today) for event in previous["events"]):
        raise CollectionError("unexpected empty collection")
    try:
        regional_events = regional_calendar(today, end)
        sources["organizerNotices"].checked += 1
        regional_count = len(regional_events)
    except CollectionError:
        regional_count = 0
        sources["organizerNotices"].failures += 1
        regional_events = [{**event, "sessions": sessions, "details": STALE_NOTE} for event in previous["events"]
                           if event["official"] == REGIONAL_LIST and (sessions := active_sessions(event["sessions"], today))]
    pdf_events, pdf_checked, pdf_failures = official_pdf_events(today, end, previous)
    sources["organizerNotices"].checked += pdf_checked
    sources["organizerNotices"].failures += pdf_failures
    pdf_verified = sum(event["details"] != STALE_NOTE for event in pdf_events)
    regional_count += pdf_verified
    events = deduplicate((*reviewed.values(), *regional_events, *pdf_events))
    if len(events) > MAX_EVENTS:
        raise CollectionError("event listing exceeds supported size")
    published_urls = {event["official"] for event in events}
    regional_published = sum(event["official"] in {REGIONAL_LIST, EHIME_SCHEDULE, *OFFICIAL_PDFS} and event["details"] != STALE_NOTE
                             for event in events) if regional_count else 0
    metrics = {}
    for source, result in sources.items():
        metrics[source] = {
            "state": result.state,
            "checked": result.checked,
            "candidates": len({lead.url for lead in result.leads}) + (regional_count if source == "organizerNotices" else 0),
            "accepted": len(accepted[source] & published_urls) + (regional_published if source == "organizerNotices" else 0),
        }
    return {"version": 2, "checkedOn": checked_on, "generatedAt": now.isoformat(timespec="seconds"),
            "sources": metrics, "events": events}


def deduplicate(events):
    by_fact = {}
    for event in events:
        key = title_key(event["title"])
        if re.search(r"出初(?:観閲)?式", key):
            name = event["municipality"]
            prefix = name if name and name in key else key.split("出初", 1)[0]
            key = re.sub(r"消防(?:局|本部)?$", "", prefix) + "出初"
        fact = (event["prefecture"], key, event["sessions"][0]["start"])
        current = by_fact.get(fact)
        score = lambda row: (
            row["status"] in {"cancelled", "postponed"},
            row["details"] != STALE_NOTE,
            row["venue"] != LOCATION_UNKNOWN,
            row["lat"] is not None,
            bool(row["activities"]),
        )
        if current is None or score(event) > score(current):
            by_fact[fact] = event
    return sorted(by_fact.values(), key=lambda event: (event["sessions"][0]["start"], event["id"]))


def event_delta(old, new):
    def snapshot(data):
        return {event["id"]: {key: value for key, value in event.items() if key != "verifiedOn"}
                for event in data["events"]}
    before, after = snapshot(old), snapshot(new)
    return (
        len(after.keys() - before.keys()),
        sum(before[key] != after[key] for key in before.keys() & after.keys()),
        len(before.keys() - after.keys()),
    )


def apply_reviewed_venues(data, reviews):
    for event in data["events"]:
        review = reviews.get(event["id"])
        if not review or event["lat"] is not None:
            continue
        original = (event["official"], event["sessions"], event["venue"], event["status"])
        confirmed = (review["official"], review["sessions"], review["sourceVenue"], review["status"])
        if original != confirmed:
            continue
        location = {field: review[field] for field in ("venue", "municipality", "lat", "lng")}
        source = safe_url(review["positionSource"],
                          lambda host: official_host(host) or host in VENUE_POSITION_HOSTS, query=True)
        if not coordinates(location["lat"], location["lng"]) or not source:
            raise ValueError("invalid reviewed venue position or source")
        event.update(location)


def apply_reviewed_changes(data, reviews):
    for event in data["events"]:
        review = reviews.get(event["id"])
        if (not review or event["official"] != review["official"] or event["sessions"] != review["sessions"]
                or event["verifiedOn"] > review["verifiedOn"] or data["checkedOn"] < review["verifiedOn"]):
            continue
        if event["status"] not in {review["previousStatus"], review["status"]}:
            continue
        event.update((field, review[field]) for field in ("status", "verifiedOn", "changes"))
        if event["status"] in {"cancelled", "postponed"}:
            event["activities"] = []
            event["details"] = NOTE


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous-file", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--keep-current-feed", action="store_true")
    parser.add_argument("--changes-output", type=Path)
    args = parser.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        output = args.output.resolve()
        if output.is_relative_to(root) or output.exists():
            raise CollectionError("unsafe collection output")
        if args.previous_file:
            old = args.previous_file.read_bytes()
        else:
            old, final, _ = fetch(PREVIOUS, lambda host: host == "bousai-wx-lab.github.io", kinds={"application/json", "text/plain"}, limit=MAX_BYTES)
            if final != PREVIOUS:
                raise CollectionError("previous published URL changed")
        previous = validate_feed(old, initial=True)
        if args.keep_current_feed:
            data = validate_feed(old)
            apply_reviewed_changes(data, json.loads(REVIEWED_CHANGES.read_bytes()))
        else:
            data = collect(previous, datetime.now(JAPAN), full=args.full)
        reviews = json.loads(REVIEWED_VENUES.read_bytes())
        apply_reviewed_venues(data, reviews)
        added, changed, removed = event_delta(previous, data)
        if args.keep_current_feed and not changed:
            payload = old
        else:
            payload = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
            validate_feed(payload)
        if args.changes_output:
            changes_output = args.changes_output.resolve()
            if changes_output.is_relative_to(root) or not changes_output.is_file():
                raise CollectionError("unsafe workflow output")
        should_publish = args.keep_current_feed or args.full or bool(added or changed or removed)
        output.write_bytes(payload)
        if args.changes_output:
            with changes_output.open("a", encoding="utf-8") as handle:
                handle.write("publish=" + ("true" if should_publish else "false") + "\n")
        print(f"EVENT_FEED_OK events={len(data['events'])} collected={data['checkedOn']} added={added} changed={changed} removed={removed}")
        for key, source in data["sources"].items():
            print(f"{key} {source['state']} checked={source['checked']} candidates={source['candidates']} accepted={source['accepted']}")
    except (OSError, ValueError, CollectionError, KeyError, TypeError, RecursionError):
        raise SystemExit("EVENT_FEED_REJECTED: collection or publication data did not pass validation") from None


if __name__ == "__main__":
    main()
