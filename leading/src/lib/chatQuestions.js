// 她在问你：问题列表的纯判定逻辑，页面与组件共用

export const Q_RECENT = 1;

export function qWaiting(row) {
  return row?.status === "asking" || row?.status === "answered";
}

// 问题不带答案就只是她的独白；已读的只留最近几条，旧的折起来
export function visibleQuestionsOf(questions, showAll) {
  if (showAll) return questions;
  return questions.filter((row, i) => i < Q_RECENT || qWaiting(row));
}

const Q_BELIEF_WORDS = { believe: "她信了", doubt: "她不信", unsure: "将信将疑" };

export function qBeliefWord(answer) {
  if (!answer) return "";
  if (answer.status === "pending") return "等她读";
  if (answer.status === "withdrawn") return "已撤回";
  if (answer.status === "superseded") return "后被更正";
  if (answer.status === "disputed") return answer.note || "存疑";
  return Q_BELIEF_WORDS[answer.belief] || "读过了";
}

// 她读完了：信了就去落地的那个页面改口，不信就自己决定接着聊还是算了
export const Q_LANDED = {
  memory: { word: "已记进旧简", to: "#/memory", label: "记忆页" },
  compile_backlog: { word: "已记进知识页", to: "#/wiki", label: "知识页" },
};

export function qPersuaded(q) {
  return q?.answer?.status === "read" && q.answer?.belief === "believe";
}

export function qLanded(q) {
  return Q_LANDED[q?.answer?.landed] || null;
}
