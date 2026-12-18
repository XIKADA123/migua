// 命线：只做纯计算，不碰 DOM、不读 localStorage、不产生随机数，同一段历史必须画出同一条曲线
import { isCurrent, judgeLife } from "./traceLife";

export const TRACE_BASE = 210;
export const TRACE_MARGIN = 42;

export function normalize(value) {
  return String(value ?? "")
    .replace(/[\uFF01-\uFF5E]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0xfee0))
    .replace(/\u3000/g, " ")
    .toLowerCase()
    .replace(/[\s\p{P}\p{S}]/gu, "");
}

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

// 话题：连续几轮说同一件事就并成一个话题；隔 TOPIC_WINDOW（10 分钟）以上，文字再像也算新话题
const TOPIC_WINDOW = 10 * 60000;

function bigrams(text) {
  const set = new Set();
  for (let i = 0; i + 2 <= text.length; i += 1) set.add(text.slice(i, i + 2));
  return set;
}

function asksBack(turn) {
  const reply = String(turn.reply || "").trim();
  if (!reply) return false;
  return /[？?]/.test(reply) || /(吗|呢|么)[。！!…]*$/.test(reply);
}

function sameTopic(prev, turn) {
  if (!prev) return false;
  const b = normalize(turn.userText);
  if (!b) return false;
  // 她自己先开口的那轮没有 user 文本（她在对话页抛的话、问的话）：下一句就是回她，隔多久都算同一个来回
  if (!prev.userText) return true;
  if (turn.start - prev.end > TOPIC_WINDOW) return false;
  const a = normalize(prev.userText || prev.reply);
  if (!a) return false;

  const mine = bigrams(b);
  const theirs = bigrams(a);
  let shared = 0;
  for (const gram of mine) if (theirs.has(gram)) shared += 1;
  const union = mine.size + theirs.size - shared;

  if (mine.size >= 2 && union > 0 && shared / union >= 0.2) return true;
  if (shared >= 2) return true;
  if (shared >= 1 && Math.min(a.length, b.length) <= 8) return true;
  if (asksBack(prev)) return true;
  if (b.length <= 4) return true;
  return false;
}

// 话题标题：分词后挑重复出现的实词拼成「鸟鸣 · 凤凰」，不调模型，同一段对话每次标题都一样
// 这张表只挡“本身没信息量”的字眼；有实义的词该上标题就上，能穷举的穷举，穷举不完的交给下面的规则
const TITLE_STOP = new Set([
  // 助词、语气词、叹词
  "的", "地", "得", "了", "着", "过", "吗", "呢", "吧", "啊", "呀", "嘛", "么", "哈", "啦", "哦", "噢", "唉", "哎", "喂",
  // 代词
  "我", "你", "她", "他", "它", "咱", "咱们", "我们", "你们", "他们", "她们", "它们", "大家", "自己", "别人",
  "这", "那", "这个", "那个", "这些", "那些", "这样", "那样", "这种", "那种", "这里", "那里", "这儿", "那儿", "这边", "那边",
  "什么", "怎么", "怎样", "怎么样", "为什么", "怎么办", "哪", "哪个", "哪里", "哪儿", "谁", "多少", "几个", "多久", "多大",
  // 副词、连词、介词
  "就", "都", "也", "还", "又", "很", "太", "更", "最", "再", "才", "只", "光", "刚", "总", "老", "挺", "蛮",
  "已经", "曾经", "正在", "一直", "马上", "立刻", "常常", "偶尔", "总是", "反正", "大概", "好像", "似乎",
  "被", "把", "给", "和", "与", "跟", "及", "而", "在", "于", "对", "向", "从", "往", "为",
  "因为", "所以", "但是", "可是", "不过", "然后", "而且", "并且", "如果", "要是", "虽然", "即使", "只要",
  "除了", "关于", "或者", "还是", "就是", "不是", "其实", "只是", "还有", "总之", "毕竟", "于是", "因此",
  "不然", "否则", "例如", "比如", "之类", "那就", "那么", "这么", "的话", "这不", "要不",
  // 判断、存在、否定、能愿
  "是", "有", "没", "没有", "不", "不要", "别", "不会", "不能", "不行", "不用", "不必", "未必", "需要",
  "可能", "应该", "可以", "能够", "愿意", "必须",
  // 数量、时间、程度这类虚指
  "一个", "一下", "一点", "一些", "一样", "一起", "一半", "一点",
  "现在", "时候", "当时", "刚才", "以后", "之前", "之后", "今天", "明天", "昨天", "最近", "有时",
  "非常", "特别", "十分", "有点", "有些", "比较", "更加", "稍微", "几乎", "差不多",
  // 空口话：说了也指不出什么
  "觉得", "感觉", "知道", "认为", "表示", "告诉", "看看", "看到", "看见", "听到", "想到",
  "问题", "东西", "事情", "情况", "方面", "样子", "类似", "传说", "真的", "确实", "当然",
  "清楚", "明白", "干嘛", "忘了", "闲着", "你在", "你看", "哎呀",
  "溜达", "逛逛", "起来", "下去", "上来", "出来", "回来",
]);

