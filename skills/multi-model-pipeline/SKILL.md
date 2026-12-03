---
name: multi-model-pipeline
description: 跨宿主全原生异构裁判流水线（主代理 0 动刀亲核源码终局裁决 ↔ 宿主原生工人底座 [Antigravity 原生 Swarm Carbon 清场制 / ALilaS 多引擎与多模态侧边栏 / LimCode 原生 run_agent 非阻塞分片制] ↔ 同源 codex app-server 只读反方与多轮严审）。融合「立·桥·破·治」四柱体系与 208 项反过度防御黑名单，用于架构设计、复杂故障根治、充分重构与代码审查。
---

# 跨宿主全原生异构裁判流水线（主代理铁面裁判 + 宿主原生工人底座 + Codex 只读反方与严审）

本技能在不自造第三方网页监控台、不包黑盒包装脚本的前提下，把 **主代理（铁面裁判）**、**宿主原生并发子代理底座** 与 **Codex（`codex app-server` 跨家族只读反方与严审）** 按长处严格分工：

- **主代理（当前主会话模型，由用户在界面选定）**：全程铁面裁判（**0 动刀改业务/测试代码，严禁自行切换主会话模型**）。每阶段结束先清空当前阶段工人，再亲自读源码与 `git diff` 逐条裁决、定稿方案、跑门禁验证并派发下一阶段。
- **探索、核验与不重叠分片编码（100% 走宿主原生底座与原生 UI）**：
  - **Antigravity 宿主**：默认调用底层原生 `swarm` 工具（默认 `model="gemini-4-carbon-medium"`，核心深水区按需升 `"gemini-4-carbon-high"`），在右侧原生 **Swarm 看板**观看；当需要跨模型编码（Claude / DeepSeek 等）、多模态图片视觉核对（`read_image`）或细粒度 `tok/s` 遥测时，调用已安装的 **`ALilaS` 插件**（`alilas_start_task` + `alilas_open_pane`），在右侧原生 **ALilaS 侧边栏**观看。
  - **VS Code LimCode 宿主**：调用原生 `run_agent(operation="spawn")`（探索用 `agent={"type": "explore"}`，互不重叠文件分片编码用 `agent={"type": "worker"}` 或指定编码子 Agent，需要跨调 Antigravity CLI 时用内置 `antigravity` 工具），在 **LimCode 原生子对话与协作时间线**观看。
- **跨家族异构反方与多轮严审（唯一协议桥：[scripts/codex_drive.py](scripts/codex_drive.py) + 官方 `codex watch` TUI）**：连接本地 `codex app-server`（Windows `ws://127.0.0.1:47821` 按需自启 / POSIX Unix Socket），全程锁定 `--mode review` 纯只读，既破除同家族互评盲区，又杜绝 GPT 动手写码时偷偷塞入搬家式吞错、伪可选参数与假测试；用户在终端运行 `codex watch [lane]`（[scripts/codex_view.py](scripts/codex_view.py)）直接挂载官方原生交互 TUI。

---

## 一、核心原则：立 · 桥 · 破 · 治

1. **立：认知一致性（源头统一，同一件事只有一条路）**
   - 完整原则见 `cognitive-consistency`（`~/.agents/skills/cognitive-consistency/SKILL.md` 或 `~/.codex/skills/认知一致性/SKILL.md`）。
   - 降低长期理解与修改成本优先于单次最小 diff：若问题源于职责分散、状态重复或链路分叉，直接在源头重构共同机制、迁移全部调用者并同步删除被替代的旧实现与旁路；严禁在旧结构外叠包装层或在下游做观察/同步/补偿。
