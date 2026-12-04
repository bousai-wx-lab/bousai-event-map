"""Public event feed contract shared by collection and Pages packaging."""

from __future__ import annotations

from datetime import date, datetime
import json
import re
import unicodedata
from urllib.parse import unquote, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import privacy_gate

JAPAN = ZoneInfo("Asia/Tokyo")
MAX_BYTES = 900_000
MAX_EVENTS = 1000
PREFECTURES = tuple(
    "北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 "
    "新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 "
    "奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 "
    "長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県".split()
)
LEGACY_OFFICIAL = {
    "www.city.chiba.jp": "千葉県",
    "www.town.shimizu.shizuoka.jp": "静岡県",
    "www.city.kanazawa.ishikawa.jp": "石川県",
    "www.city.machida.tokyo.jp": "東京都",
    "www.city.miyazaki.miyazaki.jp": "宮崎県",
    "www.city.kobe.lg.jp": "兵庫県",
    "www.city.oyama.tochigi.jp": "栃木県",
    "www.city.zentsuji.kagawa.jp": "香川県",
    "www.city.kawasaki.jp": "神奈川県",
    "eventapp.city.kawasaki.jp": "神奈川県",
    "www.city.matsuyama.ehime.jp": "愛媛県",
    "www.city.moriguchi.osaka.jp": "大阪府",
    "www.city.nagoya.jp": "愛知県",
    "www.city.sapporo.jp": "北海道",
    "www.city.oita.oita.jp": "大分県",
    "www.city.ohtawara.tochigi.jp": "栃木県",
    "www.city.toyonaka.osaka.jp": "大阪府",
    "www.city.sendai.jp": "宮城県",
    "www.city.kumamoto.jp": "熊本県",
    "www.city.saitama.lg.jp": "埼玉県",
    "www.city.niigata.lg.jp": "新潟県",
    "www.city.hamamatsu.shizuoka.jp": "静岡県",
    "www.city.okayama.jp": "岡山県",
    "www.yokohama-dezome.jp": "神奈川県",
    "www.city.amagasaki.hyogo.jp": "兵庫県",
    "www.pref.kanagawa.jp": "神奈川県",
    "www.ehime-syokyou119.jp": "愛媛県",
    "bosaifea.com": "東京都",
    "www.city.kyoto.lg.jp": "京都府",
    "www.pref.shizuoka.jp": "静岡県",
    "www.pref.miyagi.jp": "宮城県",
}
CATALOGS = {"search.ckan.jp", "data.bodik.jp", "data.data4citizen.jp", "yamaguchi-opendata.jp"}
BASE_SOURCES = {"municipalOpenData", "teamBousai", "bosaiPlus"}
SOURCES = BASE_SOURCES | {"organizerNotices", "fireEventCalendar"}
ACTIVITIES = {
    "earthquake", "gear", "food", "vehicleRide", "vehicleShow", "firefighting",
    "firstAid", "drill", "workshop",
}
STATUS = {"scheduled", "changed", "cancelled", "postponed"}
PERSONAL = re.compile(
    r"@|[\w.+%-]+\s*[＠]|(?:\+81|(?<!\d)0\d{1,4})[\s()‐‑－ー-]+\d{2,4}[\s()‐‑－ー-]+\d{3,4}"
    r"|(?<!\d)0[5789]0\d{8}(?!\d)|〒|(?:氏名|携帯番号|電話番号|メールアドレス|担当者)\s*[:：]"
    r"|(?:自宅|個人宅|私邸|携帯電話)|(?:[a-z0-9._-]+[/\\]){2,}", re.I
)
EVENT_FIELDS = {
    "id", "title", "prefecture", "municipality", "venue", "lat", "lng",
    "sessions", "time", "activities", "details", "status", "official",
}
SOURCE_FIELDS = {"state", "checked", "candidates", "accepted"}
NOTE = "参加条件や開催直前の変更は、主催者の案内をご確認ください。"
STALE_NOTE = "今回の更新では、主催者の最新告知を再確認できませんでした。"


def jp_today() -> date:
    return datetime.now(JAPAN).date()


def official_host(host: str) -> bool:
    return host.endswith((".lg.jp", ".go.jp")) or host in LEGACY_OFFICIAL


def public_path(path: str) -> bool:
    for _ in range(3):
        path = unquote(path)
    return bool(
        path.startswith("/") and len(path) <= 240
        and re.fullmatch(r"/[\w./~(),!\-]*", path)
        and "//" not in path and ".." not in path.split("/")
        and not re.search(r"(?:^|/)(?:admin|wp-admin|login|contact|inquiry|private)(?:/|\.|$)", path, re.I)
    )


def safe_url(value: str, allowed, *, query: bool = False) -> str:
    if not isinstance(value, str) or len(value) > 1500 or re.search(r"[\x00-\x20\\]", value):
        return ""
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        if (parsed.scheme != "https" or not host or parsed.netloc != host
                or not re.fullmatch(r"[a-z0-9.-]+", host) or not allowed(host)
                or not public_path(parsed.path or "/")):
            return ""
        return urlunsplit(("https", host, parsed.path or "/", parsed.query if query else "", ""))
    except ValueError:
        return ""


def clean_text(value: str, limit: int) -> str:
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    if (not 1 <= len(value) <= limit or PERSONAL.search(value)
            or any(c in value for c in "<>{}\\") or any(unicodedata.category(c).startswith("C") for c in value)):
        return ""
    return value


