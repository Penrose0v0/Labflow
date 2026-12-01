# Labflow

## 1. 项目定位

Labflow 是一个轻量级、Agent-native 的 AI 科研工作流工具，用于统一管理本地科研项目、多台远程计算服务器和实验任务。

核心目标是让研究者及 Claude Code、Codex 等 Coding Agent 在同一个本地 Workspace 中完成研究工作，同时利用多台远程 GPU 服务器执行代码。

Labflow 不应该成为新的深度学习框架，而应该成为现有科研工具和远程计算资源之间的连接层。

## 2. 核心设计原则

- **简单优先**：尽可能减少配置、依赖、抽象层和使用成本。
- **Local-first**：代码、研究上下文和项目管理状态集中在本地。
- **Remote execution**：训练、推理、评测等计算任务在远程服务器上执行。
- **Agent-native**：CLI 应当同时适合人类和 Coding Agent 使用。
- **非侵入式**：不要求第三方模型修改其代码结构、训练逻辑或日志记录方式。
- **可复现性**：尽可能记录每次实验的代码版本、执行命令和运行环境。
- **复用现有工具**：优先使用 SSH、rsync、Git、Slurm 等成熟工具，不重复实现已有功能。
- **无远程安装要求**：原则上仅在本地安装 Labflow，远程服务器不需要安装 Labflow 或运行常驻服务。

## 3. 科研 Workspace

`labflow init` 默认生成以下项目结构：

```text
my-research/
├── AGENTS.md
├── README.md
├── labflow.yaml
├── .gitignore
│
├── repos/
│   ├── baseline-a/
│   ├── baseline-b/
│   └── proposed/
│
├── experiments/
│
├── research/
│   ├── papers/
│   └── memos/
│
├── results/
│   ├── metrics/
│   ├── figures/
│   └── samples/
│
└── .labflow/
```

### 目录职责

- `AGENTS.md`：科研项目的 Agent 指令、背景信息和工作规范。
- `README.md`：科研项目介绍。
- `labflow.yaml`：Labflow 项目配置。
- `repos/`：第三方模型、自研模型及其他独立 Git 仓库。
- `experiments/`：实验代码、配置、启动脚本及评测代码。
- `research/papers/`：参考论文。
- `research/memos/`：研究思路、实验发现、失败经验和研究笔记。
- `results/metrics/`：实验指标。
- `results/figures/`：实验图表。
- `results/samples/`：实验生成的图片、视频等样本。
- `.labflow/`：Labflow 自动维护的内部状态。

上述目录结构仅作为推荐模板，不是强制规范。Labflow 应当能够接入已有科研项目，而不要求用户重新组织代码。

`repos/` 内的每个仓库可以拥有独立的 Git 历史、依赖和运行环境。

不规定 `experiments/` 内部的文件格式，也不要求每个实验必须使用 YAML 配置。

为兼容 Claude Code，可以生成引用 `AGENTS.md` 的 `CLAUDE.md`，避免重复维护 Agent 指令。

## 4. 项目配置

使用单个 `labflow.yaml` 管理项目配置。

示例：

```yaml
name: my-research

servers:
  lab:
    workspace: ~/research/my-research
    env:
      DATA_ROOT: /data/datasets
      WEIGHT_ROOT: /data/weights
      OUTPUT_ROOT: /data/outputs

  hpc:
    workspace: /scratch/user/my-research
    scheduler: slurm
    env:
      DATA_ROOT: /shared/datasets
      WEIGHT_ROOT: /shared/models
      OUTPUT_ROOT: /scratch/user/outputs

sync:
  exclude:
    - datasets/
    - weights/
    - checkpoints/
    - results/
    - .venv/
```

### 服务器配置

每台服务器支持以下字段：

- `workspace`：必填，远程代码工作目录。
- `scheduler`：可选，默认为 `direct`，支持 `slurm`。
- `env`：可选，任意用户自定义的环境变量。

