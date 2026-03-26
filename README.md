# wechat-gen — 多智能体公众号内容流水线

用多智能体协作完成公众号文章的"策划 → 写作 → 审校 → 迭代 → 终稿 → 图示建议 → 可选发布"。核心模型默认使用 DeepSeek（OpenAI 兼容接口），并提供可选的 Tavily AI 搜索与自动发布能力。

![image-20260111162413796](http://picture.treehole.fun/img/202601111624013.png)

## 目录结构

```
wechat-gen/
├── run_pipeline.py              # 自动模式入口（生成 + 可选发布）
├── run_interactive.py           # 交互模式入口（命令行）
├── run_publish.py               # 仅发布已有 Markdown
├── run_pdf_pipeline.py          # PDF 流程（当前停用）
├── start_web.py                 # Web UI 启动脚本
├── stop_web.py                  # Web UI 停止脚本
├── api_server.py                # FastAPI 后端服务
├── src/
│   ├── agents.py                # 多智能体角色封装
│   ├── prompts.py               # 提示词加载器（默认读取 prompts/*.md）
│   ├── llm_client.py            # DeepSeek/OpenAI 兼容客户端（含工具调用）
│   ├── pipeline.py              # 主流程编排与迭代控制
│   ├── publisher.py             # 调用 wenyan-mcp 发布
│   ├── tavily_search.py         # Tavily AI 搜索客户端
│   └── image_generator.py       # 图片生成接口（当前停用）
├── prompts/                     # 提示词库
│   ├── planner.md               # Planner 提示词
│   ├── writer.md                # Writer 提示词
│   ├── critic.md                # Critic 提示词
│   ├── refiner.md               # Refiner 提示词
│   ├── guided_rewriter.md       # Guided Rewriter 提示词
│   └── diagram.md               # Diagram Planner 提示词
├── frontend/                    # React 前端应用
│   ├── src/
│   │   ├── pages/
│   │   │   ├── HomePage.tsx     # 首页（登录/历史记录）
│   │   │   └── StudioPage.tsx   # 工作流画布页面
│   │   ├── services/            # API 服务层
│   │   ├── types/               # TypeScript 类型定义
│   │   └── lib/                 # 工具库（Supabase 等）
│   ├── package.json
│   ├── vite.config.ts           # Vite 配置（含代理）
│   └── .env.example             # 前端环境变量模板
├── mcp/                         # MCP 服务集合
│   └── wenyan-mcp/              # 公众号发布 MCP
├── supabase/                    # Supabase 数据库脚本
│   └── article_runs.sql         # 建表脚本
├── output/                      # 生成物落盘（自动创建）
├── assets/                      # 占位图等静态资源
├── requirements.txt
└── .env.example                 # 环境变量模板
```

## 为什么要做成"多智能体 + 任务单闭环"

公众号技术文章的难点通常不在"写不出来"，而在"写出来不稳定"：同样的主题，有时结构清晰、有时跳步严重；有时事实严谨、有时自信胡写；更关键的是你很难快速定位问题、也很难把改稿过程收敛到可发布质量。

如果把公众号写作当作"让一个模型一次写好"，或"让一个模型反复重写"，在真实生产里会反复遇到三类不可控：

1. **质量不可控**：同一套提示词、同一份材料，产出质量波动大；错误往往藏在细节（数字、边界条件、因果表述、实验设置等）。
2. **改稿不可控**：改稿像重新写一篇，每轮都可能引入新问题；很难说清到底改了哪些点。
3. **交付不可控**：最终能否发布取决于多项硬约束（结构、事实、可读性、字数、图片/封面），而这些约束如果在中途被破坏，往往要回滚重来。

`wechat-gen` 的设计思路来自更工程化的内容生产经验：把内容生成从创作黑盒拆成可控链路，把质量保障从"主观评价"变成"可执行、可验收的协议"，让系统能稳定收敛到"可发布"的交付标准。

因此它并不是让模型自由发挥写得更漂亮，而是把内容生产做成一个可控流程：

- **可控**：把"主观审稿意见"变成"可执行任务单"，让修改有明确边界与优先级。
- **可验收**：每条任务都有验收标准；Refiner 输出"执行回执"，Critic 能逐条核对。
- **可收敛**：每轮只输出"下一轮最小任务单"，问题集合逐步缩小；收益递减时提前停止，避免无休止润色。
- **可追溯**：每一步落盘留痕（outline/draft/critique/refined/report/verify/final），便于复盘与迭代提示词。

这样把创作的不确定性，转化成工程化的"审校—执行—验收"闭环，并在最后加入交付前的硬性校验（字数/图片/frontmatter），保证输出能发布、可复用、可迭代。

## 适用场景 / 非目标场景

### 适用场景

- **论文/报告解读**：把原文材料转成公众号读者能读懂的结构化文章（可选搜索补充背景与最新进展）。
- **技术趋势/产品分析**：对新技术、新产品、新模型做结构化拆解，输出"主线清晰、可读性友好"的稿件。
- **已有内容改写/二次加工**：给一份 Markdown/文本作为 `--source`，抽取图表并在终稿回插，形成可发布版本。
- **需要稳定交付的内容流水线**：希望每次产出可追踪、可复盘，且能在有限迭代内收敛到可发布质量。

### 非目标场景（建议谨慎）

- **强合规/高风险领域**：医疗、法律、金融建议等需要严格引用与责任边界的内容。可用但建议开启 `--search` 并人工复核来源与表述。
- **强事实逐条引用的写作**：例如必须在正文中逐条引用脚注/出处的学术写作。本项目更偏公众号表达与结构化总结（可扩展，但不是默认目标）。
- **需要精确版式排版的长文出版**：本项目输出 Markdown，面向公众号发布流程，而非排版出版工具链。

## 功能亮点

- 多智能体闭环：Planner → Writer → Critic ↔ Refiner → Guided Rewriter → Diagram Planner。
- 结构化审校：Critic 输出"可执行任务单"，Refiner 返回"执行回执"，支持 2–3 轮迭代。
- 事实检索可选：Writer / Critic(Plan) 可按需调用 Tavily AI 搜索。
- 输出可追踪：每次运行落盘到 `output/run-{run_id}`，保留完整版本链路。
- 图片与资源处理：自动插入 frontmatter；缺图时补占位图；支持从 `--source` 中抽取图片/表格再插入。
- 可选发布：对接 `wenyan-mcp` 推送公众号草稿箱。
- Web UI 可视化：React + ReactFlow 工作流画布，实时展示节点执行状态。
- 用户认证与历史记录：Supabase 用户系统，支持登录后持久化执行历史。

## 架构与多智能体协作

### 角色分工（简化为 6 个智能体）

- **Planner**：基于主题与上下文给出结构化大纲、读者画像、必须覆盖点与写作节奏。
- **Writer**：根据大纲与上下文生成首稿；默认不自行添加图片，仅在用户提供图片 URL 时插入。
- **Critic (Plan/Verify)**：
  - Plan：对照原始材料输出任务单（P0/P1/P2，含定位与验收标准）。
  - Verify：验收 Refiner 的修改，给出 PASS / NEED_FIX 与下一轮"最小任务单"。
- **Refiner**：逐条执行 Critic 任务，产出 refined 正文 + 执行回执（APPLIED/DEFERRED）。
- **Guided Rewriter**：读取最新 critique + outline，产出可发布终稿；当状态 PASS 时，仅轻量润色。
- **Diagram Planner**：基于终稿给出 2–4 条图示建议（目前仅输出文字）。

### 协作闭环与终止策略

- Critic 与 Refiner 通过"任务单/回执"建立可验收的闭环，避免盲改。
- 迭代终止条件：
  - Critic 判定 `PASS`；
  - 或者改动比例过小且无关键 must-fix（收益递减提前停止）。
- Guided Rewriter 使用最新 critique，避免在终稿阶段"改回去"。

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

## 快速开始

### 1) 环境要求

- Python 3.9+
- Node.js 18+（前端与 MCP 服务需要）

### 2) 安装依赖

```bash
# Python 依赖
pip install -r requirements.txt

# 前端依赖（Web UI 模式需要）
cd frontend && npm install && cd ..
```

### 3) 配置环境变量

创建 `.env` 文件：

```bash
# ============ 模型配置（可选） ============
# DeepSeek API（非必需，前端页面可选择配置）
DEEPSEEK_API_KEY=your_deepseek_api_key
# 可选，默认为 https://api.deepseek.com
DEEPSEEK_BASE_URL=https://api.deepseek.com
# 可选，模型名称
DEEPSEEK_MODEL=deepseek-chat

# ============ 搜索配置（可选） ============
# Tavily AI 搜索（推荐，免费1000次/月）
# 获取API Key: https://tavily.com/
TAVILY_API_KEY=your_tavily_api_key

# ============ 公众号发布（可选） ============
# 公众号发布所需（wenyan-mcp 使用）
WECHAT_APP_ID=your_wechat_app_id
WECHAT_APP_SECRET=your_wechat_app_secret

# ============ 其他配置（可选） ============
# 字数容忍度（默认 0.1，即 ±10%）
WORD_TOLERANCE=0.1
# 最大迭代轮数（默认 3）
MAX_REFINER_ITERS=3

# 图片生成（gemini-image-mcp，当前停用）
OPENAI_API_KEY=your_gemini_api_key
OPENAI_BASE_URL=https://api.your-openai-compatible-endpoint.com
```

### 4) 前端配置（Web UI 模式）

创建 `frontend/.env` 文件：

```bash
# Supabase 配置（可选，用于用户登录和历史记录持久化）
VITE_SUPABASE_URL=https://your-project-ref.supabase.co
VITE_SUPABASE_ANON_KEY=your_supabase_anon_key

# WebSocket 地址（可选，默认使用 Vite 代理）
# VITE_WS_BASE=ws://localhost:8000
```

如需启用「账号登录 + 首页历史记录」，还需在 Supabase SQL Editor 执行建表脚本：

```bash
supabase/article_runs.sql
```

该脚本会创建三张核心表并配置 RLS：

- `public.user_profiles`：业务用户资料（与 `auth.users` 一对一）
- `public.article_runs`：文章生成记录（一对多）
- `public.article_run_nodes`：节点级输出记录（一对多）

### 5) 运行方式

项目支持三种运行模式：

#### 模式一：Web UI 模式（推荐）

```bash
python start_web.py
```

启动后访问：
- **前端 UI**：http://localhost:3000
- **后端 API**：http://localhost:8000
- **API 文档**：http://localhost:8000/docs

停止服务：
```bash
python stop_web.py
```

#### 模式二：命令行自动模式

```bash
python run_pipeline.py \
  --prompt "帮我解读最新的 VLA 论文" \
  --title "VLA 论文解读" \
  --target-words 4000 \
  --search
```

一次性执行完整工作流，无需人工干预。

#### 模式三：命令行交互模式

```bash
python run_interactive.py \
  --prompt-file prompt.txt \
  --title "文章标题" \
  --target-words 4000 \
  --search
```

每一步完成后暂停，允许用户查看、编辑后继续。

## Web UI 功能说明

### 首页（HomePage）

![image-20260326153142068](http://picture.treehole.fun/img/202603261531316.png)

路由：`/`

- 登录/注册功能（需配置 Supabase）
- 历史记录列表（搜索、过滤、删除）
- 查看历史任务的 Markdown 输出
- 支持访客模式（不登录也可使用）

### 工作流画布（StudioPage）

路由：`/studio`

![image-20260326155002797](http://picture.treehole.fun/img/202603261550965.png)

#### 左侧配置面板

| 配置项 | 说明 |
|--------|------|
| 运行模式 | 自动模式 / 交互模式 |
| 文章标题 | 可选，留空可自动生成 |
| 主题 Topic | 可选，不填时使用标题 |
| 指令 Prompt | 必填，生成目标与要求 |
| Source 文件 | 可选，上传参考文件 |
| 发布设置 | 是否发布到公众号草稿箱 |
| 发布主题 | wenyan-mcp 主题样式 |
| 封面图 | 可选，上传封面图片 |
| 目标字数 | 期望字数（±10%） |
| 语言 | 中文 / English |
| 最大迭代轮数 | Critic ↔ Refiner 迭代次数 |
| 启用网页搜索 | 使用 Tavily API 搜索 |
| 启用图示规划 | 生成图示建议 |
| 自动生成标题 | 自动生成文章标题 |

#### 中间工作流画布

实时显示多智能体协作的执行过程：

1. **策划大纲** - Planner 生成结构化大纲
2. **生成首稿** - Writer 根据大纲生成初稿
3. **审稿任务单** - Critic 输出可执行任务单
4. **迭代修改验收** - Refiner 修改 + Critic 验收循环
5. **终稿改写** - Guided Rewriter 生成最终版本
6. **图示规划** - Diagram Planner 给出图示建议
7. **最终输出** - 生成带 frontmatter 的最终 Markdown

每个节点实时显示：
- 执行状态（等待中/执行中/已完成/已跳过/失败）
- 执行消息
- 迭代次数（如适用）

#### 右侧输出面板

点击任意节点可查看：
- 节点名称与状态
- Markdown 渲染后的内容
- 刷新输出按钮

#### 模型设置弹窗

点击「模型设置」按钮可配置：
- 多个模型配置（支持 DeepSeek、OpenAI、Qwen、Moonshot 等）
- 默认模型选择
- 按智能体指定模型（Planner、Writer、Critic 等）
- 模型连接测试

模型配置保存在浏览器本地存储，刷新后自动恢复。

### 交互模式特性

启用交互模式后：
- 每个步骤完成后自动暂停
- 右侧面板显示当前步骤输出
- 提供「继续执行」和「编辑后继续」按钮
- 编辑后可保存修改并继续
- 用户修改的内容会在后续步骤中被使用

## 命令行参数

### run_pipeline.py（自动模式）

```bash
python run_pipeline.py [OPTIONS]
```

| 参数 | 说明 |
|------|------|
| `--title` | 最终 frontmatter 的标题（必填） |
| `--topic` | 主题，不填则等同于标题 |
| `--prompt` | 一句话主题或需求 |
| `--prompt-file` | 从文件读取提示语 |
| `--source` | 已有 Markdown/文本作为上下文 |
| `--cover` | 指定封面图路径 |
| `--target-words` | 期望字数（±10%） |
| `--max-iters` | 迭代轮数（默认 3） |
| `--lang` | 语言：`zh` / `en` |
| `--search` | 启用 Tavily AI 搜索 |
| `--no-diagram` | 跳过图示规划 |
| `--publish` | 发布到公众号草稿箱 |
| `--theme` | 发布主题样式 |
| `--output` | 自定义输出目录 |

示例：

```bash
python run_pipeline.py \
  --prompt-file prompt.txt \
  --title "从AI泡沫到基础设施革命" \
  --target-words 4000 \
  --max-iters 3 \
  --search \
  --theme rainbow \
  --publish
```

### run_interactive.py（交互模式）

参数与 `run_pipeline.py` 相同，执行时每步暂停等待用户确认。

### run_publish.py（仅发布）

```bash
python run_publish.py --source /path/to/final.md --theme default
```

发布文件必须包含 frontmatter（至少 `title`），且正文或封面至少包含一张图片。

## API 接口

### REST API

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/pipeline/start` | POST | 启动工作流 |
| `/api/pipeline/{run_id}/status` | GET | 获取运行状态 |
| `/api/pipeline/{run_id}/nodes` | GET | 获取节点列表 |
| `/api/pipeline/{run_id}/output/{node_type}` | GET | 获取节点输出 |
| `/api/pipeline/{run_id}/stop` | POST | 停止工作流 |
| `/api/pipeline/{run_id}/resume` | POST | 恢复已停止的工作流 |
| `/api/pipeline/{run_id}/continue` | POST | 继续执行（交互模式） |
| `/api/pipeline/active` | GET | 获取活动的工作流列表 |
| `/api/publisher/themes` | GET | 获取发布主题列表 |
| `/api/models/test` | POST | 测试模型配置 |

### WebSocket

| 端点 | 说明 |
|------|------|
| `/ws/{run_id}` | 实时进度更新 |

WebSocket 消息类型：
- `init`：初始化状态
- `node_update`：节点状态更新
- `log`：日志消息
- `status_update`：工作流状态更新
- `waiting_for_input`：等待用户输入（交互模式）
- `diagnostic`：诊断信息

## 输出结构

运行会生成 `output/run-{run_id}/`，包含：

| 文件 | 说明 |
|------|------|
| `outline.md` | Planner 生成的大纲 |
| `draft.md` | Writer 首稿 |
| `critique_plan.md` | Critic(Plan) 任务单 |
| `refined_iter*.md` | 每轮 Refiner 执行结果 |
| `refiner_report_iter*.md` | 每轮 Refiner 执行回执 |
| `critique_verify_iter*.md` | 每轮 Critic 验收结果 |
| `critique.md` | 最终评审意见 |
| `refiner_report.md` | 最终 Refiner 回执 |
| `refined.md` | 最终 refined 版本 |
| `guided.md` | 终稿改写版本 |
| `diagrams.md` | 图示建议（可选） |
| `final.md` | 最终发布 Markdown（含 frontmatter） |
| `publish_result.json` | 发布结果（若启用 `--publish`） |
| `.pipeline_meta.json` | 运行元数据 |
| `.pipeline_state.json` | 交互模式状态快照 |

## 前端技术栈

| 技术 | 版本 | 说明 |
|------|------|------|
| React | 18.x | UI 框架 |
| TypeScript | 5.x | 类型安全 |
| Vite | 5.x | 构建工具 |
| Ant Design | 5.x | UI 组件库 |
| ReactFlow | 11.x | 工作流画布 |
| React Router | 7.x | 路由管理 |
| Supabase JS | 2.x | 用户认证与数据持久化 |
| marked | 9.x | Markdown 渲染 |

## MCP 服务说明

### wenyan-mcp（可选发布）

- 目录：`mcp/wenyan-mcp`
- 发布前需配置 `WECHAT_APP_ID` / `WECHAT_APP_SECRET`
- 用于公众号排版与草稿箱发布

## 配置与定制

### Prompt 定制

修改 `prompts/` 下的文件：
- `planner.md` - 大纲生成提示词
- `writer.md` - 首稿生成提示词
- `critic.md` - 审稿提示词
- `refiner.md` - 修改执行提示词
- `guided_rewriter.md` - 终稿改写提示词
- `diagram.md` - 图示规划提示词

### 模型配置

环境变量覆盖：
- `DEEPSEEK_MODEL` - 默认模型
- `MODEL_WRITER` / `MODEL_CRITIC` / `MODEL_REFINER` / `MODEL_GUIDED_REWRITER` / `MODEL_DIAGRAM` - 按角色指定模型

Web UI 中可通过「模型设置」弹窗配置多个模型并按智能体指定。

### 长度与输出控制

- `MAXTOK_DEFAULT` / `MINCHARS_DEFAULT` - 默认最大/最小长度
- `MAXTOK_{ROLE}` / `MINCHARS_{ROLE}` - 按角色指定
- `WORD_TOLERANCE` - 字数容忍度（默认 0.1）
- `MAX_REFINER_ITERS` - 最大迭代轮数（默认 3）

## 故障排查

### Web UI 无法启动

```bash
# 检查端口占用
lsof -i :3000  # 前端
lsof -i :8000  # 后端

# 检查依赖
pip install -r requirements.txt
cd frontend && npm install && cd ..
```

### WebSocket 连接失败

- 确保后端服务已启动（`python start_web.py`）
- 检查浏览器控制台错误信息
- 确认 Vite 代理配置正确（`frontend/vite.config.ts`）

### 生成失败

- 检查 `.env` 中的 `DEEPSEEK_API_KEY` 是否正确
- 查看终端输出的错误日志
- 检查 `output/run-{run_id}/` 目录下的中间文件

### 交互模式无法继续

- 确保点击「继续执行」按钮
- 检查 WebSocket 连接状态
- 查看浏览器控制台是否有错误

### Supabase 登录失败

- 确认 `frontend/.env` 中的 `VITE_SUPABASE_URL` 和 `VITE_SUPABASE_ANON_KEY` 正确
- 确认已在 Supabase 中执行建表脚本
- 检查 Supabase 项目是否启用邮箱登录

## 已知限制

- `run_pdf_pipeline.py` 已暂时下线：需先自行将 PDF 转为 Markdown 再运行主流程。
- 图像生成功能在主流程中标记为"暂时停用"。
- Supabase 配置为可选，不配置时仍可使用访客模式。

## 相关资源

- 文颜（wenyan）/ wenyan-mcp：用于公众号排版与草稿箱发布
  - https://yuzhi.tech/wenyan
  - https://yuzhi.tech/docs/wenyan/theme
  - https://github.com/caol64/wenyan-mcp

- Tavily AI 搜索：
  - https://tavily.com

- Supabase：
  - https://supabase.com

## 致谢

项目基于 ccblog 进行改造，感谢作者分享 [ccblog](https://github.com/Mor-Li/ccblog)
