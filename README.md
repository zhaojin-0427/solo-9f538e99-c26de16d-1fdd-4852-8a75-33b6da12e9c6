# 直播间 ICU 中俄文案校稿台（Flask + Docker Compose）

一个面向译员 / 校对的 Flask 演示网页：录入当前**中文源稿**与**俄文现用稿**两份
ICU MessageFormat 文案，在**直播（live）/ 回放（replay）**两种状态、人数
**0 ～ 所填上限（最高 100,000,000 / 一亿）**的范围内，逐分支比对两栏最终填入正文的
变量名，定位“俄文在特定人数下漏掉回放链接”一类缺陷；支持跨标签页提交俄文修订、
服务端入账闸门与退回附例、现用稿随时试显，并可用 Docker Compose 一键启动。

---

## 1. 快速开始（Docker Compose，交付主路径）

```bash
cd /workspace
docker compose up --build
# 浏览器打开 http://localhost:8000
```

- 容器内 gunicorn 监听 `0.0.0.0:8000`，宿主机映射 `8000:8000`。
- `./data` 绑定挂载到 `/app/data`：现用稿、修订箱、台账写入 `data/store.json`，
  重启 / 重建容器不丢；首次启动若该文件不存在会自动写入内置演示稿。
- 内置健康检查：`GET /api/health`（compose healthcheck）。
- 想回到初始演示场景：页面右下角「重置演示数据」，或
  `curl -X POST http://localhost:8000/api/reset`；也可删除 `data/store.json` 后重启。
- 停止：`docker compose down`。

> 本仓库的构建/自测沙箱内没有 Docker CLI 与 docker socket，因此 **未在该沙箱内实际
> 执行 `docker compose build`**；但镜像所用的 Python 3.11 依赖（Flask 3.0.3、
> gunicorn 23.0.0）已在同版本 Python 3.11.2 的虚拟环境中真实安装并以
> `gunicorn app.wsgi:app` 实跑全部接口与页面流程（见第 6 节实测）。

