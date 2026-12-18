<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import TraceLine from "../components/TraceLine.vue";
import TraceRead from "../components/TraceRead.vue";
import { api } from "../lib/api";
import { beginGaze, checkGaze, endGaze, hydrateGaze, readGaze } from "../lib/gaze";
import { markInitiativeAnswered, readInitiativeState } from "../lib/initiative";
import { readNotes, STORAGE_KEY as NOTES_KEY } from "../lib/notes";
import { useInkSweep } from "../lib/sweep";
import { buildTurns, clockStamp, layoutTrace } from "../lib/trace";
import { visitsForTopic } from "../lib/traceLife";
import "../styles/trace.css";

// 闲聊和作答同一个上限：真闲聊不会打五百字
const MAX_QUESTION_CHARS = 200;
// 回答她的问题走 answers 账本，后端上限 200 字，前端提前拦住
const MAX_ANSWER_CHARS = 200;

const offline = ref(false);
const messages = ref([]);
const gaze = ref(readGaze());

// 加载 = 命线成形：扫头沿真实基线循环扫，数据到达后从当前相位补完最后一趟，峰跟在扫头后逐座升起
const { sweeping, revealing, inking, inkOrigin, inkSpan, lit, start, finish, attach } =
  useInkSweep({ loop: 1600, inset: 42 });

const question = ref("");
const sending = ref(false);
const awaiting = ref(false);
const error = ref("");
const notice = ref("");
const curio = ref(null);
const visits = ref([]);
const notes = ref([]);
const followups = ref([]);
const live = ref(null);
let typeTimer = 0;
let liveTimer = 0;
const inviting = ref(false);
const inviteReply = ref("");
const initiativeState = ref(readInitiativeState());
const pendingTopic = ref("");
// 「她接着说」被她自己说出口后不会再变；你不接就本地收起来，换一条新的再冒出来
const dismissedFollowup = ref(readDismissedFollowup());

// 「她回看 +N」：上次进页记到她最近一条回看的时间，这次进页数出那之后她又回看了几条
const HER_LOOKS_SEEN_KEY = "miluan_trace_her_looks_seen_ts";
const herLooksDelta = ref(0);

function markHerLooksSeen() {
  // 和 traceLife 同一条口径：应你之邀留话只算「说」，不算她回看
  const rows = visits.value.filter((row) => String(row?.kind || "") !== "invite");
  const stamps = rows.map((row) => String(row?.ts || "")).filter(Boolean).sort();
  const latest = stamps.length ? stamps[stamps.length - 1] : "";
  let baseline = null;
  try {
    baseline = localStorage.getItem(HER_LOOKS_SEEN_KEY);
  } catch (error) {
    baseline = null;
  }
  // 第一次进页只记基数，不把历史回看当成「期间新增」
  herLooksDelta.value =
    baseline === null ? 0 : rows.filter((row) => String(row?.ts || "") > baseline).length;
  // 账本是空的就不写，免得下次拿空串当基线把全部历史算成新增
  if (latest) {
    try {
      localStorage.setItem(HER_LOOKS_SEEN_KEY, latest);
    } catch (error) {
      // 本地写不进去就不记，不影响页面
    }
  }
}

function readDismissedFollowup() {
  // 「不理」现在记在服务端，不再读这台浏览器的缓存
  return "";
}
const inputRef = ref(null);
const queuedId = ref("");
const queuedAsked = ref(null);
// 投喂：链接 + 一句推荐语，进她自己的篮子，不插队、不占觅食名额
const feedOpen = ref(false);
const feedUrl = ref("");
const feedNote = ref("");
const feeding = ref(false);
const feedBasket = ref([]);
const feedPending = computed(
  () => feedBasket.value.filter((row) => row?.status === "pending").length,
);
// 抽屉里只列她还没动的；动过的撤不回来，不占位置
const pendingFeeds = computed(() => feedBasket.value.filter((row) => row?.status === "pending"));
const feedBusy = ref("");

// 她在问你：她主动提的问题在这里答，和她自己觅食的搜索词解耦
const questions = ref([]);
const qBusy = ref(false);
// 等她回（队里 pending）时允许撤回，不让她下一轮再回这句
const cancellingAsk = ref(false);
// 用主输入框回答她的问题：记下正在答哪条，发送时走 answers 账本而不是闲聊
const answeringQuestion = ref(null);
const askingQuestion = computed(() =>
  questions.value.find((row) => row?.status === "asking") || null,
);

// 问题不带答案就只是她的独白；已读的只留最近几条，旧的折起来，免得越堆越高
const Q_RECENT = 1;
const qShowAll = ref(false);
function qWaiting(row) {
  return row?.status === "asking" || row?.status === "answered";
}
const visibleQuestions = computed(() => {
  if (qShowAll.value) return questions.value;
  return questions.value.filter((row, i) => i < Q_RECENT || qWaiting(row));
});
const hiddenQCount = computed(() => questions.value.length - visibleQuestions.value.length);

const selectedId = ref("");
const lookingKey = ref("");
const view = ref(null);
const width = ref(Math.max(320, window.innerWidth));
const now = ref(Date.now());

let clockTimer = 0;
let lookTimer = 0;
let queueTimer = 0;
let historyTimer = 0;
let questionTimer = 0;
let queueDeadline = 0;

const turns = computed(() => buildTurns(messages.value, followups.value));
// 每段叫什么由她自己读出来：后端问她一次，名字按段落缓存在服务端，不重复问
const topicTitles = ref({});
const layout = computed(() =>
  layoutTrace(
    turns.value,
    { gaze: gaze.value, visits: visits.value, notes: notes.value },
    width.value,
    now.value,
    view.value,
    topicTitles.value,
  ),
);
let titleSignature = "";
let titleRetry = 0;
async function resolveTopicTitles() {
  const need = (layout.value?.topics || [])
    .filter((topic) => topic.titleFrom === "fallback" && topic.digest)
    .slice(0, 6)
    .map((topic) => ({ key: topic.key, text: topic.digest }));
  const signature = need.map((item) => item.key).join("|");
  if (!signature || signature === titleSignature) return;
  titleSignature = signature;
  try {
    const data = await api.chatTitles(need);
    const titles = data?.titles || {};
    if (!Object.keys(titles).length) {
      // 她这会儿忙着（模型被占着），过会儿再问，不把没名字的样子一直留着
      titleSignature = "";
      clearTimeout(titleRetry);
      titleRetry = setTimeout(resolveTopicTitles, 90000);
      return;
    }
    topicTitles.value = { ...topicTitles.value, ...titles };
  } catch (err) {
    titleSignature = ""; // 这次没问到，下次再问
  }
}
watch(
  () => (layout.value?.topics || []).map((topic) => `${topic.key}:${topic.titleFrom}`).join("|"),
  resolveTopicTitles,
  { immediate: true },
);
const peaks = computed(() => layout.value.peaks);
const counts = computed(() => layout.value.counts);

