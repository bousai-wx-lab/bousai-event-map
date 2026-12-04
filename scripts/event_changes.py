"""Extract bounded, public, organizer-confirmed change facts."""

from datetime import date
from io import BytesIO
import re
import subprocess
import sys
from urllib.parse import urlsplit

from event_feed import clean_text, safe_url
from event_sources import CollectionError, dates, fetch, links, norm, page


# Only publish fixed labels for programs, actions and reasons. An arbitrary
# sentence from a notice can contain a person's name or contact details.
PROGRAMS = {
    "応急給水体験": r"応急給水体験",
    "足湯体験": r"足湯体験",
    "はしご車搭乗": r"はしご車(?:の)?(?:搭乗|試乗|乗車)(?:体験)?",
    "消防車搭乗": r"消防車(?:の)?(?:搭乗|試乗|乗車)(?:体験)?",
    "地震体験": r"(?:地震|起震車)(?:の)?体験",
    "消火体験": r"消火体験",
    "煙体験": r"煙(?:避難)?体験",
    "救命講習": r"救命講習",
    "炊き出し": r"炊き出し(?:訓練|体験)?",
    "非常食の試食": r"(?:非常食|備蓄食)(?:の)?試食",
    "車両展示": r"(?:消防車両|消防車|車両)(?:の)?展示",
}
REPLACEMENTS = {
    "応急給水体験": ("応急給水・パネルの展示", r"応急給水(?:の)?展示.{0,18}パネル展示|パネル展示.{0,18}応急給水(?:の)?展示"),
    "足湯体験": ("野外入浴セットの展示", r"野外入浴セット.{0,35}展示(?:のみ|とします|を行います|を実施)"),
    "はしご車搭乗": ("はしご車の展示", r"はしご車(?:の)?展示(?:のみ|とします|を行います|を実施)"),
    "消防車搭乗": ("消防車の展示", r"消防車(?:の)?展示(?:のみ|とします|を行います|を実施)"),
}
REASONS = ("大雨", "荒天", "悪天候", "台風", "雷", "渇水", "強風", "積雪", "降雪")
CONDITION = re.compile(r"場合|可能性|次第|恐れ|おそれ|昨年|前回|過去|予定です|となりましたら|中止の際")
CANCEL = r"中止(?:になりました|となりました|とします|になり|となり|しました|します|決定)|取り(?:や|止)め|実施しません|行いません"
NOTICE = r"変更|中止|延期"
PDF_LIMIT = 2_000_000
PDF_PAGES = 12
PDF_TEXT_LIMIT = 26000


def change_entry(summary, source, rows, today, *, document=False):
    dated = {}
    for text in rows:
        text = norm(text).strip(" ※●【】")
        text = re.sub(r"(?<=[\d年月])\s+(?=[\d年月日])", "", text)
        if len(text) > 75 or CONDITION.search(text):
            continue
        if re.search(r"(?:変更|中止|延期)(?:の)?(?:発表|告知)日", text):
            basis = "announced"
        elif re.search(r"^変更日\s*[:：]", text):
            basis = "changed"
        elif re.search(r"(?:変更|中止|延期)(?:のお知らせ)?(?:の)?更新日", text) or (document and re.search(r"^更新日|更新$", text)):
            basis = "updated"
        else:
            continue
        found = dates(text, today, allow_partial=False)
        if len(found) == 1 and found[0][0] == found[0][1] <= today:
            dated.setdefault(basis, set()).add(found[0][0])
    basis = next((value for value in ("announced", "changed", "updated") if value in dated), "")
    on, basis = (next(iter(dated[basis])), basis) if basis and len(dated[basis]) == 1 else (today, "confirmed")
    return {"on": on.isoformat(), "dateBasis": basis, "summary": summary, "source": source}


def program_changes(rows):
    facts = {}
    for raw in rows:
        if len(raw) > 1200:
            continue
        text = norm(raw)
        for label, subject in PROGRAMS.items():
            for clause in re.split(r"[。！？]", text):
                if CONDITION.search(clause) or re.search(r"変更前|中止を撤回|中止ではありません", clause):
                    continue
                if re.search(rf"(?:{subject})(?:について|の実施)?(?:は|を|が)?\s*(?:{CANCEL})", clause):
                    replacement = REPLACEMENTS.get(label)
                    after = replacement[0] if replacement and re.search(replacement[1], text) else ""
                    facts[label] = f"{label}を中止し、{after}に変更。" if after else f"{label}を中止。"
                elif replacement_change := REPLACEMENTS.get(label):
                    after, pattern = replacement_change
                    explicit = rf"(?:{subject})(?:から|を)\s*(?:{pattern}).{{0,16}}(?:変更|切り替え)"
                    if re.search(explicit, clause):
                        facts[label] = f"{label}から{after}に変更。"
    return facts


