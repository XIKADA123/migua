// v-spotlight：把指针位置写进 --mx/--my，供词条卡做局部光斑
export default {
  mounted(el) {
    const move = (event) => {
      const rect = el.getBoundingClientRect();
      el.style.setProperty("--mx", `${event.clientX - rect.left}px`);
      el.style.setProperty("--my", `${event.clientY - rect.top}px`);
    };
    el.classList.add("spotlight");
    el.addEventListener("pointermove", move);
    el._spotlight = move;
  },
  unmounted(el) {
    if (el._spotlight) el.removeEventListener("pointermove", el._spotlight);
  },
};