const selectedPeak = computed(
  () => peaks.value.find((peak) => peak.id === selectedId.value) || null,
);

// 输入框左边只有一个按钮，来回切两档：新话题 ↔ 接上一次；点了她抛的话题才叫「已选择话题」
const topicMode = ref("new");
const lastTopic = computed(() => {
  const list = peaks.value.filter((peak) => peak?.topic?.title);
  return String(list[list.length - 1]?.topic?.title || "");
});
const sendTopic = computed(() =>
  pendingTopic.value || (topicMode.value === "continue" ? lastTopic.value : ""),
);
// 按钮旁边把话题名露出来：接了哪个、接上一次接的是哪个，都看得见
const topicShown = computed(() =>
  answerMode.value ? String(answeringQuestion.value?.topic || "") : sendTopic.value,
);
const topicLabel = computed(() => {
  // 正在回答她的问题也算接上了话题：那道题自带 topic，不用再选
  if (answerMode.value || pendingTopic.value) return "已选择话题";
  return topicMode.value === "continue" ? "接上一次" : "新话题";
});
// 半小时内进来默认接着上一次聊；过了就回到新话题
const CONTINUE_WINDOW_MS = 30 * 60 * 1000;
let topicDefaulted = false;
watch(
  peaks,
  (list) => {
    if (topicDefaulted || !list.length) return;
    topicDefaulted = true;
    const lastAt = Number(list[list.length - 1]?.topic?.end) || 0;
    if (lastTopic.value && lastAt && Date.now() - lastAt <= CONTINUE_WINDOW_MS) {
      topicMode.value = "continue";
    }
  },
  { immediate: true },
);

function cycleTopic() {
  // 回答模式由那道题自带话题，按钮不再切换
  if (answerMode.value) return;
  if (pendingTopic.value) {
    pendingTopic.value = "";
    topicMode.value = "new";
  } else if (topicMode.value === "continue") {
    topicMode.value = "new";
  } else if (lastTopic.value) {
    topicMode.value = "continue";
  }
  inputRef.value?.focus();
}

const viewItem = computed(() => {
  const peak = selectedPeak.value;
  if (!peak) return null;
  return {
    id: peak.id,
    key: peak.key,
    topic: peak.topic,
    turns: peak.topic.turns,
    life: peak.life,
    live: lookingKey.value === peak.key,
  };
});

const viewVisits = computed(() => visitsForTopic(viewItem.value?.topic, visits.value));

const herNoteHere = computed(() => {
  const rows = viewVisits.value.filter((row) => String(row.note || "").trim());
  return rows.length ? rows[rows.length - 1].note : "";
});

const canInviteHere = computed(
  () => (viewItem.value?.life?.level || 0) >= 2 && !herNoteHere.value,
);

const recent = computed(() => {
  const topics = layout.value.topics;
  const topic = topics[topics.length - 1] || null;
  if (!topic) return null;
  const from = clockStamp(topic.start);
  const to = clockStamp(topic.end);
  const turns = topic.turns || [];
  const lastTurn = turns[turns.length - 1] || null;
  const said = String(lastTurn?.userText || "").trim();
  const reply = String(lastTurn?.reply || "").trim();
  return {
    title: topic.title,
    range:
      from === to
        ? `${from} · ${topic.count} 个来回`
        : `${from} — ${to} · ${topic.count} 个来回`,
    said,
    reply,
    wait: Boolean(said) && !reply,
  };
});

// 她最近一轮想聊的事来自 /api/curiosity；回看/邀请也写进同一份账本，但不是觅食念头，不能当「这一轮她在想」
const CHAT_KINDS = new Set(["visit", "invite", "invite_refused"]);
const initiative = computed(() => {
  const list = Array.isArray(curio.value?.records) ? curio.value.records : [];
  const latest = curio.value?.latest || null;
  const record =
    list.find((row) => !CHAT_KINDS.has(String(row?.kind || ""))) ||
    (latest && !CHAT_KINDS.has(String(latest.kind || "")) ? latest : null);
  if (!record) return null;
  // 同一条念头下常有几个检索意图指向同一个话题，展示时去重，别把「想聊」摆两遍
  const topics = [
    ...new Set(
      (record.interests || [])
        .map((item) => String(item?.topic || item?.query || "").trim())
        .filter(Boolean),
    ),
  ].slice(0, 2);
  return {
    ts: String(record.ts || ""),
    round: record.round,
    thought: String(record.thought || "").trim(),
    topics,
  };
});

const initiativeOpen = computed(
  () => Boolean(initiative.value?.ts) && initiative.value.ts !== initiativeState.value.answeredTs,
);

const pendingFollowup = computed(() => {
  const list = followups.value;
  if (!list.length) return null;
  const last = list[list.length - 1];
  if (String(last.ts || "") === dismissedFollowup.value) return null;
  const saidAt = new Date(last.ts).getTime();
  if (!Number.isFinite(saidAt)) return null;
  const replied = messages.value.some(
    (row) => row.role === "user" && new Date(row.ts).getTime() > saidAt,
  );
  return replied ? null : last;
});

const answerMode = computed(() => Boolean(answeringQuestion.value?.id));
const overLimit = computed(
  () => question.value.length > (answerMode.value ? MAX_ANSWER_CHARS : MAX_QUESTION_CHARS),
);
const typing = computed(() => question.value.trim().length > 0);
const inputHint = computed(() => {
  if (sending.value) return "她正在写…";
  if (overLimit.value) return "太长了";
  return "ENTER";
});
const inputPlaceholder = computed(() =>
  answerMode.value ? "回答她，200 字以内…" : "再说一句…",
);

// 正在作答的那条直接顶着「正在回答她」，取消后自然回到「她在问你」
function qKicker(row) {
  if (answeringQuestion.value?.id === row?.id) return "正在回答她";
  return row?.status === "asking" ? "她在问你" : "她问过";
}

