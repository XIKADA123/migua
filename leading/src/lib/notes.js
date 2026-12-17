// 你给某段对话留的话：只存本地，不发给她也不冒充她的记忆；键与回看记录用的是同一个话题 key
const STORAGE_KEY = "miluan_trace_notes";

function emptyData() {
  return { v: 1, notes: {} };
}

function validData(raw) {
  if (!raw || typeof raw !== "object" || raw.v !== 1) return false;
  if (!raw.notes || typeof raw.notes !== "object") return false;
  for (const value of Object.values(raw.notes)) {
    if (!value || typeof value !== "object") return false;
    if (typeof value.text !== "string") return false;
  }
  return true;
}

function clone(data) {
  const notes = {};
  for (const [key, value] of Object.entries(data.notes)) notes[key] = { ...value };
  return { v: 1, notes };
}

export function readNotes() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (validData(raw)) return clone(raw);
  } catch (error) {
    console.warn("[notes] 读取失败：", error);
  }
  return emptyData();
}

export function writeNote(key, text) {
  const data = readNotes();
  const value = String(text || "").trim();
  if (!value) {
    delete data.notes[key];
  } else {
    data.notes[key] = {
      text: value.slice(0, 200),
      ts: new Date().toISOString(),
    };
  }
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch (error) {
    console.warn("[notes] 写入失败：", error);
  }
  return clone(data);
}

export { STORAGE_KEY };
