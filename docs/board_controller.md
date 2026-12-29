# 本机 controller 与双服 worker

DeepSink 已独立在 `BasicTS/board/`。本机是唯一 controller，控制库默认在 `board/.local/db.sqlite3`，新旧服务器都是 worker。

## Controller 是什么

Controller（控制端）是本机持续运行的调度程序。它读取数据库里的队列和执行定义，通过 SSH 检查服务器资源，决定下一项实验在哪台服务器、哪张 GPU 上启动，登记派发令牌，并持续核对执行回执。每轮最多派发一项，完成一轮后默认等待 30 秒。

同一个 `Controller` 类可以在独立的 Python CLI 进程中运行，也可以在 Web 后端的线程中运行。浏览器通过后端查看状态和发送启动、停止请求。worker 是服务器上的单次执行程序，收到任务后负责资源复核、训练、审计和保存回执。

## 唯一控制端

- 本机保存唯一的 board 数据库，负责计划、任务、队列、资源策略、依赖判断、认领、派发、回执核对和结果导入。
  - 两台服务器不维护 board，不编辑计划或队列，不保存可运行的控制数据库，不通过 Git 同步控制状态；允许保存[本机数据的离线备份归档](backup.md)，不解压或接入 worker。
  - 同一数据库只允许运行一个本机 controller，由操作系统文件锁保证；网页和 CLI 操作同一个本机数据库。
  - controller 关闭或本机离线后，已启动的单次执行继续完成，新增派发等待本机恢复。
- 两台服务器只接受本机指定的单次执行包。
  - 包内含任务编号、幂等令牌、指定 GPU、显存门槛、预留卡数、参数数组、工作目录、环境变量、输入摘要、输出目录和审计命令。
  - worker 复核资源、持任务锁和卡锁、执行命令与审计，保存日志、事件及回执。它不选择下一项任务，不读取另一台服务器，不运行 board 服务或全局队列。
  - 执行包位于目标仓库 `logs/board_worker/<token>/`，仅含标准库 worker、GPU 探针、请求和执行证据；不要求部署服务器上的 board 包。
- 访问仍通过本机 `scripts/windows_sysu_ssh.sh`，沿用已有 Windows OpenSSH 认证。

## 等待与派发

- 等待时保存允许范围，启动时才选具体服务器和 GPU。
  - `allowed_server_ids=null` 使用全局服务器；`["new","old"]` 显式允许双服；`["old"]` 或 `["new"]` 限定同服；空数组暂不允许执行。
  - `gpu_ids=null` 选择任意合格 GPU；指定编号时只在允许编号中选。
  - 每台服务器的预留空闲卡数由本机 `servers.json` 的 `reserved_idle_gpus` 决定，悬停「服务器」页的机器名可查看。空闲同时要求无计算进程、无现有卡锁、满足显存门槛。启动前在执行机准入锁内重新检查。
  - 每轮按队列顺序找第一项具备执行入口、依赖就绪且资源合格的任务；队首阻塞时可检查后续任务。一次派发一项，下轮重新采样。
- 任务必须显式登记每台目标机已准备好的执行入口。
  - controller 不从历史 shell 命令猜测启动方式，不自动复制或改名检索缓存。源码、配置、数据和审计入口须先准备并登记 SHA256。
  - 跨服执行只选择已登记的目标；没有准备好的目标会显示等待原因。
  - `depends_on` 是必须成功完成的业务前置任务。仅为复用同一张卡设置的历史串行关系在显式移交时去掉，不能自动猜测。
  - `same_server_as` 引用配对基准任务，限制到基准实际执行机；正式主对比和消融继续遵守 BasicTS 工作区的[研究协议](../../docs/strict_v3_ablation_protocol.md)。当前 GBA 三种子组仍属于旧服同机比较。
