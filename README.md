# DeepSink · 深度托管

> 你负责深度学习，我负责深度托管。

DeepSink 是一个科研实验看板，帮你在本机安排多台服务器上的 GPU 任务、跟踪训练进度，并自动整理运行结果、做可视化对比。

[快速开始](#快速开始) · [日常使用](#日常使用) · [看板帮助](docs/board_help.md) · [命令参考](docs/commands.md)

<img src="docs/assets/deep-learning.jpg" width="320" alt="一个人坐在游泳池底的课桌前看书">

## DeepSink 能做什么

假设你想知道，多尺度输入能否降低预测误差。把这个问题写成一份**计划**，关联单尺度和多尺度两项**任务**。每项任务可以有多次**运行**，各自记录执行机、轮次、指标和审计。其他计划也可以复用同一个基准任务。

数据库保存计划、任务和调度状态，只在本机（运行 DeepSink 的电脑）维护，服务器不保存调度状态。调度器（controller）在本机后台持续运行，按队列顺序选择可执行的任务，分配空闲 GPU 并派发到服务器执行，日志、权重和缓存留在对应服务器。本机离线或调度器停止时，服务器上已启动的训练照常跑完；队列里尚未下发的任务保持等待，等本机恢复并重启 controller 后再派发。

## 快速开始

以下命令都在 DeepSink 仓库根目录执行。从 BasicTS 主仓开始时，先运行 `cd board`。已有前端构建和任务库时，直接运行 `python -m deepsink web`，打开 [本机看板](http://127.0.0.1:8765/)。

### 首次安装

准备 Python 3.9+ 和带 npm 的 Node.js（推荐 22 版）。需要结果对比时选 Python 3.10+，并安装[对比依赖](docs/commands.md#安装对比依赖)。

```sh
python -m pip install -e .
npm --prefix frontend ci
npm --prefix frontend run build
```

### 第一次打开看板

已有 `.local/db.sqlite3` 时，从第 3 步开始。

1. 确认研究工作区。默认使用 DeepSink 的上级目录，计划快照会写入该目录下的 `docs/RESEARCH_BOARD.md`。独立克隆时，可先用 `DEEPSINK_WORKSPACE` 指向自己的研究项目。[目录与配置](docs/commands.md#工作区和本机数据)
2. 在当前目录准备一份 UTF-8 编码的 `plan.md`，写下研究问题和下一步。创建第一份计划时，DeepSink 会自动建立本机任务库。命令里的 `scale` 是计划的名字（`--id`），可以换成自己的名字。

   ```sh
   deepsink plan create --id scale --title "比较单尺度与多尺度输入" --file plan.md
   ```

3. 启动服务，打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)，在「实验计划」查看正文。

   ```sh
   deepsink web
   ```

   改了后端代码或重建前端后，运行 `python scripts/restart_web.py` 换掉旧进程；脚本会核对新接口不再是 404，并打印启动横幅里的代码版本。[重启说明](docs/commands.md#开发与测试)

4. 要查看远端 GPU 或导入已有实验，先配置 SSH，再按示例填写 `.local/servers.json`，重启服务后到「服务器」点「同步实验记录」。首次打开页面时会尝试采样，使用示例地址时可能看到连接错误，本机计划仍可浏览。[服务器配置](docs/commands.md#服务器配置)

### 更新

已装好的看板按下面顺序升到最新代码。

```sh
git pull
python -m pip install -e .
npm --prefix frontend ci
npm --prefix frontend run build
python scripts/restart_web.py --port 8765
```

- **拉代码。** 本机是唯一 controller，先在网页点「停止新增派发」，`git pull` 期间不运行 `deepsink web` 和 `deepsink controller`。服务器上已启动的训练照常跑完，队列里未下发的任务等重启 controller 后再派发。[启动、查看与停止](docs/board_controller.md#启动查看与停止)
  - `git pull` 只更新代码和文档，`.local/` 里的控制库与配置不在 Git 里，不会被覆盖。
- **重装 Python 包。** 用 `python -m pip install -e .` 刷新入口和依赖；装了对比依赖时按需重装。[安装对比依赖](docs/commands.md#安装对比依赖)
- **装前端依赖。** `npm --prefix frontend ci` 按 `package-lock.json` 重建 `node_modules`，原有目录会被清掉。
  - 中途打断会让 `vite`、`esbuild` 缺失，构建报 `'vite' is not recognized`，重跑一次 `npm ci` 补上。
  - 结束时提示 esbuild 的 install-scripts 未批准时，先运行 `npm --prefix frontend install-scripts approve esbuild`，再重跑 `npm ci`。
- **构建前端。** `npm --prefix frontend run build` 生成 `frontend/dist/`，后端直接读这份产物，不构建就看不到新界面。
- **重启后端。** `python scripts/restart_web.py --port 8765` 结束同端口旧进程并用新代码启动，核对通过时打印启动横幅里的短提交号和日志路径。[开发与测试](docs/commands.md#开发与测试)

## 日常使用

### 研究计划

先到「服务器」页点「同步实验记录」，把两服的日志和输出导入本机库；再在「实验计划」编辑计划，勾选要比较的任务。打开计划查看下一步，点关联任务名，在「运行历史」按 `run_id` 查轮次和日志。

在终端里先列出在办计划，再用列表中的计划 ID（名字）查看详情。下面以上面创建的 `scale` 为例。这两步在网页的「实验计划」页也能做：默认列出进行中计划，点计划名查看正文和关联任务。[网页操作](docs/board_help.md#实验计划)

```sh
deepsink plan list --status active
deepsink plan show scale
```

### 查看进度和同步记录

- **现在还在跑吗？** 在「进行中任务」点「刷新」，看 GPU、进程 PID 和现场采样时间。
- **轮次或成绩没更新？** 在「服务器」点「同步实验记录」，按执行机查看最近入库时间和回执。同步会扫描日志和输出，更新本机库里的任务、轮次、指标和审计。[刷新与同步](docs/board_help.md#刷新与同步)

### 排队和预览派发

先查看「进行中任务」里的调度器状态。自动派发已开启时，符合条件的新任务最快下一轮就会启动。

1. 在终端用 `deepsink controller register` 登记目标机的执行入口，这一步只能在命令行完成，网页没有登记入口。[执行定义示例](docs/board_controller.md#登记任务与历史移交)
2. 在「实验任务」选「加入队列」，设置允许的服务器和显存门槛。
3. 在「进行中任务」点「预览可执行任务」，查看候选 GPU 或等待原因。调度器已停止时，确认队列后点「启动自动派发」。[队列与自动调度](docs/board_help.md#队列与自动调度)

### 对比结果和追溯原件

在「实验计划」点「对比覆盖」，选数据集和预测步。点指标数字展开来源，再点 `run_id`，按该次运行的服务器、日志路径和审计路径查原件。[结果查看与核验](docs/board_help.md#实验结果) · [导出对比表](docs/commands.md#实验结果对比与导出)

## 详细文档

- 使用看板
  - [备份与恢复本机数据](docs/backup.md)：本地完整归档、双服上传及恢复前核对。
  - [网页操作与常见问题](docs/board_help.md) · [命令与 Python 接口](docs/commands.md)
  - 网页和终端启动、Windows 隐藏后台运行、状态查询、停止与历史移交见[本机调度器说明](docs/board_controller.md)。
- 开发与迁移
  - [数据模型](DATA_MODEL.md) · [开发与测试](docs/commands.md#开发与测试) · [旧库和旧文档迁移](docs/commands.md#旧库和旧文档迁移)
  - [独立仓库迁移记录](DESIGN.md#从-basicts-独立迁移记录2026-12-12) · [迁移方案与回滚](DESIGN.md#deepsink-独立仓库迁移计划)
- BasicTS 研究工作区（DeepSink 位于 `BasicTS/board/` 时）
  - [研究文档导览](../docs/README.md) · [计划与运行快照](../docs/RESEARCH_BOARD.md) · [严格 V3 消融协议](../docs/strict_v3_ablation_protocol.md)
