# DeepSink 命令参考

从 DeepSink 仓库根目录执行示例。安装后使用 `deepsink`，也可以在仓库根目录把它换成 `python -m deepsink`。扫描子命令使用 `python -m deepsink.scan`。示例中的 `scale`、`sd-main` 等是计划编号，`T1`、`T2`、`T3` 代表完整的 `task_id`。

- 配置与采集
  - [工作区和本机数据](#工作区和本机数据) · [服务器配置](#服务器配置) · [扫描、预览与导入](#刷新任务库)
- 日常操作
  - [启动与停止](#启动与停止) · [研究计划](#研究计划) · [查任务和结果](#查任务和结果) · [实验队列](#实验队列) · [调度器启停](board_controller.md#启动查看与停止)
  - [导出明细](#导出明细) · [实验结果对比与导出](#实验结果对比与导出)
- 维护
  - [Python 接口](#python-接口与写入边界) · [旧库和旧文档迁移](#旧库和旧文档迁移) · [开发与测试](#开发与测试)

## 工作区和本机数据

- **程序目录**是 DeepSink 仓库。`deepsink/` 包含 CLI、调度器和 worker，`frontend/` 保存 Vue 前端，`adapters/basicts/` 存放 BasicTS 适配代码。
- **研究工作区**默认是程序目录的上级目录。`/files/` 读取这里的研究资料，计划快照写入这里的 `docs/RESEARCH_BOARD.md`。网页通过 `/docs/` 读取 DeepSink 自己的帮助文档。
  - 在 `.local/config.json` 设置 `workspace`，或用环境变量 `DEEPSINK_WORKSPACE` 覆盖。相对的 `workspace` 按启动命令所在目录解析，跨目录使用时建议填绝对路径。
  - `ssh_wrapper` 和 `verified_writers` 的相对路径以研究工作区为基准。独立部署时可将 `ssh_wrapper` 设为本仓库 `scripts/windows_sysu_ssh.sh` 的绝对路径。[配置示例](../config/config.example.json) · [路径解析](../deepsink/config.py)
- **本机数据目录**默认是 `.local/`，可用 `DEEPSINK_LOCAL_DIR` 指定其他目录。这里保存唯一控制库 `db.sqlite3`、连接配置 `servers.json`、导出 `exports/` 和日志 `logs/`。控制库只在本机维护，排除在 Git 同步范围外。
  - 首次创建计划或导入扫描报告时自动建库。网页和 CLI 共用这份库。[快速开始](../README.md#快速开始)
  - `deepsink web --port 8766 --db .local/copy.sqlite3` 可在另一端口打开已有的本机副本。服务仅监听 `127.0.0.1`。查询、计划、队列和导入命令的 `--db` 也放在具体子命令后。

## 启动与停止

从 DeepSink 仓库根目录执行。两条启动命令都会启动网页和调度器，进程脱离终端，关掉执行命令的终端窗口后继续运行；本机关机或重启后需要重新执行一次。

```sh
deepsink start
deepsink start -b
deepsink stop
```

- `deepsink start` 是前台命令，用于重启：先请求已有调度器停止，再换掉旧看板进程并重启两者，确认 `/api/board` 返回 200 后打印两个进程号与日志路径。改了后端代码或重新构建前端后用它。
- `deepsink start -b` 是后台启动，用于补齐服务，不重启正在运行的进程。
  - 网页已响应时只打印在运行的进程号并退出；调度器已在运行时同样不重复启动，两者都在时一条命令就能确认状态。
  - 端口被其他进程占用时报错退出，先执行 `deepsink stop` 或手工清理，不会起第二份。
  - 与前台命令一样，等待端口就绪后才打印进程号和日志路径再退出。
- 日志写入 `.local/logs/`，每次启动新增一份，重开终端后按文件名找最近的批次。
  - 网页：`web-<时间戳>.out.log` 与 `web-<时间戳>.err.log`。
  - 调度器：`controller-<时间戳>.out.log` 与 `controller-<时间戳>.err.log`。
- `deepsink stop` 停止新增派发并关闭网页后端，已下发到服务器的训练继续跑完。单独运行调度器、确认状态和停止的细节见[本机调度器说明](board_controller.md#启动查看与停止)。

## 服务器配置

1. 参照 [servers.example.json](../config/servers.example.json) 填写 `.local/servers.json`。缺少本机配置时程序读取示例地址。
   - `new` 和 `old` 是看板的服务器编号。每台的 `ssh_target` 写成 `用户@主机:端口`，`repo_root` 填远端实验仓库根目录，`python_bin` 填远端 Python 解释器绝对路径。
   - `reserved_idle_gpus` 表示单卡任务启动后要保留的空闲卡数，示例按机器给出不同张数；实际值以本机配置为准，悬停「服务器」页的机器名可查看。[字段定义](../deepsink/models.py) · [配置读取](../deepsink/servers.py)
2. 在 Windows 上准备 Git Bash 和可用的 Windows OpenSSH 登录配置。用 Git Bash 执行 `./scripts/windows_sysu_ssh.sh --server old 'hostname'`，核对返回的机器名。
   - [SSH 包装器](../scripts/windows_sysu_ssh.sh)默认连接 `new`，`--legacy` 等同于 `--server old`。手工调用时用本机 `python` 读取配置，可用 `BOARD_PYTHON_BIN` 改指。扫描器会传入自身的解释器路径。
   - 在 BasicTS 工作区中，主仓的同名脚本转发到 DeepSink。远端扫描通过 `python3` 传送临时代码，再用 `python_bin` 生成报告。
3. 改完配置后重启 Web 服务。进「服务器」看现场采样和每台的执行约束，到「进行中任务」点「同步实验记录」导入任务与运行。各机分别返回入库时间和回执。[网页操作](board_help.md#刷新与同步)

## 刷新任务库

### 采集与核对

在本机采集远端报告。省略 `--servers` 时采集所有已配置的执行机。每次扫描都生成新文件，终端逐台打印 `report` 路径、采样时间和摘要。

```sh
python -m deepsink.scan remote --servers new old --ssh-wrapper ./scripts/windows_sysu_ssh.sh --output-dir .local/logs/research_board/scans
```

把下面的 `new-report.json` 和 `old-report.json` 替换成这次成功返回的报告路径。先运行 `preview`，核对执行机、采样时间、任务归属和 `review`，再把同一批报告交给 `import`。

```sh
deepsink preview new-report.json old-report.json --output .local/exports/preview.json
deepsink import new-report.json old-report.json --output .local/exports/import.json
```

- 普通报告含指标和必要元信息。`--with-files` 可附带配置、清单、指标和审计原件。某台采集失败时查看对应的 `.error.json` 或报告内的读取错误，再单独重采该机。
- `preview` 只解析输入材料。`import` 在一次 SQLite 事务里更新任务、运行和结果。某台的报告早于已入库采样时，回执会标明跳过，采集包保留在本机。
- 只扫描当前机器上的实验目录可用 `python -m deepsink.scan local --server-id old --repo-root /home/tanzixin/BasicTS --output old-report.json`。这里的 `--server-id` 只给报告标记来源。`deepsink scan --server-id old --repo-root /home/tanzixin/BasicTS` 也走本地扫描入口。[扫描实现](../deepsink/scan/)

### 归属与接续

- 唯一对应的清单、输出、状态和审计归入同一任务。重复采集复用编号，有恢复证据的接续追加一次运行，独立重跑单独登记。多个候选输出、同一历史目录存在多份启动日志等情况进入 `review`。
- 计划清单与 worker 清单指向同一目录时，预览和导入会核对本机派发请求、回执、执行机、任务、运行编号和输出路径。仅有这两份引用且计划没有独立执行记录时，已完成的运行还须通过审计，指标路径、内容和 SHA256 均相符才自动归入 worker。失败且没有结果的运行保留失败状态。旧报告缺指标摘要时可重新扫描。
- 发现其他写入者或审计与指标不符时，继续隐藏有争议的结果。扫描报告中的共享目录提示只描述原始引用，最终归属以导入后的运行记录为准。
- 任务可以只有定义。等待阶段只要有唯一对应的执行状态，就能登记一次运行。只有清单中的计划阶段时仍按定义处理。
  - 扫描器识别 `<任务名>_worker_state.json` 和 `worker_state.json`。后者缺少 `job` 时，要求同目录只有一项实验、输出一致且数据集和 seed 无冲突。扫描时跳过预检归档 `preflight_attempts/`。
  - 跨服接续经人工核实后，先导入原运行，再给预览和导入命令传 `--bindings bindings.json`。文件按 `{"预览中的接续任务编号": "原运行编号"}` 映射。
- BasicTS 的 `four-dataset-history` 计划汇总 SD、GBA、GLA、CA。人工核实过的历史目录按执行机、目录、配置、指标摘要和各次启动日志的文件名、大小、修改时间复核。原件有变化时重新核对归属。[日志归属记录](../../docs/experiments/evidence/board/verified_output_writers.json)

### 刷新导出

默认库提交变更后，DeepSink 从同一快照生成研究工作区的计划页和本机 `.local/exports/` 中的 `tasks.csv`、`runs.csv`、`metrics.csv`、`plans.csv`、`plan_tasks.csv`。恢复备份、外部更新或收到“数据库已提交，刷新导出失败”时，运行 `deepsink refresh-exports` 重建这六个文件。

## 研究计划

### 查询和反查

```sh
deepsink plan list --status active
deepsink plan list
deepsink plan show scale
deepsink plan show scale --original
deepsink plan show scale --json
deepsink plan list --task T1
deepsink plan export
```

- `plan list` 列出全部计划。`plan show` 给出正文、关联任务、队列位置、各次运行、指标及审计路径。`--json` 可查完整字段，`--original` 查看首次录入原文。
- 同一个基准任务可关联多份计划。用 `plan list --task T1` 反查它参与的计划。BasicTS 的 `gla-scale` 和 `gla-reliability` 就共用一个 seed 43 的基准任务。
- `plan export` 单独更新计划快照。`--output` 的相对路径从研究工作区算起。查看进度时分别看计划编辑时间、运行变化时间和每台服务器最近采样时间。[BasicTS 计划快照](../../docs/RESEARCH_BOARD.md)

### 录入和维护

以下是独立的操作示例。创建时可省略 `--task T1`，待采集任务后再用 `link` 关联。

```sh
deepsink plan create --id scale --title "比较单尺度与多尺度输入" --file plan.md --task T1
deepsink plan edit scale --file updated.md
deepsink plan edit scale --started-at 2026-12-01
deepsink plan link scale --task T2
deepsink plan unlink scale --task T2
deepsink plan edit scale --no-include-in-comparison
deepsink plan edit scale --status closed
```

- 正文写研究目的、下一步和结论，资料用 Markdown 链接。`--file` 读取指定文件，初版和来源固定。相对链接按首次来源所在目录解析，缺少来源时按研究工作区根目录解析。JSON 中的 `link_base` 可用于核对。
- `--started-at` 填实际开始日期或带时区的 ISO 时间，日期可用 `YYYY-MM-DD`，不确定时留空。创建和编辑都可指定，编辑时用 `--clear-started-at` 清空。
- 计划状态由人维护。进行中用 `active`，证据和配对结论齐全后改为 `closed`。参与准确率对比的开关独立于状态，默认开启，可用 `--include-in-comparison` 恢复。

## 查任务和结果

```sh
deepsink report
deepsink list --server old --dataset SD --seed 42
deepsink list --model STMetaRAFTFusionReliabilityV3 --json
deepsink show T1
deepsink note T1 --text '人工核验：指标与日志一致'
```

- `report` 汇总任务、运行和指标数量。`list` 每项任务一行，同一筛选项多次指定取并集，不同筛选项取交集。加 `--json` 可查看运行历史。
- `note` 写入任务备注，只改备注列，不动采样时间；省略 `--text` 或传空字符串即清空。备注展示在任务详情，计划正文可以引用。
- `show` 接受一个或多个任务编号。先按 `run_id` 选中目标运行，再看它的 `server_id` 和路径。把相对路径接到该执行机的 `repo_root` 后即可定位原件。
  - 任务的 `source_path`、`entry_key` 和 `config_path` 指向定义。运行的同名字段指向本次启动来源和配置。来源可以是清单或历史输出目录。
  - 运行的 `log_path`、`output_dir`、`result_path`、`audit_path` 分别定位日志、权重所在目录、指标和审计原件。`epoch` 来自状态文件，`epoch_budget` 是计划轮数，`input_len`、`output_len` 是实际窗口长度。
  - `metrics` 包含 overall 和各预测步指标，MAPE 存比例。`audit_meta` 保留已取得的审计结论、测试次数、环境和完成时间；核验机制停用，该字段不参与判定或展示。缺失字段表示尚未采到。
- `condition` 是人工可编辑的实验条件。首次导入或缺值时从清单补充，重扫保留已有非空值。条件编号的含义写在计划中。[BasicTS 条件整理记录](../../docs/experiments/evidence/board/condition_cleanup_20261210/README.md)

### 状态和时间

- `list` 按 `updated_at` 倒序排列。该时间取观察到变化的那次扫描结束时刻（UTC）。只改名时更新任务时间，轮次、状态或结果变化时同时更新运行和任务。原样重扫沿用上次变化时间。报告的 `finished_at` 是本次扫描结束时间。
- `status` 使用英文枚举，`source_phase` 保留原件的 `phase` 或 `state`。要确认当前进程，查看网页的现场采样。[状态流转](board_help.md#状态流转) · [BoardStatus 定义](../deepsink/models.py)
  - `defined` 表示任务只有定义。运行可能经历 `queued → cache_preparing → cache_ready → waiting_for_gpu → training_started → completed`，采样可跳过中间阶段。暂停后接续会建立新运行。
  - `metrics_available` 表示已采到指标，`audit_passed` 表示原审计报告通过。`output_ambiguous` 表示输出归属待核对，`unknown` 表示阶段未知。正式结果按研究项目的评估协议核验。[BasicTS 严格 V3 消融协议](../../docs/strict_v3_ablation_protocol.md)
  - 历史收尾失败后，只读补审计（`audit_kind=posthoc_read_only`）明确通过、`original_failure` 的任务及失败时刻与状态原件一致、`audited_at` 晚于失败及状态更新时间，且指标路径、SHA256 和报告内数值均匹配时，显示 `audit_passed`；`source_phase=failed` 与原始异常继续保留。普通旧审计不能覆盖失败，补审计之后的新失败仍显示 `failed`。

## 待核对来源

同步时发现、需要人工确认的来源写进本机库，网页与命令读同一份记录。来源位置、原因和首次发现时间固定，重扫只更新最近采样时间；登记为已处理后，重扫仍保留已处理。

```sh
deepsink review list
deepsink review list --server old
deepsink review list --status resolved --json
deepsink review resolve review-<编号> --note '按日志确认写入者'
deepsink review reopen review-<编号>
```

- `list` 默认只列仍待处理的来源，按最近采样时间倒序。`--status all` 连已处理一起列出，`--server` 只看一台执行机，`--json` 输出完整字段。
- 每条记录含 `review_id`、`server_id`、`source_path`、`entry_key`、`reason`、`files`、`disputed_output`、`first_seen_at`、`last_seen_at`、`status`、`resolved_at` 和 `note`。`files` 是这次采样登记的配置、指标、审计或计划文件。
- 同步回执里的「N 条待核对」按同一张表的待处理条数统计；点开后任务页的「待核对来源」列出相同条数。核对后点「标记已处理」，回执数字随之减少。
- 来源清单只登记需要人工确认的位置，不改任务、运行和指标。人工确认输出归属后仍按任务库规则展示结果。[归属判定](../deepsink/scan/importer.py) · [来源记录](../deepsink/review_store.py)

## 实验队列

先用 `controller status` 查看调度器状态。已开启自动派发时，符合条件的入队任务可能在下一轮启动。执行入口、历史等待移交与启动步骤见[调度器说明](board_controller.md)。

```sh
deepsink controller status
deepsink queue list --plan scale
deepsink queue add T1 T2 --servers old new
deepsink queue add T3 --servers old
deepsink queue move T2 T3 --before T1
deepsink queue preview --json
deepsink controller preview
deepsink queue remove T1
```

- `queue list` 展示全局位置、允许服务器、显存门槛、卡号、最近状态和轮次。按计划筛选保留全局位置，共享任务只占一位。
- 新任务追加到队尾，重复入队保留位置。批量移动按原队列中的相对顺序一次提交。移出后保留资源条件，重新加入时排到队尾。
- `queue add` 也可更新已入队任务的资源条件。省略的条件沿用原值。
  - `--servers old` 限定旧服，`--all-servers` 恢复全局配置。
  - `--min-free-mib 16384` 指定最低空闲显存（MiB），按预检实测填写。`--use-manifest-memory` 恢复清单门槛。
  - `--gpus 0 1` 限定候选卡号，`--auto-gpus` 恢复自动选卡。
- 两个预览都只读。
  - `queue preview` 通过 SSH 采样单卡资源，每项独立使用本轮采样，按队列顺序列出候选卡、等待原因和首个资源匹配项。空队列直接返回，部分服务器采样失败时保留其余结果并返回退出码 1。
    - 默认从清单条目、setup 或公共配置读取 `min_free_mib` 或 `gpu_min_free_mib`。有定义摘要时先核对摘要。定义变化或门槛缺失时显示待核对。
    - 结合 NVIDIA 计算进程、`/tmp/basicts_granularity_gpu_<卡号>.lock`、预留卡数和显存判断空闲。
  - `controller preview` 还检查执行入口、前置任务和同机配对。网页的「预览可执行任务」对应这一项。[等待原因](board_help.md#有空卡为什么还在等)

## 导出明细

```sh
deepsink export --dataset SD --seed 42 --format csv --output .local/exports/sd42_csv
deepsink export --output .local/exports/board.csv
deepsink export --output .local/exports/tasks.xlsx
```

- 指定一个新路径。`.xlsx` 生成一个工作簿，`.csv` 生成一个目录，目录内每张表一个文件。CSV 只用标准库，Excel 明细需要 `python -m pip install -e ".[excel]"`。
- 五张表分别存放任务（`tasks`）、运行（`runs`）、按预测步展开的指标（`metrics`）、计划初版与当前正文（`plans`）、计划任务关联（`plan_tasks`）。指标通过 `run_id` 关联运行。筛选任务时同步限定计划与关联范围。

## 实验结果对比与导出

### 安装对比依赖

网页结果对比和 `export --format comparison` 共用 `llm_tfp`。在运行看板的 Python 3.10+ 环境安装。下面的 `../llm_tfp` 位于 DeepSink 的上一级，已有该项目时直接用实际路径安装，也可以安装构建好的 wheel。[结果库](https://github.com/lr580/llm4traffic_prediction) · [看板对比实现](../deepsink/comparison.py)

```sh
git clone https://github.com/lr580/llm4traffic_prediction.git ../llm_tfp
python -m pip install -e "../llm_tfp[excel]"
```

只导出 CSV 或 LaTeX 对比表时可安装 `../llm_tfp`。紧凑 Excel 布局依赖支持多列行标签的新版 `pdDataFrame2excel`。BasicTS 本机已有专用环境时，可在 PowerShell 用 `..\logs\board-python\Scripts\python.exe -m deepsink` 调用同一套命令。

### 选择计划和格式

```sh
deepsink export --format comparison
deepsink export --format comparison --plan sd-main sd-mechanism --output .local/exports/sd_plans
deepsink export --format comparison --single-sheet --plan sd-main sd-mechanism
deepsink export --format comparison --plan sd-main --labels full --output .local/exports/sd_full
deepsink export --format comparison --dataset SD --seed 42 --extra csv json --output .local/exports/sd42_sources
deepsink export --format comparison --comparison-format latex --dataset SD --horizon 3 --output .local/exports/sd_h3
```

- 默认刷新 `.local/exports/comparison.xlsx`。要单独留存，用 `--output` 指定新目录。可按服务器、数据集、seed、模型筛选，`--horizon N` 取第 N 个预测步，省略时取 overall。
- Excel 默认每个参与对比且有完整指标的计划一页。`--plan` 可指定多个计划和顺序，重复编号取一次。没有登记计划的历史库可直接导出已有运行。
  - 工作表名取计划编号，自动处理超长、禁用字符和重名。缺少完整指标的计划跳过，`--extra json` 可查原因。所选计划全部为空时无法生成工作簿。
  - `--single-sheet` 合到 `comparison_merged.xlsx`，按 `run_id` 去重。右侧 Plan 列列出涉及的计划，指标批注标明具体来源。`--labels full` 用单列展示完整运行标签。这两个选项用于 Excel。
- `--comparison-format csv` 生成 `results.csv`，`--comparison-format latex` 生成 `comparison.tex`。`--extra csv json` 可附加逐运行的 CSV 和记录来源的 `sources.json`，也可以只选其一。
- 三种格式都遵循计划的 `include_in_comparison`。共享任务只要关联一个选中的参与计划即可纳入。CSV 和 LaTeX 省略 `--plan` 时也纳入未关联计划的任务。附加 CSV 按选中任务的并集导出，共享运行只计一次。

### 读表和追溯

- 紧凑视图按 Model、Condition 排列，各数据集并排显示 MAE、MAPE、RMSE。模型和条件来自任务库，条件缺失时单独列出。相同方案的多次运行按 seed 展开，必要时再按执行机和 `run_id` 区分。
- 鼠标悬停在指标上可查 `run_id`、seed、服务器和窗口。CSV、Python Results 和完整标签保留逐运行身份。MAPE 从比例转成百分数，CSV 的 overall 预测步留空。
- 缺少有效 MAE、MAPE 或 RMSE 时查看跳过清单。未知划分 `split` 留空，未知窗口用 `-1` 表示。核验正式结果时按来源回查原审计和实验配置。[核验步骤](board_help.md#怎样核验正式结果)

### 额外因素与多种子统计

在计划正文顶格加入下面的代码块，再用 `plan edit --file` 更新。示例按执行机分行，并汇总预先核对过的同配置独立重复。

```comparison
{"factors": {"Server": "server_id"}, "summary_seeds": [42, 43, 44]}
```

- 两个字段都可省略。`factors` 可引用 `server_id`、`seed`、`input_len`、`output_len` 或 `run_tag`。学习率等因素可按任务编号声明，如 `{"factors":{"LR":{"task-a":0.001,"task-b":0.0003}}}`。缺失取值保留为独立运行。
- `summary_seeds` 为空或包含至少两个不同整数。按方案与数据集核对种子全集，每个 seed 恰有一次，执行机和窗口一致时，展示均值、样本标准差 SD（分母 n−1）和样本数 n。其他运行逐条展示，批注保留来源。
- 合并表汇集各计划的因素。参与计划声明了不同的种子组时，合并表按运行展开。[分组规则](../deepsink/comparison_layout.py)

## Python 接口与写入边界

```python
from deepsink import DEFAULT_DB
from deepsink.comparison import load_results

results, sources, skipped = load_results(DEFAULT_DB, datasets=['SD'])
```

- `results` 是 `llm_tfp.Results`，可继续调用 `flit`、`dataset_view`、`to_latex_table`。用 `flit` 查未知划分时显式传 `split=''`，该方法默认按 `6:2:2` 筛选。
- [task_store.py](../deepsink/task_store.py) 提供 `connect`、`insert_row`、`update_row` 和 `select_tasks`。写入使用调用方的同一事务，`update_row` 只更新传入字段，`None` 清空可空字段，JSON 列用 `encode` 编码。
  - 在写事务中可用 `update_row(con, 'tasks', task_id, {'condition': '单尺度，去 smoother'})` 整理条件。仅改条件时保留执行采样时间。清空后下次导入可再次从来源补值。
- [import_tasks](../deepsink/scan/importer.py) 处理归属、缺项、接续、冲突和批量事务，重扫沿用已登记的队列顺序与资源约束。[migration_inputs](../deepsink/scan/legacy_db.py) 从旧扫描库提取输入。

## 旧库和旧文档迁移

### 旧扫描库和任务库

- 旧扫描库用 `--db` 指定。`--kind`、`--report-id` 和 `scan-…` 编号适用于扫描记录。按模型筛选或导出对比表需先迁到任务库。
  - 先用 `deepsink preview --from-db old.sqlite3` 核对归属，再用 `deepsink import --from-db old.sqlite3 --db migrated.sqlite3` 导入新库。历史附件库需同时提供原执行机的报告，以找回旧指标。[BasicTS 首次迁移待核对清单](../../docs/experiments/evidence/board/migration_review.json)
- 旧任务库首次写入时迁移时间字段和历史中文状态，补充 `source_phase`。历史时间沿用已有采样时间，状态名称转换保留 `updated_at`。合并重复的 `definition_path`、`manifest_path` 及移除空的 `active_run_id` 需要 SQLite 3.35+。

### 提取研究索引和状态页

以下示例读取 BasicTS 研究工作区的归档资料。

```python
from deepsink.config import WORKSPACE
from deepsink.scan.research_docs import read_research_index, read_research_status

archive = WORKSPACE / 'docs/archived/board_migration_20261210'
index = read_research_index(archive / 'RESEARCH_INDEX.md')
status = read_research_status(archive / 'RESEARCH_STATUS.md')
```

返回的 `ResearchDocument` 保留 `original_body`、来源绝对路径和按标题组织的 `sections`。每节包含标题路径、正文、列表树、行号和链接的原始与解析目标。`observations` 保留带日期的原文条目，`next_steps` 保留“下一步”条目，缺失年份和时区需结合原文判断。

### 旧文档迁移

BasicTS 的首批迁移涉及 19 份计划。下面的路径适用于 DeepSink 位于 `BasicTS/board/` 的工作区。[映射、固定包和历史缺项](../../docs/experiments/evidence/board/plan_migration_20261210/README.md)

```sh
python -m deepsink.scan plans preview ../docs/experiments/evidence/board/plan_migration_20261210/mapping.json --output .local/exports/plans-preview.json
python -m deepsink.scan plans import ../docs/experiments/evidence/board/plan_migration_20261210/package.json --output .local/exports/plans-import.json
```

预览按摘要核对原文并列出任务关联和待核对项。导入使用已核实的固定包，一次事务写入计划和关联，失败时回滚。重复导入相同编号和原文时保留当前编辑与任务关联。[迁移逻辑](../deepsink/scan/plan_migration.py) · [计划存储](../deepsink/plan_store.py)

## 开发与测试

安装前端依赖后，在 DeepSink 根目录运行以下检查。BasicTS 主仓的文档入口检查从主仓根目录运行 `python -m unittest tests.docs_test.test_board_entry_points`。

```sh
python -m unittest discover -s tests -t .
npm --prefix frontend test
npm --prefix frontend run build
```

改了后端接口或重新构建前端后，用重启脚本换掉正在跑的旧进程，不要只在浏览器里刷新。

```sh
python scripts/restart_web.py --port 8765
```

- 脚本结束同端口的旧看板进程，用当前代码启动新进程，并核对 `/api/board` 与 `/api/run-curves`：后者必须返回提示 `需要 run_id` 的 400，返回 404 说明仍是旧代码。
- 启动横幅打印代码短提交号和启动时间，可与 `git log -1` 对照；日志写入 `.local/logs/web-<时间戳>.out.log` 和 `.err.log`。
- 启动后同端口只保留一个进程；脚本发现多余进程会报错并列出进程号。
