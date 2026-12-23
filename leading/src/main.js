import { createApp } from "vue";
import "./styles/app.css";
import App from "./App.vue";
import { installDirectives } from "./directives";

const app = createApp(App);

installDirectives(app);
app.mount("#app");
