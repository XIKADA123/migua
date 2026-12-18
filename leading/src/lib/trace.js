// 命线：只做纯计算，不碰 DOM、不读 localStorage、不产生随机数，同一段历史必须画出同一条曲线
import { isCurrent, judgeLife } from "./traceLife";

export const TRACE_BASE = 210;
export const TRACE_MARGIN = 42;

function unique(list) {
  const seen = new Set();
  const out = [];
  for (const item of list || []) {
    const text = String(item || "").trim();
    if (!text || seen.has(text)) continue;
    seen.add(text);
    out.push(text);
  }
  return out;
}

function parseTs(item) {
  const time = new Date(item).getTime();
  return Number.isFinite(time) ? time : null;
}

// 轮次配对：assistant 归入前面最近的 user；followups 带 topic_ts 的接话要挂回原话题，不另起一段
export function buildTurns(messages, followups = []) {
  const followupTopic = new Map();
  for (const row of followups || []) {
    const at = parseTs(row?.ts);
    const topic = parseTs(row?.topic_ts);
    if (at !== null && topic !== null) followupTopic.set(at, topic);
  }

  const rows = [];
  for (const message of messages || []) {
    const time = parseTs(message?.ts);
    if (time === null) {
      console.warn("[trace] 丢弃无效时间戳：", message?.ts);
      continue;
    }
    rows.push({
      role: message.role === "user" ? "user" : "assistant",
      content: String(message.content ?? ""),
      tsRaw: String(message.ts),
      ts: time,
      sources: Array.isArray(message.sources) ? message.sources : null,
      topic: typeof message.topic === "string" ? message.topic.trim() : "",
    });
  }

  const turns = [];
  let current = null;
  let leading = null;

  rows.forEach((row, index) => {
    if (row.role === "user") {
      current = {
        key: `t${index}`,
        selfTalk: false,
        user: row,
        assistants: [],
        startIndex: index,
        endIndex: index,
        startTs: row.tsRaw,
        endTs: row.tsRaw,
        start: row.ts,
        end: row.ts,
        sources: [],
        topic: row.topic,
      };
      turns.push(current);
      return;
    }

    const homeTs = followupTopic.get(row.ts);
    if (homeTs != null) {
      const home = turns.find((turn) => turn.user && turn.start === homeTs);
      if (home) {
        home.assistants.push(row);
        home.endIndex = index;
        // 她这句接话是这一轮真正说到的最后一句：接上一次的窗口和峰宽都从它算起
        if (row.ts >= home.end) {
          home.end = row.ts;
          home.endTs = row.tsRaw;
        }
        if (row.sources) home.sources.push(...row.sources);
        return;
      }
    }

    const owner = current || (leading ||= (() => {
      const turn = {
        key: `s${index}`,
        selfTalk: true,
        user: null,
        assistants: [],
        startIndex: index,
        endIndex: index,
        startTs: row.tsRaw,
        endTs: row.tsRaw,
        start: row.ts,
        end: row.ts,
        sources: [],
      };
      turns.push(turn);
      return turn;
    })());

    owner.assistants.push(row);
    owner.endIndex = index;
    owner.endTs = row.tsRaw;
    owner.end = row.ts;
    if (row.sources) owner.sources.push(...row.sources);
  });

  for (const turn of turns) {
    turn.userText = turn.user ? turn.user.content : "";
    turn.reply = turn.assistants.map((row) => row.content).join("\n");
    turn.hasUser = Boolean(turn.user);
    turn.sources = unique(turn.sources);
    // 该轮时长 = 最后一句 - 第一条 user，分钟，最小 1（峰宽按它对数映射）
    turn.durMin = turn.hasUser ? Math.max(1, Math.round((turn.end - turn.start) / 60000)) : 0;
  }

  return turns;
}

export function mapX(time, t0, t1, width) {
  const span = Math.max(1, t1 - t0);
  const left = TRACE_MARGIN;
  const right = Math.max(left, width - TRACE_MARGIN);
  const x = left + ((time - t0) / span) * (right - left);
  return Math.min(right, Math.max(left, x));
}

export function mapW(durMin) {
  const dur = Math.min(60, Math.max(2, Number(durMin) || 2));
  const width = 30 + 50 * ((Math.log(dur) - Math.log(2)) / (Math.log(60) - Math.log(2)));
  return Math.min(80, Math.max(30, width));
}

