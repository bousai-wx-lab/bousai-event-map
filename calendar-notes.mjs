export const holidayCoverage = { first: "2026-01", last: "2027-12" };
export const holidaySource = "https://www8.cao.go.jp/chosei/shukujitsu/gaiyou.html";

// Dates published by the Cabinet Office, including the statutory holidays
// between holidays and the days observed in lieu of Sunday holidays.
const holidays = {
  "2026-01-01": "元日",
  "2026-01-12": "成人の日",
  "2026-02-11": "建国記念の日",
  "2026-02-23": "天皇誕生日",
  "2026-03-20": "春分の日",
  "2026-04-29": "昭和の日",
  "2026-05-03": "憲法記念日",
  "2026-05-04": "みどりの日",
  "2026-05-05": "こどもの日",
  "2026-05-06": "振替休日",
  "2026-07-20": "海の日",
  "2026-08-11": "山の日",
  "2026-09-21": "敬老の日",
  "2026-09-22": "国民の休日",
  "2026-09-23": "秋分の日",
  "2026-10-12": "スポーツの日",
  "2026-11-03": "文化の日",
  "2026-11-23": "勤労感謝の日",
  "2027-01-01": "元日",
  "2027-01-11": "成人の日",
  "2027-02-11": "建国記念の日",
  "2027-02-23": "天皇誕生日",
  "2027-03-21": "春分の日",
  "2027-03-22": "振替休日",
  "2027-04-29": "昭和の日",
  "2027-05-03": "憲法記念日",
  "2027-05-04": "みどりの日",
  "2027-05-05": "こどもの日",
  "2027-07-19": "海の日",
  "2027-08-11": "山の日",
  "2027-09-20": "敬老の日",
  "2027-09-23": "秋分の日",
  "2027-10-11": "スポーツの日",
  "2027-11-03": "文化の日",
  "2027-11-23": "勤労感謝の日",
};

export const observances = {
  "01-17": { name: "防災とボランティアの日", source: "https://www.bousai.go.jp/kyoiku/volunteer/detail_kakugi.html" },
  "03-07": { name: "消防記念日", source: "https://www.fdma.go.jp/publication/hakusho/h23/4/cat2/2255.html" },
  "06-01": { name: "気象記念日", source: "https://www.jma.go.jp/jma/press/2605/22c/151st_anniv.html" },
  "08-01": { name: "水の日", source: "https://www.mlit.go.jp/mizukokudo/mizsei/tochimizushigen_mizsei_tk1_000009.html" },
  "09-01": { name: "防災の日", source: "https://www.bousai.go.jp/kyoiku/week/bousaiweek.html" },
  "09-09": { name: "救急の日", source: "https://www.fdma.go.jp/mission/enrichment/kyukyunohi/kyukyunohi001.html" },
  "11-05": { name: "津波防災の日", source: "https://www.bousai.go.jp/jishin/tsunami/tsunamibousai/tsunamibousaiday.html" },
  "11-09": { name: "119番の日", source: "https://www.fdma.go.jp/publication/hakusho/h23/4/cat2/2255.html" },
  "12-05": { name: "国際ボランティア・デー", source: "https://www.un.org/observances/volunteer-day" },
  "12-10": { name: "人権デー", source: "https://www.moj.go.jp/JINKEN/jinken03.html" },
};

export function calendarNotes(date) {
  return {
    holiday: holidays[date] || "",
    observance: observances[date.slice(5)]?.name || "",
  };
}
