# Datavia · AI 数据分析工作台

> 本地优先的 Agentic 数据分析工作台（原名 Northlight / DS4-AI数据分析系统）。
> 用自然语言接入数据、查询、探索、建模、生成报告，每一步产物都有血缘可追溯。

## 这是什么项目

Datavia 是一套**本地优先、单用户**的 AI 数据分析工作台。它把「数据源接入、只读查询、数据探索、特征工程、机器学习、产物血缘、报告编排、可扩展 Skills」组织到同一个项目工作区里，由一个 LLM Agent 驱动：你用自然语言描述目标，Agent 规划并执行分析步骤，在沙箱里运行自定义分析脚本，产出带血缘关系的图表、模型、预测与报告。

核心特点：

- **本地优先** —— 数据留在本机，不上传第三方；
- **自然语言驱动** —— 问答式查询，自动生成并执行 SQL（DuckDB 只读执行，不污染原始数据）；
- **全程血缘** —— 来源、SQL、代码、图表、模型、预测、报告之间的上下游关系可一键追溯；
- **可扩展 Skills** —— 把自定义 Python 分析脚本打包成 Skill，声明权限后在无网络、只读的沙箱中隔离执行；
- **离线可用** —— 项目管理、数据接入、查询、图表、建模、报告、产物管理等确定性能力无需在线模型。

## 能做什么

| 能力 | 说明 |
|---|---|
| 数据源接入 | 上传 CSV / Excel / SQLite，或连接 MySQL |
| 自然语言查询 | 问答式聚合与筛选，自动生成并执行 SQL |
| 数据探索 | 字段画像、数据质量审计、缺失 / 异常识别 |
| 特征工程 & 机器学习 | 特征构建、模型训练与评估 |
| 报告与可视化 | 编排报告，内嵌 ECharts 图表，多版本管理 |
| 产物血缘 | 查看任意数据 / SQL / 模型 / 报告之间的上下游关系 |
| 可扩展 Skills | 自定义分析脚本打包成 Skill，沙箱执行 |

## 技术栈

| 层 | 技术 |
|---|---|
| 后端 | FastAPI · SQLAlchemy · DuckDB · LangGraph · deepagents（Python 3.12） |
| 前端 | React 19 · TypeScript · Vite · ECharts · TanStack Query / Table |
| 沙箱 | Docker（默认）/ OpenSandbox（远程） |
| 存储 | SQLite（默认：运行时元数据 + Agent checkpointer） |

## 环境要求

- **Python 3.12**
- **uv**（Python 依赖与虚拟环境）
- **Node.js 22+**
- **pnpm**（前端依赖）
- 内存 8 GB 以上（推荐 16 GB）
- 浏览器：Chromium / Chrome / Edge 当前稳定版

> Docker Desktop 仅在执行「脚本型 Skill」时需要；MySQL 仅在连接 MySQL 数据源时需要（CSV / Excel / SQLite 主路径不依赖两者）。

确认本机版本：

```bash
python3.12 --version && uv --version && node --version && pnpm --version
```

## 本地部署

### 1. 拉取代码

```bash
git clone https://github.com/Deepseain/Datavia.git
cd Datavia
```

### 2. 安装依赖

```bash
uv sync --group dev                                    # 后端 + 测试依赖（装到 .venv/）
pnpm --dir frontend install --frozen-lockfile          # 前端依赖（严格按锁文件）
pnpm --dir frontend exec playwright install chromium   # 可选：E2E 测试浏览器
```

### 3. 准备配置

```bash
cp .env.example .env
```

`.env` 保存运行时配置（运行目录、默认模型名称、Base URL 等）。**真实 API Key 不写入源码**；需要在线对话时，启动后进入「设置 → 模型服务」填写 API Key、模型名称与 Base URL，连接测试通过后再保存（凭证以文件权限 `600` 保存在本机 `.runtime/` 下）。

### 4. 启动

```bash
./scripts/start.sh
```

- 前端：<http://127.0.0.1:5173>
- 后端健康接口：<http://127.0.0.1:8000/api/health>

停止：

```bash
./scripts/stop.sh
```

端口被占用时，可指定另一组端口：

```bash
NORTHLIGHT_API_PORT=18100 NORTHLIGHT_WEB_PORT=15180 ./scripts/start.sh
```

## 第一个分析项目

1. 首页创建一个分析项目；
2. 在「数据资产 / 数据源」页上传 CSV、Excel 或 SQLite 文件；
3. 回到项目对话页，选择本轮数据源；
4. 用自然语言提出查询、图表、数据质量、特征工程或建模任务；
5. 在右侧「运行、结果、报告」区查看执行步骤、产物与报告版本；
6. 在产物页查看数据、SQL、代码、图表、模型、预测、报告之间的血缘关系。

## 可选：脚本型 Skill 沙箱

执行脚本型 Skill 前，启动 Docker Desktop 并构建无网络沙箱镜像：

```bash
./scripts/build-sandbox.sh
```

沙箱后端可切换：默认 Docker；也可连接远程 OpenSandbox server，在 `.env` 中配置 `NORTHLIGHT_SANDBOX_BACKEND=opensandbox` 及对应地址 / 密钥。

## 构建与测试

```bash
# 后端：静态检查 / 类型检查 / 测试
uv run ruff check backend scripts
uv run mypy backend/northlight
uv run pytest -q

# 前端：单元测试 / 生产构建 / E2E
pnpm --dir frontend test
pnpm --dir frontend build
NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost pnpm --dir frontend test:e2e
```

## 常见问题

- **API 未就绪**：查看 `.runtime/logs/api.log`，确认 8000 端口未被占用。
- **页面连不上 API**：确认 5173 端口空闲，并为 localhost 设置 `NO_PROXY=127.0.0.1,localhost`。
- **在线对话提示无凭证**：进入设置页完成模型连接测试（不影响本地确定性能力）。
- **报告没有图表**：报告只嵌入明确引用的图表，应先保存图表再新建报告版本。
- **Skill 脚本跑不了**：确认 Docker Desktop 已启动，且已构建 `northlight-python-sandbox:0.1` 镜像。

## 项目结构

```
backend/       # FastAPI 后端（northlight 包 + tests + 内置 Skills）
frontend/      # React + Vite 前端
scripts/       # 启停、数据准备、沙箱构建等脚本
sandbox/       # 沙箱镜像 Dockerfile
fixtures/      # 测试夹具（示例 Skill 等）
demo-data/     # 演示数据
design/        # 设计系统与视觉资产
```

## 数据集说明

Olist 巴西电商数据集体积较大，**不随仓库分发**。需要复现巴西电商分析时，从 [Kaggle · Brazilian E-Commerce](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) 下载后放入 `.runtime/datasets/olist/olist.zip`，再执行：

```bash
uv run python scripts/prepare_olist.py
```

仓库内置 `demo-data/demo_orders.csv` 可作为快速上手的演示数据。