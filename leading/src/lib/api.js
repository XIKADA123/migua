// 后端端口允许在顶栏改，存 localStorage，免得换端口就要改代码
const DEFAULT_BASE = "http://127.0.0.1:5000";
const STORAGE_KEY = "miluan_api_base";

let baseUrl = localStorage.getItem(STORAGE_KEY) || DEFAULT_BASE;

export function getApiBase() {
  return baseUrl;
}

export function setApiBase(value) {
  const next = String(value || "").trim().replace(/\/+$/, "") || DEFAULT_BASE;
  baseUrl = next;
  localStorage.setItem(STORAGE_KEY, baseUrl);
}

async function request(path, options = {}) {
  const response = await fetch(baseUrl + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    data = null;
  }
  if (!response.ok) {
    const message = (data && (data.error || data.answer)) || `HTTP ${response.status}`;
    throw new Error(message);
  }
  return data;
}

export const api = {
  status: () => request("/api/status"),
  state: () => request("/api/state"),
  events: (limit = 50) => request(`/api/events?limit=${limit}`),
  activity: (limit = 8) => request(`/api/activity?limit=${limit}`),
  wiki: () => request("/api/wiki"),
  memory: (limit = 8) => request(`/api/memory?limit=${limit}`),
  report: (date = "") => request(date ? `/api/report?date=${encodeURIComponent(date)}` : "/api/report"),
  logs: (limit = 200) => request(`/api/logs?limit=${limit}`),
  curiosity: (limit = 40) => request(`/api/curiosity?limit=${limit}`),
  chatHistory: (limit = 40) => request(`/api/chat/history?limit=${limit}`),
  chatVisits: (limit = 100) => request(`/api/chat/visits?limit=${limit}`),
  chatFollowups: (limit = 20) => request(`/api/chat/followups?limit=${limit}`),
  chatTitles: (items) =>
    request("/api/chat/titles", {
      method: "POST",
      body: JSON.stringify({ items }),
    }),
  dismissChat: (kind, ts) =>
    request("/api/chat/dismiss", {
      method: "POST",
      body: JSON.stringify({ kind, ts }),
    }),
  chatLooks: () => request("/api/chat/looks"),
  queue: () => request("/api/queue"),
  cancelQueue: (id) =>
    request(`/api/queue/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
      body: JSON.stringify({}),
    }),
  recordLook: (payload) =>
    request("/api/chat/looks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  chatNotes: (limit = 500) => request(`/api/chat/notes?limit=${limit}`),
  feedBasket: (limit = 50) => request(`/api/feed?limit=${limit}`),
  feed: (url, note = "") =>
    request("/api/feed", {
      method: "POST",
      body: JSON.stringify({ url, ...(note ? { note } : {}) }),
    }),
  removeFeed: (id) =>
    request(`/api/feed/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  answers: (limit = 200) => request(`/api/answer?limit=${limit}`),
  questions: (limit = 100) => request(`/api/questions?limit=${limit}`),
  dismissQuestion: (id, asTopic = false) =>
    request(`/api/questions/${encodeURIComponent(id)}/dismiss`, {
      method: "POST",
      body: JSON.stringify(asTopic ? { as_topic: true } : {}),
    }),
  answer: (payload) =>
    request("/api/answer", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  withdrawAnswer: (id) =>
    request(`/api/answer/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  reviseAnswer: (id, answer) =>
    request(`/api/answer/${encodeURIComponent(id)}/revise`, {
      method: "POST",
      body: JSON.stringify({ answer }),
    }),
  knock: (awake = false) =>
    request("/api/knock", {
      method: "POST",
      body: JSON.stringify(awake ? { awake: true } : {}),
    }),
  gaze: () =>
    request("/api/gaze", {
      method: "POST",
      body: JSON.stringify({}),
    }),
  // 调试用：直接给某个情绪加减值
  mood: (key, delta) =>
    request("/api/mood", {
      method: "POST",
      body: JSON.stringify({ key, delta }),
    }),
  saveNote: (payload) =>
    request("/api/chat/notes", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  inviteNote: (payload) =>
    request("/api/chat/invite", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  run: () =>
    request("/api/run", {
      method: "POST",
      body: JSON.stringify({}),
    }),
  setDoor: (locked, note = "") =>
    request("/api/door", {
      method: "POST",
      body: JSON.stringify({ locked, ...(note ? { note } : {}) }),
    }),
  setSpecialty: (active) =>
    request("/api/specialty", {
      method: "POST",
      body: JSON.stringify({ active }),
    }),
  ask: (question, topic = "", replyTo = null) =>
    request("/api/ask", {
      method: "POST",
      body: JSON.stringify({
        question,
        ...(topic ? { topic } : {}),
        ...(replyTo?.text ? { reply_to: { ts: replyTo.ts || "", text: replyTo.text } } : {}),
      }),
    }),
};
