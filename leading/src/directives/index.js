import magnetic from "./magnetic";
import spotlight from "./spotlight";
import tilt from "./tilt";

// 全局指令统一在这里注册，main.js 只负责挂载
export function installDirectives(app) {
  app.directive("spotlight", spotlight);
  app.directive("tilt", tilt);
  app.directive("magnetic", magnetic);
}
