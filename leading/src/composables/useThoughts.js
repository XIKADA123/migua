import { ref } from "vue";

import { api } from "../lib/api";

// 索引面板最近三条念头：取她最近自己冒出来的念头填空
export function useThoughts() {
  const thoughts = ref([]);

  async function loadThoughts() {
    try {
      const data = await api.curiosity(8);
      thoughts.value = (data.records || []).filter((item) => item.thought).slice(0, 3);
    } catch (error) {
      thoughts.value = [];
    }
  }

  return { thoughts, loadThoughts };
}
