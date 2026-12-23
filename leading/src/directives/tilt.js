// v-tilt：轻微的立体倾斜，只给 hero 用，幅度小到不影响阅读
export default {
  mounted(el) {
    const move = (event) => {
      const rect = el.getBoundingClientRect();
      const x = (event.clientX - rect.left) / rect.width - 0.5;
      const y = (event.clientY - rect.top) / rect.height - 0.5;
      el.style.setProperty("--rx", `${(-y * 3.2).toFixed(2)}deg`);
      el.style.setProperty("--ry", `${(x * 4).toFixed(2)}deg`);
    };
    const reset = () => {
      el.style.setProperty("--rx", "0deg");
      el.style.setProperty("--ry", "0deg");
    };
    el.classList.add("tilt");
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerleave", reset);
    el._tilt = { move, reset };
  },
  unmounted(el) {
    if (!el._tilt) return;
    el.removeEventListener("pointermove", el._tilt.move);
    el.removeEventListener("pointerleave", el._tilt.reset);
  },
};
