# 本机 controller 与双服 worker

2026-12-12 确认：本机是唯一 controller，新旧服务器都是 worker。board 后续将从 BasicTS 独立；本次先固定职责和执行协议，暂不移动项目或数据库。

## 唯一控制端

- 本机保存唯一的 board 数据库，负责计划、任务、队列、资源策略、依赖判断、认领、派发、回执核对和结果导入。
  - 两台服务器不维护 board，不编辑计划或队列，不保存控制数据库副本，不通过 Git 同步控制状态。
  - 同一数据库只允许运行一个本机 controller，由操作系统文件锁保证；网页和 CLI 操作同一个本机数据库。
  - controller 关闭或本机离线后，已启动的单次执行继续完成，新增派发等待本机恢复。
- 两台服务器只接受本机指定的单次执行包。
  - 包内含任务编号、幂等令牌、指定 GPU、显存门槛、预留卡数、参数数组、工作目录、环境变量、输入摘要、输出目录和审计命令。
  - worker 复核资源、持任务锁和卡锁、执行命令与审计，保存日志、事件及回执。它不选择下一项任务，不读取另一台服务器，不运行 board 服务或全局队列。
  - 执行包位于目标仓库 `logs/board_worker/<token>/`，仅含标准库 worker、GPU 探针、请求和执行证据；不要求部署服务器上的 board 包。
- 访问仍通过本机 `scripts/windows_sysu_ssh.sh`，沿用已有 Windows OpenSSH 认证。

## 等待与派发

- 等待时保存允许范围，启动时才选具体服务器和 GPU。
  - `allowed_server_ids=null` 使用全局服务器；`研"new","old"]` 显式允许双服；`研"old"]` 或 `研"new"]` 限定同服；空数组暂不允许执行。
  - `gpu_ids=null` 选择任意合格 GPU；指定编号时只在允许编号中选。
  - 新服启动后保留两张空闲卡，旧服保留零张。空闲同时要求无计算进程、无现有卡锁、满足显存门槛。启动前在执行机准入锁内重新检查。
  - 每轮按队列顺序找第一项具备执行入口、依赖就绪且资源合格的任务；队首阻塞时可检查后续任务。一次派发一项，下轮重新采样。
- 任务必须显式登记每台目标机已准备好的执行入口。
  - controller 不从历史 shell 命令猜测启动方式，不自动复制或改名检索缓存。源码、配置、数据和审计入口须先准备并登记 SHA256。
  - 跨服执行只选择已登记的目标；没有准备好的目标会显示等待原因。
  - `depends_on` 是必须成功完成的业务前置任务。仅为复用同一张卡设置的历史串行关系在显式移交时去掉，不能自动猜测。
  - `same_server_as` 引用配对基准任务，限制到基准实际执行机；正式主对比和消融继续遵守研研究协议](strict_v3_ablation_protocol.md)。当前 GBA 三种子组仍属于旧服同机比较。
- 本机事务先认领并保留令牌，确认执行后才移出队列。
  - 同一任务最多一个有效认领。已认领任务不可再修改队列资源条件。
  - 同令牌重试只返回同一执行回执。SSH 回包丢失、worker 消失或已提交但无法确认启动时保留认领，标记待核对，禁止超时自动改派到另一台服务器。
  - 只有 worker 明确报告启动前资源拒绝，才允许下一轮重新选择。训练或审计失败保留输出，不自动重跑。
  - worker 的 `completed` 表示执行与审计命令退出成功；准确率结果准入仍依据扫描导入的原始指标与审计，不由回执伪造 `audit_passed`。

## 本机使用

```sh
deepsink controller register <task_id> --file <执行定义.json>
deepsink controller adopt-waiting <task_id> --file <执行定义.json> --worker-sha256 <已核对的旧worker摘要>
deepsink queue add <task_id> --servers old new --auto-gpus --min-free-mib 16384
deepsink controller preview
deepsink controller status
deepsink controller run --interval 30
```

- 也可在“进行中任务”启动或停止本机自动派发，预览每项的等待原因。打开网页不会自动启动派发；关闭浏览器不停止已经启动的本机后端线程。
- CLI 和页面共用本机 controller 状态与停止请求，同一数据库的第二个 controller 会拒绝启动。退出后端会停止新增派发，远端已经启动的执行继续。
- 执行定义 JSON 示例，摘要需填写实测值，审计命令需核对该 run 的评估协议、缓存指纹及磁盘占用。

```json
{
  "targets": {
    "old": {
      "cwd": "logs/my_run/source",
      "argv": 研"{python}", "-u", "experiments/train.py", "-c", "configs.my_experiment", "-g", "{gpu}"],
      "env": {"ABLATION_RUN_TAG": "my_unique_run", "ABLATION_SEED": "43"},
      "checks": {"logs/my_run/source/configs/my_experiment.py": "填写实测的64位SHA256"},
      "output_dir": "checkpoints/STMetaRAFTFusionReliabilityV3_strict_ablation/my_condition/seed_43/my_unique_run",
      "audit_argv": 研"{python}", "scripts/audit_my_run.py", "--output", "{output_dir}", "--log", "{run_dir}/train.log"]
    }
  },
  "depends_on": 研],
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