function toggleTopic(name) {
  // 选话题是普通聊天，先把「正在回答她」退出，免得这句话被当成答案递进账本
  answeringQuestion.value = null;
  pendingTopic.value = pendingTopic.value === name ? "" : name;
  inputRef.value?.focus();
}

function onResize() {
  width.value = Math.max(320, window.innerWidth);
}

function onView(next) {
  view.value = next;
}

function onGaze(result) {
  if (result?.data) gaze.value = result.data;
  if (result?.counted) {
    const peak = peaks.value.find((item) => item.key === result.key);
    api
      .recordLook({
        key: result.key,
        turn_ts: peak?.topic?.startTs || "",
        ms: result.delta || 0,
      })
      .catch(() => {});
  }
}

// 点开才叫回看：门槛 = max(5s, 来回数 * 5s)，同一话题 30 秒内不重复计（冷却在 gaze.js）
function lookNeedOf(peak) {
  return Math.max(5000, (Number(peak?.rounds) || 1) * 5000);
}

function startLook(peak) {
  if (!peak?.key) return;
  endLook();
  lookingKey.value = peak.key;
  const need = lookNeedOf(peak);
  beginGaze(peak.key, need);
  lookTimer = setTimeout(() => {
    lookTimer = 0;
    const result = checkGaze();
    if (result?.counted) onGaze(result);
  }, need);
}

function endLook() {
  if (lookTimer) {
    clearTimeout(lookTimer);
    lookTimer = 0;
  }
  const result = endGaze();
  if (result?.counted) onGaze(result);
  lookingKey.value = "";
}

function onSelect(id) {
  endLook();
  selectedId.value = id;
  inviteReply.value = "";
  const peak = peaks.value.find((item) => item.id === id);
  if (peak) startLook(peak);
}

function onClear() {
  endLook();
  selectedId.value = "";
  inviteReply.value = "";
}

let pressAt = null;

function onPress(event) {
  pressAt = { x: event.clientX, y: event.clientY };
}

function onBackdrop(event) {
  if (!selectedId.value && !inviteReply.value) return;
  if (!event.target.closest?.(".trace-stage")) return;
  if (event.target.closest?.("button, a, input, textarea, form, .trace-peak")) return;
  const moved = pressAt ? Math.hypot(event.clientX - pressAt.x, event.clientY - pressAt.y) : 0;
  if (moved > 6) return;
  onClear();
}

function onKeydown(event) {
  if (event.key !== "Escape") return;
  if (!selectedId.value && !inviteReply.value) return;
  onClear();
  event.preventDefault();
  event.stopImmediatePropagation();
}

function onVisibility() {
  if (document.visibilityState === "hidden") endLook();
}

function onEnter(event) {
  if (event.isComposing) return;
  event.preventDefault();
  send();
}

function settleInitiative() {
  // 你只要开口回了一句，就算接过了她留在「现在」的那句话：她不必再等这条被看见；
  // 挂上的话题仍是这一句用掉的，清掉它别把她的线留到下一句
  if (initiativeOpen.value) {
    initiativeState.value = markInitiativeAnswered(initiative.value.ts);
  }
  pendingTopic.value = "";
  topicMode.value = "new";
}

// 她这句接话你不接：记到服务端，换设备也不会再冒出来
async function dismissFollowup(row) {
  const ts = String(row?.ts || "");
  if (!ts) return;
  dismissedFollowup.value = ts;
  try {
    await api.dismissChat("followup", ts);
  } catch (err) {
    notice.value = "这一下没记下来，下次可能还会冒出来。";
  }
}

async function refreshCurio() {
  try {
    const data = await api.curiosity(12);
    if (data) curio.value = data;
  } catch (err) {
  }
}

async function refreshVisits() {
  const data = await api.chatVisits(0).catch(() => null);
  if (Array.isArray(data?.visits)) visits.value = data.visits;
}

async function saveNote(payload) {
  error.value = "";
  try {
    const data = await api.saveNote(payload);
    if (Array.isArray(data?.notes)) notes.value = data.notes;
  } catch (err) {
    error.value = `批注没存上：${err.message}`;
  }
}

async function inviteNote() {
  const topic = viewItem.value?.topic;
  const turnTs = topic?.startTs;
  if (!turnTs || inviting.value) return;
  if (!(topic?.turns || []).some((turn) => turn.hasUser)) return;
  inviting.value = true;
  inviteReply.value = "";
  error.value = "";
  try {
    const data = await api.inviteNote({ turn_ts: turnTs });
    inviteReply.value = data?.text || "";
    if (data?.accepted) {
      inviteReply.value = "";
      await refreshVisits();
      refreshCurio();
    }
  } catch (err) {
    error.value = `话没递进去：${err.message}`;
  } finally {
    inviting.value = false;
  }
}

function toggleFeed() {
  feedOpen.value = !feedOpen.value;
  error.value = "";
  notice.value = "";
}

async function refreshFeed() {
  try {
    const data = await api.feedBasket(50);
    feedBasket.value = Array.isArray(data?.feeds) ? data.feeds : [];
  } catch (err) {
  }
}

// 她在问你：拉取问题账本，每条带最新一条回答（她信没信、她怎么回的）
async function loadQuestions() {
  try {
    const data = await api.questions(100);
    const rows = Array.isArray(data?.questions) ? data.questions : [];
    // 标了不理的不再挂在输入区上；闲聊只是她的独白，留在对话流里，不进这个列表
    questions.value = rows.filter((row) => row?.status !== "dismissed" && row?.kind !== "chat");
    // 正在作答的那条要是已经答过/被收起，退出作答态，避免再把话递进一个旧问题
    if (answeringQuestion.value?.id) {
      const row = questions.value.find((item) => item.id === answeringQuestion.value.id);
      if (!row || row.status !== "asking") answeringQuestion.value = null;
    }
  } catch (err) {
  }
}

const Q_BELIEF_WORDS = { believe: "她信了", doubt: "她不信", unsure: "将信将疑" };
function qBeliefWord(answer) {
  if (!answer) return "";
  if (answer.status === "pending") return "等她读";
  if (answer.status === "withdrawn") return "已撤回";
  if (answer.status === "superseded") return "后被更正";
  if (answer.status === "disputed") return answer.note || "存疑";
  return Q_BELIEF_WORDS[answer.belief] || "读过了";
}

