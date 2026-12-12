"""Read the organizer's ruled table, including its merged date and weather cells."""

import io
import json
import subprocess
import sys
import re
from datetime import date

from event_sources import CollectionError, norm

TOWNS = frozenset("松前町 伊予市 愛南町 四国中央市 松山市 鬼北町 西予市 松野町 内子町 上島町 宇和島市 新居浜市 東温市 大洲市 砥部町 今治市 久万高原町 八幡浜市 西条市 伊方町".split())


def read_rows(text, table):
    year = re.search(r"令和(\d{1,2})年出初式日程表", norm(text))
    if not year or not all(label in norm(text) for label in ("上段:晴天", "下段:雨天", "愛媛県消防協会")):
        raise ValueError("unrecognized schedule or weather legend")
    if not table or [norm(v).replace(" ", "") for v in table[0]] != ["", "日付", "曜日", "市・町", "時間", "場所"]:
        raise ValueError("unrecognized schedule columns")
    rows, seen = [], set()
    day = None
    if len(table) != 1 + 2 * len(TOWNS):
        raise ValueError("incomplete town or weather rows")
    for i in range(1, len(table), 2):
        number, label, weekday, town, opening, venue = table[i]
        rain = table[i + 1]
        if (number != str((i + 1) // 2) or town not in TOWNS or town in seen
                or rain[:4] != [None] * 4 or (label is None) != (weekday is None)):
            raise ValueError("unexpected merged cells")
        seen.add(town)
        if label is not None:
            value = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", norm(label))
            if not value:
                raise ValueError("unknown date")
            next_day = date(2018 + int(year[1]), int(value[1]), int(value[2]))
            if "月火水木金土日"[next_day.weekday()] != weekday or day and next_day <= day:
                raise ValueError("inconsistent date group")
            day = next_day
        if day is None:
            raise ValueError("missing first date")

        def weather_fields(time, place):
            clock = re.fullmatch(r"(\d{1,2}):([0-5]\d)", norm(time or ""))
            if not clock or int(clock[1]) > 23 or not place:
                raise ValueError("missing venue or time")
            name, _, note = " ".join(place.split()).partition("※")
            return f"{int(clock[1]):02d}:{clock[2]}", name.strip(), note.strip()

        start, venue, note = weather_fields(opening, venue)
        wet_start, wet_venue, wet_note = weather_fields(*rain[4:])
        details = "雨天時 " + wet_start + " " + wet_venue
        if wet_note:
            details += "（" + wet_note + "）"
        if note:
            details = note + "。" + details
        rows.append((day.isoformat(), town, venue, start, details))
    return rows


def schedule_entries(payload):
    try:
        result = subprocess.run([sys.executable, __file__], input=payload, capture_output=True,
                                check=True, timeout=12)
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise CollectionError("official schedule table needs review") from exc


if __name__ == "__main__":
    import pdfplumber

    payload = sys.stdin.buffer.read(3_500_001)
    if len(payload) > 3_500_000:
        raise SystemExit("unexpected PDF size")
    with pdfplumber.open(io.BytesIO(payload)) as pdf:
        if len(pdf.pages) != 1:
            raise SystemExit("unexpected page count")
        page = pdf.pages[0]
        print(json.dumps(read_rows(page.extract_text(), page.extract_table())))
