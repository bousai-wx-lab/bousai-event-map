"""Bounded discovery from public event indexes and licensed municipal datasets."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass, field
from datetime import date, timedelta, timezone
from html.parser import HTMLParser
from email.utils import format_datetime
from http.client import HTTPException
import io
import json
import re
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from event_feed import CATALOGS, LEGACY_OFFICIAL, PREFECTURES, official_host, safe_url

TEAM = "https://bosaijapan.jp/event/"
BOSAI = "https://bosai-plus.info/event-calendar/"
CATALOG = "https://search.ckan.jp/backend/api/package_search"
KAWASAKI = "https://eventapp.city.kawasaki.jp/data/api/v1/events"
KEYWORDS = re.compile(r"防災|減災|防火|消防|出初(?:め)?式|地震体験|水防訓練|避難訓練|避難生活|救命講習|災害伝承|もしもフェスタ|備えるフェスタ")
LICENSE = re.compile(r"^(?:cc[-_ ]?by|cc0|pdl)(?:[-_ .]?(?:\d|jp|intl))*$", re.I)
HTML_TYPE = {"text/html", "application/xhtml+xml"}
SKIP_ELEMENTS = {"script", "style", "header", "footer", "nav", "aside", "svg", "noscript"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "wbr"}
DATE_PATTERN = re.compile(
    r"(?:(?:(20\d{2})年?[/\.\-]?|令和\s*(\d{1,2}|元)年)\s*)?"
    r"(1[0-2]|0?[1-9])\s*([月/\.\-])\s*(3[01]|[12]\d|0?[1-9])(日|(?![\d]))"
)
DATE_HEADER = re.compile(r"^(?:[0-9]+[.、)）]\s*|【[^】]{0,15}】\s*)?(?:開催(?:日(?:時|程)?|時間|期間)|実施(?:日(?:時|程)?|時間|期間)|(?:訓練|イベント)?日時|日程|とき|期日|日時・会場|日 時|日付|月日|開催予定日|イベント日時|実施日程|期間(?=$|[:：]))(?=$|[・：: 　\d（(令])")
PLACE_HEADER = re.compile(r"^(?:[0-9]+[.、)）]\s*|【[^】]{0,15}】\s*)?(?:開催(?:場所|会場)|実施(?:場所|会場)|訓練会場|会場|場所|場 所|ところ|施設名|開催地)(?=$|[：: 　])")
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
    "mito": "茨城県", "funabashi": "千葉県", "sodegaura": "千葉県", "himeji": "兵庫県",
    "sasebo": "長崎県", "matsubara": "大阪府", "tsukuba": "茨城県", "chita": "愛知県",
    "utsunomiya": "栃木県", "higashiosaka": "大阪府", "sagamihara": "神奈川県",
    "toyama": "富山県", "fukuyama": "広島県", "nishinomiya": "兵庫県", "tottori": "鳥取県",
}
MUNI_NAME = re.compile(r"^([\u3400-\u9fff々ぁ-ヶー]{1,12}市(?:[\u3400-\u9fff々ぁ-ヶー]{1,10}区)?|[\u3400-\u9fff々ぁ-ヶー]{1,12}[区町村])$")
ATTR_NAME = re.compile(r"([\u3400-\u9fff々ぁ-ヶー]{1,9}市(?:[\u3400-\u9fff々ぁ-ヶー]{1,8}区)?|[\u3400-\u9fff々ぁ-ヶー]{1,9}[区町村])")


def government(host):
    return official_host(host)


def source_host(host):
    return government(host) or host in CATALOGS


class CollectionError(Exception):
    pass


class NotModified(CollectionError):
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


def fetch(url, allowed, *, query=False, kinds=None, limit=2_500_000, since=None):
    url = safe_url(url, allowed, query=query)
    if not url:
        raise CollectionError("unapproved collection endpoint")
    opener = build_opener(ProxyHandler({}), ApprovedRedirect(allowed, query))
    try:
        headers = {"User-Agent": "BousaiEventMap/1.0", "Accept-Language": "ja"}
        if since:
            headers["If-Modified-Since"] = format_datetime(since.astimezone(timezone.utc), usegmt=True)
        request = Request(url, headers=headers)
        with opener.open(request, timeout=8) as response:
            content_type = response.headers.get_content_type()
            if kinds and content_type not in kinds:
                raise CollectionError("unexpected source content type")
            payload = response.read(limit + 1)
            if len(payload) > limit or not payload:
                raise CollectionError("unexpected source size")
            return payload, response.geturl(), response.headers.get_content_charset()
    except HTTPError as error:
        if since and error.code == 304:
            raise NotModified("source unchanged") from None
        raise CollectionError("source request failed") from None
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


def page(url, allowed, *, since=None):
    payload, final, charset = fetch(url, allowed, kinds=HTML_TYPE, since=since)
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
            if day >= before and re.fullmatch(r"\s*(?:[（(](?:[月火水木金土日](?:曜日?)?|祝|・| )+[）)]\s*)?(?:〜|~|～|から|–|－)\s*", offset):
                sessions[-1] = (sessions[-1][0], day)
                continue
        tail = value[end_pos:(matches[index + 1][1] if index + 1 < len(matches) else len(value))]
        abbreviated = re.match(r"\s*(?:[（(](?:[月火水木金土日](?:曜日?)?|祝|・| )+[）)]\s*)?(?:〜|~|～|から)\s*(3[01]|[12]\d|0?[1-9])日", tail)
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
            cells = [child for child in row.children if isinstance(child, Element) and child.tag in {"td", "th"}]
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
            by_url = {}
            for label, url in links(cells[2], final):
                if label and label not in by_url.setdefault(url, []):
                    by_url[url].append(label)
            row_titles = [value for value in re.findall(r"「([^」]+)」", text) if KEYWORDS.search(value)]
            for url, labels in by_url.items():
                official = safe_url(url, government)
                if not official or urlsplit(official).path.lower().endswith((".pdf", ".xlsx", ".docx")):
                    continue
                joined = " ".join(labels)
                quoted = re.search(r"「(.+?)」", joined)
                title = quoted.group(1) if quoted else max(labels, key=len)
                matching = [value for value in row_titles if re.sub(r"\s+", "", value) in re.sub(r"\s+", "", joined)]
                if not matching and len(row_titles) == 1 and len(by_url) == 1:
                    matching = row_titles
                if matching:
                    title = max(matching, key=len)
                if not KEYWORDS.search(title + joined) and not matching:
                    continue
                if "「" in title or not KEYWORDS.search(title):
                    title = ""
                title = norm(title)
                host = urlsplit(official).hostname
                found = region("", host) or pref
                old = unique_leads.get(official)
                if old:
                    unique_leads[official] = Lead(old.source, title if len(title) > len(old.title) else old.title, old.url,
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


def catalog(today, end, since=None):
    result = Discovery()
    datasets = {}
    for query in ('title:"イベント一覧"', 'title:"イベント情報"', 'title:"防災イベント"', 'title:"行事予定"'):
        args = urlencode({"q": query, "sort": "metadata_modified desc", "rows": 250})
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
            lower = (since.date() - timedelta(days=2)) if since else (today - timedelta(days=275))
            if stamp[:10] < lower.isoformat():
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
    selected = [(url, owner) for _, url, owner in sorted(datasets.values(), reverse=True)]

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

# The first component is an official notice or event calendar address.
# Region and municipal labels are search metadata. Event facts come from the notice.
ORGANIZER_PAGES = (
    ("https://www.city.sapporo.jp/s128/240427.html", "北海道", "札幌市"),
    ("https://www.tfd.metro.tokyo.lg.jp/inf/dezome/index.html", "東京都", "江東区"),
    ("https://www.city.sasebo.lg.jp/syoubou/yobou/dezomesiki.html", "長崎県", "佐世保市"),
    ("https://www.city.mito.lg.jp/site/shobo/88077.html", "茨城県", "水戸市"),
    ("https://www.city.funabashi.lg.jp/kurashi/shoubou/001/p121321.html", "千葉県", "船橋市"),
    ("https://www.city.kobe.lg.jp/a46152/bousaitudoi/04_2027.html", "兵庫県", "神戸市"),
    ("https://www.city.nagoya.jp/bousai/shoubou/1013262/1012722/1052144.html", "愛知県", "名古屋市"),
    ("https://www.city.himeji.lg.jp/shisei/0000031678.html", "兵庫県", "姫路市"),
    ("https://www.city.gifu.lg.jp/kurashi/syoubou/1001548/1001553/1042076.html", "岐阜県", "岐阜市"),
    ("https://www.city.sodegaura.lg.jp/soshiki/shobo-somu/reiwagonendezomesiki.html", "千葉県", "袖ケ浦市"),
    ("https://www.city.matsubara.lg.jp/docs/3175777.html", "大阪府", "松原市"),
    ("https://www.city.chita.lg.jp/docs/2026102800018/", "愛知県", "知多市"),
    ("https://www.city.tsukuba.lg.jp/kurashi/oshirase/29741.html", "茨城県", "つくば市"),
    ("https://www.city.yokohama.lg.jp/city-info/koho-kocho/press/shobo/2026/1015dezome2027.html", "神奈川県", "横浜市"),
    ("https://www.city.yokohama.lg.jp/kanko-bunka/kanko-event/eventannai/kyoku-sagasu/shobo/minamidezome2027.html", "神奈川県", "横浜市南区"),
    ("https://www.city.toyonaka.osaka.jp/machi/shigaichiseibi/shigaichiseibi_topi/mosimofesta_2026.html", "大阪府", "豊中市"),
    ("https://www.city.kumamoto.jp/kiji00352188/index.html", "熊本県", "熊本市"),
    ("https://www.city.matsuyama.ehime.jp/kurashi/bosai/sbbousai/sboshirase/fesuta.html", "愛媛県", "松山市"),
    ("https://www.city.kawasaki.jp/601/page/0000191366.html", "神奈川県", "川崎市"),
    ("https://www.city.kawasaki.jp/miyamae/page/0000192100.html", "神奈川県", "川崎市宮前区"),
    ("https://www.city.kyoto.lg.jp/shobo/page/0000360202.html", "京都府", "京都市"),
    ("https://www.city.fukui.lg.jp/kurasi/bosai/syoubo/phoenix.html", "福井県", "福井市"),
    ("https://www.city.saitama.lg.jp/sakura/005/003/p134386.html", "埼玉県", "さいたま市桜区"),
    ("https://www.city.sendai.jp/gensaisuishin/kurashi/anzen/saigaitaisaku/sonaete/bousainohiroba2026.html", "宮城県", "仙台市"),
    ("https://www.city.okayama.jp/webkouhoushi/0000087141.html", "岡山県", "岡山市"),
    ("https://www.city.ginowan.lg.jp/soshiki/shobo/keibouka/11458.html", "沖縄県", "宜野湾市"),
    ("https://www.city.kobe.lg.jp/a27706/729125010359.html", "兵庫県", "神戸市垂水区"),
    ("https://www.city.kobe.lg.jp/a08868/655417419124.html", "兵庫県", "神戸市"),
    ("https://www.city.amagasaki.hyogo.jp/kurashi/syobo/infomation/1023629.html", "兵庫県", "尼崎市"),
    ("https://www.yokohama-dezome.jp/", "神奈川県", "横浜市"),
    ("https://bosaifea.com/", "東京都", "港区"),
)


ORGANIZER_INDEXES = (
    ("https://www.city.chiba.jp/shobo/somu/somu/event.html", "千葉県", "千葉市"),
    ("https://www.city.sapporo.jp/s128/208908.html", "北海道", "札幌市"),
    ("https://www.city.nagoya.jp/bousai/shoubou/1013262/1012722/index.html", "愛知県", "名古屋市"),
    ("https://www.city.saitama.lg.jp/001/011/014/index.html", "埼玉県", "さいたま市"),
    ("https://www.city.kyoto.lg.jp/shobo/event1/calendar_list.html", "京都府", "京都市"),
    ("https://www.city.osaka.lg.jp/shobo/index.html", "大阪府", "大阪市"),
    ("https://www.city.fukuoka.lg.jp/syobo/index.html", "福岡県", "福岡市"),
    ("https://www.city.yokohama.lg.jp/bousai-kyukyu-bohan/shobo/shobosho/nishi/nishi-inf.html", "神奈川県", "横浜市西区"),
    ("https://www.city.hannan.lg.jp/kakuka/somu/kiki/osirase/index.html", "大阪府", "阪南市"),
    ("https://www.pref.kanagawa.jp/docs/kd8/cnt/shobo/guide.html", "神奈川県", ""),
)


def organizer_notices():
    result = Discovery(checked=len(ORGANIZER_PAGES))
    for url, prefecture, city in ORGANIZER_PAGES:
        result.leads.append(Lead("organizerNotices", "", url, (), prefecture, city))

    def visit(item):
        url, prefecture, city = item
        try:
            doc, final = page(url, government)
        except CollectionError:
            return None
        main = next(doc.walk({"main"}), doc)
        host = urlsplit(final).hostname
        leads = []
        for label, href in links(main, final):
            destination = safe_url(href, government)
            if (not destination or destination == final or urlsplit(destination).hostname != host
                    or urlsplit(destination).path.lower().endswith((".pdf", ".docx", ".xlsx", "index.html"))
                    or not KEYWORDS.search(label)
                    or not re.search(r"出初|フェア|フェスタ|防災.{0,14}(?:体験|訓練|ひろば|講座|講演|教室)|消防.{0,12}体験", label)
                    or re.search(r"終了|開催済|しました|の様子|報告|過去|申請書|申込書|募集要領|実技試験", label)):
                continue
            leads.append(Lead("organizerNotices", label, destination, (), prefecture, city))
        return leads

    with ThreadPoolExecutor(max_workers=4) as pool:
        for leads in pool.map(visit, ORGANIZER_INDEXES):
            if leads is None:
                result.failures += 1
            else:
                result.checked += 1
                result.leads.extend(leads)
    return result


FIRE_CALENDAR = "https://shouboushi.com/event/"


def fire_calendar(today, end):
    result = Discovery()
    try:
        doc, final = page(FIRE_CALENDAR, lambda host: host == "shouboushi.com")
    except CollectionError:
        result.failures += 1
        return result
    cards = [item for item in doc.walk({"li"}) if item.has_class("ev-item")]
    if not cards:
        result.failures += 1
        return result
    result.checked = 1
    for card in cards:
        if card.has_class("ev-item--recruit"):
            continue
        title = next((el.text() for el in card.walk({"a"}) if el.has_class("js-event-detail-link")), "")
        header = next((el.text() for el in card.walk({"div", "time"}) if el.has_class("ev-item__date")), "")
        sessions = dates(header, today, allow_partial=False)
        if not sessions:
            text_before_title = card.text().split(title, 1)[0] if title else ""
            sessions = dates(text_before_title, today, allow_partial=False)
        if not title or not overlaps(sessions, today, end):
            continue
        for label, href in links(card, final):
            url = safe_url(href, government)
            if not url or "公式ページ" not in label or urlsplit(url).path.lower().endswith(".pdf"):
                continue
            host = urlsplit(url).hostname
            prefecture = region("", host)
            if not prefecture:
                prefecture = next((p for p in PREFECTURES if p in card.text()), "")
            result.leads.append(Lead("fireEventCalendar", title, url, tuple(sessions), prefecture))
    return result
