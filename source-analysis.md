# DS4-AI数据分析系统源码分析记录

## 1. 分析范围

本记录以学员版源码白名单中的 FastAPI 后端、React 前端、项目脚本、锁文件和架构清单为范围，沿真实 HTTP 入口追踪业务服务、元数据存储、项目工作区和产物发布过程。项目对外名称为“DS4-AI数据分析系统”，Python 包名仍为 `northlight`。

## 2. 运行时总体结构

| 层次 | 主要实现 | 职责 |
|---|---|---|
| 浏览器表现层 | `frontend/src/pages/`、`frontend/src/components/` | 项目、数据资产、对话、探索、建模、报告、产物、Skills 和架构页面 |
| 前端数据层 | `frontend/src/api.ts`、TanStack Query | 封装 HTTP 请求、缓存查询结果、轮询模型任务并刷新业务状态 |
| API 层 | `backend/northlight/api.py` | 参数校验、依赖注入、HTTP 状态转换和服务编排入口 |
| Agent 与应用服务层 | `agent_runtime.py`、`query_service.py`、`analysis_service.py`、`ml_service.py`、`report_service.py`、`skill_service.py` | 意图分流、确定性工具调用、训练、报告版本和 Skill 执行 |
| 任务执行层 | `model_jobs.py`、`scripts/run-sandbox.sh` | 独立训练进程、状态轮询、取消、超时和 Docker 无网络沙箱 |
| 持久化层 | `repository.py`、`models.py`、`database.py`、`workspace.py` | SQLite 元数据、项目隔离目录、文件产物、哈希与血缘 |
| 外部边界 | OpenAI 兼容模型服务、MySQL 8、Docker | 按需提供在线对话、数据库来源和脚本型 Skill 隔离执行 |

## 3. 核心功能识别

### 3.1 分析项目生命周期与隔离工作区

- 前端入口：`frontend/src/pages/HomePage.tsx:18-109`。
- API 入口：`backend/northlight/api.py:144-156`、`backend/northlight/api.py:215-223`。
- 业务持久化：`backend/northlight/repository.py:36-101`。
- 数据结构：`backend/northlight/models.py:17-38`。
- 调用链：项目名称提交 → 创建项目记录 → 返回项目 ID → 路由进入项目对话页；归档和恢复通过状态字段实现，导出按项目边界生成。
- 失败边界：空名称由前端阻止；不存在的项目由仓储层拒绝；删除和归档不允许跨项目修改其他工作区。

### 3.2 多源数据资产登记与全局复用

- 前端入口：`frontend/src/pages/DataPage.tsx:38-225`。
- API 入口：`backend/northlight/api.py:344-451`。
- 业务服务：`backend/northlight/data_assets.py:47-396`。
- 画像实现：`backend/northlight/data_sources.py:46-205`。
- 调用链：上传文件或提交 MySQL URL → 类型检测与安全校验 → 保存资产 → 生成字段、样本和规模画像 → 计算源指纹 → 登记全局资产及项目使用关系。
- 支持范围：CSV、Excel、SQLite 与 MySQL；资产默认不进入任何项目，必须显式绑定。
- 失败边界：不支持的扩展名、不可读文件、无效 MySQL 连接和仍被项目使用的资产删除都会返回明确错误。

### 3.3 项目数据源绑定、画像与变化控制

- 前端入口：`frontend/src/pages/SourcesPage.tsx:17-94`。
- API 入口：`backend/northlight/api.py:457-499`。
- 业务服务：`backend/northlight/data_sources.py:207-368`。
- 调用链：选择全局资产 → 在项目目录复制文件或保存连接别名 → 生成项目级来源记录 → 保存基线画像和指纹 → 查询前检查来源状态。
- 变化控制：重新画像会重新计算表结构、字段统计、样本策略与指纹，避免无提示地沿用旧基线。
- 失败边界：不存在的资产、跨项目来源 ID、已失效文件或连接失败不会被包装为可用来源。

### 3.4 意图分流的 Agent 对话与持久化运行

- 前端入口：`frontend/src/pages/ChatPage.tsx`。
- API 入口：`backend/northlight/api.py:756-783` 及消息、Run 查询接口。
- 业务服务：`backend/northlight/agent_runtime.py:159-859`。
- 持久化：`backend/northlight/repository.py:278-459`、`backend/northlight/models.py:101-169`。
- 调用链：保存学员问题和所选数据 → 创建 Analysis Run → 识别查询、画像、清洗、可视化、建模或报告意图 → 逐步调用结构化工具或项目 Skill → 将步骤状态、输出摘要、产物 ID 和最终消息持久化。
- 失败边界：工具异常保留在对应步骤；Run 与产物均绑定项目；在线模型未配置时确定性页面能力仍可使用，但自然语言 Agent 不会伪造在线回答。

### 3.5 只读 SQL 查询与交互结果

- 前端入口：`frontend/src/pages/ExplorePage.tsx:14-76`。
- API 入口：`backend/northlight/api.py:503-541`。
- 业务服务：`backend/northlight/query_service.py:36-286`。
- 调用链：选择来源、结果名称和 SQL → SQLGlot 解析 → 拒绝 DDL、DML 和多语句 → 对文件来源使用 DuckDB、对 MySQL 使用只读事务 → 限制返回不超过 5000 行 → 保存 Parquet、SQL、源指纹、预览和 SHA-256。
- 失败边界：写操作、多语句、未知表、失效来源和数据库异常以错误状态返回；失败请求不登记成功产物。

