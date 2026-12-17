// 报告页线账：算式、判读句、五轮线、词条全部按真值算，不编数
const DIGITS = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"];

export function cnNum(value) {
  const n = Math.max(0, Math.trunc(Number(value) || 0));
  if (n < 10) return DIGITS[n];
  if (n < 100) {
    const tens = Math.floor(n / 10);
    const rest = n % 10;
    if (tens === 1) return `十${rest ? DIGITS[rest] : ""}`;
    return `${DIGITS[tens]}十${rest ? DIGITS[rest] : ""}`;
  }
  if (n < 1000) {
    const hundreds = Math.floor(n / 100);
    const rest = n % 100;
    if (!rest) return `${DIGITS[hundreds]}百`;
    if (rest < 10) return `${DIGITS[hundreds]}百零${DIGITS[rest]}`;
    const tens = Math.floor(rest / 10);
    const unit = rest % 10;
    return `${DIGITS[hundreds]}百${tens === 1 ? "一十" : `${DIGITS[tens]}十`}${unit ? DIGITS[unit] : ""}`;
  }
  if (n < 10000) {
    const thousands = Math.floor(n / 1000);
    const rest = n % 1000;
    if (!rest) return `${DIGITS[thousands]}千`;
    if (rest < 10) return `${DIGITS[thousands]}千零${DIGITS[rest]}`;
    if (rest < 100) return `${DIGITS[thousands]}千零${cnNum(rest)}`;
    return `${DIGITS[thousands]}千${cnNum(rest)}`;
  }
  return String(n);
}

export function cnRound(value) {
  const n = Math.max(0, Math.round(Number(value) || 0));
  return n >= 100 ? String(n) : cnNum(n);
}

function intOf(value) {
  const n = Number(value);
  return Number.isFinite(n) ? Math.max(0, Math.round(n)) : 0;
}

export function dayTotals(report) {
  const rounds = Array.isArray(report?.rounds) ? report.rounds : [];
  const counted = rounds.filter((item) => !item?.partial);
  const sum = (key) => counted.reduce((total, item) => total + intOf(item?.[key]), 0);
  const totals = report?.totals || {};
  return {
    rounds: intOf(totals.rounds ?? counted.length),
    partial_rounds: intOf(totals.partial_rounds ?? rounds.filter((item) => item?.partial).length),
    foraged_entries: intOf(totals.foraged_entries ?? sum("forage_entries")),
    batch_kept: intOf(totals.batch_kept ?? sum("batch_kept")),
    compiled_pages: intOf(totals.compiled_pages ?? sum("compiled")),
    wiki_pages: intOf(totals.wiki_pages ?? 0),
  };
}

// 线的缩放缓动：k = min(30, 720 / 最大抓取量)，抓得多的日子线也不会画到框外
export function scaleK(rounds) {
  const list = Array.isArray(rounds) ? rounds : [];
  const maxSeek = list.reduce((max, item) => Math.max(max, intOf(item?.forage_entries)), 0);
  return Math.min(30, 720 / Math.max(1, maxSeek));
}

// 五轮线只取当前窗口；词条仍从全天轮次倒序合并，最多 8 条
export function buildRows(report, activity, offset = 0) {
  const rounds = (Array.isArray(report?.rounds) ? report.rounds : [])
    .filter((item) => item && Number.isFinite(Number(item.round)))
    .slice()
    .sort((a, b) => Number(a.round) - Number(b.round));

  const k = scaleK(rounds);
  const allRows = rounds.map((item) => ({
    round: Number(item.round),
    partial: Boolean(item.partial),
    forage: intOf(item.forage_entries),
    kept: intOf(item.batch_kept),
    compiled: intOf(item.compiled),
  }));
  const end = Math.max(0, allRows.length - Math.max(0, Number(offset) || 0));
  const start = Math.max(0, end - 5);
  const rows = allRows.slice(start, end);

  const activityMap = new Map(
    (Array.isArray(activity?.rounds) ? activity.rounds : []).map((item) => [Number(item?.round), item]),
  );
  const learned = [];
  for (const item of rounds.slice().sort((a, b) => Number(b.round) - Number(a.round))) {
    const found = activityMap.get(Number(item.round));
    const items = Array.isArray(found?.learned) ? found.learned : [];
    for (const row of items) {
      if (!row?.title) continue;
      learned.push({ title: String(row.title), source: String(row.source || "") });
      if (learned.length >= 8) break;
    }
    if (learned.length >= 8) break;
  }

  return { rows, learned, k, total: allRows.length };
}

// 一天的判读句：主句固定，尾句按顺序命中第一条
export function daySentence(report) {
  const totals = dayTotals(report);
  const rounds = Array.isArray(report?.rounds) ? report.rounds : [];
  const segments = [
    { t: `${cnRound(totals.rounds)}轮跑下来：吃进` },
    { t: cnNum(totals.foraged_entries), g: true },
    { t: "条，" },
    { t: cnNum(totals.batch_kept), g: true },
    { t: "条进了批次，编成" },
    { t: cnNum(totals.compiled_pages), g: true },
    { t: "页。" },
  ];

  if (totals.partial_rounds > 0) {
    const partial = rounds.slice().reverse().find((item) => item?.partial);
    segments.push({ t: "第 " });
    segments.push({ t: cnRound(partial?.round ?? 0), g: true });
    segments.push({ t: " 轮跑到一半就断了。" });
  } else if (totals.compiled_pages === 0) {
    segments.push({ t: "一页也没编成。" });
  } else if (totals.compiled_pages >= 3) {
    segments.push({ t: "这一天没白跑。" });
  }
  return segments;
}

function pad(value) {
  return String(value).padStart(2, "0");
}

export function todayText() {
  const now = new Date();
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function shiftDate(date, delta) {
  const base = /^\d{4}-\d{2}-\d{2}$/.test(String(date || ""))
    ? new Date(`${date}T12:00:00`)
    : new Date();
  if (Number.isNaN(base.getTime())) {
    return todayText();
  }
  base.setDate(base.getDate() + (Number(delta) || 0));
  return `${base.getFullYear()}-${pad(base.getMonth() + 1)}-${pad(base.getDate())}`;
}

export function dateLabel(date) {
  const text = String(date || "");
  return text.length >= 10 ? text.slice(5, 7) + "/" + text.slice(8, 10) : "—";
}

export function sourceMark(source) {
  return String(source || "").slice(0, 3).toUpperCase();
}