// 话题：同一段里反复出现的词，才说明这几轮在说同一件事；满篇都有的词被 idf 压到 0，不用再列虚词表
const TOPIC_WINDOW = 10 * 60000;
// 相似度门槛：两段话共用的“专属词”占多少，不是一个词一个词点名
const TOPIC_SIMILARITY = 0.18;

// 分词只做一件事：把中文切成词，剩下的判断全交给语料本身
function wordsOf(text) {
  const body = String(text || "");
  const segmenter =
    typeof Intl !== "undefined" && Intl.Segmenter
      ? new Intl.Segmenter("zh", { granularity: "word" })
      : null;
  const parts = segmenter
    ? [...segmenter.segment(body)].filter((item) => item.isWordLike).map((item) => item.segment)
    : (() => {
        const out = [];
        for (let i = 0; i + 2 <= body.length; i += 1) out.push(body.slice(i, i + 2));
        return out;
      })();
  return parts.map((word) => word.trim()).filter((word) => /^[\u4e00-\u9fa5]+$/.test(word));
}

// 一轮自己的词频：你说的话算两份，她说的算一份
function turnWords(turn) {
  const counts = new Map();
  const bump = (text, weight) => {
    for (const word of wordsOf(text)) counts.set(word, (counts.get(word) || 0) + weight);
  };
  bump(turn.userText, 2);
  bump(turn.reply, 1);
  return counts;
}

function mergeWords(target, source) {
  for (const [word, count] of source) target.set(word, (target.get(word) || 0) + count);
  return target;
}

// 有多少轮里出现过这个词：满篇都出现的词 idf 趋零，自己就沉下去了
function documentFreq(turns) {
  const df = new Map();
  for (const turn of turns) {
    for (const word of turnWords(turn).keys()) df.set(word, (df.get(word) || 0) + 1);
  }
  return df;
}

function wordWeight(word, tf, df, total) {
  const seen = df.get(word) || 0;
  const idf = Math.log((total + 1) / (seen + 0.5));
  return tf * Math.max(0, idf);
}

// 两段话像不像：只看各自的“专属词”叠不叠得上，共用越多越像
function alike(a, b, df, total) {
  let dot = 0;
  let na = 0;
  let nb = 0;
  for (const [word, tf] of a) {
    const weight = wordWeight(word, tf, df, total);
    na += weight * weight;
    if (b.has(word)) dot += weight * wordWeight(word, b.get(word), df, total);
  }
  for (const [word, tf] of b) {
    const weight = wordWeight(word, tf, df, total);
    nb += weight * weight;
  }
  if (!na || !nb) return 0;
  return dot / Math.sqrt(na * nb);
}

// 标题：这段到底在聊什么，只有她自己读得出来，所以名字让模型起（见后端 topic_title）。
// 这里只留两个不装聪明的退路：她亲口那句、她原话的开头
const HER_LINE_MAX = 18;
const FALLBACK_TITLE_CHARS = 12;

function fallbackTitle(topic) {
  const said = topic.turns.find((turn) => turn.userText)?.userText || topic.turns[0]?.reply || "";
  const head = String(said).split(/[。！？!?\n]/)[0].trim();
  return [...head].slice(0, FALLBACK_TITLE_CHARS).join("") || "没起名的一段";
}

