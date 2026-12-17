// 四级生命周期：D0 暗点(3 天内可读) → D1 任一方参与(亮 7 天) → D2 双方参与(亮 30 天) → D3 双方留言(永久)；硬窗口 D1≤3天 / D2≤7天 / D3≤30天，过期冻结
const DAY = 24 * 60 * 60 * 1000;
const CURRENT_WINDOW = 10 * 60 * 1000;

const D1_WINDOW = 3 * DAY;
const D2_WINDOW = 7 * DAY;
const D3_WINDOW = 30 * DAY;
const D1_BRIGHT = 7 * DAY;
const D2_BRIGHT = 30 * DAY;
const D0_READABLE = 3 * DAY;

export function countsOf(topic) {
  let sentences = 0;
  for (const turn of topic?.turns || []) {
    if (turn.user) sentences += 1;
    sentences += Array.isArray(turn.assistants) ? turn.assistants.length : 0;
  }
  return { sentences, rounds: (topic?.turns || []).length };
}

export function isCurrent(topic, now) {
  return Boolean(topic) && now - topic.end < CURRENT_WINDOW;
}

function timeOf(value) {
  if (value === null || value === undefined || value === "") return null;
  const time = new Date(value).getTime();
  return Number.isFinite(time) ? time : null;
}

function earliest(values) {
  let best = null;
  for (const value of values) {
    const time = Number.isFinite(value) ? value : timeOf(value);
    if (time === null) continue;
    if (best === null || time < best) best = time;
  }
  return best;
}

export function visitsForTopic(topic, visits) {
  const stamps = new Set((topic?.turns || []).map((turn) => String(turn.startTs || "")));
  return (visits || []).filter((row) => stamps.has(String(row?.turn_ts || "")));
}

// 参与度 → 保留比例：score = 看次数 * 1 + 说次数 * 3，封顶 6 档查表
const KEEP_TABLE = [0.2, 0.3, 0.45, 0.6, 0.7, 0.8, 0.9];

export function keepRatioOf(looks, speaks) {
  const score = Math.max(0, (Number(looks) || 0) + 3 * (Number(speaks) || 0));
  return KEEP_TABLE[Math.min(6, score)];
}

function dateStamp(time) {
  const date = new Date(time);
  if (Number.isNaN(date.getTime())) return "—";
  return `${date.getMonth() + 1}/${date.getDate()}`;
}

