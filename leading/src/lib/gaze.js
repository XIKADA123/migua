// 探看是你自己的行为，不算她的记忆：后端已冻结，次数只存 localStorage，她的话里永远不会提这件事
const STORAGE_KEY = "miluan_trace_gaze";
const MIN_DWELL = 5000;
const COOLDOWN = 30000;
const WRITE_DELAY = 200;

let cache = null;
let writeTimer = 0;
let session = null;

function emptyData() {
  return { v: 1, gaps: {} };
}

function validData(raw) {
  if (!raw || typeof raw !== "object" || raw.v !== 1) return false;
  if (!raw.gaps || typeof raw.gaps !== "object") return false;
  for (const value of Object.values(raw.gaps)) {
    if (!value || typeof value !== "object") return false;
    if (!Number.isFinite(Number(value.n))) return false;
  }
  return true;
}

function clone(data) {
  const gaps = {};
  for (const [key, value] of Object.entries(data.gaps)) gaps[key] = { ...value };
  return { v: 1, gaps };
}

function localIso(date) {
  const pad = (n) => String(n).padStart(2, "0");
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const abs = Math.abs(offset);
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}` +
    `${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`
  );
}

function scheduleWrite() {
  if (writeTimer) clearTimeout(writeTimer);
  writeTimer = setTimeout(() => {
    writeTimer = 0;
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(cache));
    } catch (error) {
      console.warn("[gaze] 写入失败：", error);
    }
  }, WRITE_DELAY);
}

function ensure() {
  if (cache) return cache;
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (validData(raw)) {
      cache = clone(raw);
    } else {
      cache = emptyData();
      scheduleWrite();
    }
  } catch (error) {
    cache = emptyData();
    scheduleWrite();
  }
  return cache;
}

export function readGaze() {
  return clone(ensure());
}

// 后端的 gaps 覆盖本地：本地只管即时计数和 30 秒冷却，丢掉后端次数会让 D2 掉回 D1
export function hydrateGaze(gaps) {
  ensure();
  const next = emptyData();
  for (const [key, value] of Object.entries(gaps || {})) {
    if (!key || !value || typeof value !== "object") continue;
    next.gaps[key] = {
      n: Math.max(0, Number(value.n) || 0),
      first: String(value.first || ""),
      last: String(value.last || ""),
      ms: Math.max(0, Number(value.ms) || 0),
    };
  }
  cache = next;
  scheduleWrite();
  return clone(cache);
}

function commit(key, elapsed) {
  ensure();
  const now = Date.now();
  const prev = cache.gaps[key];
  if (prev?.last) {
    const last = new Date(prev.last).getTime();
    if (Number.isFinite(last) && now - last < COOLDOWN) {
      return { counted: false, key, entry: prev ? { ...prev } : null, data: clone(cache) };
    }
  }
  const stamp = localIso(new Date(now));
  const elapsedMs = Math.max(0, Math.round(elapsed));
  const entry = {
    n: (Number(prev?.n) || 0) + 1,
    first: prev?.first || stamp,
    last: stamp,
    ms: (Number(prev?.ms) || 0) + elapsedMs,
  };
  cache.gaps[key] = entry;
  scheduleWrite();
  return {
    counted: true,
    key,
    entry: { ...entry },
    data: clone(cache),
    // 这一趟停留的净时长，同步后端 looks.jsonl 用，不能重复累加
    delta: elapsedMs,
  };
}

// 停留门槛按话题长度算：一个来回 5 秒，越长的话题要看得越久才算一次回看
export function beginGaze(key, requiredMs = MIN_DWELL) {
  if (!key) return;
  const need = Math.max(0, Number(requiredMs) || MIN_DWELL);
  session = { key, started: performance.now(), need };
}

export function checkGaze() {
  if (!session) return null;
  const elapsed = performance.now() - session.started;
  if (elapsed < session.need) return null;
  const { key } = session;
  session = null;
  return commit(key, elapsed);
}

export function endGaze() {
  if (!session) return null;
  const { key, started, need } = session;
  session = null;
  const elapsed = performance.now() - started;
  if (elapsed < need) return { counted: false, key, elapsed };
  return commit(key, elapsed);
}

export { STORAGE_KEY };
