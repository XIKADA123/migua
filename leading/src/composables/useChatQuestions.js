import { computed, ref } from "vue";

import { api } from "../lib/api";
import { visibleQuestionsOf } from "../lib/chatQuestions";

// 她在问你：问题账本、作答态与「不理 / 当话题聊 / 撤回回答」都收在这里
export function useChatQuestions({ error, notice, focusInput }) {
  const questions = ref([]);
  const qBusy = ref(false);
  const qShowAll = ref(false);
  // 用主输入框回答她的问题：记下正在答哪条，发送时走 answers 账本而不是闲聊
  const answeringQuestion = ref(null);

  const askingQuestion = computed(
    () => questions.value.find((row) => row?.status === "asking") || null,
  );
  const visibleQuestions = computed(() => visibleQuestionsOf(questions.value, qShowAll.value));
  const hiddenQCount = computed(() => questions.value.length - visibleQuestions.value.length);

  // 拉取问题账本，每条带最新一条回答（她信没信、她怎么回的）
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
      // 拉不到就保持上一次的样子，不伪造数据
    }
  }

  // 点「回答」：不弹独立输入框，把主输入框变成回答她这条的入口
  function answerQ(q) {
    // 作答是另一条线：不碰她留的话和别的问题
    answeringQuestion.value = { id: String(q?.id || ""), question: String(q?.question || "") };
    focusInput();
  }

  function cancelAnswerQ() {
    answeringQuestion.value = null;
  }

  // 当话题聊：不往输入框塞她的话，也不递进答案账本，只把这条收起来，聊天照常
  async function useAsTopic(q) {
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

  return {
    questions,
    qBusy,
    qShowAll,
    answeringQuestion,
    askingQuestion,
    visibleQuestions,
    hiddenQCount,
    loadQuestions,
    answerQ,
    cancelAnswerQ,
    useAsTopic,
    dismissQ,
    withdrawAnswerQ,
  };
}
