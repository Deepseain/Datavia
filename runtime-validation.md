# DS4-AI数据分析系统运行验证记录

## 1. 验证时间与环境

- 验证日期：2026-08-05。
- 验证主机：macOS Apple Silicon。
- 页面服务：`http://127.0.0.1:5173`，返回 HTTP 200。
- API 服务：`http://127.0.0.1:8000/api/health`，返回 `{"status":"ok","model":"configured","mysql":"configured","sandbox":"docker"}`。
- 运行目录占用：约 5.2 GiB，包含演示数据、项目产物、模型、报告、缓存与本地 MySQL 数据。

## 2. 真实业务数据

当前运行库包含 4 个分析项目、4 项全局数据资产和 13 个已安装 Skills，其中 10 个为系统内置 Skill。4 项数据资产分别为 CSV、Excel、SQLite 和 MySQL；Olist 主项目绑定 1 个 SQLite 数据源。

主项目“Olist 履约体验与客户口碑诊断”当前包含 6 次成功 Analysis Run 和 40 项已登记产物。产物类型分布如下：agent_run 1 项、code 6 项、derived 2 项、extract 9 项、html 3 项、model 4 项、predictions 5 项、profile 1 项、report 3 项、visual 6 项。截图采集过程中新增的查询、清洗、特征、模型与 HTML 均通过真实页面操作产生，因此数量高于首次素材盘点。

用于模型实验的“差评预测训练样本”包含 5000 行和 9 个字段：`delivery_days`、`promised_days`、`price`、`freight_value`、`item_count`、`payment_value`、`installments`、`is_late`、`low_review`。本轮通过模型实验室真实运行带基础超参数搜索的 Random Forest 分类任务，并另行启动 Stacking 任务后执行用户取消。

## 3. 页面状态验证

`screenshot-plan.json` 定义 10 项核心功能、35 个 capture 分组和每项功能的入口、配置、过程、结果、失败/恢复及必要变化状态。本轮通过 Playwright 持久化浏览器逐项采集，35 张图片均为当前源码运行页面，尺寸均为 1920×1080。

承重状态包括：新建项目对话框、存储与导出、MySQL 资产登记、项目数据源入口、只读查询配置、真实查询结果、`DELETE` 被拒绝、标准清洗结果、特征工程结果、图表预览、模型配置、训练过程、成功指标、用户取消、历史实验比较、预测产物血缘、报告 Markdown 编辑、历史版本、HTML 生成、Skill 完整阅读、权限展开以及架构源码抽屉与数据接入流程。

## 4. 截图执行记录

截图由以下可重复步骤文件驱动：

- `screenshot-steps.json`：主工作台、结果、报告、模型、产物、Skills、设置与架构基础状态；
- `screenshot-steps-coverage-static.json`：项目创建、存储、MySQL、数据源、Skill 阅读器和架构补充状态；
- `screenshot-steps-explore.json`：查询、拒绝、清洗、特征与图表状态；
- `screenshot-steps-model.json`：训练、取消、比较和预测血缘状态；
- `screenshot-steps-report.json`：报告编辑、历史版本与 HTML 状态。

所有执行文件均使用 `http://127.0.0.1:5173` 和 Olist 主项目的真实 ID。输入的项目创建示例只打开对话框并填写名称，没有提交；查询、派生、模型、预测和 HTML 操作则真实提交并保留产物。

## 5. 兼容性结论

macOS Apple Silicon 已实际验证。Linux 与 WSL2 具备 Python、Node、pnpm、uv、Docker 和 Bash 的架构条件，但本轮未在目标机执行完整验收，因此只能标记为“架构支持，需目标机验证”。Windows 原生 PowerShell 运行不属于当前支持路径，因为启动、停止、沙箱和权限脚本依赖 Bash、POSIX 信号与 Unix 文件权限；Windows 学员应使用 WSL2。

项目自带 `mysql-local.sh` 针对 Homebrew 路径，只属于 macOS Apple Silicon 的本地演示辅助。Linux 与 WSL2 可连接已有 MySQL 8.x，不应直接照搬该脚本。
