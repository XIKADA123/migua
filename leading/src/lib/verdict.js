// 养成页判读：四句人话、刻环、里程碑溯源全部由真值算出，没有演示数据
const DIGITS = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"];
const FRACTIONS = {
  2: "二分之一",
  3: "三分之一",
  4: "四分之一",
  5: "五分之一",
  6: "六分之一",
  7: "七分之一",
  8: "八分之一",
  9: "九分之一",
  10: "十分之一",
};

export function cnNum(value) {
  const n = Math.trunc(Number(value) || 0);
  if (n < 0) return String(n);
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

function clamp100(value) {
  const n = Math.round(Number(value) || 0);
  return Math.min(100, Math.max(0, n));
}

function fractionOf(satiety) {
  const n = Math.min(10, Math.max(2, Math.round(100 / satiety)));
  return FRACTIONS[n] || "十分之一";
}

const UP_WORDS = {
  curiosity: "更想看",
  caution: "更小心",
  openness: "更愿意试",
  stubbornness: "更倔",
};
const DOWN_WORDS = {
  curiosity: "更懒得看",
  caution: "更莽",
  openness: "更认死理",
  stubbornness: "更肯改",
};
const TRAIT_ORDER = ["curiosity", "caution", "openness", "stubbornness"];

// 四句判读返回分段数组交给模板渲染，禁止 v-html
export function verdictLines(state, milestones) {
  const status = state?.status || {};
  const personality = state?.personality || {};
  const round = Math.max(0, Math.round(Number(state?.round) || 0));
  const reached = Array.isArray(milestones) ? milestones : milestones?.reached || [];
  const markCount = reached.length;

  const satiety = clamp100(status.satiety);
  const fatigue = clamp100(status.fatigue);

  const lines = [];

  if (satiety <= 8) {
    lines.push([{ t: "她几乎什么都没吃。" }]);
  } else if (satiety < 45) {
    lines.push([
      { t: "她只吃饱了" },
      { t: fractionOf(satiety), g: true },
      { t: "。" },
    ]);
  } else if (satiety < 75) {
    const tenths = Math.round(satiety / 10);
    lines.push([
      { t: "她吃了" },
      { t: `${cnNum(tenths)}成`, g: true },
      { t: "饱。" },
    ]);
  } else {
    lines.push([{ t: "她吃饱了，正闲得发慌。" }]);
  }

  let roundUsed = false;
  if (fatigue >= 70) {
    lines.push([{ t: "她累得快关机了。" }]);
  } else if (fatigue >= 45) {
    lines.push([{ t: "她还撑得住，但已经很钝。" }]);
  } else if (round > 0) {
    roundUsed = true;
    lines.push([
      { t: cnRound(round), g: true },
      { t: "轮了，她还没有累坏。" },
    ]);
  } else {
    lines.push([{ t: "她还没有累坏。" }]);
  }

  const deltas = TRAIT_ORDER.map((key) => ({
    key,
    delta: Math.round(Number(personality[key]) || 0) - 50,
  }));
  const maxUp = deltas.reduce((best, item) => (item.delta > best.delta ? item : best), deltas[0]);
  const maxDown = deltas.reduce((worst, item) => (item.delta < worst.delta ? item : worst), deltas[0]);
  const span = Math.max(Math.abs(maxUp.delta), Math.abs(maxDown.delta));
  if (span < 3) {
    lines.push([{ t: "她跟第一轮几乎没差。" }]);
  } else if (maxDown.delta <= -3) {
    lines.push([
      { t: "她比第一轮" },
      { t: UP_WORDS[maxUp.key], g: true },
      { t: "，却也更" },
      { t: DOWN_WORDS[maxDown.key], g: true },
      { t: "。" },
    ]);
  } else {
    lines.push([
      { t: "她比第一轮" },
      { t: UP_WORDS[maxUp.key], g: true },
      { t: "，别的没怎么动。" },
    ]);
  }

  if (markCount > 0) {
    const parts = [];
    if (!roundUsed && round > 0) parts.push({ t: cnRound(round), g: true }, { t: "轮了，" });
    parts.push({ t: "她已经跨过" }, { t: cnNum(markCount), g: true }, { t: "道刻。" });
    lines.push(parts);
  } else if (round === 0) {
    lines.push([{ t: "她还站在第一轮前面。" }]);
  } else if (roundUsed) {
    lines.push([{ t: "她还一道刻没留下。" }]);
  } else {
    lines.push([
      { t: cnRound(round), g: true },
      { t: "轮了，她还一道刻没留下。" },
    ]);
  }

  return lines;
}

const ACTION_WORDS = {
  forage: "它自己出去觅食了一趟",
  compile: "它把那条线索编进了词条",
  answer: "它答了你一句，顺手记下了",
  curiosity: "它自己追问了一趟",
  correct: "它被你纠正了一次",
  filter_keep: "它留下了一条线索",
};

function timeValue(value) {
  const ms = new Date(String(value)).getTime();
  return Number.isFinite(ms) ? ms : NaN;
}

// 里程碑溯源：取该轮里离里程碑最近的一条事件，再找前后 1 小时内最近的一句用户原话
export function traceTo(milestone, events, messages) {
  if (!milestone) return null;
  const reachedAt = timeValue(milestone.ts);
  const round = Number(milestone.round);
  if (!Number.isFinite(reachedAt) || !Number.isFinite(round)) return null;

  const lastEvent = (Array.isArray(events) ? events : [])
    .filter((event) => Number(event?.round) === round)
    .map((event) => ({ event, ms: timeValue(event?.ts) }))
    .filter((item) => Number.isFinite(item.ms) && item.ms <= reachedAt)
    .sort((a, b) => a.ms - b.ms)
    .pop();
  if (!lastEvent) return null;

  const eventMs = lastEvent.ms;
  const quoteRow = (Array.isArray(messages) ? messages : [])
    .filter((message) => message?.role === "user")
    .map((message) => ({ message, ms: timeValue(message?.ts) }))
    .filter((item) => Number.isFinite(item.ms) && Math.abs(item.ms - eventMs) <= 60 * 60 * 1000)
    .sort((a, b) => Math.abs(a.ms - eventMs) - Math.abs(b.ms - eventMs))[0];

  const quote = quoteRow ? String(quoteRow.message.content || "").slice(0, 18) : "";
  return {
    at: new Date(eventMs),
    action: ACTION_WORDS[lastEvent.event.kind] || "它动了一下",
    quote,
  };
}

// 刻环：每轮一道，超过 72 轮改每 5 轮一道，里程碑额外一道长刻
export function dialTicks(round, milestones) {
  const total = Math.max(0, Math.round(Number(round) || 0));
  if (!total) return { ticks: [], marks: [], dense: false };
  const step = total > 72 ? 5 : 1;
  const ticks = [];
  for (let i = 0; i < total; i += step) {
    const angle = -90 + (i / total) * 360;
    const last = i + step >= total;
    ticks.push({
      angle,
      len: last || i % 10 === 0 ? 13 : 6,
      big: last || i % 10 === 0,
      delay: Math.round((i / total) * 520),
    });
  }
  const marks = (Array.isArray(milestones) ? milestones : [])
    .map((item) => Math.round(Number(item?.round) || 0))
    .filter((value) => value > 0 && value <= total)
    .map((value) => ({
      angle: -90 + ((value - 1) / total) * 360,
      delay: Math.round(((value - 1) / total) * 520),
    }));
  return { ticks, marks, dense: total > 72 };
}