2. **桥：保证交付定律与重构四步收缩律**
   - **准入即定型**：边界校验返回不可变定型结构而非 `bool` 或裸 `dict`；持久层不变量落成表结构 `CHECK` 与唯一读取原语；写原语当场交出新生成值消灭同事务写后回读；明确只读共享、改写点唯一复制、公开出口隔离一次的所有权。
   - **重构四步收缩闭环**：① 立共同机制 → ② 迁全链调用方（Python `symbol_locator` + 跨语言 `rg`）→ ③ 归零清创（旧符号生产引用归零、只锁旧壳测试连根删、私有名正名、旧原语附带守卫剥离、禁函数内延迟 `import` 躲环）→ ④ 单向收紧棘轮基线。
3. **破：4 条第一性原理拷问 + 15 大母题 / 208 项黑名单**
   - **主表（派发必传路径）**：[references/blacklist.md](references/blacklist.md)（4 条拷问全文 + A～O 15 个母题识别信号）。
   - **案例库（按编号按需检索，勿整份塞入提示词）**：[references/blacklist-cases.md](references/blacklist-cases.md)。
   - 对每一处设计与代码改动主动执行 4 问：① **存在性**（删掉会怎样？行为不变即废代码）；② **单一事实源**（上游算过/证过了吗？显式传参复用）；③ **信任边界**（外部边界校验一次到位，内部受控结构禁反射/深拷贝/宽泛 `except`）；④ **语义保真**（合法的 `0`/`[]`/`False`/`""` 意思变了吗？未误删真实业务保护）。
4. **治：防门禁异化与终轮逐条结案制**
   - 先分层抽样核清生产可达性与真垃圾率，禁拿原始扫描信号数定 KPI；
   - 终轮审查严禁将小问题整包放行：每条发现（含子项）必须逐条判 **“修 / 推迟（必写明确重启条件）/ 驳回（必写源码事实依据）”**；“被测试锁定”须先证生产可达，“非本轮引入”只记来源不作放行理由。

---

## 二、双宿主原生调度与无轮询唤醒契约

### 1. Antigravity 宿主（车道前缀固定为 `ag-`）
1. **原生 `swarm` 分阶段工人（默认通道）**：
   - **只借造人底座，不加载 `/swarm` 自由群聊规则**：直接调用底层 `swarm`、`read_board`、`post_message`、`swarm_wait` 工具，不建常驻 `monitor` 或 `narrator`。
   - **显式指定模型与分片清场**：常规派发传 `model="gemini-4-carbon-medium"`（高危并发/核心算法深挖单点升 `"gemini-4-carbon-high"`），并发分片用 `tasks=[...]` 一次拉起；每阶段收齐报告后**必须立即调用 `swarm(action="kill", name=...)` 整组销毁**，下一阶段用全新递增名字重建。
   - **禁轮询与自动唤醒**：首轮 `swarm(action="add")` 后在回复附上看板胶囊链接并立即结束当前轮（等工人 `@coordinator` 自动拉起）；后续未交齐时用 `swarm_wait{since: <已读最大序号>, mentions_only: false}` 挂起。工人提示词必带铁律：**严禁调 `read_board{since:0}` 翻旧帖、严禁 `@` 除 `@coordinator` 外的成员、严禁私自 `add` 子工人**。
2. **`ALilaS` 多引擎与多模态子代理（按需通道）**：
   - 适用场景：需要指定非 Carbon 引擎（如 `direct` 直连预设、`claude`、`dsh` DeepSeek Harness）、需要调用 `read_image` 核对 UI 截图/设计稿，或用户点名使用 `ALilaS` 时。
   - 调用规范：`alilas_start_task` 传入精确 `cwd` 与当前 `conversation_id`（默认保留用户已选 `driver` / `model` / `effort`）；若 90 秒内未跑完，用 `alilas_wait_task(run_id, wait_sec=240)` 以 4 分钟心跳保活上游 5 分钟 Prompt Cache；连续 3 次重复同一报错或 `[STALLED]` 时调 `alilas_stop_task` 终止整棵进程树并补齐上下文重派。