def iso_day(value: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid date")
    return date.fromisoformat(value)


def coordinates(lat, lng) -> bool:
    return type(lat) in {int, float} and type(lng) in {int, float} and 20 <= lat <= 46 and 122 <= lng <= 154


def validate_feed(payload: bytes, *, initial: bool = False) -> dict:
    if len(payload) > MAX_BYTES:
        raise ValueError("event feed too large")

    def unique_pairs(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise ValueError("duplicate data field")
        return result

    data = json.loads(payload, object_pairs_hook=unique_pairs)
    if not isinstance(data, dict) or type(data.get("version")) is not int:
        raise ValueError("invalid event feed")
    version = data["version"]
    keys = {"version", "checkedOn", "events"}
    if version == 2:
        keys |= {"generatedAt", "sources"}
    elif version != 1 or not initial:
        raise ValueError("invalid event feed version")
    if set(data) != keys:
        raise ValueError("invalid event feed shape")
    checked = iso_day(data["checkedOn"])
    if version == 2:
        timestamp = datetime.fromisoformat(data["generatedAt"])
        if timestamp.tzinfo is None or timestamp.astimezone(JAPAN).date() != checked:
            raise ValueError("invalid event feed timestamp")
        if set(data["sources"]) not in (BASE_SOURCES, BASE_SOURCES | {"organizerNotices"}, SOURCES):
            raise ValueError("missing collection source")
        for record in data["sources"].values():
            if not isinstance(record, dict) or set(record) != SOURCE_FIELDS or record["state"] not in {"ok", "partial", "unavailable"}:
                raise ValueError("invalid source status")
            if any(type(record[key]) is not int or not 0 <= record[key] <= 10000 for key in SOURCE_FIELDS - {"state"}):
                raise ValueError("invalid source count")
            if record["accepted"] > record["candidates"]:
                raise ValueError("invalid accepted count")
    if not isinstance(data["events"], list) or len(data["events"]) > MAX_EVENTS:
        raise ValueError("invalid event count")
    ids = set()
    sanitized = []
    official_urls = set()
    for event in data["events"]:
        expected = EVENT_FIELDS | ({"verifiedOn"} if version == 2 else set())
        if not isinstance(event, dict) or set(event) - {"changes"} != expected:
            raise ValueError("invalid event fields")
        event_id = event["id"]
        if not isinstance(event_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", event_id) or len(event_id) > 90 or event_id in ids:
            raise ValueError("invalid event ID")
        ids.add(event_id)
        if event["prefecture"] not in PREFECTURES or event["status"] not in STATUS:
            raise ValueError("invalid event region or status")
        for field, limit in (("title", 140), ("venue", 140), ("municipality", 50), ("time", 80), ("details", 200)):
            value = event[field]
            if not isinstance(value, str) or not clean_text(value, limit):
                raise ValueError("invalid display text")
            sanitized.append(unicodedata.normalize("NFKC", value))
        url = event["official"]
        if not isinstance(url, str) or not url or safe_url(url, official_host) != url:
            raise ValueError("invalid organizer URL")
        official_urls.add(url)
        # Inspect decoded paths independently of the permitted host.
        sanitized.append(unquote(urlsplit(url).path))
        if not coordinates(event["lat"], event["lng"]) and (event["lat"], event["lng"]) != (None, None):
            raise ValueError("invalid event coordinates")
        sessions = event["sessions"]
        if not isinstance(sessions, list) or not 1 <= len(sessions) <= 50:
            raise ValueError("invalid event sessions")
        previous = None
        for session in sessions:
            if not isinstance(session, dict) or set(session) != {"start", "end"}:
                raise ValueError("invalid event session")
            start, end = iso_day(session["start"]), iso_day(session["end"])
            if (end < start or (end - start).days > 366 or (previous and start <= previous)
                    or (version == 2 and set(data["sources"]) == SOURCES and start < checked)):
                raise ValueError("invalid event date interval")
            previous = end
        tags = event["activities"]
        if not isinstance(tags, list) or len(tags) != len(set(tags)) or not set(tags) <= ACTIVITIES:
            raise ValueError("invalid activity list")
        if version == 2 and iso_day(event["verifiedOn"]) > checked:
            raise ValueError("invalid official verification date")
        if "changes" in event:
            changes = event["changes"]
            if event["status"] == "scheduled" or not isinstance(changes, list) or not 1 <= len(changes) <= 5:
                raise ValueError("invalid event changes")
            last = checked
            for change in changes:
                if not isinstance(change, dict) or set(change) != {"on", "dateBasis", "summary", "source"}:
                    raise ValueError("invalid event change fields")
                on = iso_day(change["on"])
                summary = change["summary"]
                source = change["source"]
                if (on > last or change["dateBasis"] not in {"announced", "changed", "confirmed", "updated"}
                        or not isinstance(summary, str) or not clean_text(summary, 240)
                        or not source or safe_url(source, official_host) != source):
                    raise ValueError("invalid event change")
                last = on
                official_urls.add(source)
                sanitized.extend((unicodedata.normalize("NFKC", summary), unquote(urlsplit(source).path)))
    # Keep text scanning strict. The only network URLs are structured organizer
    # fields, checked above against organizer hosts and decoded paths.
    safe_bytes = payload.decode()
    for url in official_urls:
        safe_bytes = safe_bytes.replace(json.dumps(url), '"[verified official URL]"')
    if privacy_gate.scan_text("event feed", safe_bytes + "\n" + "\n".join(sanitized), set(), set(), scan_browser_apis=False):
        raise ValueError("event feed privacy check failed")
    return data
