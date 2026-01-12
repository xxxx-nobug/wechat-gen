# wechat-gen — 多智能体公众号内容流水线

用多智能体协作完成公众号文章的“策划 → 写作 → 审校 → 迭代 → 终稿 → 图示建议 → 可选发布”。核心模型默认使用 DeepSeek（OpenAI 兼容接口），并提供可选的 MCP 网页搜索与自动发布能力。

![image-20260111162413796](http://picture.treehole.fun/img/202601111624013.png)

## 目录结构

```
wechat-gen/
├── run_pipeline.py              # 主流程入口（生成 + 可选发布）
├── run_publish.py               # 仅发布已有 Markdown
├── run_pdf_pipeline.py          # PDF 流程（当前停用）
├── src/
│   ├── agents.py                # 多智能体角色封装
│   ├── prompts.py               # 提示词加载器（默认读取 prompts/*.md）
│   ├── llm_client.py            # DeepSeek/OpenAI 兼容客户端（含工具调用）
│   ├── pipeline.py              # 主流程编排与迭代控制
│   ├── publisher.py             # 调用 wenyan-mcp 发布
│   ├── web_search_mcp.py         # MCP 网页搜索客户端
│   └── image_generator.py       # 图片生成接口（当前停用）
├── prompts/                     # 提示词库
├── mcp/                         # MCP 服务集合（open-webSearch、wenyan-mcp 等）
├── output/                      # 生成物落盘（自动创建）
├── assets/                      # 占位图等静态资源
└── requirements.txt
```

## 为什么要做成“多智能体 + 任务单闭环”

公众号技术文章的难点通常不在“写不出来”，而在“写出来不稳定”：同样的主题，有时结构清晰、有时跳步严重；有时事实严谨、有时自信胡写；更关键的是你很难快速定位问题、也很难把改稿过程收敛到可发布质量。

如果把公众号写作当作“让一个模型一次写好”，或“让一个模型反复重写”，在真实生产里会反复遇到三类不可控：

1. **质量不可控**：同一套提示词、同一份材料，产出质量波动大；错误往往藏在细节（数字、边界条件、因果表述、实验设置等）。
2. **改稿不可控**：改稿像重新写一篇，每轮都可能引入新问题；很难说清到底改了哪些点。
3. **交付不可控**：最终能否发布取决于多项硬约束（结构、事实、可读性、字数、图片/封面），而这些约束如果在中途被破坏，往往要回滚重来。

`wechat-gen` 的设计思路来自更工程化的内容生产经验：把内容生成从创作黑盒拆成可控链路，把质量保障从“主观评价”变成“可执行、可验收的协议”，让系统能稳定收敛到“可发布”的交付标准。

因此它并不是让模型自由发挥写得更漂亮，而是把内容生产做成一个可控流程：

- **可控**：把“主观审稿意见”变成“可执行任务单”，让修改有明确边界与优先级。
- **可验收**：每条任务都有验收标准；Refiner 输出“执行回执”，Critic 能逐条核对。
- **可收敛**：每轮只输出“下一轮最小任务单”，问题集合逐步缩小；收益递减时提前停止，避免无休止润色。
- **可追溯**：每一步落盘留痕（outline/draft/critique/refined/report/verify/final），便于复盘与迭代提示词。

这样把创作的不确定性，转化成工程化的“审校—执行—验收”闭环，并在最后加入交付前的硬性校验（字数/图片/frontmatter），保证输出能发布、可复用、可迭代。

## 适用场景 / 非目标场景

### 适用场景

- **论文/报告解读**：把原文材料转成公众号读者能读懂的结构化文章（可选搜索补充背景与最新进展）。
- **技术趋势/产品分析**：对新技术、新产品、新模型做结构化拆解，输出“主线清晰、可读性友好”的稿件。
- **已有内容改写/二次加工**：给一份 Markdown/文本作为 `--source`，抽取图表并在终稿回插，形成可发布版本。
- **需要稳定交付的内容流水线**：希望每次产出可追踪、可复盘，且能在有限迭代内收敛到可发布质量。

### 非目标场景（建议谨慎）

- **强合规/高风险领域**：医疗、法律、金融建议等需要严格引用与责任边界的内容。可用但建议开启 `--search` 并人工复核来源与表述。
- **强事实逐条引用的写作**：例如必须在正文中逐条引用脚注/出处的学术写作。本项目更偏公众号表达与结构化总结（可扩展，但不是默认目标）。
- **需要精确版式排版的长文出版**：本项目输出 Markdown，面向公众号发布流程，而非排版出版工具链。

## 功能亮点

- 多智能体闭环：Planner → Writer → Critic ↔ Refiner → Guided Rewriter → Diagram Planner。
- 结构化审校：Critic 输出“可执行任务单”，Refiner 返回“执行回执”，支持 2–3 轮迭代。
- 事实检索可选：Writer / Critic(Plan) 可按需调用 MCP 网页搜索。
- 输出可追踪：每次运行落盘到 `output/run-YYYYMMDD-HHMMSS`，保留完整版本链路。
- 图片与资源处理：自动插入 frontmatter；缺图时补占位图；支持从 `--source` 中抽取图片/表格再插入。
- 可选发布：对接 `wenyan-mcp` 推送公众号草稿箱。

## 架构与多智能体协作

### 角色分工（简化为 6 个智能体）

- **Planner**：基于主题与上下文给出结构化大纲、读者画像、必须覆盖点与写作节奏。
- **Writer**：根据大纲与上下文生成首稿；默认不自行添加图片，仅在用户提供图片 URL 时插入。
- **Critic (Plan/Verify)**：
  - Plan：对照原始材料输出任务单（P0/P1/P2，含定位与验收标准）。
  - Verify：验收 Refiner 的修改，给出 PASS / NEED_FIX 与下一轮“最小任务单”。
- **Refiner**：逐条执行 Critic 任务，产出 refined 正文 + 执行回执（APPLIED/DEFERRED）。
- **Guided Rewriter**：读取最新 critique + outline，产出可发布终稿；当状态 PASS 时，仅轻量润色。
- **Diagram Planner**：基于终稿给出 2–4 条图示建议（目前仅输出文字）。

### 协作闭环与终止策略

- Critic 与 Refiner 通过“任务单/回执”建立可验收的闭环，避免盲改。
- 迭代终止条件：
  - Critic 判定 `PASS`；
  - 或者改动比例过小且无关键 must-fix（收益递减提前停止）。
- Guided Rewriter 使用最新 critique，避免在终稿阶段“改回去”。

### 端到端流程（简化示意）

```
输入 prompt/source
  ↓
Planner → outline.md
  ↓
Writer → draft.md
  ↓
Critic(Plan) → critique_plan.md
  ↔
Refiner ↔ Critic(Verify) → refined_iter*.md / critique_verify_iter*.md
  ↓
Guided Rewriter → guided.md
  ↓
(可选) 字数校验与长度对齐（最多 2 轮微调）
  ↓
Diagram Planner → diagrams.md
  ↓
Post-process → final.md (frontmatter + 图片处理) → 可选发布
```

## 任务单驱动迭代打磨是如何工作的

这套流程的关键在于：**把审稿从“主观评价”变成“工单（任务单）”，把改稿从“自由重写”变成“按工单施工”，再把验收从“通读凭感觉”变成“逐条对照验收标准”**。

### 1) Plan：Critic 产出“可执行任务单”（带验收标准）

第一次审稿（Plan 模式）不重写正文，只产出任务清单，典型字段包括：

- **ID**：任务唯一编号（例如 `S1-LOGIC-01`）
- **优先级**：P0/P1/P2（决定执行顺序）
- **定位**：具体章节 + 段落提示（可定位到文本位置）
- **问题**：问题是什么（逻辑/准确性/完整性/可读性…）
- **修复目标**：修完要达成的读者体验/事实一致性目标
- **验收标准**：做到什么算完成（可检查）
- **建议改法**：给出最小改动方向（补一句过渡/补定义/改为保守表述/删除重复等）

这样设计的好处是：Refiner 不用猜“你到底想怎么改”，只需照任务单逐条完成，并避免过度修改。

### 2) Execute：Refiner 按任务单逐条修改，并输出“执行回执”

Refiner 的输出分两部分：

1. **Refined 正文**：修改后的完整 Markdown
2. **refiner_report（执行回执）**：逐条说明每个 ID：
   - 是否已完成（APPLIED）或延期（DEFERRED）
   - 做了什么动作（insert/replace/merge/delete_repeat/rephrase）
   - 改在什么位置（章节/段落提示）
   - 如何满足验收标准（简短说明）

执行回执的价值在于“可解释/可审计”：下一轮 Critic 不必在全文里“找不同”，而可以先按回执逐条核对，从而更快、更稳定地判断是否达标。

### 3) Verify：Critic 逐条验收，并给出“下一轮最小任务单”

第二次及后续（Verify 模式）不再从头评一次，而是：

- 输出 **PASS / NEED_FIX**
- 对上一轮 must-fix 的每个 ID 给出 **PASS/FAIL** 与原因
- 若仍需修改：只输出“下一轮最小任务单”（未通过项 + 新增关键问题），不重复已通过项

这能让迭代天然收敛：每轮问题集合都在变小，避免“改着改着又冒出一堆新需求”。

### 4) 迭代终止：通过或收益递减提前停止

终止条件包括：

- Critic 验收 `PASS` → 结束迭代
- 或者修改幅度极小且无关键 must-fix → 提前停止（避免无意义润色）

这是一种产品取舍：公众号发布更关注“达到可发布标准并稳定交付”，而不是无限追求润色的边际收益。

## 字数校验与长度对齐（交付约束）

公众号文章是交付场景，除了“结构/事实/可读性”，还有一个决定能否发布与阅读体验的硬约束：**篇幅**。字数偏短会显得信息密度不足，偏长又会导致阅读疲劳和结构松散。为了让输出更可预期，`wechat-gen` 将字数控制纳入交付流程：当设置 `--target-words` 时，会在终稿阶段进行字数校验，并在必要时进行有限轮次的长度对齐。

### 为什么把字数校验放在终稿阶段（Guided Rewriter 之后）

这是一个刻意的流程设计：**先收敛内容质量，再对齐交付规格**。

- 任务单阶段经常需要“补漏”（补定义/补限制/补设置）也需要“删赘述”，如果过早把字数卡死，会让 Refiner 在完成 must-fix与凑字数/压字数之间摇摆，反而拉长迭代并引入新问题。
- Guided Rewriter 才是最终交付形态的统一阶段：语气、节奏、段落组织会定型；在此之前，草稿/中间稿的表达密度波动较大，早做字数判断意义有限。
- 把字数对齐放在最后，能把它变成发布前质检：仅做长度微调，不改变结构与事实，从而减少终稿阶段“改回去/改散”的风险。

### 字数统计方式

字数由代码进行可复现统计：会剔除 Markdown 代码块与行内代码后，按启发式规则计数：

- 统计中文 CJK 字符数（每个汉字计 1）
- 统计英文/数字 token 数（连续字母数字串计 1）
- 最终字数 = 中文字符数 + 英文/数字 token 数

### 如何对齐（最多 2 轮“微调式”扩写/压缩）

当设置 `--target-words` 时：

- 系统根据容忍度（默认 ±10%，由 `WORD_TOLERANCE` 控制）计算目标范围；
- 若终稿偏离范围，最多执行 2 轮长度修正（扩写/压缩）；
- 每轮都强调：**只做长度微调，不改变结构与事实，不删除关键观点与案例**。
  - 偏短：优先补解释/例子/背景/限定条件
  - 偏长：优先删重复/赘述/无信息句

## 输入与上下文处理

- **输入来源**
  - `--prompt`：一句话主题或需求。
  - `--prompt-file`：从文件读取提示语。
  - `--source`：已有 Markdown/文本；将作为上下文参考。
- **资源抽取**
  - 当提供 `--source` 时，自动抽取其中的图片和表格并在终稿中回插。
  - 以“相邻上下文片段”定位，匹配失败则追加到末尾。
- **图片与占位**
  - 所有本地图片路径会被规范化为绝对路径；缺失图片用占位图替换。
  - 若正文无图片且未指定 `--cover`，会自动插入占位图并设置为封面。
- **字数控制**
  - 设置 `--target-words` 时，终稿会在字数超出容忍范围时进行最多 2 轮“扩写/压缩”微调。

## 输出结构

运行会生成 `output/run-YYYYMMDD-HHMMSS/`，包含：

- `outline.md`：Planner 生成的大纲。
- `draft.md`：Writer 首稿。
- `critique_plan.md`：Critic(Plan) 任务单。
- `refined_iter*.md` / `refiner_report_iter*.md`：每轮 Refiner 执行结果与回执。
- `critique_verify_iter*.md`：每轮 Critic 验收结果。
- `critique.md`：最终一版评审意见（最新 critique）。
- `refiner_report.md`：最终一版 Refiner 回执（最新 report）。
- `refined.md`：最终 refined 版本（最后一轮）。
- `guided.md`：终稿改写版本。
- `diagrams.md`：图示建议（可选）。
- `final.md`：最终发布 Markdown（含 frontmatter）。
- `publish_result.json`：发布结果（若启用 `--publish`）。
- `images/placeholder.png`：占位图（自动生成/拷贝）。
- `search-mcp-*.log`：自动启动的搜索服务日志（若启用 `--search` 且本地服务未启动）。

<img src="http://picture.treehole.fun/img/202601112050618.png" alt="image-20260111205049578" style="zoom:50%;" />

## 快速开始

### 1) 环境要求

- Python 3.9+
- Node.js 18+（MCP 服务需要）

### 2) 安装依赖

```bash
pip install -r requirements.txt
```

### 3) 环境变量

必需：

- `DEEPSEEK_API_KEY`：DeepSeek 密钥。

可选：

- `DEEPSEEK_BASE_URL`：默认 `https://api.deepseek.com`
- `DEEPSEEK_MODEL`：默认 `deepseek-chat`
- `WECHAT_APP_ID` / `WECHAT_APP_SECRET`：发布公众号草稿箱必需
- `WEBSEARCH_MCP_URL`：默认 `http://localhost:3000/mcp`
- `WEBSEARCH_FALLBACK_ENGINES`：默认 `duckduckgo,exa,brave`
- `WORD_TOLERANCE`：目标字数容忍度，默认 `0.1`
- `MAX_REFINER_ITERS`：Critic ↔ Refiner 最大迭代轮数，默认 `3`
- `PLACEHOLDER_IMAGE_PATH`：自定义占位图路径

### 4) 运行主流程

```bash
python run_pipeline.py \
  --prompt "帮我解读最新的 VLA 论文" \
  --title "VLA 论文解读" \
  --theme rainbow \
  --publish
```

从文件读取主题：

```bash
python run_pipeline.py \
  --prompt-file prompt.txt \
  --title "从AI泡沫到基础设施革命：黄仁勋详解人工智能新趋势" \
  --target-words 4000 \
  --max-iters 3 \
  --search \
  --search-engine "duckduckgo" \
  --theme rainbow \
  --publish
```

使用已有 Markdown 作为上下文：

```bash
python run_pipeline.py \
  --source /path/to/source.md \
  --title "从原文改写的公众号稿" \
  --target-words 2000
```

例子：

![image-20260111205009991](http://picture.treehole.fun/img/202601112050113.png)

## 命令行参数

- `--title`：最终 frontmatter 的标题（必填）。
- `--topic`：主题，不填则等同于标题。
- `--prompt` / `--prompt-file` / `--source`：输入来源三选一或叠加。
- `--cover`：指定封面图路径（写入 frontmatter）。
- `--target-words`：期望字数（±10%）。
- `--max-iters`：迭代轮数（默认 3）。
- `--lang`：`zh` / `en`。
- `--search` / `--search-engine`：启用 MCP 搜索及指定引擎。
- `--no-diagram`：跳过图示规划。
- `--generate-images`：图像生成（当前停用，仅保留接口）。
- `--publish` / `--theme`：发布到公众号草稿箱（wenyan-mcp）。
- `--output`：自定义输出目录（默认 `output/`）。
- `--no-progress`：关闭进度日志。

## 发布与验收

仅发布已有 Markdown：

```bash
python run_publish.py --source /path/to/final.md --theme default
```

注意：发布文件必须包含 frontmatter（至少 `title`），且正文或封面至少包含一张图片；可用 `--skip-validate` 跳过校验。格式如下：

```
---
title: 文章标题
cover: /absolute/path/to/cover.png
---

正文内容...
```

- `title`：必填
- `cover`：可选（但如果正文没有图片，最好提供 cover，或让系统自动插入占位图作为封面）

## MCP 服务说明

### open-webSearch（可选）

- 目录：`mcp/open-webSearch-main`
- 启用方式：运行时加 `--search`
- 运行逻辑：若本地服务未启动且 URL 为 localhost，脚本会自动启动并在 `output/` 写入日志。
- 支持引擎：`baidu,bing,linuxdo,csdn,duckduckgo,exa,brave,juejin`

手动构建/启动：

```bash
cd mcp/open-webSearch-main
npm install
npm run build
MODE=http PORT=3000 npm run start
```

### wenyan-mcp（可选发布）

- 目录：`mcp/wenyan-mcp`
- 入口：`node mcp/wenyan-mcp/dist/index.js`
- 发布前需配置 `WECHAT_APP_ID` / `WECHAT_APP_SECRET`

## 配置与定制

- **Prompt 定制**：`prompts/` 下的 `planner.md` / `writer.md` / `critic.md` / `refiner.md` / `guided_rewriter.md` / `diagram.md`。
- **模型覆盖**：`MODEL_WRITER` / `MODEL_CRITIC` / `MODEL_REFINER` / `MODEL_GUIDED_REWRITER` / `MODEL_DIAGRAM`。
- **长度与输出控制**：
  - `MAXTOK_DEFAULT` / `MINCHARS_DEFAULT`
  - `MAXTOK_{ROLE}` / `MINCHARS_{ROLE}`（如 `MAXTOK_WRITER`）
- **图片生成（预留）**：`src/image_generator.py` 走 Omni-Adapter MCP，需 `OMNI_MCP_URL`，当前主流程未启用。
- **字数容忍度**：`WORD_TOLERANCE`：默认 0.1（±10%）
- **迭代轮数**：`MAX_REFINER_ITERS`：默认 3

## 已知限制

- `run_pdf_pipeline.py` 已暂时下线：需先自行将 PDF 转为 Markdown 再运行主流程。
- 图像生成功能在主流程中标记为“暂时停用”。

## 相关资源

- 文颜（wenyan）/ wenyan-mcp：用于公众号排版与草稿箱发布
  https://yuzhi.tech/wenyan
  https://yuzhi.tech/docs/wenyan/theme
  https://github.com/caol64/wenyan-mcp

- 搜索MCP：
  https://github.com/Aas-ee/open-webSearch

## 致谢

项目基于ccblog进行改造，感谢作者分享 [ccblog](https://github.com/Mor-Li/ccblog)