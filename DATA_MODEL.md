# 实验任务看板：简化后的当前设计

SQLite 保存任务与运行、各预测步的指标和审计摘要。原件由服务器编号与执行机仓库相对路径定位。任务登记、查询和导出已实现。[操作入口](README.md) · [实际字段](deepsink/models.py) · [表定义](deepsink/task_store.py)。下面保留控制字段设计与后续调度方案。min_free_mib 默认 None。

## 1. 先说明基础对象

任务是一次独立实验。运行实例是一次具体启动，从准备、启动、训练到停止或完成。暂停接续产生新的运行实例，但沿用任务编号；独立重跑则新建任务。

### 1.1 文件定位 FileLocation

| 中文名 | 字段名 | 类型与含义 |
|---|---|---|
| 服务器编号 | `server_id` | 字符串，如new或old |
| 相对路径 | `path` | 字符串，相对于服务器映射表中的仓库根目录 |
| 文件内条目 | `entry_key` | 字符串或null；扫描使用 #/jobs/0 等 JSON Pointer，兼容唯一条目名；直接引用文件或独立目录则为null |

服务器配置在 [servers.py](deepsink/servers.py) 的 `SERVERS: dict[str, ServerConfig]` 中集中保存 server_id、ssh_target、repo_root、远端 python_bin 与 reserved_idle_gpus，扫描器和 Windows SSH 包装器共同读取。任务库的 servers 表保存 server_id、repo_root 和最近一次成功导入的扫描结束时间 last_scan_finished_at，用于识别迟到采样。文件定位仅引用 server_id。新服预留 2 卡、旧服预留 0 卡已登记在配置中；调度尚未实现，当前扫描不执行 GPU 准入。原文件字段不因看板命名而改动。

### 1.2 运行实例 RunRef

| 中文名 | 字段名 | 类型与含义 |
|---|---|---|
| 运行编号 | `run_id` | 字符串，UUID；同时作为本次启动的幂等编号 |
| 执行记录位置 | `location` | FileLocation对象，三个字段；指向执行目录或其清单条目 |

原运行和后续恢复运行统一放入 Run 列表。新调度拟在启动前分配 run_id 和预定目录，因此运行实例也可处于准备阶段。执行状态、进程、GPU、命令、恢复来源与指标的原件保存在执行文件中；SQLite 保存最近采样的枚举状态及必要摘要供离线查询。历史运行登记时生成 run_id，但不把此 ID 伪装成原执行时已有的编号。

- 当前已实现的状态摘要
  - `RunRef.status` 使用 [models.py](deepsink/models.py) 中的 `BoardStatus`；SQLite、JSON、命令行及表格导出均使用精确英文枚举值，`source_phase` 保留执行原件的阶段原文。
  - 执行阶段、暂停/失败分支、指标与审计结论的含义及优先级以该枚举的类说明为准。采样允许跳步；没有运行的任务显示 `defined`，暂停后的接续另建运行并设置 `resumed_from`。
  - 现有中文状态只在一次旧库写事务中迁移；读取严格匹配枚举，不接受别名。命名迁移保持 `updated_at`。这些是带采样时间的观察摘要，调度与实时进程核验尚未实现。
  - `runs.started_at` 只取执行状态文件里的 `started_at`：带时区时换算成 UTC 入库，没有时区标记则保留原值，界面按北京时间展示并在无法判定时标注“时区未知”。取不到就保持为空，不由其它字段推算；重扫不覆盖已登记的值。
  - `runs.finished_at` 保存日志里的真实收尾时刻：优先取原审计记录的 `finished_at`，其次取已停下阶段状态文件的 `updated_at`（缺失时用 `time`）；训练、排队等仍在变化的阶段不写。历史运行等重扫补值，取不到时界面退回看板最近记录时间。

启动回执拟为launch_receipt.json，至少记录task_id、run_id和state_path。task_id是任务编号，run_id是上表定义的运行编号，state_path相对于运行仓库指向实际状态文件。此前独立的launch_id/token合并进run_id。同次启动的网络重试沿用run_id，锁及回执应使用同一编号。

## 2. 任务 Task 与队列字段