- 本机事务先认领并保留令牌，确认执行后才移出队列。
  - 同一任务最多一个有效认领。已认领任务不可再修改队列资源条件。
  - 同令牌重试只返回同一执行回执。SSH 回包丢失、worker 消失或已提交但无法确认启动时保留认领，标记待核对，禁止超时自动改派到另一台服务器。
  - 只有 worker 明确报告启动前资源拒绝，才允许下一轮重新选择。训练或审计失败保留输出，不自动重跑。在「进行中任务」的「失败待处理」查看回执、记录处理说明并关联独立重跑任务。关联重跑开始后，原失败移入历史；若重跑再次失败，由新失败记录进入待处理，原失败保留在历史。
  - 训练结束后 worker 立即执行登记的自动审核命令。只有命令成功、报告明确 `passed=true`、报告指向本 run 输出且指标 SHA256 和原值一致，才返回 `completed`；否则直接 `failed`，原因与 `audit.log` 保留。没有跑完后等待人工审核的阶段。
  - 完成回执携带核验后的指标、审核摘要、配置与原件路径，controller 下一轮直接登记为 `audit_passed` 并展示结果，无需等整服扫描。失败结果保留原指标供排查，不进入结果比较。已启动的旧 worker 无需重启；本机查询其完成状态时，按同一规则补齐结果回执。

## 启动、查看与停止

下面的命令从 `BasicTS/board/` 执行，使用同一个本机配置和数据库。`python` 应指向运行看板的 Python 环境；本工作区现有环境为 `../logs/board-python/Scripts/python.exe`。已安装命令入口时可将 `python -m deepsink` 写成 `deepsink`。

### 从网页启动

运行 `python -m deepsink web`，打开「进行中任务」，先预览队列，再点「启动自动派发」。controller 运行在 Web 后端线程中，关闭浏览器后仍会调度。退出该 Web 后端进程后，新增派发停止。

### 从终端前台启动

```powershell
python -X utf8 -u -m deepsink controller run --interval 30
```

终端需要保持运行，按 `Ctrl+C` 请求停止，程序在当前轮次结束后退出。同一数据库已有 controller 时，另一次启动会被文件锁拒绝。

### Windows 隐藏后台启动

2026-12-12 迁库接管使用了这种方式。以下 PowerShell 命令从 `BasicTS/board/` 启动独立 Python 进程，隐藏窗口并把输出写入日志。解释器路径采用本工作区已配置的环境，其他工作区请改成自身环境的绝对路径。

```powershell
$controllerRoot = (Get-Location).Path
$controllerPython = (Resolve-Path -LiteralPath '..\logs\board-python\Scripts\python.exe').Path
$controllerLogDir = Join-Path $controllerRoot '.local\logs'
New-Item -ItemType Directory -Path $controllerLogDir -Force | Out-Null
$controllerStamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$controllerOut = Join-Path $controllerLogDir "controller-$controllerStamp.out.log"
$controllerErr = Join-Path $controllerLogDir "controller-$controllerStamp.err.log"
Start-Process -FilePath $controllerPython -ArgumentList @('-X', 'utf8', '-u', '-m', 'deepsink', 'controller', 'run', '--interval', '30') -WorkingDirectory $controllerRoot -WindowStyle Hidden -RedirectStandardOutput $controllerOut -RedirectStandardError $controllerErr -PassThru
```

关闭启动它的终端、浏览器或聊天窗口后，独立进程继续运行。本机关机或重启后需重新启动 controller。本机离线期间，远端已启动的执行继续，后续派发等待连接恢复。当前方式按次启动，开机自启需另行配置。

### 确认启动与查看日志

网页「进行中任务」可查看 controller 是否运行、最近采样和等待原因。也可以从 `board/` 用同一 Python 环境查询，它会结合操作系统锁核实运行状态。

```powershell
python -X utf8 -c "import json; from deepsink import config; from deepsink.controller import Controller; print(json.dumps(Controller(config.DEFAULT_DB).status(), ensure_ascii=False, indent=2))"
```

检查 `running`、`pid`、`error` 和 `latest.preview.sampled_at`。连续两轮采样时间推进且服务器采样没有错误，表示轮询在持续工作。Windows 环境的启动进程 PID 可能与实际 Python PID 不同，运行状态中的 `pid` 定位实际控制端。`deepsink controller status` 用于查询执行定义、派发和移交记录。

同一 PowerShell 会话可用以下命令读后台日志。重新打开终端后，按 `.local/logs/controller-*.out.log` 和 `.err.log` 的文件名查找对应启动批次。采样和等待原因记录在状态文件中，正常轮询期间输出日志可能只有启动提示。

```powershell
Get-Content -LiteralPath $controllerOut -Tail 30
Get-Content -LiteralPath $controllerErr -Tail 30
```

### 停止新增派发

在网页点「停止新增派发」，或从 `board/` 发送停止请求。此命令也能停止由另一个 CLI 进程启动的 controller，控制端在当前轮次结束后处理停止请求并释放锁。