### 3.6 数据质量、清洗、特征工程与可视化

- 前端入口：`frontend/src/pages/ExplorePage.tsx:26-76`。
- API 入口：`backend/northlight/api.py:546-601` 及图表接口。
- 业务服务：`backend/northlight/analysis_service.py:30-183`、`backend/northlight/query_service.py:250-286`。
- 调用链：读取已登记表格产物 → 生成质量画像或执行标准清洗 → 根据日期列和数值列生成确定性特征 → 保存派生 Parquet 和生成代码 → 浏览器在表格、柱状图、折线图与散点图之间切换 → 可将图表配置登记为 visual 产物。
- 失败边界：输入必须是当前项目可读取的表格产物；空字段、无效列或不适合图形的坐标不会生成可用图表产物。

### 3.7 异步机器学习实验、比较与预测

- 前端入口：`frontend/src/pages/ModelPage.tsx:16-137`。
- API 入口：`backend/northlight/api.py:606-665`。
- 任务管理：`backend/northlight/model_jobs.py:18-151`。
- 模型服务：`backend/northlight/ml_service.py:156-306`。
- 调用链：选择数据、任务、目标、特征、算法和调参开关 → 创建模型任务 → 使用 multiprocessing `spawn` 启动独立进程 → 前端每 750 ms 轮询 → 完成预处理、固定随机种子、交叉验证、训练和验证集评估 → 分别登记复现代码、模型、指标和逐行预测。
- 支持任务：分类、回归和 K-Means 聚类；分类含 Random Forest、Logistic Regression、Gradient Boosting、Soft Voting 与 Stacking，回归含 Random Forest、Ridge、Gradient Boosting、加权平均与 Stacking。
- 并发与恢复：同一后端最多同时运行两个本地模型任务；学员可取消；任务超过配置时限会终止；应用关闭时只终止自身拥有的训练进程。

### 3.8 项目产物登记、哈希与血缘追踪

- 前端入口：`frontend/src/pages/ArtifactsPage.tsx:13-25`。
- 仓储实现：`backend/northlight/repository.py:230-269`。
- 数据结构：`backend/northlight/models.py:85-100`。
- 调用链：承重服务先写文件 → 计算 SHA-256 → 以稳定 UUID、类型、相对路径、结构化元数据、状态和上游产物 ID 登记 → 产物页按类型过滤并显示详情。
- 类型范围：extract、derived、profile、code、visual、model、predictions、report、html 与 agent_run。
- 失败边界：跨项目产物 ID 不可读取；文件不存在或状态异常不能被当作 ready 结果引用。

### 3.9 证据驱动的版本化报告与离线 HTML

- 前端入口：`frontend/src/components/ReportCanvas.tsx:20-214`。
- API 入口：`backend/northlight/api.py:949-1021`。
- 业务服务：`backend/northlight/report_service.py:46-226`。
- 调用链：从项目产物进行 evidence audit → 创建报告键和 v1 Markdown → 编辑或恢复时始终写新版本 → 报告版本保存引用产物和 `based_on_version` → 选择任一版本生成 HTML → 通过 MarkdownIt、Jinja2 和本地 ECharts 资源生成离线文件并登记 html 产物。
- 失败边界：报告 Run 若启用 `restrict_to_run`，只能引用该 Run 产生的产物；不存在的版本不能恢复；HTML 渲染不允许 Markdown 内嵌原始 HTML。

### 3.10 Skills 渐进披露、权限与沙箱执行

- 前端入口：`frontend/src/pages/SkillsPage.tsx:17-169`。
- API 入口：`backend/northlight/api.py:1030-1280`。
- 业务服务：`backend/northlight/skill_service.py:83-574`。
- 沙箱入口：`scripts/run-sandbox.sh`。
- 调用链：全局安装或读取内置 Skill → 校验清单、文件树、内容哈希、权限和入口脚本 → 在项目内显式启用 → Agent 或页面请求执行入口 → Docker 以无网络、当前项目边界和约定输出路径运行 → 成功后登记产物和 Run 归属。
- 失败边界：全局安装不自动获得项目数据；未启用、未声明入口、越权路径、网络访问、非零退出和缺失约定输出都不能发布成功结果。

## 4. 技术版本来源

后端 Python 版本与依赖范围来自 `pyproject.toml` 和 `uv.lock`；前端版本来自 `frontend/package.json` 与 `frontend/pnpm-lock.yaml`。项目要求 Python 3.12，前端使用 React 19.1、React Router 7.8、TanStack Query 5.90、ECharts 6、TypeScript 5.8 和 Vite 7；后端使用 FastAPI、SQLAlchemy 2、Pydantic Settings、DuckDB、Pandas、Polars、PyArrow、SQLGlot、scikit-learn、Jinja2、MarkdownIt 与 Uvicorn。具体解析版本以学员包锁文件为准。

## 5. 文档核心功能结论

最终介绍文档保留上述 10 项核心功能。它们分别对应独立的用户目标、页面状态和源码调用链，不把导航菜单机械等同于功能，也不因文档篇幅压缩真实能力。截图覆盖以 `screenshot-plan.json` 的 35 个 capture 分组为动态最低集合，第七章以 10 份 Mermaid 时序图逐项对账。
