import { createApp } from "vue";
import "./styles/app.css";
import App from "./App.vue";

const app = createApp(App);

app.directive("spotlight", {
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
});

// 轻微的立体倾斜：只给 hero 用，幅度小到不影响阅读
app.directive("tilt", {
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
});

// 磁性：按钮被指针轻轻吸住，离开后弹回
app.directive("magnetic", {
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
});

app.mount("#app");
