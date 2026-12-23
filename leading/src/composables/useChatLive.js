import { onBeforeUnmount, ref } from "vue";

import { api } from "../lib/api";

// 她正在写：等待态文案 + 逐字回复动画，结束后把整句落进对话流
export function useChatLive(messages) {
  const live = ref(null);
  let typeTimer = 0;
  let liveTimer = 0;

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
      // 状态没拉到就保持上一句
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

  onBeforeUnmount(clearTyping);

  return { live, clearTyping, startLive, typeReply };
}
