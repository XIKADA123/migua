import { computed, ref } from "vue";

import { api } from "../lib/api";

// 投喂篮：链接 + 一句推荐语，进她自己的篮子，不插队、不占觅食名额
export function useFeedBasket({ refreshHistory, error, notice }) {
  const feedOpen = ref(false);
  const feedUrl = ref("");
  const feedNote = ref("");
  const feeding = ref(false);
  const feedBasket = ref([]);
  const feedBusy = ref("");

  const feedPending = computed(
    () => feedBasket.value.filter((row) => row?.status === "pending").length,
  );
  // 抽屉里只列她还没动的；动过的撤不回来，不占位置
  const pendingFeeds = computed(() => feedBasket.value.filter((row) => row?.status === "pending"));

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
      // 拉不到就保持上一次的篮子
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

  return {
    feedOpen,
    feedUrl,
    feedNote,
    feeding,
    feedBasket,
    feedBusy,
    feedPending,
    pendingFeeds,
    toggleFeed,
    refreshFeed,
    submitFeed,
    withdrawFeed,
  };
}
