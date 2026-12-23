import { onBeforeUnmount, watch } from "vue";

import { api } from "../lib/api";

// 每段叫什么由她自己读出来：后端问她一次，名字按段落缓存在服务端，不重复问
export function useTopicTitles(layout, topicTitles) {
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

  onBeforeUnmount(() => {
    if (titleRetry) clearTimeout(titleRetry);
  });
}