export function buildTopics(turns, titles = {}) {
  // 全部轮次先过一遍，才知道哪些词是这几轮特有的、哪些满篇都是
  const df = documentFreq(turns);
  const total = Math.max(1, turns.length);
  const topics = [];
  let current = null;

  for (const turn of turns) {
    const stats = turnWords(turn);
    const picked = String(turn.topic || "").trim();
    // 她先开口、你还没回：下一句就是回她，隔多久都算同一个来回
    const opening = Boolean(current && !current.turns.some((item) => item.userText));
    const inWindow = Boolean(current && turn.start - current.end <= TOPIC_WINDOW);
    const merge = Boolean(
      current &&
        (picked || opening || (inWindow && alike(stats, current.words, df, total) >= TOPIC_SIMILARITY)),
    );

    if (!merge) {
      current = {
        key: `topic:${turn.startTs}`,
        turns: [],
        start: turn.start,
        end: turn.end,
        startTs: turn.startTs,
        endTs: turn.endTs,
        words: new Map(),
        lastUser: "",
        lastReply: "",
        selfTalk: turn.selfTalk,
        picked: turn.topic || "",
      };
      topics.push(current);
    }

    current.turns.push(turn);
    // 我明确接了她哪个话题：这一段就用她的说法当标题
    if (turn.topic) current.picked = turn.topic;
    mergeWords(current.words, stats);
    current.end = turn.end;
    current.endTs = turn.endTs;
    if (turn.userText) current.lastUser = turn.userText.trim();
    if (turn.reply) current.lastReply = turn.reply.trim();
  }

  for (const topic of topics) {
    topic.count = topic.turns.length;
    topic.durMin = Math.max(1, Math.round((topic.end - topic.start) / 60000));
    // 这段话原文：模型还没起名时拿它去问，问回来的名字按段落缓存
    topic.digest = topic.turns
      .map((turn) => [turn.userText, turn.reply].filter(Boolean).join("\n"))
      .join("\n")
      .slice(0, 1000);
    // 名字的来路：你选的 > 她亲口那句 > 她起的 > 原文开头
    const said = herLine(topic);
    const named = String(titles?.[topic.key] || "").trim();
    if (topic.picked) {
      topic.title = topic.picked;
      topic.titleFrom = "picked";
    } else if (said) {
      topic.title = said;
      topic.titleFrom = "her";
    } else if (named) {
      topic.title = named;
      topic.titleFrom = "model";
    } else {
      topic.title = fallbackTitle(topic);
      topic.titleFrom = "fallback";
    }
  }

  return topics;
}

// 她在这段里亲口说过的第一句：短就拿来当标题，太长就让它退回字面挑词
function herLine(topic) {
  const said = (topic.turns || []).find((turn) => turn.selfTalk && turn.reply);
  const line = String(said?.reply || "").split(/[。！？!?\n]/)[0].trim();
  return line.length >= 2 && line.length <= HER_LINE_MAX ? line : "";
}

function peakPath(x, w, h) {
  const y = TRACE_BASE - h;
  const wl = w;
  const wr = w * 1.06;
  const path = `M ${x - wl} ${TRACE_BASE} C ${x - 0.4 * wl} ${TRACE_BASE} ${x - Math.min(14, wl)} ${y} ${x} ${y} C ${x + Math.min(13, wr)} ${y} ${x + 0.42 * wr} ${TRACE_BASE} ${x + wr} ${TRACE_BASE}`;
  return { path, y, wl, wr };
}

const LEVEL_H = [0, 60, 84, 108];

// 相邻峰太挤时只留最高的那座，宁少不叠；最近的峰要给「现在」点和它的标签让位，否则会贴在一起
const MIN_APEX_GAP = 20;
const MIN_PEAK_W = 6;
const NOW_GAP = 40;

function taller(candidate, current) {
  if (candidate.level !== current.level) return candidate.level > current.level;
  if (candidate.h !== current.h) return candidate.h > current.h;
  return candidate.x > current.x;
}

function clash(left, right) {
  return right.x - left.x < MIN_APEX_GAP
    || right.x - right.w / 2 < left.x + left.w / 2;
}

function resolveCollisions(list, width) {
  const right = Math.max(TRACE_MARGIN, width - TRACE_MARGIN - NOW_GAP);
  const peaks = list.slice().sort((a, b) => a.x - b.x);

  const kept = [];
  for (const peak of peaks) {
    let drop = false;
    while (kept.length) {
      const prev = kept[kept.length - 1];
      if (!clash(prev, peak)) break;
      if (taller(peak, prev)) {
        kept.pop();
        continue;
      }
      drop = true;
      break;
    }
    if (!drop) kept.push(peak);
  }

  const overflow = kept.length ? kept[kept.length - 1].x - right : 0;
  if (overflow > 0) {
    for (const peak of kept) peak.x = Math.max(TRACE_MARGIN, peak.x - overflow);
  }

  for (const peak of kept) {
    const room = peak.x - 6;
    if (room > 0 && peak.w / 2 > room) peak.w = room * 2;
  }

  for (let i = 1; i < kept.length; i += 1) {
    const room = kept[i].x - kept[i - 1].x;
    const budget = Math.max(MIN_PEAK_W, room * 0.45);
    kept[i - 1].w = Math.min(kept[i - 1].w, budget);
    kept[i].w = Math.min(kept[i].w, budget);
  }

  kept.forEach((peak, index) => {
    const leftRoom = index > 0 ? peak.x - kept[index - 1].x : 24;
    const rightRoom = index < kept.length - 1 ? kept[index + 1].x - peak.x : 24;
    peak.hit = Math.max(12, Math.min(24, Math.min(leftRoom, rightRoom) * 0.9));
  });

  return kept;
}