| 中文名 | 字段名 | 类型/默认值 | 含义 |
|---|---|---|---|
| 任务编号 | `task_id` | 字符串主键 | 标识独立实验，接续不变 |
| 实验定义来源 | `source` | FileLocation，必填 | 找配置、seed、实验条件和冻结源码等；历史仅有结果目录时也可引用该目录 |
| 全部运行实例 | `runs` | Run数组，默认[] | 同时包含原运行和后续接续，不再区分continuations |
| 排队顺序 | `queue_order` | 整数或null | 小值优先；空表示未排队 |
| 允许服务器 | `allowed_server_ids` | 字符串数组或null | null按全局可用服务器；[]表示无允许目标 |
| 最低空闲显存覆盖值 | `min_free_mib` | 非负整数或null | 可选的任务级覆盖值；null读取原清单/已有预检要求，未知仍是未知 |
| 指定使用的 GPU | `gpu_ids` | 非空的整数数组或null | null由调度按空闲情况选择；列出时只在其中挑卡，候选为空的处理写在预览说明 |

两个资源约束直接保存为可选字段。min_free_mib 通常沿用清单要求，调度时仍须核验可用显存。需求未知时先做预检。

- `Task.condition` / `tasks.condition` 保存整理后的简短实验条件，属于 board 可编辑业务数据。首次导入或缺值时从清单补充，重导入保留已有非空值。来源模块名和完整配置沿 `source_path`、`config_path` 等原件位置追溯，详细解释写在 plan；导出直接呈现数据库值。

- `Task.note` / `tasks.note` 保存人工核验结论或说明，可空。用 `deepsink note` 写入，任务详情展示，计划正文可以引用；重扫不改动该字段。

覆写来源要求必须有实际批量预检证据。GLA原manifest的24576MiB门槛大于部分旧卡实际可用值；需要依据真实预检修正本任务覆盖值，保留原manifest和原参数。

## 3. 为什么保留source，同时合并所有runs

source与runs回答不同问题：前者找实验定义，后者找具体执行过程及结果。原运行与后续接续的分组没有必要，已经统一为runs。

具体例子：同一GLA seed43实验，定义来自新服manifest；run-001在新服训练到156轮后暂停；run-002到旧服从156轮checkpoint接续。查询seed或原配置从source读；查新服日志找run-001；查旧服最终指标找run-002。run-001和run-002为说明编号，run-002尚未实际发生。

不保留source也可以，但必须在每个run重复挂定义或规定某个run负责定义，且尚未启动、runs为空的排队任务仍需一个定义入口。因此保留source更直接。source与某次run恰好指向同一目录时，允许重复存位置引用，原始文件内容不复制。

| 关系 | 基数与限制 |
|---|---|
| 服务器与文件定位 | 一台服务器对应多个定位，定位包含一个server_id |
| 任务与定义来源 | 每项任务有一个source |
| 任务与运行 | 一项任务有0到多个Run；每个Run归属于一项任务 |
| 运行与产物 | 一次运行可产生多个日志、权重与结果文件 |

source 定位执行机上的定义。Run 的 metrics 保存已归属的指标数值，audit_meta 保留自动审核结论、失败原因和适用标量。正式派发训练结束后自动审核，通过即由完成回执登记指标，失败则将运行标为 failed；不设人工待审状态。失败运行保留原指标供排查，不进入结果比较。完整配置、数据集、模型、权重及原始报告按服务器路径读取。没有可靠运行边界的历史记录先按 source 登记，runs 可以为空。

## 计划 Plan 与任务关联（已实现）

- `plans` 的字段
  - `plan_id` 是稳定主键，`title` 是可编辑标题，`status` 为 active 或 closed。
  - `started_at` 是可编辑的实际起始时间，支持 ISO 日期或带时区时间。仅知道日期时按北京时间保留日期；None 表示未开始或缺少依据。
  - `include_in_comparison` 是准确率对比开关，默认开启；性能优化计划可关闭。共享任务在任一参与对比的计划中均可展示。
  - `source_path` 是首次来源的仓库相对路径，可空。`original_body` 保存初版正文，数据库触发器保护二者固定。
  - `body` 是当前可编辑 Markdown，写目的、下一步、结论和资料链接。相对链接以首次来源目录为基准，来源为空时以仓库根目录为基准。
  - `updated_at` 是正文、状态或任务关联最近发生变化的 UTC 时间，执行机采样时间仍从服务器与运行读取。