// 列表外的还有一类：词尾挂着助词/语气的（说得、看了、想吧），按规则挡，不必一个个列进来
const TITLE_TAIL = /[了着过的吧呢吗啊呀嘛么哈啦哦噢唉哎]$/;
// 能当标题的词放宽到两到六个字，凑不满就少拼一个，宁短不长
const TITLE_MIN_WORD = 2;
const TITLE_MAX_WORD = 6;
const TITLE_MAX_WORDS = 3;
const TITLE_MAX_CHARS = 14;
// 她亲口那句能直接当标题的上限；字面回落时最多取几个字
const HER_LINE_MAX = 18;
const TITLE_FALLBACK_CHARS = 12;

function usableWord(word) {
  if (word.length < TITLE_MIN_WORD || word.length > TITLE_MAX_WORD) return false;
  if (TITLE_STOP.has(word) || TITLE_TAIL.test(word)) return false;
  return /^[\u4e00-\u9fa5]+$/.test(word);
}

// 分词只有一套：能用 Intl.Segmenter 就用，退化成两字滑窗也只是兜底
function segments(text) {
  const body = String(text || "");
  const segmenter =
    typeof Intl !== "undefined" && Intl.Segmenter
      ? new Intl.Segmenter("zh", { granularity: "word" })
      : null;
  if (!segmenter) {
    const out = [];
    for (let i = 0; i + 2 <= body.length; i += 1) out.push(body.slice(i, i + 2));
    return out;
  }
  return [...segmenter.segment(body)].filter((part) => part.isWordLike).map((part) => part.segment);
}

function titleWords(texts) {
  const counts = new Map();
  const firstAt = new Map();
  let order = 0;

  for (const item of texts) {
    for (const raw of segments(item.text)) {
      const word = raw.trim();
      if (!usableWord(word)) continue;
      counts.set(word, (counts.get(word) || 0) + item.weight);
      if (!firstAt.has(word)) firstAt.set(word, order);
      order += 1;
    }
  }

  const ranked = [...counts.entries()]
    .filter(([, count]) => count >= 2)
    .sort(
      (a, b) =>
        b[1] - a[1] ||
        b[0].length - a[0].length ||
        firstAt.get(a[0]) - firstAt.get(b[0]),
    );

  const picked = [];
  for (const [word] of ranked) {
    if (picked.length >= TITLE_MAX_WORDS) break;
    if (picked.some((item) => [...item].some((ch) => word.includes(ch)))) continue;
    const next = [...picked, word].join(" · ");
    if (picked.length && [...next].length > TITLE_MAX_CHARS) break;
    picked.push(word);
  }
  return picked;
}

// 一句里最像“这段在说什么”的那截：先剥掉开头的口头话，再取最长的一个实词，实在没有才砍字
function strongestPhrase(text) {
  let body = String(text || "")
    .split(/[。！？!?\n]/)[0]
    .replace(/[\s\p{P}\p{S}]/gu, "");
  const lead = /^(?:行吧|好吧|对啊|是吧|那么|所以|然后|不过|可是|但是|还有|就是|那|你|我|她|他|它|这|嗯|哦|啊|哎)/;
  for (let round = 0; round < 6; round += 1) {
    const next = body.replace(lead, "");
    if (next === body) break;
    body = next;
  }
  let best = "";
  for (const raw of segments(body)) {
    const word = raw.trim();
    if (!usableWord(word)) continue;
    if (word.length > best.length) best = word;
  }
  if ([...best].length >= 2) return best;
  const head = [...body].slice(0, TITLE_FALLBACK_CHARS).join("");
  return [...head].length >= 4 ? head : "";
}

function titleOf(topic) {
  const texts = [];
  for (const turn of topic.turns) {
    if (turn.userText) texts.push({ text: turn.userText, weight: 2 });
    if (turn.reply) texts.push({ text: turn.reply, weight: 1 });
  }
  const words = titleWords(texts);
  const name = words.join(" · ");
  if ([...name].length >= 6) return name;
  // 没有重复出现的词就退一步：从话里挑最像实词的一段，而不是硬砍前十个字
  const said = topic.turns.find((turn) => turn.userText)?.userText || topic.turns[0]?.reply || "";
  return strongestPhrase(said) || name || "没起名的一段";
}

export function buildTopics(turns) {
  const topics = [];
  let current = null;

  for (const turn of turns) {
    const text = normalize(turn.userText);
    const prevTurn = current ? current.turns[current.turns.length - 1] : null;
    // 我按「接上一次」发的话带着话题名：那就是明说要接着聊，隔多久都并回这一段
    const picked = String(turn.topic || "").trim();
    const merge = Boolean(current && (picked || sameTopic(prevTurn, turn)));

    if (!merge) {
      current = {
        key: `topic:${turn.startTs}`,
        turns: [],
        start: turn.start,
        end: turn.end,
        startTs: turn.startTs,
        endTs: turn.endTs,
        lastText: "",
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
    current.end = turn.end;
    current.endTs = turn.endTs;
    if (text) current.lastText = text;
    if (turn.userText) current.lastUser = turn.userText.trim();
    if (turn.reply) current.lastReply = turn.reply.trim();
  }

  for (const topic of topics) {
    topic.count = topic.turns.length;
    topic.durMin = Math.max(1, Math.round((topic.end - topic.start) / 60000));
    // 标题只认她的原话或你选中的那句；两样都没有，才用字面挑词垫底
    topic.title = topic.picked || herLine(topic) || titleOf(topic);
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

export function layoutTrace(turns, actions, width, now, view) {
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

  const topics = buildTopics(turns);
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
