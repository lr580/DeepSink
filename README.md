# DeepSink · 深度托管

> 你负责深度学习，我负责深度托管。

![“深度学习”梗图：一个人坐在游泳池底的课桌前看书](docs/assets/deep-learning.jpg)

DeepSink 是一个科研实验管理与调度平台。你可以在本机按研究计划安排实验，把任务派到多台服务器的空闲 GPU 上，跟踪训练进度并对比结果。

## 安装与目录

从 BasicTS 工作区以可编辑方式安装：`python -m pip install -e ./board`，之后在任意目录使用 `deepsink`；未安装时也可在本仓库运行 `python -m deepsink`。

- **程序目录**为本仓库：Python 包、CLI、controller 和 worker 在 `deepsink/`，Vue 前端在 `frontend/`，BasicTS 专用适配在 `adapters/basicts/`。
- **研究工作区**默认是本仓库的上级目录（BasicTS），计划正文的相对链接、`/files/` 路由和计划 Markdown 快照按它解析；可用 `.local/config.json` 的 `workspace` 或环境变量 `DEEPSINK_WORKSPACE` 改指。
- **本机数据目录**为 `.local/`，保存 `db.sqlite3`、`servers.json`、`exports/` 和 `logs/`，不纳入 Git；两份配置示例见 `config/`，其中 `servers.example.json` 的地址字段需按实际执行机填写。
- 测试命令为 `python -m unittest discover -s tests -t .`；前端为 `npm --prefix frontend ci`、`npm --prefix frontend test`、`npm --prefix frontend run build`。

## 实验任务看板

默认数据库 `.local/db.sqlite3` 存放计划（`plans`）、计划任务关联（`plan_tasks`）、独立任务（`tasks`）、运行及结果（`runs`）和服务器位置（`servers`）。用 `deepsink` 或 `python -m deepsink` 离线查询。完整原件按服务器编号和路径访问执行机。

- 本机是唯一 controller，唯一数据库和计划、队列、认领、派发均在本机维护；新旧服务器只执行 worker，不维护 board，不同步控制数据库。
- board 已从 BasicTS 独立为 DeepSink 仓库，通用调度与实验适配分开。controller 的含义、网页与终端启动、Windows 隐藏后台运行、状态查询和停止步骤见 [controller 说明](docs/board_controller.md)。