// 她读完了：信了就去落地的那个页面改口，不信就自己决定接着聊还是算了
const Q_LANDED = {
  memory: { word: "已记进旧简", to: "#/memory", label: "记忆页" },
  compile_backlog: { word: "已记进知识页", to: "#/wiki", label: "知识页" },
};
function qPersuaded(q) {
  return q?.answer?.status === "read" && q.answer?.belief === "believe";
}
function qLanded(q) {
  return Q_LANDED[q?.answer?.landed] || null;
}
async function useAsTopic(q) {
  // 当话题聊：不往输入框塞她的话，也不递进答案账本，只把这条收起来，聊天照常
  if (qBusy.value) return;
  qBusy.value = true;
  error.value = "";
  try {
    await api.dismissQuestion(q.id, true);
    if (answeringQuestion.value?.id === q?.id) answeringQuestion.value = null;
    await loadQuestions();
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    qBusy.value = false;
  }
}
// 点「回答」：不弹独立输入框，把主输入框变成回答她这条的入口
function answerQ(q) {
  // 作答是另一条线：不碰她留的话和别的问题
  answeringQuestion.value = { id: String(q?.id || ""), question: String(q?.question || "") };
  inputRef.value?.focus();
}
function cancelAnswerQ() {
  answeringQuestion.value = null;
}
async function dismissQ(q) {
  if (qBusy.value) return;
  qBusy.value = true;
  error.value = "";
  notice.value = "";
  try {
    await api.dismissQuestion(q.id);
    if (answeringQuestion.value?.id === q?.id) answeringQuestion.value = null;
    await loadQuestions();
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    qBusy.value = false;
  }
}
// 她还没读到之前，回答可以拿回来重答；读过之后只能改口，不能撤回
async function withdrawAnswerQ(q) {
  const answerId = String(q?.answer?.id || "");
  if (!answerId || qBusy.value) return;
  qBusy.value = true;
  error.value = "";
  notice.value = "";
  try {
    await api.withdrawAnswer(answerId);
    if (answeringQuestion.value?.id === q?.id) answeringQuestion.value = null;
    notice.value = "回答撤回了，这题还能重答。";
    await loadQuestions();
  } catch (err) {
    error.value = err.message || String(err);
  } finally {
    qBusy.value = false;
  }
}
// 晾她抛的话题：本地先收起来，同时记进服务端，她下一轮还想聊就再冒出来
async function dismissInitiative() {
  const ts = String(initiative.value?.ts || "");
  if (!ts) return;
  initiativeState.value = markInitiativeAnswered(ts);
  pendingTopic.value = "";
  try {
    await api.dismissChat("initiative", ts);
  } catch (err) {
    notice.value = "这一下没记下来，下次可能还会冒出来。";
  }
}

// 投喂只放进篮子，不保证她马上吃：她睡着她累着，东西就留在那儿
async function submitFeed() {
  const url = feedUrl.value.trim();
  if (!url || feeding.value) return;
  feeding.value = true;
  error.value = "";
  notice.value = "";
  try {
    const result = await api.feed(url, feedNote.value.trim());
    const title = String(result?.feed?.title || url);
    feedUrl.value = "";
    feedNote.value = "";
    feedOpen.value = false;
    notice.value = `放进她篮子了：《${title}》。她醒着、饿了或好奇才会碰。`;
    await refreshHistory({ force: true });
    await refreshFeed();
  } catch (err) {
    const message = String(err?.message || "");
    error.value = message.includes("打不开")
      ? `她没接住：《${url}》打不开，这条留了“坏了”的记录。`
      : `没投进去：${message}`;
    await refreshFeed();
  } finally {
    feeding.value = false;
  }
}

// 篮子抽屉：撤回只对没动过的那份有用
async function withdrawFeed(row) {
  if (!row?.id || feedBusy.value) return;
  feedBusy.value = row.id;
  error.value = "";
  notice.value = "";
  try {
    await api.removeFeed(row.id);
    notice.value = `从篮子里拿回来了：《${row.title || row.url}》。`;
    // 撤回连对话流里那句“投喂：…”一起收走，不然它还挂在那儿像她没回
    await refreshHistory({ force: true });
  } catch (err) {
    error.value = `没撤回来：${err.message}`;
  } finally {
    feedBusy.value = "";
  }
}

function stopQueueWatch() {
  if (queueTimer) {
    clearInterval(queueTimer);
    queueTimer = 0;
  }
  queueDeadline = 0;
}

function clearQueued() {
  queuedId.value = "";
  queuedAsked.value = null;
  stopQueueWatch();
}

function finishQueued() {
  clearQueued();
  awaiting.value = false;
  notice.value = "";
  endLook();
  selectedId.value = "";
  view.value = null;
}

async function cancelAsk() {
  const id = queuedId.value;
  if (!id || cancellingAsk.value) return;
  cancellingAsk.value = true;
  try {
    await api.cancelQueue(id);
    notice.value = "取消了，这句话撤了。";
    clearTyping();
    live.value = null;
    finishQueued();
  } catch (err) {
    // 409：她已经回了/拒了，撤不掉，留着轮询把回复接进来
    notice.value = err?.message || "撤不掉了。";
  } finally {
    cancellingAsk.value = false;
  }
}

async function pollQueue() {
  const id = queuedId.value;
  if (!id) {
    stopQueueWatch();
    return;
  }
  if (queueDeadline && Date.now() > queueDeadline) {
    stopQueueWatch();
    queuedId.value = "";
    queuedAsked.value = null;
    awaiting.value = false;
    notice.value = "这句话还在队里，等下一轮跑完再刷新看看。";
    return;
  }

  let data = null;
  try {
    data = await api.queue();
  } catch (err) {
    return;
  }
  const message = [...(data?.messages || []), ...(data?.dead_letter || [])].find(
    (row) => row?.id === id,
  );
  if (!message) return;

  if (message.status === "done") {
    const askedText = queuedAsked.value?.content || String(message.content || "");
    if (askedText && !messages.value.some((row) => row.role === "user" && row.content === askedText)) {
      messages.value = [...messages.value, { role: "user", content: askedText, ts: String(message.ts || "") }];
    }
    typeReply(String(message.result_answer || "……"), askedText);
    finishQueued();
    refreshCurio();
    return;
  }

  if (message.status === "refused" || message.status === "failed") {
    notice.value =
      message.status === "refused"
        ? `她这轮没接：${message.last_decision_reason || "她没想回答"}`
        : "这句话没递进去，等会儿再试。";
    clearTyping();
    live.value = null;
    clearQueued();
    awaiting.value = false;
  }
}