- `plan_tasks(plan_id, task_id)` 的两个外键组成主键，一份计划关联多个任务，一个 baseline 可供多个计划复用。创建来源沿 Task 的 source 追溯。
- `plan_store.py` 提供创建、编辑、关联和查询，`scan/plan_migration.py` 整理旧文档并匹配现有任务。重复迁移保留当前人工编辑，新增计划及其关联在一个事务中完成。[日常命令](docs/commands.md#研究计划)

## 4. 调度事务与文件一致性

队列草案拟在一个SQLite事务中检查任务是否仍排队、分配run_id和目标记录位置、将Run追加到runs并出队。是否需要记录当前运行引用，留待队列实现时结合启动、接续和失联恢复流程确定。随后执行器核验资源、持锁启动并写回执。跨服务器操作不属于SQLite事务。

SSH失联后的远端锁、回执与同一run_id核对流程仍属未来队列设计。确认原执行未启动或已结束后才能重新安排；PID复用不能仅凭数字判断存活。查询已有外部运行时先核对并接管，避免与旧监督器重复调度。

## 5. Python目录与实现步骤

当前库读写和导出位于 `deepsink/`，来源采集、研究文档提取与历史导入集中在唯一的 `scan/` 子目录。

```text
deepsink/
    __init__.py
    models.py
    main.py
    task_store.py
    plan_store.py
    db.py
    scan/
        __init__.py
        __main__.py
        local.py
        remote.py
        report.py
        research_docs.py
        plan_migration.py
        legacy_db.py
        extract.py
        importer.py
    query.py
    queue.py
    runner.py
    export.py
    comparison.py
```

- 文件职责
  - `models.py`：已实现的数据类定义。
  - `main.py`：argparse 入口，参数解析与调用；支持 `deepsink`。
  - `task_store.py`：当前任务和运行的表定义、明确字段读写、表结构升级与查询。
  - `scan/`：扫描报告、旧库兼容、历史身份归属与导入，及可独立调用的 research index/status 提取；具体接口见 [命令参考](docs/commands.md#python-接口与写入边界)。
  - `db.py`：共用 SQLite 连接、数据库类型校验与事务。
  - `query.py`：计划多任务查询、按配置筛选、进度与结果展示。
  - `queue.py` 负责批量入队、移出、调序与队列查询。`queue_preview.py` 根据 `queue_probe.py` 在各服采到的显存、计算进程、卡锁和原清单解释单卡资源条件。
  - `runner.py`：计划双服采样、资源检查、分配运行、启动与失联核对；使用授权的 Windows SSH 访问路径。
  - `export.py`：Excel/CSV 任务明细导出。
  - `comparison.py`：实验结果整理与对比导出，复用独立结果库，由 `export --format comparison` 调用。

测试放在 `tests/`。query、runner 为后续设计。默认数据库是 `.local/db.sqlite3`，扫描报告与导出存放在 `.local/logs/research_board/`。

依次交付：
1. 只读扫描与list/show/filter，用真实实验核对字段及来源，不接管现有进程。
2. SQLite登记、运行关联与队列增删调序；本阶段编辑队列不触发启动。
3. 实验结果对比与导出，用真实结果核对数值、单位、来源。
4. 双服调度与恢复，核对现有监督器后启用；测试新服留2卡、旧服准入、并发认领及SSH失联重试。

当前 CLI 已实现任务查询、导出、扫描导入、队列编辑和资源预览。自动调度待实现。


## 8. 已有执行文件：内容与来源

以下保留前版核实的文件摘录，供查阅存储对应；它们不是新建数据库表。样本核验时间为2026-12-08北京时间16:17—16:18，不能视为持续更新的实时状态。表中 `C`、`D` 仅在第9节定义后用于缩短长路径。

| 中文用途 | 文件 | 内容概要 |
|---|---|---|
| 实验清单 | `manifest.json` | 公共参数及实验条目，给出配置、日志、checkpoint位置 |
| 实际配置 | `cfg.txt` | 数据集、seed、模型类、开关、训练预算等文本快照 |
| 模型实现 | 冻结 `source/` 中的 `.py` | 按配置的 `MODEL.ARCH` 找实现；配置模块也可能依赖同目录构建函数 |
| 最近执行状态 | `*_worker_state.json` | `phase`、`pid`、`gpu`、`epoch`等 |
| 事件历史 | `*_events.jsonl` | 每行一个JSON事件，包含时间与阶段 |
| 训练过程 | `*.log` | 轮次、时间、训练/验证记录，用于进度与ETA |
| 暂停依据 | `pause_resume_20261208.json` | 可恢复轮次、checkpoint路径及哈希 |
| 续训权重 | `*.pt` | 模型、优化器、轮次、最佳验证记录 |
| 测试指标 | `test_metrics.json` | overall及不同预测步的MAE/MAPE/RMSE |
| 完成核验 | `*.audit.json` | 训练/测试次数、指标关联、完整性与审计结论 |

## 9. 真实文件摘录（保留原生字段）

### 9.1 manifest.json：批次公共参数 + 实验条目

以下从新服 GLA 真实 manifest 摘取；用符号 `C` 代替很长的 checkpoint 目录，原文件实际写完整路径。

```json
{
  "setup": {
    "repo": "/data2/tanzixin/BasicTS",
    "runtime_root": "/data2/tanzixin/BasicTS/logs/strict_ablation_GLA/gla_candidate_reliability_seed43_new_20261202/source",
    "tag": "gla_candidate_reliability_seed43_new_20261202"
  },
  "seed": 43,
  "epochs": 200,
  "gpu_min_free_mib": 24576,
  "jobs": [
    {
      "name": "gla_no_smoother_no_reliability_seed_43",
      "dataset": "GLA",
      "gpu": 5,
      "n_period": 3,
      "config": "configs.ablation_gla_candidate_20261202.gla_no_reliability",
      "checkpoint": "C",
      "log": "logs/strict_ablation_GLA/gla_candidate_reliability_seed43_new_20261202/gla_no_smoother_no_reliability_seed_43.log"
    }
  ]
}
```

该 manifest 的相对路径为 `logs/strict_ablation_GLA/gla_candidate_reliability_seed43_new_20261202/manifest.json`。

`C` 的完整值为 `checkpoints/STMetaRAFTFusionReliabilityV3_strict_ablation/no_smoother_no_reliability/seed_43/GLA_200_12_12/gla_candidate_reliability_seed43_new_20261202/a634ebd3031ad7b566130e0a3aa7211b`。

| 中文名 | 原文件字段 | 如何使用 |
|---|---|---|
| 冻结代码根目录 | `setup.runtime_root` | 从本次实验冻结的 `source/` 查配置和模型代码 |
| 批次标签 | `setup.tag` | 原 run 标签，可做分组查询 |
| 随机种子、预算 | `seed`、`epochs` | 此 manifest 的公共值，被条目使用 |
| 实验名称 | `jobs[].name` | 此来源的 `entry_key` 匹配值 |
| 数据集 | `jobs[].dataset` | 筛选查询读取；不在任务表再写一份 |
| 原 GPU | `jobs[].gpu` | 原计划/原执行信息；迁移时不当作必须继续使用的 GPU |
| 配置入口 | `jobs[].config` | Python 模块名，结合冻结代码解析；不是完整配置内容 |
| 输出位置 | `jobs[].checkpoint`、`jobs[].log` | 找配置快照、权重、指标和训练日志 |

不同历史 manifest 结构由读取器适配，不要求修改原文件。例如工程对照的真实片段为：

```json
{"dataset":"SD","seed":42,"epochs":5,"conditions":["baseline","resident"]}
```

它位于 `logs/engineering_sd/residency_5epoch_seed42_20261204/manifest.json`，没有 `jobs`。baseline 和 resident 各登记一项任务。原 manifest 里的源码/数据哈希和缓存信息继续引用原字段。

### 9.2 Python config、cfg.txt、模型源码和数据

GLA 冻结配置模块实际只有：

```python
from .common import build_cfg
CFG=build_cfg()
```

因此不能只保存这个模块名就假装有完整配置，必须结合其冻结依赖代码。已运行实验的 `cfg.txt` 是该次实际配置快照。以下为旧服 SD graphmeta 的真实字段摘录，缩进保留结构，省略无关部分：

```yaml
DATASET:
  NAME: SD
  PARAM:
    train_val_test_ratio: [0.6, 0.2, 0.2]
    input_len: 12
    output_len: 12
MODEL:
  NAME: STMetaGraphMetaRetrievalFusion
  ARCH: <class 'examples.arch.stmeta_graphmeta_fusion.STMetaGraphMetaRetrievalFusion'>
  PARAM:
    n_period: 3
    use_delta_smoother: False
TRAIN:
  NUM_EPOCHS: 200
  DATA:
    BATCH_SIZE: 8
ENV:
  SEED: 42
```

`cfg.txt` 属于配置的文本表示，内含 Python 类名及张量表示，不能当成普通 JSON 或用 `eval` 执行。读取器安全抽取需要的标量；重跑使用冻结的 Python 配置。

| 中文名 | 原文件字段或路径 | 例子与说明 |
|---|---|---|
| 数据集/划分/窗口 | `DATASET.NAME`、`DATASET.PARAM.*` | SD，0.6/0.2/0.2，输入输出均为12 |
| 模型名称与实现 | `MODEL.NAME`、`MODEL.ARCH` | 类实现查冻结 `source/examples/arch/stmeta_graphmeta_fusion.py`；名称与权重分开理解 |
| 实验开关 | `MODEL.PARAM.*` | `use_delta_smoother=False` 等，筛选时直接读原配置 |
| 训练配置 | `TRAIN.*`、`ENV.SEED` | 轮数、批量、优化器、seed 等 |
| 数据与缓存文件 | 原配置路径及 manifest 哈希/缓存字段 | 数据如 `datasets/SD/data.dat`、`desc.json`；缓存如 `meta.json`、`train.bin`。数据/权重/二进制缓存只记录路径与校验依据，无需复制进数据库 |

上述 SD 配置与结果目录为 `checkpoints/STMetaRAFTFusionReliabilityV3_strict_ablation/graphmeta_graphmeta/seed_42/SD_200_12_12/sd_graphmeta_seed42_old_20261206_v2/73374711cf67354147e9e43cdeb9883b`，下文用 `D` 代称。

## 10. 真实执行证据（保留原生字段）

一次执行的位置由服务器及运行路径确定。后续接续的 `runs[].location` 采用三字段文件引用，根目录由服务器映射表取得，目标为新执行目录；当前 GLA 还没有实际接续目录，不能把示意目录当作已发生的运行。

### 10.1 状态、日志与事件

| 中文名 | 文件/英文字段 | 真实例子与说明 |
|---|---|---|
| 最近状态 | `<job>_worker_state.json` 的 `phase` | GLA 当前文件为 `paused` |
| 训练进程 | `pid`、`supervisor_pid` | 暂停后均为 `null`；运行时还须核对进程身份，不能仅凭 PID 数字判断存活 |
| 本次执行机与卡 | `target`、`gpu` | 原执行新服、GPU5；迁移后看新执行自己的记录 |
| 原始启动命令 | `command` | 字符串数组，含解释器、脚本、配置入口、GPU 参数 |
| 进度 | `epoch` + 训练 `.log` | GLA 状态记156；旧日志进入157但该轮未完成；查询应区分当前轮与可恢复轮 |
| 事件时间 | `time` / `updated_at` | 现有文件同时有两者，暂停事件的 `time` 比 `updated_at` 新；保留原字段并按事件语义判断 |
| 事件历史 | `<job>_events.jsonl` | 每行一个 JSON，记录 cache_reused、waiting_for_gpu、training_started、paused 等 |
| 轮次耗时与指标 | `<job>.log` / 原 training log | 普通文本，可抽取轮次和时间估计 ETA；恢复训练时排除停机间隔 |

GLA 状态文件节选：

```json
{
  "phase":"paused",
  "job":"gla_no_smoother_no_reliability_seed_43",
  "gpu":5,
  "pid":null,
  "supervisor_pid":null,
  "epoch":156,
  "time":"2026-12-08T14:42:33.487036+08:00"
}
```

同目录事件文件的一行节选：

```json
{"time":"2026-12-08T14:42:33.487036+08:00","phase":"paused","job":"gla_no_smoother_no_reliability_seed_43","epoch":156}
```

状态文件便于查最近记录，事件文件保留发生顺序。看板显示的“排队中”“运行中”“暂停”“完成”等状态由控制表和执行证据合成，不在任务表另存一份不断变旧的状态。

### 10.2 暂停回执与二进制 checkpoint

GLA 的 `pause_resume_20261208.json` 就在上述 manifest 同目录。真实字段节选；`C/...` 为前面定义的完整目录缩写：

```json
{
  "phase":"paused",
  "epoch":156,
  "resume_checkpoint":"C/STMetaRAFTFusionReliabilityV3_156.pt",
  "checkpoint_keys":["epoch","model_state_dict","optim_state_dict","best_metrics"],
  "resume_explicitly_authorized":true
}
```

| 中文名 | 字段名 | 含义 |
|---|---|---|
| 可恢复轮次 | 回执及权重里的 `epoch` | 156，后续从157轮接续 |
| 权重位置 | `resume_checkpoint` | 完整 `.pt` 文件路径 |
| 权重校验 | `checkpoint_sha256` | 回执里已记录完整 SHA256，用来核对迁移文件 |
| 模型参数 | `.pt` 的 `model_state_dict` | 张量字典，不写进 SQLite |
| 优化器状态 | `.pt` 的 `optim_state_dict` | 续训所需的动量等状态 |
| 最佳验证记录 | `.pt` 的 `best_metrics` | 沿用验证集选优记录；还须保留本任务 best-val 权重 |
| 接续授权记录 | `resume_explicitly_authorized` | 该暂停回执为 true |

权重是 PyTorch 二进制文件，以上是内容结构说明。该历史 checkpoint 没有完整 RNG/数据加载器状态；接续可能与连续训练存在逐位差异。旧回执中的指定卡位是当时安排，后续调度应用用户更新后的规则。

### 10.3 最终指标和审计

旧服 SD graphmeta 的 `D/test_metrics.json` 真实节选：

```json
{
  "overall":{"MAE":18.19802676474761,"MAPE":0.12118823747988587,"RMSE":30.841713964737384},
  "horizon_3":{"MAE":15.293723128244984,"MAPE":0.09846689114076292,"RMSE":25.283188269974993},
  "horizon_6":{"MAE":18.190496526081354,"MAPE":0.12020513461169008,"RMSE":30.190413761057425},
  "horizon_12":{"MAE":22.71571950626952,"MAPE":0.1567639820562336,"RMSE":38.54311731917272}
}
```

同次执行的 `logs/strict_ablation_SD/sd_graphmeta_seed42_old_20261206_v2/sd_graphmeta_seed_42.audit.json` 真实节选；`D` 仍为路径缩写：

```json
{
  "passed":true,
  "epochs":200,
  "test_calls":1,
  "validation_calls":200,
  "metrics":"D/test_metrics.json",
  "cache_unchanged":true,
  "source_and_dataset_unchanged":true,
  "finished_at":"2026-12-08T02:43:13.888707+08:00"
}
```

| 中文名 | 英文字段名 | 必要说明 |
|---|---|---|
| 汇总指标 | `overall.MAE/MAPE/RMSE` | MAPE 原值是比例，显示为12.1188% |
| 指定预测步指标 | `horizon_3/6/12` | 老实验缺失时保持空，不推算 |
| 审计结论 | `passed` | 配合原日志及适用协议核验 |
| 实际训练/评估次数 | `epochs`、`test_calls`、`validation_calls` | 本例为200/1/200 |
| 指标原件关联 | `metrics`、`metrics_sha256` | 审计指向对应指标文件并记录校验值 |
| 最优验证权重加载 | `best_val_load` | 原审计保存实际加载 best-val 的日志行 |
| 完整性与完成时间 | `cache_unchanged`、`source_and_dataset_unchanged`、`finished_at` | 沿用已有证据 |

指标文件存在不自动等于正式实验完成。正式派发自动审核通过后发布结果，审核失败直接标记失败并保留原因；历史多次测试或不同预算另按原协议解释。接续后的最终结果按执行关联追溯，不能把多个执行片段当作多个独立样本。


## 11. 导出与查询输出不是新增实体

数据集、seed、模型等筛选值是从原配置重建的索引；进度、ETA、完成状态是带采样时间的查询输出，不作为任务主记录的重复事实。

结果对比由 `comparison.py` 实现，统一使用 `export --format comparison`，默认生成对比 Excel、兼容 CSV 和来源 JSON；`--comparison-format` 可改为 CSV 或 LaTeX。结果 CSV 遵循底层库列顺序 `model,dataset,mae,mape,rmse,split,inLen,outLen,tags,horizon,source`。每次导出只取一个指标范围，默认 overall，`--horizon N` 指定单步；MAPE 乘100，overall 的 horizon 留空，h3/6/12 写3/6/12。`source` 及附带来源文件保留任务、执行、原指标路径。以上 SD 示例的 overall 三项为18.1980、12.1188、30.8417，属于单seed结果，不能冒充多seed均值。对比表复用独立结果库的展示逻辑，各 seed、执行机和运行分别保留。

`--plan` 接受多个计划编号，经 `plan_tasks` 取关联任务，并与其他筛选取交集。Excel 每个计划一张 sheet，共享基准在各组复用，`sources.json` 保存 plan_id 到 sheet 名及结果来源的对应。兼容 CSV 和 LaTeX 输出使用任务并集，同一运行只保留一份。

## 12. 成果视图是研究者登记的取数定义

上一节说的是查询输出不是新实体；成果视图是例外，它是研究者人工保存的定义，不是从任务和运行派生的结果。表 `result_views` 由 `result_view_store.py` 维护，随任务库的写事务幂等建表。

- `view_id`、`title`、`draft_ref`、`source_kind`、`note`：编号用于地址栏的 `view_id` 参数；`draft_ref` 是对 draft.md 图表的定位，非空时由唯一索引保证一张图表只对应一条视图；`source_kind=script` 表示登记生成脚本、证据与预览图等出处路径，不影响视图能否按 `query` 回放。
- `query`、`presentation`、`provenance`：JSON 文本。前者是结果页地址栏参数白名单，回放时直接还原查看方式；中者留给不进地址栏的画图设置；后者登记生成脚本、证据、预览、冻结快照的仓库相对路径，以及保存时的运行引用摘要。写入前校验白名单、路径边界、自选运行集合与基准是否仍在任务库。
- `created_at`、`updated_at`：人工修改时间，与采样时间分别展示；更新和删除按 `updated_at` 做版本校验，避免另一窗口的修改被覆盖。

视图只登记口径，不冻结指标数值：回放得到的是最近采样的结果。引用运行不在当前任务库时由看板数据附带缺失清单，页面提示核对，任务、运行、控制器和 worker 都不依赖这张表。

## 13. 待核对来源是同步发现的人工待办

`review_items` 由 `review_store.py` 维护，随任务库的写事务幂等建表。它不是从任务和运行派生的展示结果，而是每次同步时发现、需要人工确认的来源清单，刷新和重启后不丢，网页、同步回执和命令读同一份记录。

- `review_id` 按服务器、来源路径、来源条目键和原因生成，同一来源同一原因重复出现时命中同一条记录，不会重复登记。
- `server_id`、`source_path`、`entry_key`、`name`、`reason`：来源位置、任务名和需要核对的原因。`files` 保存这次采样登记的配置、指标、审计或计划文件路径，`disputed_output` 记录归属冲突的输出目录。
- `first_seen_at`、`last_seen_at`：首次发现和最近一次仍发现这条来源的采样时刻，都是扫描结束时间，不是人工处理时间。重扫只更新后者。
- `status` 为 `pending` 或 `resolved`，`resolved_at`、`note` 记录人工处理时间与说明。已处理的来源再次被扫到时保留已处理状态，避免同一位置反复回到待办。
- 同步回执的「待核对」数字按同一张表的 `pending` 条数统计，任务页「待核对来源」视图按服务器和处理状态读取同一批记录，因此回执数字与列表条数一致。

来源清单只登记需要人工确认的位置，不改变任务、运行、指标和队列；人工确认输出归属后，结果仍由任务库的归属规则决定展示。