服务器名称默认对应 `~/.ssh/config` 中的 Host。Labflow 不自行管理 SSH 私钥、密码和认证信息。

### 路径管理

Labflow 仅负责管理远程代码工作目录，不强制规定数据集、模型权重、Checkpoint、运行环境和实验产物的存放位置。

用户可以通过每台服务器的 `env` 字段自由定义所需路径及其他环境变量。环境变量名称不受 Labflow 限制。

执行 `exec` 或 `submit` 时，Labflow 应自动将对应服务器的环境变量注入远程执行环境，包括 Slurm 实际运行的计算任务。

例如：

```bash
labflow exec lab 'python experiments/test.py --data "$DATA_ROOT"'
```

同一份实验代码可以在不同服务器上运行，无须为不同服务器修改硬编码路径。

### 实现要求

- 正确处理远程绝对路径、相对路径和 `~`。
- 环境变量应在远程执行环境中生效，而不是在本地提前展开。
- 正确处理环境变量值中的空格及 Shell 特殊字符。
- 正式实验应记录实际使用的路径配置和环境变量，但不得将密码、API Key 等敏感信息写入实验记录。
- 实验产物可以位于 Workspace 之外，结果回收机制应支持指定远程路径。
- 不自行实现 Dataset Registry、Model Registry 或路径映射系统。
- 不自动移动、复制或删除用户指定的数据集及模型权重。

配置字段应尽可能少，保持灵活性，并提供合理的默认行为。

## 5. 代码同步

本地 Workspace 是代码和研究上下文的主要来源。

代码同步默认采用本地到远程的单向增量同步，基于 rsync 实现。

默认行为：

- 同步 `repos/` 和 `experiments/` 中需要执行的代码。
- 保留相对目录结构。
- 不同步数据集、模型权重、Checkpoint、虚拟环境等大型文件。
- 不同步 `.labflow/` 内部状态。
- 不默认同步研究论文、研究笔记和 Agent 对话历史。
- 实验结果通过独立的回收机制从远程获取。

同步规则必须允许用户自定义，以兼容已有项目结构。

禁止默认删除远程独有的文件。不得未经用户明确授权使用具有破坏性的同步选项。

不实现实时双向文件同步。

## 6. 远程执行

Labflow 在本地通过 SSH 执行远程命令。

提供两类执行方式。

### exec

用于开发、调试和短时间任务。

```bash
labflow exec lab "python experiments/test.py"
```

预期行为：

1. 同步本地代码到目标服务器。
2. 在指定的远程工作目录中执行命令。
3. 实时返回 stdout 和 stderr。
4. 正确返回远程命令的退出状态。

### submit

用于训练、批量推理和长时间运行的实验。

```bash
labflow submit hpc "python experiments/train.py"
```

预期行为：

1. 创建唯一 Run ID。
2. 生成独立的代码执行快照。
3. 记录实验命令和代码版本。
4. 提交远程后台任务。
5. 保存远程进程或 Slurm Job ID。
6. 支持后续查询任务状态和日志。

后台任务不应因为本地终端关闭或 SSH 连接断开而停止。

普通服务器使用可靠的后台进程机制；HPC 服务器使用 Slurm。

正式实验的代码快照不得受到后续代码同步的影响。

第一版不负责自动安装依赖或自动配置 CUDA、Conda、Docker 等运行环境。用户或 Agent 可以通过远程命令完成这些操作。

## 7. 实验管理

每个通过 `submit` 启动的实验对应一个 Run。

至少记录以下信息：

- Run ID
- 实验名称（可选）
- 目标服务器
- 执行命令
- 远程工作目录
- 创建及执行时间
- 运行状态
- Git commit
- 代码快照标识
- 远程进程 ID 或 Slurm Job ID
- stdout / stderr 路径
- 实验输出路径
- 退出状态

如果项目包含多个 Git 仓库，应分别记录相关仓库的版本信息。