- [DeepSink 独立仓库迁移计划](DESIGN.md#deepsink-独立仓库迁移计划)记录目录归属、控制库交接、迁移结果、验收和回滚步骤。

## Vue 实验看板

在仓库根目录构建并启动本地页面：

```sh
npm --prefix frontend ci
npm --prefix frontend run build
deepsink web
```

- 打开 http://127.0.0.1:8765 。其他端口用 `--port`，单独查看或试写数据库副本用 `--db <路径>`。只监听本机。前端依赖打包在本地，重新启动服务可直接运行最后一条命令。
- 工作台、计划、任务、结果对比、队列和服务器页面共用当前任务库。计划可编辑正文、管理关联及删除；正文按 Markdown 渲染，相对链接以 `link_base` 解析后经只读 `/files/` 路由打开仓库资料，编辑仍保存原始 Markdown；删除会清除该计划的首次原文和关联。队列支持移入、移出、调序及编辑资源条件。
- 进行中任务页分为活跃实验、等待执行和手工待调度。等待前序、等待 GPU、已排队及缓存就绪的运行自动出现在等待执行区，不要求手工队列位置；接续仍由执行机原有 worker 管理。工作台与导航按任务去重，“执行中”计训练与缓存准备，“排队”合并服务器等待与手工队列。各区标注现场或入库采样时间。现场识别支持框架改写后的 `@BasicTS` 进程名，并按同机日志或清单目录的唯一归属关联任务。
- 任务详情展示各次运行的原始指标和审计，MAPE 显示为百分数。结果对比沿用下文的 `llm_tfp` 安装方式、计划统计规则和数据集布局，可按预测步、模型、计划、数据集、执行机与 seed 查询。
- 刷新重读本地库并通过已有 SSH 配置分别采集双服，自动刷新间隔 30 秒。GPU 和训练进程显示各执行机的现场采样时间，训练进程按同机唯一日志路径关联 board 运行，其他 GPU 进程保留 PID。连接失败时标出错误和上次成功采样时间。
- 服务器页的“同步实验记录”从本机启动双服扫描、预览和导入。采集材料按次保存在本机 `.local/logs/research_board/scans/`，控制数据库不上传到服务器。

## 研究计划

```sh
deepsink plan list --status active
deepsink plan list
deepsink plan show gla-scale
deepsink plan show gla-scale --original
deepsink plan list --task task-810bf5d1552c514fbe6b04c3e23525ad
deepsink plan export
deepsink plan create --id my-plan --title "研究目的" --file draft.md --task <task_id>
deepsink plan edit my-plan --file updated.md
deepsink plan edit my-plan --started-at 2026-12-01
deepsink plan edit my-plan --status closed
deepsink plan edit my-plan --no-include-in-comparison
deepsink plan link my-plan --task <task_id>
deepsink plan unlink my-plan --task <task_id>
```

- 在办列表承接原状态页，全部计划列表承接研究索引。正文写目的、下一步和结论，附普通 Markdown 资料链接。计划状态为人工维护的 active 或 closed。
- [RESEARCH_BOARD.md](../docs/RESEARCH_BOARD.md) 展示计划正文、关联任务、运行指标、审计摘要及各服务器最近采样时间。它在默认库写入后随明细 CSV 自动刷新。`plan export` 可单独生成 Markdown 快照，修改计划使用 board 的计划编辑和任务关联命令。
- `started_at` 为计划实际开始的日期或带时区时间，支持创建时指定、编辑纠正，以及 `--clear-started-at` 清空。历史资料只有日期时保留 YYYY-MM-DD，不确定时留空。该时间独立于录入时间、更新时间和复用 baseline 的启动时间。
- 首次录入原文和来源固定，日常修改当前正文。`--file` 只读取文件。正文中的相对链接以首次来源所在目录解析，来源为空时以仓库根目录解析；JSON 查看结果提供 `link_base`。
- `show` 展示关联任务的各次运行、指标和审计路径，并分别标注运行变化时间和服务器最近扫描时间。`--json` 提供完整正文、指标、审计摘要和原件路径。计划编辑不会刷新实验采样。
- 一个 baseline task 可关联多份计划，例如 `gla-scale` 和 `gla-reliability` 共用三尺度去 smoother 的 seed43。任务和运行通过已有编号查询。
- 全局代码与协议从[文档导览](../docs/README.md)访问。命令、缓存和权重位置沿任务定义、运行及执行报告追溯。两服根目录和解释器由 [servers.py](deepsink/servers.py) 配置。
- 迁移录入了 19 份计划，完整来源、旧入口去向及当前 task 库的历史缺项见[迁移记录](../docs/experiments/evidence/board/plan_migration_20261210/README.md)。

## 实验队列

以下示例中的 T1、T2、T3 替换为已有的 task_id。

```sh
deepsink queue add T1 T2 --servers old new
deepsink queue add T3 --servers old
deepsink queue move T2 T3 --before T1
deepsink queue list --plan gla-reliability
deepsink queue preview --json
deepsink queue remove T1
```

- 新任务追加到队尾，重复入队保留位置。批量移动保留组内原顺序，整批在同一事务中提交。移出后保留资源条件，重新加入时排到队尾。
- `queue list` 展示全局位置、允许服务器、显存覆盖值及最近采到的运行状态和轮次。`--plan` 按计划筛选，位置仍按整条队列计算。共享任务只占一位，`plan show`、计划 Markdown 和 JSON 也能查看该位置。
- `queue add` 可更新已入队任务的资源条件。`--servers old` 限定旧服，`--all-servers` 恢复使用全局服务器配置。按实测预检设置 `--min-free-mib N`，用 `--use-manifest-memory` 恢复清单门槛。`--gpus 0 1` 指定使用的卡，`--auto-gpus` 恢复由调度按空闲情况选择。省略选项沿用已有条件。
- `queue preview` 通过 SSH 只读采样，按全局顺序列出每项的候选 GPU 或等待原因，并指出最靠前的资源匹配项。每项独立使用本轮采样，JSON 附各服采样时间。它仅检查单卡资源；实际派发用 `controller preview` / `controller run`，同时核对执行定义、依赖和同机配对。历史等待与暂停续训仍需显式移交。
  - 从来源机原清单读取任务条目、setup 或公共的 `min_free_mib`、`gpu_min_free_mib`。已登记定义摘要的条目先核对摘要。定义变化或门槛缺失时，该任务显示待核对。
  - 按 NVIDIA 计算进程和现有 worker 的 `/tmp/basicts_granularity_gpu_<卡号>.lock` 判断空闲，再核对预留卡数和候选卡显存。某台服务器采样失败时仍展示其余服务器的结果，退出码为 1。空队列直接返回。

## 服务器配置

- [servers.py](deepsink/servers.py) 从本机 `.local/servers.json` 读取 `SERVERS: dict[str, ServerConfig]`，未配置时退回 `config/servers.example.json`。按 `new`、`old` 保存 SSH 目标、仓库路径、远端 Python 解释器和预留空闲 GPU 数量。字段说明见 [ServerConfig](deepsink/models.py)。扫描器直接读取实例，SSH 包装器也从同一入口读取目标地址和端口。
- [Windows SSH 包装器](scripts/windows_sysu_ssh.sh) 默认连接新服，`--legacy` 连接旧服，也支持 `--server new` / `--server old`。示例：在 BasicTS 工作区根目录运行 `./scripts/windows_sysu_ssh.sh --server old 'hostname'`；该入口转发到本仓库的包装器。认证继续使用已有 Windows OpenSSH 配置。
- 包装器需要调用端 Python 3.9+ 读取配置；手动调用默认使用 `python`，可通过 `BOARD_PYTHON_BIN` 指定本地解释器。扫描器自动传入自身的解释器路径；每台服务器的 `python_bin` 是远端执行扫描时使用的解释器。
- `queue preview` 读取 `reserved_idle_gpus`。当前新服预留 2 卡，旧服预留 0 卡。

## 查任务和结果

```sh
deepsink report
deepsink list --server old --dataset SD --seed 42
deepsink show <task_id>
deepsink export --dataset SD --seed 42 --format csv --output .local/exports/sd42_csv
deepsink export --output .local/exports/board.csv
deepsink export --output .local/exports/tasks.xlsx
deepsink export --format comparison --dataset SD --seed 42 --output .local/exports/sd42_comparison
```

- `list` 每行是一项任务。可按服务器、数据集、模型、seed 筛选，同一选项可重复。加 `--json` 可同时查看运行历史。
- `show` 中每次运行的 `metrics` 保存 overall 及各预测步的指标，MAPE 按比例保存。`audit_meta` 保存可取得的审计结论、测试次数、环境及完成时间。`epoch_budget` 保存计划轮数，`input_len` 和 `output_len` 保存实际配置中的输入与预测步数。缺失字段表示尚未取得。
- 任务的 `source_path` 和 `entry_key` 定位定义来源及条目；运行的同名字段定位本次启动来源及条目。`source_path` 可能是 manifest，也可能是历史输出目录。任务的 `config_path` 指向计划配置，运行的 `config_path`、`result_path`、`audit_path` 指向执行原件。按该行的 `server_id` 找到 `servers.repo_root`，再拼接相对路径。原件消失后仍可从数据库查到已经登记的指标；明细导出的 metrics 表按 `run_id` 关联，不重复导出结果路径。
- `condition` 是 board 维护的简短实验条件，可直接整理；首次导入或缺值时从清单补充，已有非空值在重导入时保留。完整配置沿路径追溯，条件编号的解释放在 plan。[本次整理记录](../docs/experiments/evidence/board/condition_cleanup_20261210/README.md)
- `list` 按 `updated_at` 从新到旧排列。时间取看板观测到内容变化的那次扫描结束时刻（UTC）。只改名更新任务时间；运行的状态、已记录轮次或结果变化时，同时更新运行和所属任务。原样重扫时两者保持原值。采集报告的 `finished_at` 可查扫描时间。
- `runs[].server_id`、`output_dir` 和 `log_path` 用于到执行机找权重和日志。`epoch` 来自运行状态文件，缺失时为空。“审计报告通过”表示所采原审计写明通过。正式比较的准入按[研究协议](../docs/strict_v3_ablation_protocol.md)。
- 状态全集与流转说明集中在 [models.py](deepsink/models.py) 的 `BoardStatus`。SQLite、JSON、CLI 列表和 Excel/CSV 均使用精确英文枚举值。运行的 `source_phase` 保留执行原件中的 `phase` 或 `state`。状态是采样结果，未经现场进程核验。
  - `defined` 只用于无运行的任务；执行阶段可经 `queued → cache_preparing → cache_ready → waiting_for_gpu → training_started → completed`，并有暂停、失败和依赖阻塞分支。采样可跳过中间阶段；暂停后的接续新建运行。
  - `metrics_available` 与 `audit_passed` 分别表示已有指标、对应原审计通过；完成记录不自动等同于审计通过。输出归属冲突为 `output_ambiguous`，未知阶段为 `unknown` 并保留原文。
  - 旧库需先通过一次写事务增加 `source_phase` 并迁移现存中文运行状态；平时读取严格匹配枚举，不做别名转换。迁移不改变 `updated_at`；原扫描报告的 `phase/state` 保持原样。
- 首次向旧任务库写入时自动迁移时间字段。历史行沿用已有采样时间作为起点，后续按实际变化更新。
- 旧库写入时合并重复的 `definition_path`、`manifest_path`，并移除空的 `active_run_id`。此迁移需要 SQLite 3.35+。更早的本地附件库在首次导入时先恢复指标和定义摘要，再合并路径。当前运行引用留到队列阶段设计。
- `export` 统一提供三类格式：`xlsx` 为 Excel 明细，`csv` 为 CSV 明细目录，`comparison` 为实验结果对比目录。省略格式时由 `.xlsx` 或 `.csv` 后缀推断，CSV 目录内每张表一个文件。
- Excel 和 CSV 明细导出共用五张表。tasks 每项任务一行，runs 每次执行一行，metrics 展开各预测步指标，plans 保存首次原文和当前正文，plan_tasks 保存计划任务关联。指定任务筛选时，计划及关联同步限定到匹配任务。Excel 需要 openpyxl，CSV 只依赖标准库。使用新的导出目标路径。
- 旧扫描库可通过 `--db <旧库>` 查看。旧库的 `--kind`、`--report-id` 和 `scan-…` 查询仅适用于扫描记录；旧库不支持 `--model`，传入时明确报错，需先迁移为任务库再按模型筛选。

## 实验结果对比与导出

本仓由 [comparison.py](deepsink/comparison.py) 整理和导出实验结果，命令为 `export --format comparison`。底层复用独立项目 [llm4traffic_prediction](https://github.com/lr580/llm4traffic_prediction) 的结果库，安装后的 Python 包名为 `llm_tfp`。建议克隆到与 BasicTS 同级的 `../llm_tfp`，这样下面的安装命令可直接照抄：

```sh
git clone https://github.com/lr580/llm4traffic_prediction.git ../llm_tfp
```

目录名也可自行指定，安装时把 `../llm_tfp` 换成实际路径即可。也可从该项目构建 wheel 后安装，此时无须保留相邻目录；结果对比只依赖已安装的包。

在运行看板的 Python 3.10+ 环境安装：

```sh
python -m pip install -e "../llm_tfp[excel]"
deepsink export --format comparison --dataset SD --seed 42 --output .local/exports/sd42_comparison
deepsink export --format comparison --comparison-format latex --dataset SD --horizon 3 --output .local/exports/sd_h3_comparison
deepsink export --format comparison --plan sd-main sd-mechanism --output .local/exports/sd_plan_comparison
deepsink export --format comparison
deepsink export --format comparison --single-sheet
deepsink export --format comparison --single-sheet --plan sd-main sd-mechanism
deepsink export --format comparison --plan sd-main --labels full --output .local/exports/sd_full_labels
deepsink export --format comparison --dataset SD --seed 42 --extra csv json --output .local/exports/sd42_with_sources
```

- `comparison` 使用标准 `from llm_tfp import ...` 导入底层依赖。结果处理无需 Torch 或 LLM 依赖，普通看板明细导出无需安装此库。
- `--format comparison` 默认直接写入 `.local/exports/comparison.xlsx`。再次运行会刷新同名文件。用 `--extra csv json` 将逐运行的 `results.csv` 和来源 `sources.json` 写入同一层，也可只选一种。用 `--output <新目录>` 单独保存一份报告。
- `--comparison-format latex` 输出 `comparison.tex`，`--comparison-format csv` 输出 `results.csv`。这两种格式可只安装 `../llm_tfp`。
- `--comparison-format`、`--extra` 和 `--horizon` 只用于 `--format comparison`，其他导出格式传入时报错。结果对比使用任务库，支持相同的服务器、数据集、seed、模型筛选；旧扫描库需先迁移，不支持扫描记录的 `--kind`、`--report-id`。
- Excel 默认导出全部参与准确率对比的计划，每个有完整指标的计划一张 sheet。`--plan planA planB ...` 限定计划与分页顺序，重复编号只取一次。旧库尚未登记计划时，省略 `--plan` 可直接导出已有运行。
- `--single-sheet` 将相同范围的运行合到 `comparison_merged.xlsx`。总表按模型、条件及各计划声明的额外因素排列，右端 Plan 列列出整行涉及的计划，每个指标的批注注明该 run 的计划。共享 run 只占一份。同种子的多次运行按执行机、必要时再按 run_id 区分。总表使用各次运行的原始指标，计划指定的多种子统计见分页表。
- `include_in_comparison` 默认开启。在 `plan create` 或 `plan edit` 中用 `--no-include-in-comparison` 关闭，用 `--include-in-comparison` 开启。Excel、CSV 和 LaTeX 对比都遵循此设置。共享任务只要有一个选中的参与计划即可纳入。CSV 和 LaTeX 省略 `--plan` 时也保留未关联计划的任务。
- sheet 名使用 plan_id，超过 31 字符或有 Excel 禁用字符时自动调整，重名追加序号；没有符合筛选条件的完整指标时省略该 sheet，`--extra json` 仍记录该计划及跳过原因。所选计划全部为空时不生成空白工作簿；不存在的 plan 会报错。
- `--extra csv` 附带的 `results.csv` 按选中计划的任务并集导出，共享 task/run 保留一份。`sources.json` 仅在 `--extra json` 时写入。`--comparison-format csv/latex` 同样支持 `--plan`，生成合并结果和逐计划的来源说明。
- Excel 默认按 Model、Condition 排行，各数据集并排展示 MAE、MAPE、RMSE。同一方案在不同数据集的 seed、服务器和窗口可以不同。将鼠标放到指标的单元格上可查看来源 run_id、seed、服务器和窗口。
  - 同一方案在同一数据集有多条运行时按 seed 展开，同 seed 的多条运行再按 run_id 展开。条件缺失的运行单列。相同 run_id 只计一次。
  - 默认布局适用于新计划。特殊比较可通过 `plan edit --file` 在计划正文中加入一个标记为 `comparison` 的 JSON 代码块。例如按执行机分行，并报告预先确认的同配置种子组：

    ```comparison
    {"factors": {"Server": "server_id"}, "summary_seeds": [42, 43, 44]}
    ```

    - 两项独立可选。代码块在计划正文中顶格书写。`factors` 可引用 `server_id`、`seed`、`input_len`、`output_len` 或 `run_tag`。学习率等额外因素按已核对的 task_id 声明，如 `{"factors":{"LR":{"task-a":0.001,"task-b":0.0003}}}`。缺失的取值保留为独立运行。
    - 指定 `summary_seeds` 前，先核对这些运行属于相同配置的独立重复。按方案和数据集分别计算，仅汇总 seed 集合完全匹配、每个 seed 恰有一次且登记的服务器和窗口一致的结果。指标列给均值，SD 列给样本标准差（分母 n−1），n 列给样本数。其余运行逐条展示，批注列出每个数值使用的原始 run_id。
- Model 和 Condition 直接读取数据库中的 `model`、`condition`，缺失条件留空；导出不根据模型名、配置模块或目录翻译条件。长文本按列宽换行。`--model` 填写数据库中的模型名，例如 `STMetaRAFTFusionReliabilityV3`。`--labels full` 恢复单列完整标签，仅用于 comparison Excel。可选模型展示名仍只是[暂缓设计](DESIGN.md)，没有新增数据库字段。
- 紧凑展示需要包含多列行标识导出能力的新版 `llm_tfp`。本仓负责业务字段，库的 `pdDataFrame2excel(..., row_labels=..., hidden_labels=...)` 负责按唯一索引对齐并排版；CSV 和 Python `Results` 的字段约定沿用原格式。
- 默认仅取 overall；`--horizon N` 取第 N 个预测步。MAPE 从数据库的比例乘 100，CSV 的 overall horizon 留空。缺少 MAE/MAPE/RMSE 的运行在跳过清单中列明，不补零。
- CSV 和 Python Results 的内部标签、`--labels full` 的展示名包含模型、条件、seed、服务器和完整 run_id，分别保留各次运行；不自动求均值、不将不同预测步合并。原审计和状态保留在来源中，此命令不重新判定正式比较准入。
- 数据库尚未记录划分比例，导出 `split` 留空；未知输入/输出窗口为 `-1`。比较前按来源核对协议，不能把这些空缺当作默认 6:2:2 或 12 步。
- 在 Python 中可直接调用 `from deepsink.comparison import load_results`，`results, sources, skipped = load_results(db_path, datasets=['SD'])`；返回的 `results` 是库的 `Results` 实例，可继续使用 `flit`、`dataset_view`、`to_latex_table` 等 API。`flit` 默认划分为 `6:2:2`，针对当前看板的未知划分应明确传入 `split=''`。
- 本次接入的本机专用环境为 `logs/board-python`，已可编辑安装相邻库。PowerShell 示例：`.\logs\board-python\Scripts\python.exe -m deepsink export --format comparison --dataset SD --seed 42 --output .local/exports/sd42_comparison`。其他机器按上面的安装命令配置自身 Python 环境。

## 刷新任务库

扫描入口为 [scan/](deepsink/scan/)，由 `local` 扫描当前机器上的仓库，`remote` 在调用端收集服务器报告。Windows 通过 Git Bash 调用仓库的 SSH 包装器，沿用用户的 Windows OpenSSH 配置。

```sh
deepsink scan remote --servers new old --ssh-wrapper ./scripts/windows_sysu_ssh.sh --output-dir .local/logs/research_board/scans
deepsink preview <新服采集包.json> <旧服采集包.json> --output .local/exports/preview.json
deepsink import <新服采集包.json> <旧服采集包.json> --output .local/exports/import.json
deepsink refresh-exports
```

- 在执行机扫描本机仓库：`deepsink scan local --server-id old --repo-root /home/tanzixin/BasicTS --output <新文件>`。`server-id` 只是报告标签，不触发 SSH。`deepsink scan ...` 是同一套本机扫描逻辑的转发入口。
- 省略子命令报参数错误。导入模块不执行扫描或连接服务器。
- `remote` 默认收集全部已配置服务器，`--servers` 可指定一个或多个目标。调用端输出目录保存收集结果。临时包携带模型定义、清单摘要和本机扫描所需模块，远端显式执行 `local`。
- 普通报告已携带指标和必要元信息。导入在一次 SQLite 事务里更新任务、运行和结果。旧版带附件的采集包仍可导入，附件只在内存中核对。日常共享看板数据只需提交数据库。
- 默认库经 board 提交变更后，从同一份数据库快照刷新计划页和 `.local/exports/` 中的 `tasks.csv`、`runs.csv`、`metrics.csv`、`plans.csv`、`plan_tasks.csv`。从本机备份恢复或经外部 SQLite 工具更新默认库后，可用 `refresh-exports` 重建这六个文件。若自动导出失败，数据库变更已提交，可用同一命令重试。
- 有唯一对应的清单、输出、状态和审计归入同一任务。有明确恢复依据的执行追加到原任务。独立重跑单独登记；多个候选输出、单个历史目录内多份启动日志等情形记在回执的 `review` 中。历史任务只有定义时可以没有运行。已有编号在重复扫描时复用。
- 状态文件支持 `<任务名>_worker_state.json` 和 `worker_state.json`。已唯一关联的执行阶段本身就足以建立运行记录，等待阶段不要求已有日志、输出或审计；清单中的计划阶段不单独作为执行证据。后者缺少 `job` 时，仅在同目录只有一项实验、引用同一输出且数据集与 seed 无冲突时关联；训练日志可从已关联状态补充。`preflight_attempts/` 为预检归档，保留执行机原件，扫描时跳过，避免归档清单争用正式输出。
- `four-dataset-history` 汇总 SD、GBA、GLA、CA 的历史模型结果。对于人工核实过最终写入日志的历史目录，导入器按[日志归属记录](../docs/experiments/evidence/board/verified_output_writers.json)核对执行机、输出目录、配置及指标摘要，以及各次启动日志的文件名、大小和修改时间。原件发生变化时，归属回到待核对状态。
- 人工核实跨服接续后，可在导入时传 `--bindings <文件.json>`，文件内容为 `{"预览中的接续任务编号": "原运行编号"}`。两项应有明确的恢复证据，原运行先入库。
- 要从旧五表扫描库提取任务，先用 `preview --from-db <旧库>` 检查归属，再用 `import --from-db <旧库> --db <新库>`。迁移曾引用本地附件的任务库时，一次导入原来两台执行机的报告，旧指标从尚存的结果文件或报告恢复。首次迁移的[待核对清单](../docs/experiments/evidence/board/migration_review.json)记录执行机上的原件位置。

## Python 接口与写入边界

- [scan/importer.py](deepsink/scan/importer.py) 的 `import_tasks(db, packages, preview=False)` 处理历史采样的身份归属、缺项沿用、接续、冲突和批量事务。旧扫描库输入由 [scan/legacy_db.py](deepsink/scan/legacy_db.py) 的 `migration_inputs(db)` 提取。
- [task_store.py](deepsink/task_store.py) 提供当前库的 `connect`、`insert_row`、`update_row` 和 `select_tasks`。写入接口使用调用方的同一事务。`update_row(con, 'tasks', task_id, fields)` 只修改传入的字段，显式 `None` 清空可空字段；JSON 列使用 `encode` 编码。历史重扫沿用已登记的队列顺序及资源约束。
- 整理条件可在上述事务中调用 `update_row(con, 'tasks', task_id, {'condition': '单尺度，去 smoother'})`。只修改条件时保留执行采样时间；清空为 `None` 后，后续导入可再次从来源补值。
- 当前库的查询、编辑、明细与对比导出均可独立于扫描模块运行。

## 提取研究索引和状态页

```python
from deepsink.scan.research_docs import read_research_index, read_research_status

index = read_research_index('docs/archived/board_migration_20261210/RESEARCH_INDEX.md')
status = read_research_status('docs/archived/board_migration_20261210/RESEARCH_STATUS.md')
```

- 返回的 `ResearchDocument` 保存 `original_body`、源文件绝对路径及按标题组织的 `sections`。每节保留标题路径、正文、列表树和来源行号。行内 Markdown 链接同时保留原目标与按源文档目录解析的目标。
- 状态条目的 `observations` 提供带日期的原文条目，`next_steps` 提供以“下一步”开头的条目。日期保留原文，省略的年份和时区由调用方结合正文解释。同条目中的多项实验保留共同上下文。
- 接口只读取文件。`scan/plan_migration.py` 根据来源映射整理正文并匹配已有 Task，通过 `plan_store.py` 入库。

## 旧文档迁移

```sh
deepsink scan plans preview docs/experiments/evidence/board/plan_migration_20261210/mapping.json --output .local/exports/plans-preview.json
deepsink scan plans import docs/experiments/evidence/board/plan_migration_20261210/package.json --output .local/exports/plans-import.json
```

- 预览按记录的来源摘要检查原文并生成任务关联及待核对列表，源文件有变时需重新核对。已退役的两份入口可从归档读取。
- 导入使用核对后的固定包，同一编号和原文重复导入保留当前编辑和任务关联。首次导入在单个事务中创建计划和关联，失败全量回滚。
- `plan_store.py` 负责当前库操作，`scan/` 负责旧文档解释与匹配，日常查询和编辑可独立于 scan 运行。