function startQueueWatch() {
  if (queueTimer) return;
  queueDeadline = Date.now() + 45 * 60 * 1000;
  queueTimer = setInterval(pollQueue, 4000);
  pollQueue();
}

function clearTyping() {
  if (typeTimer) clearInterval(typeTimer);
  if (liveTimer) clearInterval(liveTimer);
  typeTimer = 0;
  liveTimer = 0;
}

async function refreshLiveState() {
  if (!live.value || live.value.text) return;
  try {
    const data = await api.status();
    const status = data?.stats?.status || {};
    const tired = Number(status.fatigue) >= 70 || Number(status.satiety) <= 20;
    const busy = Boolean(data?.schedule?.busy);
    live.value = {
      ...live.value,
      state: tired ? "她太累了，得缓一会儿。" : busy ? "她在忙这一轮的事。" : "她在想。",
    };
  } catch (err) {
  }
}

function startLive(asked) {
  clearTyping();
  live.value = { ask: asked, state: "话递过去了。", text: "" };
  liveTimer = setInterval(refreshLiveState, 5000);
  refreshLiveState();
}

function typeReply(text, asked) {
  clearTyping();
  const full = String(text || "……");
  live.value = { ask: asked, state: "", text: "" };
  let index = 0;
  typeTimer = setInterval(() => {
    index += 1;
    if (index < full.length) {
      live.value = { ...live.value, text: full.slice(0, index) };
      return;
    }
    clearInterval(typeTimer);
    typeTimer = 0;
    live.value = { ...live.value, text: full };
    setTimeout(() => {
      if (!live.value) return;
      live.value = null;
      messages.value = [
        ...messages.value,
        { role: "assistant", content: full, ts: new Date().toISOString() },
      ];
    }, 600);
  }, 45);
}

async function send() {
  const text = question.value.trim();
  if (!text || sending.value || overLimit.value) return;
  if (live.value) {
    notice.value = "她还没说完这句，等一等。";
    return;
  }
  if (queuedId.value) {
    notice.value = "上一句还在她那儿排队，等回答回来再发下一句。";
    return;
  }

  // 正在回答她的某个问题：走 answers 账本，她下一轮读判；不当成闲聊，也不清她别的话题
  if (answeringQuestion.value?.id) {
    const qid = answeringQuestion.value.id;
    const askedAt = new Date().toISOString();
    const asked = { role: "user", content: text, ts: askedAt };
    question.value = "";
    sending.value = true;
    error.value = "";
    notice.value = "";
    messages.value = [...messages.value, asked];
    try {
      await api.answer({ question_id: qid, answer: text });
      // 状态会直接变成「你答的 … 等她读…」，不再额外挂一条提示
      answeringQuestion.value = null;
      await loadQuestions();
    } catch (err) {
      messages.value = messages.value.filter((row) => row !== asked);
      error.value = `话没递进去：${err.message}`;
    } finally {
      sending.value = false;
      inputRef.value?.focus();
    }
    return;
  }

  const askedAt = new Date().toISOString();
  const asked = { role: "user", content: text, ts: askedAt };
  question.value = "";
  sending.value = true;
  error.value = "";
  notice.value = "";
  messages.value = [...messages.value, asked];
  startLive(text);

  try {
    const result = await api.ask(text, sendTopic.value);
    if (result?.queued) {
      // 202 排队：她还在忙。话已进队列，盯 /api/queue 轮询，不伪造一条她没说过的回答
      awaiting.value = true;
      settleInitiative();
      refreshCurio();
      const id = String(result.message_id || "");
      if (id) {
        queuedId.value = id;
        queuedAsked.value = asked;
        startQueueWatch();
      }
      return;
    }
    // 她那头等超时了：这句按“没送出去”收场，不留在对话里，也不写进记录
    if (result?.abandoned) {
      clearTyping();
      live.value = null;
      messages.value = messages.value.filter((row) => row !== asked);
      awaiting.value = false;
      notice.value = "这句没送进去，再说一次。";
      return;
    }
    awaiting.value = false;
    settleInitiative();
    refreshCurio();
    endLook();
    selectedId.value = "";
    view.value = null;
    typeReply(result?.answer || "……", text);
  } catch (err) {
    clearTyping();
    live.value = null;
    messages.value = messages.value.filter((row) => row !== asked);
    error.value = `话没递进去：${err.message}`;
    awaiting.value = false;
  } finally {
    sending.value = false;
    inputRef.value?.focus();
  }
}

async function refreshHistory({ force = false } = {}) {
  if (document.visibilityState !== "visible") return;
  if (live.value) return;
  // 正翻着某一段的卡就不刷：整条命线一换，看着的那座峰也跟着没了
  if (!force && (selectedId.value || inviteReply.value)) return;
  refreshFeed();
  try {
    const history = await api.chatHistory(0);
    const rows = Array.isArray(history?.messages) ? history.messages : [];
    if (!rows.length) return;
    if (force) {
      messages.value = rows;
    } else {
      // 只补后面的：前面那段对得上就接着长，不会因为一次轮询把整条扫痕重画
      const known = messages.value;
      let same = 0;
      while (
        same < known.length
        && same < rows.length
        && known[same].role === rows[same].role
        && String(known[same].content || "") === String(rows[same].content || "")
      ) {
        same += 1;
      }
      if (same < known.length) messages.value = rows;
      else if (rows.length > same) messages.value = [...known, ...rows.slice(same)];
    }
    const newLast = messages.value[messages.value.length - 1] || null;
    if (newLast?.role === "assistant") awaiting.value = false;
  } catch (err) {
  }
}

// 旧版本批注存在 localStorage：首次加载搬进后端，搬完删本地键，避免两边不一致
async function loadNotesWithMigration(serverNotes) {
  notes.value = Array.isArray(serverNotes?.notes) ? serverNotes.notes : [];
  let local = { notes: {} };
  try {
    local = readNotes();
  } catch (err) {
    local = { notes: {} };
  }
  const entries = Object.entries(local.notes || {}).filter(([, item]) =>
    String(item?.text || "").trim(),
  );
  if (!entries.length) return;
  try {
    await Promise.all(
      entries.map(([key, item]) => api.saveNote({ key, turn_ts: "", text: item.text })),
    );
    const fresh = await api.chatNotes(0);
    if (Array.isArray(fresh?.notes)) notes.value = fresh.notes;
    localStorage.removeItem(NOTES_KEY);
  } catch (err) {
  }
}

