export function shortTime(value) {
  if (!value) return "—";
  const text = String(value);
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) {
    return text.length >= 19 ? text.slice(11, 19) : text;
  }
  return date.toLocaleTimeString("zh-CN", { hour12: false });
}

export function shortDate(value) {
  if (!value) return "—";
  const text = String(value);
  return text.length >= 10 ? text.slice(0, 10) : text;
}

export function shortStamp(value) {
  if (!value) return "—";
  const date = new Date(String(value));
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("zh-CN", { hour12: false, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function durationText(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value < 60) return `${value.toFixed(value < 10 ? 1 : 0)} 秒`;
  const minutes = Math.floor(value / 60);
  const rest = Math.round(value % 60);
  return `${minutes} 分 ${rest} 秒`;
}

export function elapsedText(start, end) {
  if (!start) return "—";
  const from = new Date(start).getTime();
  const to = end ? new Date(end).getTime() : Date.now();
  if (!Number.isFinite(from) || !Number.isFinite(to)) return "—";
  return durationText(Math.max(0, (to - from) / 1000));
}

export function boolText(value) {
  if (value === true) return "是";
  if (value === false) return "否";
  return "—";
}

export function jsonText(value) {
  try {
    return JSON.stringify(value, null, 2);
  } catch (error) {
    return String(value);
  }
}

export function padRound(value, size = 3) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return String(Math.max(0, Math.trunc(number))).padStart(size, "0");
}

export const STEP_LABELS = {
  read_diet: "读食谱",
  curiosity: "好奇",
  forage: "觅食",
  feed: "投喂",
  filter: "筛选",
  compile: "编译",
  reflect: "反思",
  answer: "回答",
  question: "问题",
  work: "干活",
  backlog: "待编",
  visit: "回看",
  sleep: "睡",
  sweep: "收旧问题",
  followup: "接话",
  memory: "沉淀",
  invite: "叫她留话",
  rest: "歇着",
  events_append: "写事件",
  report_build: "写日报",
};

export function stepLabel(name) {
  return STEP_LABELS[name] || name || "未知步骤";
}

export const STAT_LABELS = {
  satiety: "饱腹",
  fatigue: "疲惫",
  focus: "专注",
  curiosity: "好奇",
  caution: "审慎",
  openness: "开放",
  stubbornness: "固执",
  energy: "精力",
  hunger: "饥饿",
  intimacy: "亲密",
};

export const DEPTH_LABELS = { shallow: "浅挖", medium: "中挖", deep: "深挖", skip: "不挖" };

export const EVENT_LABELS = {
  forage: "觅食",
  curiosity: "好奇",
  filter: "筛选",
  compile: "编译",
  reflect: "反思",
  answer: "回答",
  answer_believe: "信了",
  answer_doubt: "起疑",
  answer_revise_accept: "接受更正",
  answer_revise_resist: "不肯改口",
  answer_revise_unsure: "更正存疑",
  knock: "敲门",
  wake: "醒来",
  sleep: "沉睡",
  rest: "休息",
  submit: "送批",
  score: "打分",
};

export const STATUS_LABELS = {
  idle: "空闲",
  running: "进行中",
  done: "完成",
  failed: "失败",
  partial: "部分完成",
  pending: "等待",
  queued: "排队中",
};

export function statChanges(changes) {
  if (!changes) return "—";
  const parts = Object.entries(changes).map(([key, value]) => {
    const sign = Number(value) > 0 ? "+" : "";
    return `${STAT_LABELS[key] || key} ${sign}${value}`;
  });
  return parts.join(" / ") || "—";
}

export function depthLabel(value) {
  return DEPTH_LABELS[String(value || "").toLowerCase()] || value || "—";
}

export function eventLabel(value) {
  return EVENT_LABELS[value] || value || "其他";
}

export function statusLabel(value) {
  return STATUS_LABELS[value] || value || "—";
}