function clockStamp(time) {
  const date = new Date(time);
  if (Number.isNaN(date.getTime())) return "--:--";
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

function captionOf(topic, level, sentences, now) {
  if (level === 0) return `${sentences} 句`;
  const sameDay = new Date(topic.start).toDateString() === new Date(now).toDateString();
  return sameDay ? clockStamp(topic.start) : dateStamp(topic.start);
}

export function judgeLife(topic, actions, now) {
  const moment = Number.isFinite(now) ? now : Date.now();
  const gazeMap = actions?.gaze?.gaps || {};
  const visits = visitsForTopic(topic, actions?.visits || []);
  const notes = (actions?.notes || []).filter(
    (row) => String(row?.key || "") === topic.key && String(row?.text || "").trim(),
  );

  const gaze = gazeMap[topic.key] || null;
  const keeperLooks = Math.max(0, Number(gaze?.n) || 0);
  // 她自己回来看才算「看」；应你之邀留话只算「说」，不算她回看
  const herLookRows = visits.filter((row) => String(row?.kind || "") !== "invite");
  const herLooks = herLookRows.length;

  const herSpeakRows = visits.filter((row) => String(row?.note || "").trim());
  const keeperSpeaks = notes.length ? 1 : 0;
  const herSpeaks = herSpeakRows.length ? 1 : 0;

  const keeperPartTs = earliest([gaze?.first, ...notes.map((row) => row.ts)]);
  const herPartTs = earliest(visits.map((row) => row.ts));
  const keeperSpeakTs = earliest(notes.map((row) => row.ts));
  const herSpeakTs = earliest(herSpeakRows.map((row) => row.ts));

  const archivedAt = topic.end;
  let level = 0;
  let reachedAt = 0;
  let brightUntil = archivedAt + D0_READABLE;

  const firstPart = earliest([keeperPartTs, herPartTs]);
  if (firstPart !== null && firstPart - archivedAt <= D1_WINDOW) {
    level = 1;
    reachedAt = firstPart;
    brightUntil = firstPart + D1_BRIGHT;
  }

  if (level >= 1 && keeperPartTs !== null && herPartTs !== null) {
    const bothAt = Math.max(keeperPartTs, herPartTs);
    if (bothAt - reachedAt <= D2_WINDOW) {
      level = 2;
      reachedAt = bothAt;
      brightUntil = bothAt + D2_BRIGHT;
    }
  }

  if (level >= 2 && keeperSpeakTs !== null && herSpeakTs !== null) {
    const bothSaidAt = Math.max(keeperSpeakTs, herSpeakTs);
    if (bothSaidAt - reachedAt <= D3_WINDOW) {
      level = 3;
      reachedAt = bothSaidAt;
      brightUntil = Number.POSITIVE_INFINITY;
    }
  }

  let state;
  if (level === 0) state = "dot";
  else if (level === 3 || moment < brightUntil) state = "bright";
  else state = "dim";

  let textMode;
  if (level === 0) {
    textMode = moment < brightUntil ? "full" : "counts";
  } else if (level === 3 || state === "bright") {
    textMode = "full";
  } else {
    textMode = "degraded";
  }

  const { sentences, rounds } = countsOf(topic);
  const current = isCurrent(topic, moment);

  return {
    level,
    state: current ? "current" : state,
    archivedAt,
    reachedAt,
    brightUntil,
    textMode,
    looks: { keeper: keeperLooks, her: herLooks },
    speaks: { keeper: keeperSpeaks, her: herSpeaks },
    keepRatio: {
      keeper: keepRatioOf(keeperLooks, keeperSpeaks),
      her: keepRatioOf(herLooks, herSpeaks),
    },
    sentences,
    rounds,
    caption: captionOf(topic, level, sentences, moment),
    current,
  };
}

// 确定性降级：同一段话、同一个比例，每次得到同一份缺损
function seedOf(text) {
  let hash = 2166136261;
  const raw = String(text || "");
  for (let i = 0; i < raw.length; i += 1) {
    hash ^= raw.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function rand(seed, index) {
  let x = (seed ^ Math.imul(index + 1, 0x9e3779b1)) >>> 0;
  x ^= x >>> 16;
  x = Math.imul(x, 0x7feb352d);
  x ^= x >>> 15;
  x = Math.imul(x, 0x846ca68b);
  x ^= x >>> 16;
  return (x >>> 0) / 4294967296;
}

function keptFlags(items, ratio, seed) {
  if (ratio >= 0.999) return items.map(() => true);
  const flags = items.map((_, index) => rand(seed, index) < ratio);
  if (items.length && !flags.some(Boolean)) flags[0] = true;
  return flags;
}

const SENTENCE_RE = /[^。！？!?；;\n]+[。！？!?；;\n]?/g;
const WORD_SPLIT_RE = /[\u4e00-\u9fa5]+|[A-Za-z0-9]+|[^\u4e00-\u9fa5A-Za-z0-9]+/g;

function splitWords(text) {
  return String(text || "").match(WORD_SPLIT_RE) || [];
}

function dropChars(word, ratio, seed) {
  if (ratio >= 0.999) return word;
  const chars = [...word];
  const flags = keptFlags(chars, ratio, seed);
  return chars.map((char, index) => (flags[index] ? char : "·")).join("");
}

function degradeText(text, ratio, seedKey) {
  const raw = String(text || "");
  if (!raw) return "";
  const value = Number.isFinite(ratio) ? Math.max(0, Math.min(1, ratio)) : 1;
  if (value >= 0.999) return raw;

  const seed = seedOf(seedKey);
  const sentences = raw.match(SENTENCE_RE) || [raw];
  const sentenceFlags = keptFlags(sentences, value, seed);

  const wordKeep = Math.min(1, value + 0.2);
  const charKeep = Math.min(1, value + 0.4);

  const out = [];
  sentences.forEach((sentence, sIndex) => {
    if (!sentenceFlags[sIndex]) {
      out.push("……");
      return;
    }
    const tokens = splitWords(sentence);
    const wordFlags = keptFlags(tokens, wordKeep, seed + sIndex * 131);
    const rebuilt = tokens
      .map((token, index) => {
        const isWord = /[\u4e00-\u9fa5A-Za-z0-9]/.test(token);
        if (!isWord) return token;
        if (!wordFlags[index]) return "□";
        return dropChars(token, charKeep, seed + sIndex * 977 + index);
      })
      .join("");
    out.push(rebuilt);
  });

  return out.join("").replace(/(……){2,}/g, "……").replace(/(□){2,}/g, "□");
}

export function degradeTurns(topic, keepRatio, seedKey) {
  const seed = seedKey || topic?.key || "";
  return (topic?.turns || []).map((turn) => ({
    ...turn,
    userText: degradeText(turn.userText, keepRatio?.keeper ?? 1, `${seed}:u:${turn.key}`),
    reply: degradeText(turn.reply, keepRatio?.her ?? 1, `${seed}:r:${turn.key}`),
  }));
}