不能仅依靠 Git commit 描述包含未提交修改的实验代码，应当保留实际执行快照的信息。

任务状态以远程实际状态为准。SSH 连接失败不等于实验失败，应当区分任务失败与状态未知。

## 8. 内部状态

使用 `.labflow/` 保存项目内部状态。

第一版优先使用 SQLite：

```text
.labflow/
└── state.db
```

数据库用于记录实验信息、任务状态及必要的同步信息。

`.labflow/` 不参与 Git 版本管理和代码同步。

远程服务器只需要保存实际执行所需的代码、任务日志、运行状态文件和实验产物，不需要维护完整的 Labflow 数据库。

不要将数据库作为实验原始结果的唯一存储位置。

## 9. 实验结果与日志

Labflow 不自行实现深度学习 Logger。

允许第三方模型继续使用：

- Weights & Biases
- TensorBoard
- CSV / JSONL
- 自定义日志
- 标准输出

第一版只负责获取远程日志和实验产物，不需要实现统一指标格式或 Logger Adapter。

实验结果可按需下载到本地 `results/` 目录。

大型视频、Checkpoint 和模型权重默认保留在远程服务器，不自动下载。

实验分析和可视化由研究者或 Coding Agent 使用 Python、HTML、Matplotlib 等工具完成。

## 10. CLI

第一版应提供以下核心命令：

```bash
labflow init

labflow sync <server>

labflow exec <server> "<command>"

labflow submit <server> "<command>"

labflow status

labflow logs <run-id>

labflow stop <run-id>

labflow pull <run-id>
```

命令职责：

| 命令 | 功能 |
|---|---|
| init | 初始化科研 Workspace |
| sync | 增量同步代码 |
| exec | 前台远程执行 |
| submit | 提交远程后台实验 |
| status | 查看服务器连接及实验状态 |
| logs | 查看实验日志 |
| stop | 停止指定实验 |
| pull | 回收指定实验的结果 |

CLI 应当具备以下特性：

- 输出清晰、简洁。
- 提供明确的错误信息。
- 正确设置退出码。
- 查询类命令支持 `--json` 结构化输出，便于 Agent 调用。
- 支持非交互式执行。
- 涉及删除、覆盖和停止任务等操作时，具有明确的安全边界。
- 不允许停止不属于目标 Run 的其他进程或 Slurm 任务。

## 11. MVP 范围

第一版仅实现四项核心能力：

1. Workspace 初始化与配置管理。
2. 多服务器 SSH 连接和代码同步。
3. 远程代码执行及后台实验管理。
4. 实验状态、日志和结果回收。

以下功能暂不实现：

- Web Dashboard
- 自定义训练框架
- 自定义 Logger SDK
- W&B 替代品
- MCP Server
- 自动 GPU 调度
- 自动环境部署
- 自主科研 Agent
- 向量数据库及研究知识库
- 实时双向文件同步

除非实际使用过程中出现明确需求，否则不要主动扩展上述功能。

## 12. 实现原则

优先采用 Python 实现 CLI。

推荐使用 Python 标准库、Typer、PyYAML 和 SQLite，尽可能减少第三方依赖。

SSH、rsync、Git 和 Slurm 优先通过系统命令调用。

不要在 MVP 阶段引入微服务、消息队列、复杂插件系统或大型前端框架。

代码应当保持模块化，但避免过早抽象。

开发过程中：

- 优先实现端到端可用的最小流程。
- 对 SSH 失败、同步失败、任务提交失败和网络中断进行明确处理。
- 注意 Shell 参数转义及本地、远程路径的区别。
- 防止代码同步覆盖远程实验产物。
- 为核心功能编写测试。
- 不擅自扩大项目范围。

最终目标是让研究者和 Coding Agent 能够在一个本地 Workspace 中，通过少量统一命令操作多台远程计算服务器，并管理完整的实验执行过程。