async function loadGazeWithMigration(serverLooks) {
  const serverGaps = serverLooks?.gaps || null;
  if (serverGaps && Object.keys(serverGaps).length) {
    gaze.value = hydrateGaze(serverGaps);
    return;
  }
  const local = readGaze();
  const entries = Object.entries(local.gaps || {});
  if (!entries.length) {
    if (serverGaps) gaze.value = hydrateGaze(serverGaps);
    return;
  }
  try {
    const jobs = [];
    for (const [key, value] of entries) {
      const n = Math.max(1, Math.min(200, Number(value.n) || 1));
      const each = Math.max(0, Math.round((Number(value.ms) || 0) / n));
      for (let i = 0; i < n; i += 1) {
        jobs.push(api.recordLook({ key, turn_ts: "", ms: each }));
      }
    }
    await Promise.all(jobs);
    const fresh = await api.chatLooks();
    if (fresh?.gaps) gaze.value = hydrateGaze(fresh.gaps);
  } catch (err) {
  }
}

onMounted(async () => {
  window.addEventListener("resize", onResize);
  // 捕获阶段先接 Esc：App 的全局 Esc 是回首页，这里必须先一步把回看关掉
  window.addEventListener("keydown", onKeydown, true);
  document.addEventListener("visibilitychange", onVisibility);
  historyTimer = setInterval(refreshHistory, 12000);
  questionTimer = setInterval(loadQuestions, 15000);
  clockTimer = setInterval(() => {
    now.value = Date.now();
  }, 60000);

  start();

  try {
    const history = await api.chatHistory(0);
    messages.value = Array.isArray(history?.messages) ? history.messages : [];
    offline.value = false;
  } catch (err) {
    messages.value = [];
    offline.value = true;
  } finally {
    finish();
  }

  try {
    const [curioData, visitData, followupData, looksData, notesData, feedData, questionData] =
      await Promise.all([
        api.curiosity(12).catch(() => null),
        api.chatVisits(0).catch(() => null),
        api.chatFollowups(20).catch(() => null),
        api.chatLooks().catch(() => null),
        api.chatNotes(0).catch(() => null),
        api.feedBasket(50).catch(() => null),
        api.questions(100).catch(() => null),
      ]);
    curio.value = curioData || null;
    visits.value = Array.isArray(visitData?.visits) ? visitData.visits : [];
    followups.value = Array.isArray(followupData?.followups) ? followupData.followups : [];
    feedBasket.value = Array.isArray(feedData?.feeds) ? feedData.feeds : [];
    questions.value = (Array.isArray(questionData?.questions) ? questionData.questions : []).filter(
      (row) => row?.status !== "dismissed" && row?.kind !== "chat",
    );
    await loadNotesWithMigration(notesData);
    await loadGazeWithMigration(looksData);
    // 没拉到回看账本就不记基数，免得下次把历史总数误当成新增
    if (visitData) markHerLooksSeen();
    try {
      const raw = localStorage.getItem("miluan_chat_focus");
      if (raw) {
        localStorage.removeItem("miluan_chat_focus");
        const focus = JSON.parse(raw);
        const at = new Date(focus?.ts).getTime();
        if (Number.isFinite(at)) {
          const peak = peaks.value.find(
            (item) => item?.topic && item.topic.start <= at && at <= item.topic.end,
          );
          if (peak) onSelect(peak.id);
        }
      }
    } catch (error) {
      localStorage.removeItem("miluan_chat_focus");
    }
  } catch (err) {
  }

  now.value = Date.now();
});

onBeforeUnmount(() => {
  window.removeEventListener("resize", onResize);
  window.removeEventListener("keydown", onKeydown, true);
  document.removeEventListener("visibilitychange", onVisibility);
  if (clockTimer) clearInterval(clockTimer);
  if (historyTimer) clearInterval(historyTimer);
  if (questionTimer) clearInterval(questionTimer);
  if (titleRetry) clearTimeout(titleRetry);
  clearTyping();
  stopQueueWatch();
  endLook();
});
</script>

