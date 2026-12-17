# 麋鸹展示层（leading）

Vue 3 + Vite 的单文件组件工程。页面只读后端 `/api`，不执行抓取、筛选、编译，也不直接调模型。

## 目录

| 路径 | 内容 |
| --- | --- |
| `index.html` | 挂载点，只引 `/src/main.js` |
| `src/App.vue` | 顶栏、哈希路由、全屏索引、启动幕布、常驻观测场景 |
| `src/pages/` | 8 个页面：望气、刻痕、骨节、旧简、琥珀、反刍、歧路、脉案 |
| `src/components/` | 装置与零件：图腾、命线、线账、四角、刻环、页头、页面加载 |
| `src/lib/` | API、格式化、命线/线账/判读纯计算、加载编排、四角修形 |
| `src/styles/` | `app.css` 设计令牌与布局，另按页拆 `trace/report/growth` |
| `src/assets/brand/` | 品牌线稿（图腾采样用） |
| `dist/` | `npm run build` 产物 |

## 常用命令

```powershell
npm install     # 首次
npm run dev     # 开发服务器，默认 http://localhost:5173
npm run build   # 生产构建
npm run preview # 预览构建产物
```

后端默认 `http://127.0.0.1:5000`，可在「索引」菜单底部的输入框修改，地址存 `localStorage["miluan_api_base"]`。

设计约定见 `.trae/documents/项目交接-代码框架与设计理论.md` 第 5 章；改动前先看禁忌清单。