## 2. 本地开发 / 自测（不用 Docker）

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/gunicorn --bind 127.0.0.1:8000 --workers 1 --threads 8 app.wsgi:app
# 或： .venv/bin/python -m flask --app app.wsgi run --port 8000
```

一键自测（单元测试 + 启动服务 + HTTP 端到端）：

```bash
bash scripts/selftest.sh 8000
```

单独运行：

```bash
.venv/bin/python -m unittest discover -s tests -v     # 55 个用例
.venv/bin/python scripts/e2e_check.py http://127.0.0.1:8000   # 70 项 HTTP 检查
node scripts/ui_dom_smoke.cjs http://127.0.0.1:8000     # 可选：jsdom 驱动真实页面（26 项）
```

`ui_dom_smoke.cjs` 需要 jsdom（开发期依赖，不进 Docker 镜像）：

```bash
mkdir -p /tmp/jsdom-smoke && cd /tmp/jsdom-smoke && npm i jsdom@24
node /workspace/scripts/ui_dom_smoke.cjs
```

## 3. 页面使用流程

1. **① 录入文案**：左上 / 右上两个等宽编辑器分别是中文现用稿与俄文现用稿；填写
   “人数上限”（≤ 1 亿）。「仅校检编辑器内容」对未保存内容出报告；
   「保存为现用稿并校检」通过 `PUT /api/current` 落库。
   「状态键映射」默认自动识别 `{scene, select, live{…} replay{…}}` 中的
   live/replay 键（也兼容 `直播/回放/playback/…` 等别名与自定义键、每栏复数规则
   zh/ru/en）。
2. **② 同状态同人数试显**：顶部切换直播 / 回放，输入任意人数（含快捷筹码 0/1/2/21/
   100/10000/上限），两栏用同一 `(state, n)` 渲染，占位符替换为示例值，并显示命中
   分支路径与变量名。该面板始终取**服务器现用稿**。
3. **③ 分支比对结果**：摘要卡（覆盖场景 / 合格 / 差异场景 / 差异组 / 缺参组·多参组）；
   每个差异组一张卡：状态、差异类型（缺参 / 多参 / 混合）、中俄各自命中的分支路径与
   原始 ICU 正文、变量名 chips、缺 / 多变量清单、该分支在 `0..上限` 内的命中人数说明
   （俄语 one/few/many 余数规则计数与示例），以及一个**可编辑人数的「🔍 点开试显」
   输入**，展开后在组内并排渲染两栏。可用「仅缺参 / 仅多参」筛选。
4. **④ 修订箱**：译员在下方表单粘贴完整俄文修订（每个浏览器标签页有独立
   `sessionStorage` 标签页 ID，提交携带 `tab_id` 与署名）；提交后立即得到“入账预检”
   结论。列表每 4 秒轮询 `/api/state`，**不同标签页 / 会话的提交与处理结果自动同步**；
   若现用稿被其他标签页更新，页面顶部出现横幅，可一键载入。
5. **入账 / 退回**：待入账卡片提供「✓ 入账」与「退回并填写原因」。入账由服务端按
   第 5 节闸门（全区间符号覆盖）校验；不通过时接口返回 `422 GATE_REJECTED`，修订自动
   置为「已退回」，卡片展示中文原因与附例（状态、人数、分支、中文 / 现用俄文 / 修订俄文
   三份模板对照，并列出该组在 0–上限 内受影响的人数与“已修 / 仍坏”人数示例）。附例可
   折叠展开，点「🔍 点开对照」可输入任意人数，按**入账当时冻结的快照**并排渲染中文源稿、
   现用俄文与修订俄文的正文和占位符；即使之后现用稿换稿，复看结果不变。手动退回必须
   填写原因。任何退回都不改动现用稿，②号试显继续可用。
6. **⑤ 入账台账**：所有种子、保存、提交、入账、退回动作追加到 `ledger`，可展开查看。

## 4. 内置演示数据与“原错”场景

`app/seed.py` 内置的中俄稿是一个完整可复现的故事：外层 `{scene, select, live{…}
replay{…}}`，内层 `{viewerCount, plural, …}`。

- **缺陷 D1（缺参，题眼）**：俄文 `replay` 的 `one` 分支
  `one {Запись эфира уже посмотрел # зритель.}` 漏掉了 `{replayUrl}`。
  俄语整数 `one` 在 `n ≡ 1 (mod 10)` 且 `n % 100 ≠ 11` 时命中（1、21、31、…，
  10 万上限内约 9000 人）；而中文在 `=1` 与 `other` 分支都带 `{replayUrl}`。
  校检因此列出两个分支对组（n=1 对中文 `=1`；n=21 等对中文 `other`），差异均为
  俄文缺 `replayUrl`。
- **缺陷 D2（多参）**：俄文 `live` 的 `other` 分支多了中文源稿没有的 `{hostName}`，
  影响直播 n≥1 的回落分支（整组标为“多参 hostName”）。

**最小外科式修复**（只改 D1 的 one 分支，自测与 README 的 curl 流程使用）：

```icu
one {Запись эфира уже посмотрел # зритель. Ссылка на запись: {replayUrl}}
```

**完整修复**还需把直播 other 中的 `Ведёт эфир {hostName}. ` 删除
（见 `app/seed.py` 的 `SEED_RU_MINIMAL_FIX` / `SEED_RU_FIXED`）。

## 5. 核心实现与规则口径

- **手写 ICU 子集解析器**（`app/icu.py`，约 380 行，无第三方 ICU 依赖）：递归下降，
  支持 `{name}` 普通占位符；`{name, select, key {body} …}` 与嵌套；
  `{name, plural, =n {…} one/few/many/zero/other {…}}`（`selectordinal` 按整数
  plural 处理）；分支间逗号可有可无（兼容 ICU 官方无逗号写法与带逗号写法）；
  `'…'` 引号与 `''` 转义（引号内 `{}`、逗号为字面量）；plural 分支内的 `#`
  在 AST 中归一为绑定该 plural 变量的 `Hash` 节点；`{x, number}` 等简单样式按
  普通占位符保留变量名；语法错误返回中文错误与位置。
- **比对口径**（`app/analysis.py`）：两栏使用**同一 `(state, n)` 上下文**分别解析；
  只比较最终命中树中出现的变量名集合——普通占位符取其名，`#` 计为所在 plural 的
  人数变量（因此中文写 `{viewerCount}`、俄文写 `#` 视为同一参数）。不比较译文措辞、
  不比较占位符的示例值。
- **人数域覆盖（不靠遍历一亿次）**：plural 选择只取决于显式 `=n` 与复数类别。
  校检报告（③）的见证点集合 = 两稿全部 `=n`（落在 `[0,max]` 内）+ 各 keyword 分支在
  `0..min(max,299)` 周期扫描中取得的真实见证（俄语类别模 100 周期）+
  `0 / max / max-1` 与一组大数量锚点；嵌套 select 的选项做小笛卡尔积（上限 16 组，
  超出给覆盖提示）。每个可达分支至少被一个场景命中；组内聚合同签名 / 同差异的场景，
  并给出该分支在整个区间内的命中总数与示例。**试显接口接受 `0..1e8` 的任意 n**，
  直接渲染，不受见证点限制。另有用例对 `max=300` 做了 0..300 全量暴力扫描，证明
  符号化覆盖不漏差异类别（`tests/test_analysis.py::BruteForceCoverageTests`）。
- **入账闸门的全区间符号覆盖（=n 特例防线）**：提交预检与入账闸门（`app/gate.py`）
  不再使用采样见证点，而用 `full_range_counts` 生成**分支完备的代表人数集**——
  余数 `0..min(max,99)` 各取一个不被显式分支遮蔽的见证，加上区间内**每一个**显式
  `=n` 与 `0 / max / max-1`（1 亿上限下也只有约 100 个代表点、200 个状态×人数场景，
  实测约 10ms）。因为 zh/ru/en 的复数选择以 100 为周期、`=n` 只覆盖单个人数，该集合
  能命中 `0..max` 内每一类可达分支而无需逐个试跑；嵌套 select 沿用同一套上限组合规则。
  基线差异组按**现用稿自身**的缺/多参划分（与候选无关），组内只要还有一个人数未修好
  （典型写法：只为采样人数加 `=n` 特例，同一 one/few/many 分支其余人数仍漏链接），
  预检与入账都判 `partially_fixed_group` 拒绝并附例；直播与回放两状态同等覆盖。
  `tests/test_gate_full_range.py` 另有 400 条随机文案 / 多 locale 的“符号集合 vs
  0..max 全量扫描”分支完备性对拍，以及多组 max 下闸门结论与逐人数暴力结论的一致性对拍。
- **复数规则**：中文列按 CLDR zh（整数恒为 `other`，`=n` 优先）；俄文列按
  CLDR ru 的 one/few/many 余数规则；默认英语式 `one iff n==1`；显式 `=n` 最高
  优先；类别分支缺失时按 ICU 语义回落 `other`（并在提示中标注“回落”）。
- **入账闸门**（`app/gate.py`）：`POST /api/revisions/<id>/accept` 时**重新读取
  当前现用稿**作为基准（“每次入账前以现用稿为准”），用全区间符号覆盖的规范场景评估
  现用俄文与候选俄文：
  1. 候选必须能解析；
  2. 至少有一个**基准差异组被完整修复**（组内 0..上限的全部人数、直播与回放两状态，
     全部由缺/多参变为与中文一致；只修组内部分人数——例如只给被采样到的人数加 `=n`
     特例而同一 plural 分支其余人数仍旧缺参——判 `partially_fixed_group` 拒绝；
     与现用稿相同同样不算）；
  3. 对所有**基准已合格**的场景，候选俄文“解析后正文模板”（含文字与
     `{占位符}`/`#` 的规范化形态）必须与现用稿**逐字相同**——改动任何已合格分支
     的措辞 / 占位符即拒绝，并附 `(状态, n, 分支, 中文模板, 现用模板, 候选模板)` 例。
  满足才把候选写入现用稿、记 `accepted` 台账；否则把修订置 `rejected`，原因与
  附例持久化并在卡片展示。入账 / 退回时还会把当时的中文稿、俄文现用稿与候选稿
  **快照**存到修订记录（`snapshot`）；新增
  `POST /api/revisions/<id>/example_render` 按快照复现任意 `(状态, 人数)` 下
  三份文案的正文与占位符，日后现用稿换稿也能复看。另有独立的手动退回接口
  （原因必填，可带 examples，同样保存快照）。
- **持久化与跨标签页**（`app/store.py`）：`data/store.json` 原子写
  （tmp + `os.replace`），进程内 `RLock`；gunicorn 固定 1 worker + 8 线程。
  前端 4 秒轮询轻量签名并增量重绘修订列表 / 台账，`sessionStorage` 生成每标签页 ID。
- **前端**：`app/templates/index.html` + `app/static/app.js`（约 760 行原生 JS）
  + `styles.css`，**无任何 CDN / 构建步骤**，离线可用；所有用户输入经 HTML 转义。

## 6. API 一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | 校稿页 |
| GET | `/api/health` | 健康检查 |
| GET | `/api/state` | 现用稿 + 全部修订 + 台账 + 现用稿实时报告 |
| PUT | `/api/current` | 保存现用稿 `{zh, ru, max_count, state_cfg?}`，校验 ICU |
| POST | `/api/analyze` | 不落库校检 `{zh, ru, max_count, state_cfg?}` → 报告 |
| POST | `/api/render` | 单例试显 `{state:"live\|replay", n, state_cfg?}` → 两栏渲染 |
| POST | `/api/revisions` | 提交俄文修订 `{ru, author?, note?, tab_id?}`（解析校验 + 预检） |
| GET | `/api/revisions/<id>` | 修订详情 |
| POST | `/api/revisions/<id>/accept` | 按现用稿跑入账闸门（全区间符号覆盖）；成功 200，拦截 422 |
| POST | `/api/revisions/<id>/reject` | 手动退回 `{reason}`（必填），保存入账当时快照 |
| POST | `/api/revisions/<id>/example_render` | 按修订卡快照对照渲染 `{state, n}` → 中文 / 现用俄文 / 候选俄文三栏 |
| POST | `/api/reset` | 恢复内置种子并清空修订 / 台账 |

`state_cfg` 可选，形如
`{"zh":{"var":"scene","live":"live","replay":"replay","locale":"zh"},
  "ru":{"var":"scene","live":"live","replay":"replay","locale":"ru"}}`；
省略时服务端自动识别。

### curl 走一遍“提交修复 → 入账 → 验证”

```bash
BASE=http://localhost:8000
curl -s $BASE/api/state | python3 -m json.tool | head -40

# 1) 提交最小修复（把 replay 的 one 分支补上链接）
FIX='{scene, select,
  live {
    {viewerCount, plural,
      =0 {Трансляция ещё не началась — займите место первым! Ссылка на эфир: {liveUrl}}
      other {Сейчас трансляцию смотрят # зрителей. Ведёт эфир {hostName}. Войти в эфир: {liveUrl}}
    }
  }
  replay {
    {viewerCount, plural,
      =0 {Запись эфира уже готова, просмотров пока нет. Ссылка на запись: {replayUrl}}
      one {Запись эфира уже посмотрел # зритель. Ссылка на запись: {replayUrl}}
      few {Запись эфира уже посмотрели # зрителя. Ссылка на запись: {replayUrl}}
      many {Запись эфира уже посмотрели # зрителей. Ссылка на запись: {replayUrl}}
      other {Запись эфира доступна по ссылке: {replayUrl}}
    }
  }
}'
RID=$(curl -s -X POST $BASE/api/revisions -H 'Content-Type: application/json' \
  -d "$(python3 -c 'import json,sys;print(json.dumps({"ru":sys.stdin.read(),"author":"curl译员","tab_id":"tab-curl"}))' <<<"$FIX")" \
  | python3 -c 'import json,sys;print(json.load(sys.stdin)["revision"]["id"])')
echo "revision: $RID"

# 2) 入账（闸门通过 → 200；若把已合格分支也改了 → 422 且修订被退回）
curl -s -X POST $BASE/api/revisions/$RID/accept | python3 -m json.tool | head -60

# 3) 试显原缺陷人数 n=1 的回放状态，应能看到示例回放链接
curl -s -X POST $BASE/api/render -H 'Content-Type: application/json' \
  -d '{"state":"replay","n":1}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["render"]["columns"]["ru"]["text"])'
```

## 7. 实测记录（本次交付前在 /workspace 实际执行）

环境：Debian 12 容器、Python 3.11.2、Node v22.23.4；无 Docker CLI / docker socket。

| 验证 | 命令 / 方式 | 结果 |
| --- | --- | --- |
| 单元 / 分析 / 工作流 / 全区间闸门 | `.venv/bin/python -m unittest discover -s tests` | **55 tests OK**（ICU 解析 12、分析/范围/符号覆盖 18、Flask 工作流 11、新增 =n 全区间闸门与快照 14） |
| 真实 WSGI 启动 | `.venv/bin/gunicorn --bind 127.0.0.1:8000 ... app.wsgi:app` | 健康检查 200，`/` 200，`app.js` / `styles.css` 200 |
| HTTP 端到端 | `python scripts/e2e_check.py`（对实跑 gunicorn） | **70 checks, 0 failures**：种子 3 组、n=1/21 缺陷复现、1 亿上限边界、**=n 特例修订预检即拒、入账 422 且现用稿不变、附例带状态/仍坏人数/三份模板、快照对照接口、换稿后快照复看不变**、坏修订 422、原样修订退回、最小修复入账（D1 两组全人数修好、剩 D2）、完整修复全绿、手动退回、跨会话、台账、reset |
| 全区间对拍 | 自写驱动：22 组 max∈{21,30,100,300,100000} 场景逐人数暴力扫描 vs 闸门结论；400 条随机 plural 文案（zh/ru/en、随机 =n/keyword 组合）的分支完备性对拍 | **全部一致**：闸门 accept/reject 与暴力结论完全相同；符号代表点覆盖全量扫描命中的每一个分支签名，无漏类 |
| 性能 | 1 亿上限下提交预检 / 入账闸门计时 | 代表点 104 个、场景 208 个，**单次闸门约 10ms**，无逐人数试跑 |
| 真实页面 DOM 流程 | `node scripts/ui_dom_smoke.cjs`（jsdom 加载真实模板与 app.js） | **26 checks, 0 failures，无未捕获页面错误**：含 =n 特例卡预检拒绝、入账退回、附例展开、快照三栏对照（候选栏仍无链接） |
| 配置交付物 | 脚本断言 `docker-compose.yml` / Dockerfile 关键指令；`requirements.txt` 固定版本实装 | 校验通过；Flask 3.0.3 / gunicorn 23.0.0 已在 Python 3.11.2 venv 实跑 |
| 容器式数据目录 | `DATA_DIR=/tmp/... create_app(...)` | 首次启动自动建目录与 `store.json`，健康 200、种子 3 组 |
| 交付前清理 | 删除自测产生的 `data/store.json`、`__pycache__` | Compose 首次 `up` 将以干净种子启动 |

本次修复针对的真实缺陷与处理：

1. **=n 特例绕过入账闸门（题眼）**：旧闸门只在采样见证点（含 1、21、…）上评估，
   译员给这些人数补 `=n` 分支即可让预检 / 入账双双放行，但同一 `one` 分支在 n=101 等
   未采样人数仍漏 `{replayUrl}`（已用最小复现脚本确认旧行为：入账后 n=101 无链接）。
   修复：闸门改用模 100 余数 + 全量 `=n` 的分支完备代表集；基线组按现用稿自身差异划分；
   组内部分修复判 `partially_fixed_group` 拒绝。最小 / 完整正规修复（直接改 keyword
   分支）的入账行为保持不变。
2. **退回证据随换稿丢失**：旧附例只存模板字符串且无候选栏。现入账 / 退回均冻结
   `snapshot`（中文、现用俄文、候选俄文、上限、状态配置、时间），新增
   `/api/revisions/<id>/example_render` 按快照复现，修订卡可点开三栏对照并自定义人数。
3. 前端附例升级为可折叠卡片，带状态 / 人数 / 类型标题、三份模板、组内受影响人数清单与
   已修 / 仍坏人数示例；闸门卡片展示全区间覆盖说明；页面规则提示同步更新。

## 8. 待补项 / 局限

- **未在本沙箱实跑 Docker**：环境无 docker / compose / socket；需在装有 Docker
  的机器执行 `docker compose up --build` 做最终冒烟（镜像为标准 `python:3.11-slim`
  + 固定依赖，风险低；本次已用同版本 Python 3.11.2 venv 中的 gunicorn 实跑同一
  WSGI 入口、全部接口与页面流程）。
- **全区间覆盖的周期假设**：分支完备代表集依赖“zh/ru/en 整数复数规则以 100 为周期、
  `=n` 只影响单个人数”的性质；若将来引入其它非 100 周期 locale（如阿拉伯语）或
  小数 / 偏移 plural，需要扩展 `FULL_RANGE_PERIOD` 与代表点生成（已有随机文案对拍测试
  兜底，新增 locale 时应先补对拍）。
- 每条入账 / 退回记录会冻结一份文案快照以便永久复看，修订量很大时 `store.json`
  会随之增长；生产化可改为对象存储 / 数据库并加保留期策略。
- ICU 覆盖为任务所需子集：未实现 `number/date/time` 样式的真正格式化、参数内表达式、
  复杂引号嵌套与全部 CLDR locale 复数规则；`selectordinal` 目前按整数 plural 规则
  处理。如需对接真实 ICU 库，可在 `app/icu.py` 后接 `PyICU` / `@formatjs/icu-messageformat-parser`
  做交叉校验。
- 演示应用无登录 / 权限 / 审计签名；持久化是单 JSON 文件 + 单 worker 锁。生产化建议：
  加认证与 CSRF、改用 SQLite/PostgreSQL、多 worker 时换文件锁或数据库事务、修订附件与
  差异高亮。
- 试显的占位符值是启发式示例（URL / 主播名 / 人数），不代表真实业务数据；页面未做
  真实 Chromium 截图回归（用 jsdom 流程冒烟替代），视觉细节建议在 Docker 启动后人工
  过一遍。
- 入账闸门按需求采用“合格分支模板逐字保留”的严格口径：若译员在修复时顺手调整了
  原本合格分支的缩进 / 空白，也会被拦截并给出对照例；这是有意为之的防回归保护，
  译员应只改出错分支（README 与页面提示均给出了外科式修法）。
