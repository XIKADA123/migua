// v-magnetic：按钮被指针轻轻吸住，离开后弹回
export default {
  mounted(el, binding) {
    const strength = binding.value || 0.32;
    const move = (event) => {
      const rect = el.getBoundingClientRect();
      const dx = event.clientX - (rect.left + rect.width / 2);
      const dy = event.clientY - (rect.top + rect.height / 2);
      el.style.transition = "transform 0.12s ease-out";
      el.style.transform = `translate(${dx * strength}px, ${dy * strength}px)`;
    };
    const reset = () => {
      el.style.transition = "transform 0.55s cubic-bezier(0.22, 1, 0.36, 1)";
      el.style.transform = "translate(0, 0)";
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerleave", reset);
    el._magnetic = { move, reset };
  },
  unmounted(el) {
    if (!el._magnetic) return;
    el.removeEventListener("pointermove", el._magnetic.move);
    el.removeEventListener("pointerleave", el._magnetic.reset);
  },
};
