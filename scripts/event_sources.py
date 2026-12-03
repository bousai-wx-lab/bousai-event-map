"""Bounded discovery from public event indexes and licensed municipal datasets."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass, field
from datetime import date, timedelta
from html.parser import HTMLParser
from http.client import HTTPException
import io
import json
import re
import unicodedata
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from event_feed import CATALOGS, LEGACY_OFFICIAL, PREFECTURES, official_host, safe_url

TEAM = "https://bosaijapan.jp/event/"
BOSAI = "https://bosai-plus.info/event-calendar/"
CATALOG = "https://search.ckan.jp/backend/api/package_search"
KAWASAKI = "https://eventapp.city.kawasaki.jp/data/api/v1/events"
KEYWORDS = re.compile(r"防災|減災|防火|消防|地震体験|水防訓練|避難訓練|避難生活|救命講習|災害伝承")
LICENSE = re.compile(r"^(?:cc[-_ ]?by|cc0|pdl)(?:[-_ .]?(?:\d|jp|intl))*$", re.I)
HTML_TYPE = {"text/html", "application/xhtml+xml"}
SKIP_ELEMENTS = {"head", "script", "style", "header", "footer", "nav", "aside", "svg", "noscript"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "wbr"}
DATE_PATTERN = re.compile(
    r"(?:(?:(20\d{2})年?[/\.\-]?|令和\s*(\d{1,2}|元)年)\s*)?"
    r"(1[0-2]|0?[1-9])\s*([月/\.\-])\s*(3[01]|[12]\d|0?[1-9])(日|(?![\d]))"
)
DATE_HEADER = re.compile(r"^(?:[0-9]+[.、)）]\s*|【[^】]{0,15}】\s*)?(?:開催(?:日(?:時|程)?|時間|期間)|実施(?:日(?:時|程)?|時間|期間)|(?:訓練|イベント)?日時|日程|とき|期日|日時・会場)(?=$|[・：: 　\d（(令])")
PLACE_HEADER = re.compile(r"^(?:[0-9]+[.、)）]\s*|【[^】]{0,15}】\s*)?(?:開催(?:場所|会場)|実施(?:場所|会場)|訓練会場|会場|場所|ところ|施設名)(?=$|[：: 　])")
REGIONS = (
    "hokkaido aomori iwate miyagi akita yamagata fukushima ibaraki tochigi gunma saitama chiba tokyo kanagawa "
    "niigata toyama ishikawa fukui yamanashi nagano gifu shizuoka aichi mie shiga kyoto osaka hyogo "
    "nara wakayama tottori shimane okayama hiroshima yamaguchi tokushima kagawa ehime kochi fukuoka saga "
    "nagasaki kumamoto oita miyazaki kagoshima okinawa"
).split()
CODE_TO_PREF = {str(index).zfill(2): pref for index, pref in enumerate(PREFECTURES, 1)}
REGION_TO_PREF = dict(zip(REGIONS, PREFECTURES))
CITY_HOSTS = {
    "www.city.oyama.tochigi.jp": "栃木県",
    "www.city.zentsuji.kagawa.jp": "香川県",
    "www.city.kawasaki.jp": "神奈川県",
    "eventapp.city.kawasaki.jp": "神奈川県",
    "www.city.matsuyama.ehime.jp": "愛媛県",
    "www.city.moriguchi.osaka.jp": "大阪府",
    "www.town.shimamoto.lg.jp": "大阪府",
    "www.city.utunomiya.tochigi.jp": "栃木県",
    "www.city.utsunomiya.lg.jp": "栃木県",
    "www.town.saitama-ina.lg.jp": "埼玉県",
    "www.city.nagoya.jp": "愛知県",
    "www.city.sapporo.jp": "北海道",
}
HOST_REGIONS = {
    "kisarazu": "千葉県", "bunkyo": "東京都", "fukuoka": "福岡県", "munakata": "福岡県",
    "yokohama": "神奈川県", "machida": "東京都", "edogawa": "東京都", "hannan": "大阪府",
    "kadoma": "大阪府", "neyagawa": "大阪府", "kawasaki": "神奈川県", "kanazawa": "石川県",
}
MUNI_NAME = re.compile(r"^([\u3400-\u9fff々ぁ-ヶー]{1,12}市(?:[\u3400-\u9fff々ぁ-ヶー]{1,10}区)?|[\u3400-\u9fff々ぁ-ヶー]{1,12}[区町村])$")
ATTR_NAME = re.compile(r"([\u3400-\u9fff々ぁ-ヶー]{1,9}市(?:[\u3400-\u9fff々ぁ-ヶー]{1,8}区)?|[\u3400-\u9fff々ぁ-ヶー]{1,9}[区町村])")


def government(host):
    return official_host(host)


def source_host(host):
    return government(host) or host in CATALOGS


class CollectionError(Exception):
    pass


class ApprovedRedirect(HTTPRedirectHandler):
    max_redirections = 4

    def __init__(self, allowed, query):
        self.allowed = allowed
        self.query = query

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirect = safe_url(newurl, self.allowed, query=self.query)
        if not redirect:
            raise CollectionError("unapproved redirect")
        return super().redirect_request(req, fp, code, msg, headers, redirect)


def fetch(url, allowed, *, query=False, kinds=None, limit=2_500_000):
    url = safe_url(url, allowed, query=query)
    if not url:
        raise CollectionError("unapproved collection endpoint")
    opener = build_opener(ProxyHandler({}), ApprovedRedirect(allowed, query))
    try:
        request = Request(url, headers={"User-Agent": "BousaiEventMap/1.0", "Accept-Language": "ja"})
        with opener.open(request, timeout=8) as response:
            content_type = response.headers.get_content_type()
            if kinds and content_type not in kinds:
                raise CollectionError("unexpected source content type")
            payload = response.read(limit + 1)
            if len(payload) > limit or not payload:
                raise CollectionError("unexpected source size")
            return payload, response.geturl(), response.headers.get_content_charset()
    except (OSError, ValueError, HTTPException) as error:
        raise CollectionError("source request failed") from error


def decode(payload, charset=None):
    for encoding in dict.fromkeys(("utf-8-sig", charset, "cp932", "euc-jp")):
        if encoding:
            try:
                return payload.decode(encoding)
            except (UnicodeError, LookupError):
                continue
    raise CollectionError("source encoding unavailable")


def norm(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split())


@dataclass
class Element:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)

    def walk(self, tags=None):
        if tags is None or self.tag in tags:
            yield self
        for node in self.children:
            if isinstance(node, Element):
                yield from node.walk(tags)

    def text(self):
        return norm(" ".join(item if isinstance(item, str) else item.text() for item in self.children))

    def has_class(self, name):
        return name in self.attrs.get("class", "").split()

    def text_blocks(self):
        tags = {"h1", "h2", "h3", "h4", "h5", "p", "li", "tr", "dt", "dd", "th", "td", "div"}
        for node in self.walk(tags):
            if any(child.tag in tags for child in list(node.walk(tags))[1:]) and node.tag in {"li", "div"}:
                continue
            if node.tag == "tr" and any(child.tag == "td" for child in node.walk({"td"})):
                # Preserve the separation between table fields, including labels.
                continue
            raw = node.text()
            if raw and len(raw) <= 3500:
                yield node.tag, raw


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        if len(self.stack) >= 90:
            raise CollectionError("markup nested too deeply")
        node = Element(tag, {key: value or "" for key, value in attrs})
        if tag not in SKIP_ELEMENTS:
            self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def page(url, allowed):
    payload, final, charset = fetch(url, allowed, kinds=HTML_TYPE)
    parser = PageParser()
    parser.feed(decode(payload, charset))
    return parser.root, final


def links(node, base):
    for a in node.walk({"a"}):
        href = a.attrs.get("href")
        if href:
            yield a.text(), urljoin(base, href)


def dates(value, hint, *, allow_partial=True):
    value = norm(value)
    matches = []
    for match in DATE_PATTERN.finditer(value):
        year, era, month, kind, day, end = match.groups()
        if not year and not era and (not allow_partial or (kind != "月" and end != "日")):
            continue
        if kind == "月" and end != "日":
            continue
        if match.start() and value[match.start() - 1].isdigit():
            continue
        mm, dd = int(month), int(day)
        if year:
            yyyy = int(year)
        elif era:
            yyyy = 2018 + (1 if era == "元" else int(era))
        else:
            yyyy = min((hint.year - 1, hint.year, hint.year + 1),
                       key=lambda y: abs((y - hint.year) * 372 + (mm - hint.month) * 31 + dd - hint.day))
        try:
            matches.append((date(yyyy, mm, dd), match.start(), match.end()))
        except ValueError:
            continue
    sessions = []
    for index, (day, start_pos, end_pos) in enumerate(matches):
        if index:
            before, _, prior_end = matches[index - 1]
            offset = value[prior_end:start_pos]
            if day >= before and re.fullmatch(r"\s*(?:[（(][月火水木金土日祝・ ]+[）)]\s*)?(?:〜|~|～|から|–|－)\s*", offset):
                sessions[-1] = (sessions[-1][0], day)
                continue
        tail = value[end_pos:(matches[index + 1][1] if index + 1 < len(matches) else len(value))]
        abbreviated = re.match(r"\s*(?:[（(][月火水木金土日祝・ ]+[）)]\s*)?(?:〜|~|～|から)\s*(3[01]|[12]\d|0?[1-9])日", tail)
        if abbreviated:
            try:
                finish = day.replace(day=int(abbreviated.group(1)))
                if finish >= day:
                    sessions.append((day, finish))
                    continue
            except ValueError:
                pass
        sessions.append((day, day))
    return sessions


def region(text, host=""):
    text = norm(text)
    for pref in PREFECTURES:
        if text.startswith(pref) or re.search(rf"(?:^|[（(　\s]){pref}", text):
            return pref
    if host in CITY_HOSTS or host in LEGACY_OFFICIAL:
        return CITY_HOSTS.get(host) or LEGACY_OFFICIAL[host]
    for part in host.split("."):
        if part in REGION_TO_PREF or part in HOST_REGIONS:
            return HOST_REGIONS.get(part) or REGION_TO_PREF[part]
    return ""


def municipality(text, pref=""):
    value = norm(text)
    if pref and value.startswith(pref):
        value = value[len(pref):].lstrip()
    value = re.split(r"[\s:：・、(（]", value, 1)[0]
    if MUNI_NAME.fullmatch(value):
        return value
    match = ATTR_NAME.match(value)
    return match.group() if match else ""


def overlaps(intervals, today, end):
    return any(start <= end and finish >= today and (finish - start).days <= 366 for start, finish in intervals)


@dataclass(frozen=True)
class Lead:
    source: str
    title: str
    url: str
    sessions: tuple
    prefecture: str = ""
    municipality: str = ""
    venue: str = ""
    lat: float | None = None
    lng: float | None = None
    attribution: str = ""


@dataclass
class Discovery:
    leads: list = field(default_factory=list)
    checked: int = 0
    failures: int = 0

    @property
    def state(self):
        if self.failures and not self.checked:
            return "unavailable"
        return "partial" if self.failures else "ok"


def team(today, end):
    result = Discovery()
    try:
        doc, final = page(TEAM, lambda host: host == "bosaijapan.jp")
        sections = [el for el in doc.walk({"section"}) if el.has_class("event-list")]
        if not sections:
            raise CollectionError("event index structure unavailable")
        result.checked = 1
        for section in sections:
            title = next((h.text() for h in section.walk({"h2"})), "")
            rows = [[td.text() for td in row.walk({"td"})] for row in section.walk({"tr"})]
            cells = [cell for row in rows for cell in row]
            if len(cells) < 3:
                continue
            organization, calendar, venue = cells[:3]
            sessions = dates(calendar, today)
            if not title or not overlaps(sessions, today, end):
                continue
            for _, href in links(section, final):
                official = safe_url(href, government)
                if official:
                    host = urlsplit(official).hostname
                    pref = region(organization, host) or region(venue)
                    result.leads.append(Lead("teamBousai", title, official, tuple(sessions),
                                             pref, municipality(organization, pref)))
    except CollectionError:
        result.failures += 1
    return result


def bosai(today, end):
    result = Discovery()
    allowed = lambda host: host == "bosai-plus.info"
    try:
        root, final = page(BOSAI, allowed)
        result.checked += 1
    except CollectionError:
        result.failures += 1
        return result
    pages = [(root, final)]
    following_months = set()
    month = today.replace(day=1)
    while month <= end:
        following_months.add((month.year, month.month))
        month = (month + timedelta(days=32)).replace(day=1)
    index_links = list(links(root, final))
    index_links.extend(("", BOSAI + f"{year % 100:02d}{month:02d}-event/")
                       for year, month in sorted(following_months)[:3])
    for _, link in index_links:
        match = re.fullmatch(r"/event-calendar/(\d\d)(0[1-9]|1[0-2])-event/?", urlsplit(link).path)
        if not match or not safe_url(link, allowed):
            continue
        year, month = 2000 + int(match.group(1)), int(match.group(2))
        if (year, month) not in following_months:
            continue
        following_months.remove((year, month))
        try:
            pages.append(page(link, allowed))
            result.checked += 1
        except CollectionError:
            result.failures += 1
    unique_leads = {}
    for doc, final in pages:
        if not any(doc.walk({"tr"})):
            continue
        headings = " ".join(h.text() for h in doc.walk({"h1"}))
        month_match = re.search(r"(20\d{2})年\s*(\d{1,2})月.{0,20}イベント", headings)
        match = re.fullmatch(r"/event-calendar/(\d\d)(0[1-9]|1[0-2])-event/?", urlsplit(final).path)
        if month_match:
            year, month = map(int, month_match.groups())
        elif match:
            year, month = 2000 + int(match.group(1)), int(match.group(2))
        else:
            result.failures += 1
            continue
        for row in doc.walk({"tr"}):
            cells = list(row.walk({"td"}))
            if len(cells) < 3 or not cells[0].text().isdigit():
                continue
            try:
                day = date(year, month, int(cells[0].text()))
            except ValueError:
                continue
            if not today <= day <= end:
                continue
            text = cells[2].text()
            pref = region(text)
            for label, url in links(cells[2], final):
                official = safe_url(url, government)
                if not official or urlsplit(official).path.lower().endswith((".pdf", ".xlsx", ".docx")):
                    continue
                quoted = re.search(r"「(.+?)」", label)
                title = quoted.group(1) if quoted else label
                if not KEYWORDS.search(title):
                    continue
                host = urlsplit(official).hostname
                found = region("", host) or pref
                old = unique_leads.get(official)
                if old:
                    unique_leads[official] = Lead(old.source, old.title, old.url,
                        tuple(sorted(set(old.sessions) | {(day, day)})), old.prefecture or found, old.municipality)
                else:
                    unique_leads[official] = Lead("bosaiPlus", title, official, ((day, day),), found, municipality(text, found))
    result.leads = list(unique_leads.values())
    return result


def number(raw):
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def open_data_url(url):
    return safe_url(url, source_host, query=True)


def kawasaki(today, end):
    result = Discovery()
    for page_no in range(1, 9):
        args = urlencode({"page": page_no, "format": "JSON", "from": today.isoformat(), "to": end.isoformat()})
        try:
            payload, _, _ = fetch(KAWASAKI + "?" + args, government, query=True)
            data = json.loads(payload)
            records = data["event_data"]
            total = int(data["total_pages"])
            if not isinstance(records, list):
                raise CollectionError("invalid municipal records")
            result.checked += 1
        except (CollectionError, ValueError, KeyError, TypeError):
            result.failures += 1
            break
        for row in records:
            if not isinstance(row, dict):
                continue
            title = norm(row.get("title"))
            if not KEYWORDS.search(title):
                continue
            dates_found = [interval for item in row.get("date_list") or [] if isinstance(item, dict)
                           for interval in dates(item.get("date"), today, allow_partial=False)]
            if not overlaps(dates_found, today, end):
                continue
            urls = [row.get("open_url")]
            urls += [item.get("rel_url") for item in row.get("rel_list") or [] if isinstance(item, dict)]
            for url in urls[:5]:
                if official := safe_url(url, government):
                    result.leads.append(Lead("municipalOpenData", title, official, tuple(dates_found),
                                             "神奈川県", municipality(norm(row.get("place_adr")), "神奈川県") or "川崎市", norm(row.get("place")),
                                             number(row.get("place_lat")), number(row.get("place_lon")),
                                             "川崎市イベント情報API（CC BY 2.1 JP）"))
        if page_no >= total:
            break
    else:
        result.failures += 1
    return result


def pick(row, *names):
    return next((norm(row[name]) for name in names if row.get(name)), "")


def read_dataset(resource, owner, today, end):
    payload, _, charset = fetch(resource, source_host, query=True)
    rows = csv.DictReader(io.StringIO(decode(payload, charset)))
    if not rows.fieldnames or not any(key in rows.fieldnames for key in {"イベント名", "タイトル", "event_name", "催し名"}):
        raise CollectionError("municipal event columns unavailable")
    codelabel = re.search(r"(?:^|:)(\d{2})\d{3,}", owner[0])
    leads = []
    for row in rows:
        title = pick(row, "イベント名", "タイトル", "event_name", "催し名")
        description = pick(row, "概要", "説明", "内容", "summary", "description", "キーワード")
        if not title or not KEYWORDS.search(title + " " + description):
            continue
        start_text = pick(row, "開始日", "開催日", "開催日(システム用)", "開催日（システム用）", "start_date")
        end_text = pick(row, "終了日", "end_date")
        sessions = dates(start_text + ("〜" + end_text if end_text else ""), today, allow_partial=False)
        if not overlaps(sessions, today, end):
            continue
        official = next((url for field in ("コンテンツURL", "URL", "詳細URL", "content_url", "event_url", "url")
                         if (url := safe_url(pick(row, field), government))), "")
        if not official:
            continue
        local_name = pick(row, "地方公共団体名", "市区町村名", "所在地_市区町村", "seat_city") or owner[1]
        area = pick(row, "所在地_都道府県", "都道府県名", "都道府県", "seat_prefecture")
        code = pick(row, "全国地方公共団体コード", "local_government_code")
        pref = (region(area or local_name, urlsplit(official).hostname)
                or CODE_TO_PREF.get(code[:2], "")
                or (CODE_TO_PREF.get(codelabel.group(1), "") if codelabel else ""))
        leads.append(Lead("municipalOpenData", title, official, tuple(sessions), pref, municipality(local_name, pref)))
    return leads


def catalog(today, end):
    result = Discovery()
    datasets = {}
    for query in ('title:"イベント一覧"', 'title:"イベント情報"', 'title:"防災イベント"'):
        args = urlencode({"q": query, "sort": "metadata_modified desc", "rows": 45})
        try:
            payload, _, _ = fetch(CATALOG + "?" + args, source_host, query=True)
            packages = json.loads(payload)["result"]["results"]
            if not isinstance(packages, list):
                raise CollectionError("invalid catalog result")
            result.checked += 1
        except (CollectionError, KeyError, ValueError, TypeError):
            result.failures += 1
            continue
        for package in packages:
            if not isinstance(package, dict):
                continue
            raw_id = norm(package.get("xckan_id") or package.get("name"))
            stamp = norm(package.get("xckan_last_updated") or package.get("metadata_modified"))
            if stamp[:10] < (today - timedelta(days=275)).isoformat():
                continue
            license_id = norm(package.get("license_id"))
            if not LICENSE.fullmatch(license_id):
                continue
            organization = package.get("organization") or {}
            owner = norm(organization.get("title")) if isinstance(organization, dict) else ""
            csvs = [res for res in package.get("resources") or [] if isinstance(res, dict)
                    and norm(res.get("format")).casefold() == "csv" and open_data_url(res.get("url"))]
            if csvs and raw_id:
                recent = max(csvs, key=lambda res: norm(res.get("last_modified") or res.get("created") or res["url"]))
                datasets[raw_id] = (stamp, recent["url"], (raw_id, owner))
    recent = sorted(datasets.values(), reverse=True)
    rotating = recent[14:]
    if rotating:
        pivot = (today.toordinal() * 12) % len(rotating)
        recent = recent[:14] + rotating[pivot:] + rotating[:pivot]
    selected = [(url, owner) for _, url, owner in recent[:26]]

    def attempt(item):
        try:
            return read_dataset(*item, today, end)
        except (CollectionError, csv.Error, TypeError, ValueError, UnicodeError):
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        for response in pool.map(attempt, selected):
            if response is None:
                result.failures += 1
            else:
                result.checked += 1
                result.leads.extend(response)
    return result