### 2. VS Code LimCode 宿主（车道前缀固定为 `lc-`）
1. **原生 `run_agent` 分片调度**：
   - 阶段 1/2 只读探索与核验：`run_agent(operation="spawn", agent={"type": "explore"}, taskName=..., prompt=...)`；
   - 阶段 5.1/5.4b 编码与返修：按**严格互不重叠的文件白名单（Disjoint File Slices）**并发调用 `run_agent(operation="spawn", agent={"type": "worker"}, skills=["cognitive-consistency", "stop-that-shit"], ...)`；收齐核验后按需用 `interrupt_subtree` / `delete_subtree` 清场。
2. **非阻塞收尾与子任务直答（`#105` / `#106` 原生契约）**：
   - 派发异步子任务、后台命令或跨对话 `followup_agent_task` 后，完成本轮独立工作即将等待中的任务在 `todo_write` 标为 `blocked` 并直接结束本轮，等待宿主 `RuntimeDeliveryWake` 自动唤醒——**严禁循环轮询 `wait_agent_messages` 或 `run_agent(operation="wait")`**；
   - 当子任务因 `ask_user` 主动唤醒父对话时，主代理亲自核实源码后调用 `run_agent(operation="answer_question", answerBridgeId=..., ...)` 直接拍板回复恢复子任务。

### 3. 跨家族异构反方与严审（`codex_drive.py` + `claude_drive.py`）
- **双主控并发隔离铁律**：Antigravity 固定用 `--lane ag-counter` / `--lane ag-review`；LimCode 固定用 `--lane lc-counter` / `--lane lc-review`；**严禁使用无前缀公用车道名**（防空闲态重写线程指针覆盖对方上下文，运行中撞名返回退出码 `75 BUSY`）。
- **每轮必先 `new` 开无上下文新线程**：无论是阶段 3 反方还是阶段 5 每一轮代码严审，启动前必须先跑 `new --lane <prefix>-<role> --cwd <repo>`，彻底隔绝历史锚定偏见。
- **非阻塞挂起与退出码 `77` 互动**：
  - 在 Antigravity 中用 `run_command(IsDaemon=false, WaitMsBeforeAsync=500)` 启动 `turn` / `answer` / `wait` 后输出简短说明立即结束本轮；在 LimCode 中直接走后台命令通道并将后续步骤标 `blocked` 结束本轮。
  - 退出码 `0` = 完成，`1` = 异常，`77` = Codex 调 `request_user_input` 提问（问题保存在该车道 `question.json`，线程在 `app-server` 内存原地等待）；主代理读源码核实裁决后执行 `answer --lane <lane> --prompt-file <reply.md>` 送回答案继续执行；运行中可用 `steer` 动态补充分片说明。
- **全原生终端实时观看（零自绘网页）**：
  - 看 Codex：在任意终端运行 `python <scripts>/codex_view.py [ag-review|lc-review]`（配置壳层函数后即 `codex watch [lane]`），挂载官方 `codex resume --remote ... --no-alt-screen` TUI；
  - 可选独立 Claude Code 车道：调用 [scripts/claude_drive.py](scripts/claude_drive.py)（Windows 原生走 `claude --bg` 后台会话，终端运行 [scripts/claude_view.py](scripts/claude_view.py) 直接调用官方 `claude attach` / `claude agents` TUI；首次进入未信任目录若提示 `Workspace not trusted`，在该目录交互运行一次 `claude` 确认信任即可）；
  - 可选 Kimi CLI 会话：终端原生支持 `kimi -S <sessionId>` 续接 TUI 或 `kimi vis [sessionId]` 打开官方轨迹可视化。

```powershell
$S = "$env:USERPROFILE\.agents\skills\multi-model-pipeline\scripts"
$P = "ag"   # Antigravity 主控填 "ag"；VS Code LimCode 主控填 "lc"

python "$S\codex_drive.py" new    --lane "$P-counter" --cwd "<repo_root>"
python "$S\codex_drive.py" turn   --lane "$P-counter" --mode review --prompt-file "<work>\counter.md"
python "$S\codex_drive.py" new    --lane "$P-review"  --cwd "<repo_root>"
python "$S\codex_drive.py" turn   --lane "$P-review"  --mode review --prompt-file "<work>\review_r1.md"
python "$S\codex_drive.py" steer  --lane "$P-review"  --prompt "补充分片已完成落盘，请一并核查 src/foo.py"
python "$S\codex_drive.py" answer --lane "$P-review"  --prompt-file "<work>\answer_1.md"
python "$S\codex_drive.py" wait   --lane "$P-review"
```