```powershell
python -X utf8 -c "from deepsink import config; from deepsink.controller import Controller; Controller(config.DEFAULT_DB).stop()"
```

随后用上面的状态查询确认 `running=false`。已经在服务器上启动的训练继续执行。

### 迁库或重启后如何恢复

1. 确认旧数据库对应的 controller 已退出并释放锁。不同数据库路径各有自己的锁，迁库时需分别核对新旧两端。
2. 检查新库里的队列顺序、执行定义、历史移交回执和未决派发令牌。保留已有 `task_id`、`run_id` 与队列，使用同一份数据库启动新 controller。
3. controller 每轮先向原执行机核对已有派发回执，再选择可启动任务。连接失败或启动情况未明时保留原认领，恢复连接后继续核对。
4. 检查至少两轮成功采样，并将接管时间、数据库路径、日志和等待原因写入关联计划。2026-12-12 的本机接管回执保存在 `.local/logs/controller-20261212-201813-936.takeover.json`。

## 登记任务与历史移交

```sh
deepsink controller register <task_id> --file <执行定义.json>
deepsink controller adopt-waiting <task_id> --file <执行定义.json> --worker-sha256 <已核对的旧worker摘要>
deepsink queue add <task_id> --servers old new --auto-gpus --min-free-mib 16384
deepsink controller preview
deepsink controller status
deepsink controller run --interval 30
```

- 执行定义 JSON 示例，摘要需填写实测值，审计命令需核对该 run 的评估协议、缓存指纹及磁盘占用。

```json
{
  "targets": {
    "old": {
      "cwd": "logs/my_run/source",
      "argv": ["{python}", "-u", "experiments/train.py", "-c", "configs.my_experiment", "-g", "{gpu}"],
      "env": {"ABLATION_RUN_TAG": "my_unique_run", "ABLATION_SEED": "43"},
      "checks": {"logs/my_run/source/configs/my_experiment.py": "填写实测的64位SHA256"},
      "output_dir": "checkpoints/STMetaRAFTFusionReliabilityV3_strict_ablation/my_condition/seed_43/my_unique_run",
      "audit_argv": ["{python}", "scripts/audit_my_run.py", "--output", "{output_dir}", "--log", "{run_dir}/train.log"]
    }
  },
  "depends_on": [],
  "same_server_as": "配对基准task_id"
}
```

- `targets` 可以只准备一台，另一台准备好后再登记；同机约束和依赖字段无需要时省略。
- `cwd`、`output_dir`、`checks` 的键都是目标仓库相对路径；代码不经过 shell。占位符支持 `{python}`、`{repo}`、`{gpu}`、`{run_dir}`、`{output_dir}`。
- `output_dir` 必须指向实际配置会写入的独立输出；启动时存在则拒绝。输入摘要应覆盖冻结代码、配置、数据及审计脚本。检索缓存仍由原项目 API 校验或构建。
- 历史等待通过 `adopt-waiting` 显式移交，要求只有一条未训练记录，且没有训练日志、指标或输出。
  - 执行机按已核对的 worker 摘要、命令参数、PID 身份和用户核对原监督器，冻结后再次确认等待阶段且无子进程，才停止监督器并留下原状态、事件和移交回执。已经进入训练的进程会拒绝移交并恢复运行。
  - 本机拿到明确释放回执后登记控制归属；此前不会派发。尚未开始训练的历史等待沿用原 task/run 身份，派发另外保存令牌，冻结清单、训练及审计逻辑不改。
  - 接管后的执行定义须提供一次性入口，由入口使用本机已分配的 GPU，去掉旧资源等待；不能重新调用原来的自主选卡等待循环。暂停续训仍使用专门恢复流程。

## 独立拆分边界

- board 保留与训练框架无关的本地控制库、计划任务、队列、UI、SSH 传输和回执协议。
- BasicTS 适配层负责实验定义提取、冻结执行入口、数据与缓存核对、训练恢复和正式结果审计。
- worker 使用独立标准库脚本和 JSON 参数，不导入 controller、SQLite 或 UI。服务器根目录与解释器由配置提供，不写死在调度算法中。
- 拆分时迁移本机数据库、连接配置和资料链接基址；旧 task_id、run_id 与证据路径保持可追溯。历史数据库和文档中关于“新服维护 board”的方案已经被本文件取代。