export function layoutTrace(turns, actions, width, now, view, titles = {}) {
  const safeWidth = Math.max(320, Number(width) || 1280);
  const moment = Number(now) || Date.now();
  const rangeMax = moment;
  const earliest = turns.length ? Math.min(...turns.map((turn) => turn.start)) : rangeMax;
  const rangeMin = Math.min(earliest, rangeMax - 60000);

  let v0 = rangeMin;
  let v1 = rangeMax;
  if (view && Number.isFinite(view.start) && Number.isFinite(view.end)) {
    const span = Math.min(rangeMax - rangeMin, Math.max(60000, view.end - view.start));
    v0 = Math.max(rangeMin, Math.min(view.start, rangeMax - span));
    v1 = v0 + span;
  }

  const topics = buildTopics(turns, titles);
  const lastTopic = topics[topics.length - 1] || null;
  const past = [];
  let current = null;

  for (const topic of topics) {
    const life = judgeLife(topic, actions, moment);
    topic.life = life;
    if (topic === lastTopic && isCurrent(topic, moment)) {
      current = topic;
      continue;
    }
    past.push(topic);
  }

  const allPeaks = [];
  for (const topic of past) {
    const life = topic.life;
    const h = life.level === 0 ? 0 : LEVEL_H[Math.min(3, life.level)];
    const x = mapX(topic.start, v0, v1, safeWidth);
    const w = life.level === 0 ? 10 : topic.selfTalk ? 24 : mapW(topic.durMin);

    allPeaks.push({
      id: `p:${topic.key}`,
      key: topic.key,
      topic,
      turns: topic.turns,
      level: life.level,
      state: life.state,
      life,
      x,
      h,
      w,
      caption: life.caption,
      sentences: life.sentences,
      rounds: life.rounds,
    });
  }

  const inView = allPeaks.filter(
    (peak) => peak.topic.end >= v0 && peak.topic.start <= v1,
  );
  const visible = resolveCollisions(inView, safeWidth);

  const LABEL_GAP = 56;
  const rowEnds = [];
  for (const peak of visible) {
    let row = 0;
    while (row < 3 && rowEnds[row] !== undefined && peak.x - rowEnds[row] < LABEL_GAP) row += 1;
    peak.labelRow = row < 3 ? row : -1;
    if (row < 3) rowEnds[row] = peak.x;
  }

  for (const peak of visible) {
    if (peak.level === 0) {
      peak.path = "";
      peak.y = TRACE_BASE;
      peak.wl = 0;
      peak.wr = 0;
      continue;
    }
    const shape = peakPath(peak.x, peak.w, peak.h);
    peak.path = shape.path;
    peak.y = shape.y;
    peak.wl = shape.wl;
    peak.wr = shape.wr;
  }

  const sentences = topics.reduce((sum, topic) => sum + topic.life.sentences, 0);
  const retained = past.filter((topic) => topic.life.level > 0 && topic.life.state === "bright").length;

  return {
    peaks: visible,
    current,
    topics,
    t0: v0,
    t1: v1,
    rangeMin,
    rangeMax,
    counts: {
      sentences,
      topics: topics.length,
      retained,
      faded: past.length - retained,
      yourLooks: topics.reduce((sum, topic) => sum + topic.life.looks.keeper, 0),
      herLooks: topics.reduce((sum, topic) => sum + topic.life.looks.her, 0),
    },
  };
}

export function dateStamp(time) {
  const date = new Date(time);
  if (Number.isNaN(date.getTime())) return "—";
  return `${date.getMonth() + 1}/${date.getDate()}`;
}

export function clockStamp(time) {
  const date = new Date(time);
  if (Number.isNaN(date.getTime())) return "--:--";
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

export function fullStamp(time) {
  const date = new Date(time);
  if (!time || Number.isNaN(date.getTime())) return "—";
  return `${dateStamp(time)} ${clockStamp(time)}`;
}