---

## 三、五阶段铁面裁判流程（每阶段必过清场与主代理亲核门禁）

> **直通路径**：需求与涉及模块已非常明确的中小开发/修复任务，跳过阶段 1～3，直接从 **阶段 4（主代理亲核源码定稿方案）→ 阶段 5** 启动。

1. **阶段 1：原生分片广撒网（只读）→ 清场 → 主代理亲核初裁**
   - 按正交模块切分 3～4 个分片并发派发原生只读工人，提示词必传 `cognitive-consistency` 与 [references/blacklist.md](references/blacklist.md) 绝对路径及项目已裁决不改清单。
   - 收齐报告立即销毁当前阶段工人，主代理亲自读源码剔除假阳性，向用户输出《阶段 1 初裁表》。
2. **阶段 2：工具实证核验 + 高危核心链路深挖（只读）→ 清场 → 主代理阶段 2 裁决**
   - 派全新原生工人用 `python -m tools.symbol_locator`、`rg` 与最小运行探针逐条核实线索真伪（动态核验隐式协议调用，保留“不成立”条目及证据供复核），同时独立深挖 1 条核心事务/并发链路。
   - 收齐清场后，主代理亲自读源码复核，输出《阶段 2 逐条裁决表》与源头改法草案。
3. **阶段 3：Codex 跨家族反方挑刺（`--lane <P>-counter --mode review`）**
   - 必先 `codex_drive.py new` 开全新无上下文会话，只读回答：“这套方案会破坏什么现有契约、漏掉了哪些跨入口调用点、哪里把简单问题复杂化或引入了新冗余？”
4. **阶段 4：主代理终局裁决与分片编码单定稿**
   - 主代理亲自用 `read_file` + `symbol_locator` 核对反方意见，区分真漏洞与保守防御建议，输出《阶段 4 终局裁决表》，将改动切分为**严格互不重叠的文件白名单分片**并备份修改前 `git status` / `git diff` 快照。
5. **阶段 5：原生分片编码 ↔ Codex Dual-Prompt 多轮严审 ↔ 源头返修闭环**
   - **5.1 首稿编码**：按互不重叠文件分片派发原生编码工人（严禁跨分片改文件、严禁 `git commit/reset`），改完自跑定点单测与语法检查。
   - **5.2 首稿门禁**：清空编码工人，主代理亲审 `git diff`（严查四步收缩完成度与 15 母题反模式）并跑初筛门禁。
   - **5.3 Codex 全新会话严审（`--lane <P>-review --mode review`）**：每轮必先 `codex_drive.py new` 开干净会话，执行 **Dual Prompt 双重指令**——① 明确本轮靶心、修改文件与已裁决不改边界；② **强制开放式全链路猎杀指令**（不只看已知改动，必须顺着受改文件上下游调用链与兄弟入口开放式排查漏改调用点、契约分裂、残留旁路与新增防御垃圾）。
   - **5.4 亲核裁决与源头返修**：主代理亲自核实每条严审意见，向用户展示**逐条裁决表（接受 / 推迟 / 驳回及源码依据）**；需要修改的派全新原生工人从源头返修并再次清场亲审 `git diff`，送新一轮全新 Codex 会话复审，直至签字 **0 问题通过**。
   - **5.5 终局门禁**：运行项目全量单测，若为 Python 项目依次通过 `scan_over_defense`、`scan_dead_code_islands`、`scan_import_cycles`、`scan_private_imports` 与 `scan_dead_path_literals` 核验后交付。
