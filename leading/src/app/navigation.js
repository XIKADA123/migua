import ChatPage from "../pages/ChatPage.vue";
import CuriosityPage from "../pages/CuriosityPage.vue";
import GrowthPage from "../pages/GrowthPage.vue";
import LogsPage from "../pages/LogsPage.vue";
import MemoryPage from "../pages/MemoryPage.vue";
import ReportPage from "../pages/ReportPage.vue";
import StatusPage from "../pages/StatusPage.vue";
import WikiPage from "../pages/WikiPage.vue";

// 全屏索引的八个入口；key 与 hash 路由、views 映射保持一致
export const NAV = [
  { key: "status", idx: "01", label: "望气", en: "Auspice", desc: "毛色底下有天气" },
  { key: "chat", idx: "02", label: "刻痕", en: "Trace", desc: "话落地成纹，冷处回温" },
  { key: "growth", idx: "03", label: "骨节", en: "Joint", desc: "一节一节，都是暗里长的" },
  { key: "memory", idx: "04", label: "旧简", en: "Relic", desc: "翻旧了的纸，还带手温" },
  { key: "report", idx: "05", label: "琥珀", en: "Amber", desc: "吃下的，都留了底味" },
  { key: "wiki", idx: "06", label: "反刍", en: "Ruminate", desc: "咽下去的世界，再嚼一遍" },
  { key: "curiosity", idx: "07", label: "歧路", en: "Fork", desc: "岔口在那儿，不问人" },
  { key: "logs", idx: "08", label: "脉案", en: "Pulse", desc: "笔迹潦草，只给灯看" },
];

export const DEFAULT_ROUTE = "status";

// 观测页是常驻场景，不放进 views 映射
export const VIEWS = {
  chat: ChatPage,
  growth: GrowthPage,
  memory: MemoryPage,
  report: ReportPage,
  logs: LogsPage,
  wiki: WikiPage,
  curiosity: CuriosityPage,
};

export function readHash() {
  return location.hash.replace(/^#\//, "") || DEFAULT_ROUTE;
}