def pdf_program_rows(rows):
    # PDF line breaks regularly separate the cancellation from its replacement.
    # Use only the corresponding paragraph, and keep each explicit line too.
    text = "\n".join(rows)
    sections = re.split(r"\n\s*\n|(?m:^\s*[〇○●])", text)
    return [*rows, *(norm(section) for section in sections)]


def status_change(status, title, rows):
    if status == "cancelled":
        outcome = "開催予定から中止に変更。"
    elif status == "postponed":
        outcome = "当初の予定から開催を延期。"
    else:
        return ""
    pattern = "中止" if status == "cancelled" else "延期"
    for text in [title, *rows]:
        for clause in re.split(r"[。！？]", text):
            if CONDITION.search(clause) or not re.search(pattern, clause):
                continue
            reason = next((word for word in REASONS if re.search(word + r".{0,28}(?:ため|伴い|により|見込まれ).{0,60}" + pattern, clause)), "")
            if reason:
                return f"{reason}のため、{outcome}"
    return outcome


def compared_changes(previous, event, *, venue, time):
    if not previous:
        return []
    facts = []
    if previous["sessions"] != event["sessions"]:
        def label(day):
            return f"{day.year}年{day.month}月{day.day}日"

        def format_sessions(sessions):
            pieces = []
            for session in sessions:
                start, end = (date.fromisoformat(session[key]) for key in ("start", "end"))
                pieces.append(label(start) + ("〜" + label(end) if end != start else ""))
            return "・".join(pieces)

        facts.append(f"開催日程を{format_sessions(previous['sessions'])}から{format_sessions(event['sessions'])}に変更。")
    if re.fullmatch(r"\d{2}:\d{2}(?:〜\d{2}:\d{2})?", time) and re.fullmatch(r"\d{2}:\d{2}(?:〜\d{2}:\d{2})?", previous["time"]):
        if time != previous["time"]:
            facts.append(f"開催時間を{previous['time']}から{time}に変更。")
    if venue and venue != previous["venue"] and previous["venue"] != "会場は主催者案内へ":
        facts.append(f"会場を{previous['venue']}から{venue}に変更。")
    return [fact for fact in facts if len(fact) <= 240 and clean_text(fact, 240)]


def merge_changes(prior, entries):
    history = list(prior)
    for entry in entries:
        match = next((record for record in history if record["summary"] == entry["summary"]), None)
        if match:
            if match["dateBasis"] == "confirmed" and entry["dateBasis"] != "confirmed":
                history[history.index(match)] = entry
        else:
            history.append(entry)
    return sorted(history, key=lambda entry: entry["on"], reverse=True)[:5]


def pdf_pages(payload):
    try:
        result = subprocess.run(
            [sys.executable, __file__, "--pdf-text"], input=payload, capture_output=True, timeout=5, check=True,
        )
        return [text.splitlines() for text in result.stdout.decode().split("\f") if text.strip()]
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []


def change_documents(doc, url, *, program_notice):
    host = urlsplit(url).hostname

    def same_host(candidate):
        return candidate == host

    main = next(doc.walk({"main"}), doc)
    eligible = {}
    for caption, link in links(main, url):
        target = safe_url(link, same_host)
        if not target or target == url or re.search(r"昨年|過去|申込|申請|結果|報告|募集|変更前", caption):
            continue
        is_pdf = urlsplit(target).path.lower().endswith(".pdf")
        explicit = re.search(NOTICE, caption)
        program_pdf = is_pdf and program_notice and re.search(r"実施内容|プログラム", caption)
        if explicit or program_pdf:
            eligible[target] = is_pdf
    # A same-site attachment from the verified event page can corroborate a
    # change. Limit requests and never follow links from those attachments.
    for target, is_pdf in list(eligible.items())[:2]:
        try:
            if is_pdf:
                payload, final, _ = fetch(target, same_host, kinds={"application/pdf"}, limit=PDF_LIMIT)
                for rows in pdf_pages(payload):
                    yield final, rows, True
            else:
                document, final = page(target, same_host)
                main = next(document.walk({"main"}), document)
                yield final, [text for _, text in main.text_blocks()][:180], False
        except (CollectionError, ValueError, RecursionError):
            continue


def pdf_text_main():
    from pypdf import PdfReader

    payload = sys.stdin.buffer.read(PDF_LIMIT + 1)
    if len(payload) > PDF_LIMIT or not payload.startswith(b"%PDF-"):
        return
    reader = PdfReader(BytesIO(payload))
    remaining = PDF_TEXT_LIMIT
    for page_number, page in enumerate(reader.pages):
        if page_number >= PDF_PAGES or remaining <= 0:
            break
        text = page.extract_text()
        if len(text) > remaining:
            break
        sys.stdout.write(text + "\f")
        remaining -= len(text)


if __name__ == "__main__" and sys.argv[1:] == ["--pdf-text"]:
    pdf_text_main()
