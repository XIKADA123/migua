# migua（麋鸹）

一只自己养的电子生物。后端让她按轮次过日子，前端把她显示出来。

![人形](docs/home-human.png)

## 是什么

麋鸹有自己的三围和性格：饱腹、疲惫、专注，好奇、审慎、开放、固执。
后端每隔一段时间叫醒她一次，她决定这一轮是觅食、读书、编译、反思还是接着睡；
做过的事记进事件账本，三围和人格按规则变化，状态从账本重放出来。
她也会主动问问题、留话、敲门，这些都能在前端看到。

![兽形](docs/home-beast.png)

## 目录

- `leading/` 前端，Vue 3 + Vite。八个页面：望气、刻痕、骨节、旧简、琥珀、反刍、歧路、脉案。
- `after/` 后端，Python。Flask 接口、轮次编排、觅食、编译、问答、日报。
- `docs/` README 用的截图。

前端只读后端接口，不抓取、不筛选、不调模型。

## 跑起来

需要 Python 3.12+、Node 20+。

后端：

```powershell
cd after
uv sync
# 没有 uv 就直接装：pip install feedparser filelock flask jieba python-dotenv pyyaml requests
.\.venv\Scripts\python -m miluan.server.api
```

接口默认在 `http://127.0.0.1:5000`。第一次跑会自动补 `runtime/` 目录和种子文件。

模型接的是 OpenAI 兼容的 HTTP 接口，不绑定厂商，换谁家都行。配置写在 `after/.env`（不进版本库）：

```ini
# 一把 key 一行，编号从 1 开始连着写，只填一把也行
# 后端按顺序轮流用，撞上限流会自动换下一把
MILUAN_LLM_KEY_1=...
MILUAN_LLM_KEY_2=...

# 网关地址：填到版本号那一级，不要带 /chat/completions
MILUAN_LLM_BASE_URL=...

# 对话模型：能听懂中文、支持多轮，记得住前几轮上下文
MILUAN_LLM_CHAT_MODEL=...

# 批量打分模型：能按格式稳定吐 JSON 的便宜模型
# 网关没有批量接口，就跟上面那个填一样
MILUAN_LLM_BATCH_MODEL=...

# 批量接口路径：按网关文档填，不填默认 /chat/completions
MILUAN_LLM_BATCH_ENDPOINT=...
```

换模型只改地址和两个模型名，代码不用动。

前端：

```powershell
cd leading
npm install
npm run dev
```

打开 `http://localhost:5173`，开发服务器会把 `/api` 转到 5000。
后端端口换了就在顶栏「索引」里改，地址存在浏览器本地。

## 说明

- `runtime/` 是她的运行数据，不入库。克隆下来是空的，跑一轮就有了。
- 后端改完要重启接口进程，没有热重载。
- 这是个个人项目，代码和注释都是给自己看的。

## 许可

源码用 [PolyForm Noncommercial 1.0.0](LICENSE)，简单说：

- 能看、能跑、能改，自己学习、研究、做毕设、业余玩都没问题。
- 不能商用：拿去卖、做成付费产品或服务、放进公司的业务系统，都要先找我要授权。
- 你把改过的版本发给别人，得连这份许可证一起带上。

不是无版权作品。没明确给出去的权利都保留，商用授权、合作之类的事直接开 issue 找我。

