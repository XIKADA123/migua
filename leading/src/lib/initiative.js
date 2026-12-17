// 她留在「现在」的那句话被回复后就不再出现；这里只记「哪一条已回过」，不动她自己的记录
const STORAGE_KEY = "miluan_trace_initiative";

function emptyData() {
  return { v: 1, answeredTs: "" };
}

function validData(raw) {
  if (!raw || typeof raw !== "object" || raw.v !== 1) return false;
  return typeof raw.answeredTs === "string";
}

export function readInitiativeState() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (validData(raw)) return { v: 1, answeredTs: raw.answeredTs };
  } catch (error) {
    console.warn("[initiative] 读取失败：", error);
  }
  return emptyData();
}

export function markInitiativeAnswered(ts) {
  const data = { v: 1, answeredTs: String(ts || "") };
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch (error) {
    console.warn("[initiative] 写入失败：", error);
  }
  return data;
}

export { STORAGE_KEY };
