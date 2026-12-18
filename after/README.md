# 麋鸹后端（after）

根目录只放 `diet.yaml`、本地渠道 `channels.local.yaml`、依赖清单和运行期数据；能力实现全在 `miluan/` 包里。

## 目录

| 路径 | 内容 |
| --- | --- |
| `miluan/server/` | Flask 接口（`api.py`）与守夜调度（`nightwatch.py`） |
| `miluan/pipeline/` | 一轮编排 `run_once.py`、读任务 `work.py` |
| `miluan/harvest/` | 觅食：好奇、检索、正文、筛选、打分、元决策、队列与恢复 |
| `miluan/knowledge/` | 知识：问答、语气、编译、页面读写、回看、接话、留言、批注 |
| `miluan/core/` | 基础设施：路径、配置、进度、属性规则、可行集、任务账本、活动簿 |
| `miluan/llm/` | 模型接入：凭据池 `llm_pool`、`batch_api` |
| `miluan/output/` | 产出：日报、导出、状态重建 |
| `diet.yaml` | 食谱配置（阈值、抓取上限、读块上限、编译并发；抓取源不写在这） |
| `channels.example.yaml` | 觅食渠道模板：抓取源与检索口，复制成 `channels.local.yaml` 再填自己的，后者不入库 |
| `tests/` | unittest 用例，全部在临时目录跑 |
| `runtime/state/` | 快照：`progress.json`、`state.json`、`tasks.json`、`current_round.json`、`batch_jobs.json`、`keys_state.json`、`milestones.json` |
| `runtime/corpus/` | 正文按块落盘，跨轮续读 |
| `runtime/ledger/` | 追加事实：`events.jsonl`、`activity.jsonl`、`decisions.jsonl`、`curiosity.jsonl`、对话与回看账本、`queue.json` |
| `runtime/logs/` | `miluan.log` |
| `runtime/reports/` | 每日日报 `YYYY-MM-DD.json` |
| `runtime/wiki/` | 编译后的知识页面 |
| `runtime/batch/` | Batch 请求、结果与抓取原始条目 |
| `runtime/diet_history/` | 食谱变更历史 |
| `runtime/locks/` | 所有 `.lock` |

`runtime/` 不进版本库，首轮运行会自动补齐目录与种子文件。

## 依赖方向

只允许向下依赖，不反向引用：

```
server / pipeline  →  harvest · knowledge · llm  →  core
```

`core/paths.py` 是路径的唯一来源（`paths.ROOT` 指向 `code/after`），其它模块不自己拼根目录。

## 常用命令

必须用本目录的 `.venv` 解释器（机器上另一个 uv python 缺 `filelock`、`jieba`）：

```powershell
.\.venv\Scripts\python.exe -m miluan.pipeline.run_once --dry-run   # 演练一轮
.\.venv\Scripts\python.exe -m miluan.pipeline.run_once             # 正式一轮
.\.venv\Scripts\python.exe -m miluan.server.api                    # 启动 Flask，127.0.0.1:5000
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

改完后端代码必须重启接口进程（没有热重载）。