<template>
  <section class="trace-page" :class="{ 'is-staging': !lit }" @click="onBackdrop" @pointerdown="onPress">
    <header class="trace-head">
      <span class="trace-kicker">TRACE / 留痕</span>
      <div class="trace-head-aside">
        <span class="trace-count">
          <b>{{ counts.sentences }}</b> 句
          <span class="sep">·</span>
          <b>{{ counts.topics }}</b> 个话题
          <span class="sep">·</span>
          留下 <b>{{ counts.retained }}</b> 段
        </span>
        <button
          v-if="selectedPeak"
          type="button"
          class="trace-back-head"
          @click="onClear"
        >回到现在</button>
      </div>
    </header>

    <div class="trace-criteria" aria-hidden="true">
      <span class="label">留痕</span>
      <span class="is-dot">点 · 没人参与</span>
      <span class="is-d1">D1 · 一方看过</span>
      <span class="is-d2">D2 · 双方参与</span>
      <span class="is-d3">D3 · 双方留言</span>
    </div>

    <div class="trace-stage">
      <TraceLine
        :peaks="revealing ? peaks : []"
        :width="width"
        :t0="layout.t0"
        :t1="layout.t1"
        :range-min="layout.rangeMin"
        :range-max="layout.rangeMax"
        :selected-id="selectedPeak?.id || ''"
        :now="now"
        :awaiting="awaiting"
        :typing="typing"
        :forming="sweeping"
        :revealing="inking"
        :reveal-origin="inkOrigin"
        :reveal-span="inkSpan"
        @select="onSelect"
        @clear="onClear"
        @view="onView"
      />
      <span
        v-if="sweeping"
        :ref="attach"
        class="trace-sweep-head"
        aria-hidden="true"
      ></span>
    </div>

    <div class="trace-read-wrap">
      <transition name="trace-fade" mode="out-in">
        <TraceRead
          v-if="viewItem"
          :key="viewItem.id"
          :item="viewItem"
          :visits="viewVisits"
          :notes="notes"
          :now="now"
          :inviting="inviting"
          :invite-reply="inviteReply"
          @save-note="saveNote"
          @invite="inviteNote"
        />
        <div v-else :key="'default'" class="trace-summary" :class="{ 'is-revealed': revealing }">
          <div class="trace-recent">
            <span class="trace-side-k">我们最近在聊</span>
            <template v-if="!revealing && !recent">
              <span class="tl-skel-text" style="width: 62%"></span>
              <span class="tl-skel-text" style="width: 38%"></span>
            </template>
            <template v-else-if="recent || live">
              <p v-if="recent" class="trace-title">{{ recent.title }}</p>
              <p v-if="recent" class="trace-recent-when">{{ recent.range }}</p>
              <p v-if="recent && recent.said" class="trace-recent-said">{{ recent.said }}</p>
              <p v-if="live && live.text" class="trace-recent-reply">{{ live.text }}</p>
              <p v-else-if="live" class="trace-recent-wait">{{ live.state }}</p>
              <p v-else-if="recent && recent.reply" class="trace-recent-reply">{{ recent.reply }}</p>
              <p v-else-if="recent && recent.wait" class="trace-recent-wait">
                {{ awaiting ? "她还在回，话已经记下了。" : "这一句她还没回。" }}
              </p>
            </template>
            <p v-else-if="offline" class="trace-empty">她不在。</p>
            <p v-else class="trace-empty">还没有聊过什么。</p>
          </div>

          <aside class="trace-stats">
            <div class="trace-stat"><span>聊过</span><b>{{ revealing ? `${counts.topics} 个话题` : "—" }}</b></div>
            <div class="trace-stat"><span>留下</span><b>{{ revealing ? `${counts.retained} 段` : "—" }}</b></div>
            <div class="trace-stat"><span>已过去</span><b>{{ revealing ? `${counts.faded} 段` : "—" }}</b></div>
            <div class="trace-stat"><span>她回看</span><b>{{ revealing ? `${counts.herLooks} 次` : "—" }}<i v-if="revealing && herLooksDelta > 0" class="trace-stat-delta">+{{ herLooksDelta }}</i></b></div>
            <div class="trace-stat"><span>你回看</span><b>{{ revealing ? `${counts.yourLooks} 次` : "—" }}</b></div>
          </aside>
        </div>
      </transition>
    </div>

    <div class="trace-composer">
      <ul v-if="feedOpen && pendingFeeds.length" class="trace-basket">
        <li v-for="row in pendingFeeds" :key="row.id">
          <span class="trace-basket-t">{{ row.title || row.url }}</span>
          <button
            type="button"
            class="trace-basket-x"
            :disabled="feedBusy === row.id"
            @click="withdrawFeed(row)"
          >{{ feedBusy === row.id ? "撤…" : "撤回" }}</button>
        </li>
      </ul>
      <div v-if="feedOpen" class="trace-feed">
        <input
          v-model="feedUrl"
          class="trace-feed-input"
          type="url"
          placeholder="链接，http/https"
          autocomplete="off"
          spellcheck="false"
          :disabled="feeding"
          @keydown.enter.prevent="submitFeed"
        >
        <input
          v-model="feedNote"
          class="trace-feed-note"
          type="text"
          placeholder="推荐语，可空"
          maxlength="80"
          autocomplete="off"
          :disabled="feeding"
          @keydown.enter.prevent="submitFeed"
        >
        <button
          type="button"
          class="trace-feed-save"
          :disabled="feeding || !feedUrl.trim()"
          @click="submitFeed"
        >{{ feeding ? "投喂中…" : "放下" }}</button>
        <button type="button" class="trace-feed-cancel" @click="toggleFeed">算了</button>
      </div>
      <div v-else class="trace-exchange">
        <p v-if="error || notice" class="trace-note" :class="{ 'is-bad': error }">{{ error || notice }}</p>

        <p v-if="viewItem && canInviteHere" class="trace-her-wait">
          <span class="trace-her-wait-k">这一段她还没留言</span>
          <button
            type="button"
            class="trace-her-topic"
            :disabled="inviting"
            @click="inviteNote"
          >{{ inviting ? "她在想…" : "叫她留一句" }}</button>
          <span class="trace-her-tip">留不留由她定，她也可以拒绝。</span>
        </p>

        <p v-if="!viewItem && pendingFollowup" class="trace-her-wait">
          <span class="trace-her-wait-k">她接着说</span>
          <span class="trace-her-said">「{{ pendingFollowup.text }}」</span>
          <span class="trace-her-tip">等你回她。</span>
          <button type="button" class="trace-her-topic is-plain" @click="dismissFollowup(pendingFollowup)">不理</button>
        </p>

        <p
          v-if="!viewItem && initiativeOpen && initiative.topics.length"
          class="trace-her-wait"
        >
          <span class="trace-her-wait-k">她留了个话</span>
          <template v-if="pendingTopic">
            <button
              type="button"
              class="trace-her-topic is-on"
              @click="toggleTopic(pendingTopic)"
            >已挂上「{{ pendingTopic }}」</button>
            <span class="trace-her-tip">你写你的，发什么都行。</span>
          </template>
          <template v-else>
            <span class="trace-her-tip">想和你聊</span>
            <button
              v-for="name in initiative.topics"
              :key="name"
              type="button"
              class="trace-her-topic"
              @click="toggleTopic(name)"
            >「{{ name }}」</button>
            <span class="trace-her-tip">等你回她。</span>
          </template>
          <button type="button" class="trace-her-topic is-plain" @click="dismissInitiative">不理</button>
        </p>

        <div v-if="questions.length" class="trace-questions">
          <p
            v-for="q in visibleQuestions"
            :key="q.id"
            class="trace-her-wait"
            :data-status="q.status"
          >
            <span class="trace-her-wait-k">{{ qKicker(q) }}</span>

            <!-- 字本身就是动作：点问题 = 回答 / 当话题聊 / 去改口，点正在答的那句 = 取消 -->
            <template v-if="answeringQuestion?.id === q.id">
              <button type="button" class="trace-her-topic is-on" @click="cancelAnswerQ">「{{ q.question }}」</button>
              <span class="trace-q-count">{{ question.length }}/{{ MAX_ANSWER_CHARS }}</span>
            </template>
            <template v-else-if="q.status === 'asking'">
              <button type="button" class="trace-her-topic" @click="answerQ(q)">「{{ q.question }}」</button>
            </template>
            <template v-else-if="q.status === 'read' && qPersuaded(q)">
              <a
                v-if="qLanded(q)"
                class="trace-her-topic"
                :href="qLanded(q).to"
              >「{{ q.question }}」</a>
              <span v-else class="trace-her-tip">「{{ q.question }}」</span>
            </template>
            <template v-else-if="q.status === 'read'">
              <button
                type="button"
                class="trace-her-topic"
                :disabled="qBusy"
                @click="useAsTopic(q)"
              >「{{ q.question }}」</button>
            </template>
            <template v-else>
              <span class="trace-her-tip">「{{ q.question }}」</span>
            </template>

            <span v-if="q.topic" class="trace-her-tip">· {{ q.topic }}</span>

            <template v-if="q.status === 'answered'">
              <span class="trace-her-tip">你答「{{ q.answer?.answer }}」</span>
              <span class="trace-q-state">等她读…</span>
              <button
                type="button"
                class="trace-her-topic is-plain"
                :disabled="qBusy || !q.answer?.id"
                @click="withdrawAnswerQ(q)"
              >撤回回答</button>
              <button
                type="button"
                class="trace-her-topic is-plain"
                :disabled="qBusy"
                @click="dismissQ(q)"
              >不理</button>
            </template>
            <template v-else-if="q.status === 'read'">
              <span v-if="q.answer?.reply" class="trace-her-tip">「{{ q.answer.reply }}」</span>
              <span class="trace-q-state" :data-belief="q.answer?.belief">{{ qBeliefWord(q.answer) }}</span>
              <template v-if="qPersuaded(q)">
                <span class="trace-her-tip">{{ qLanded(q)?.word || "已记进旧简" }}</span>
                <span v-if="qLanded(q)" class="trace-her-tip">点问题去改口。</span>
              </template>
              <template v-else>
                <span class="trace-her-tip">点问题当话题聊。</span>
                <button
                  type="button"
                  class="trace-her-topic is-plain"
                  :disabled="qBusy"
                  @click="dismissQ(q)"
                >不理</button>
              </template>
            </template>
            <template v-else-if="q.status === 'asking'">
              <button
                type="button"
                class="trace-her-topic is-plain"
                :disabled="qBusy"
                @click="dismissQ(q)"
              >不理</button>
            </template>
          </p>
          <button
            v-if="hiddenQCount"
            type="button"
            class="trace-q-more"
            @click="qShowAll = !qShowAll"
          >{{ qShowAll ? "只看最近的" : `更早的 ${hiddenQCount} 条` }}</button>
        </div>
      </div>
      <div class="trace-rule" aria-hidden="true"></div>
      <div class="trace-form">
        <button
          type="button"
          class="trace-topic-mode-k"
          :class="{ 'is-on': sendTopic || answerMode }"
          :title="answerMode ? '正在回答她，话题跟着那道题走' : pendingTopic ? `已接「${pendingTopic}」` : sendTopic ? `接「${sendTopic}」` : '开一个新话题'"
          @click="cycleTopic"
        >{{ topicLabel }}</button>
        <span v-if="topicShown" class="trace-topic-name">「{{ topicShown }}」</span>
        <input
          ref="inputRef"
          v-model="question"
          class="trace-input"
          type="text"
          :placeholder="inputPlaceholder"
          autocomplete="off"
          spellcheck="false"
          :disabled="sending"
          :aria-busy="sending ? 'true' : 'false'"
          @keydown.enter="onEnter"
        >
        <span
          class="trace-feed-open"
          :class="{ on: feedOpen }"
          role="button"
          tabindex="0"
          @click="toggleFeed"
          @keydown.enter.prevent="toggleFeed"
        >投喂{{ feedPending ? ` · ${feedPending}` : "" }}</span>
        <button
          v-if="awaiting"
          type="button"
          class="trace-her-topic is-plain"
          :disabled="cancellingAsk"
          @click="cancelAsk"
        >取消</button>
        <span
          class="trace-enter"
          :class="{ over: overLimit, busy: sending }"
        >{{ inputHint }}</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
/* 往来区是正常流：话题、她接着说、她的问题都按同一行排，按钮一律挂在行尾 */
.trace-questions {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 72ch;
}
/* 还在等她回答的那条把标签提亮，和「她留了个话」那种闲聊区分开 */
.trace-her-wait[data-status="asking"] .trace-her-wait-k {
  color: #b58a3a;
}
.trace-q-count {
  margin-right: 8px;
  font-family: var(--mono);
  font-size: 10px;
  color: rgba(171, 148, 122, 0.45);
}
.trace-q-state {
  margin-right: 8px;
  font-family: var(--sans);
  font-size: 12px;
  color: rgba(171, 148, 122, 0.55);
}
.trace-q-state[data-belief="believe"] {
  color: #4a8a5a;
}
.trace-q-state[data-belief="doubt"] {
  color: #b55a5a;
}
.trace-q-more {
  align-self: flex-start;
  padding: 0;
  border: 0;
  background: none;
  font-family: var(--mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  color: rgba(171, 148, 122, 0.5);
  cursor: pointer;
}
.trace-q-more:hover {
  color: var(--gold);
}
.trace-questions a.trace-her-topic {
  text-decoration: none;
}
/* 输入行的「取消」跟往来区同款，只是不跟输入框抢间距 */
.trace-form .trace-her-topic {
  flex: none;
  margin: 0;
}
/* 输入框左边一个按钮来回切：新话题 ↔ 接上一次；点了她抛的话题才是「已选择话题」 */
.trace-topic-mode-k {
  flex: none;
  padding: 0;
  border: 0;
  background: none;
  font-family: var(--sans);
  font-size: 12px;
  line-height: 1.8;
  color: rgba(171, 148, 122, 0.55);
  cursor: pointer;
}
.trace-topic-mode-k.is-on {
  color: rgba(216, 176, 106, 0.85);
}
.trace-topic-mode-k:hover {
  color: var(--gold-bright);
}
/* 按钮后面跟的话题名：接了哪一个，直接看见 */
.trace-topic-name {
  flex: none;
  max-width: 220px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-family: var(--sans);
  font-size: 12px;
  line-height: 1.8;
  color: rgba(171, 148, 122, 0.72);
}
</style>
