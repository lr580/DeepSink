# 双服实验队列与 Python CLI 工作看板

- 更新日期为 2026-12-12，北京时间。
- 当前架构以[本机 controller 与双服 worker](docs/board_controller.md)为准：唯一数据库和控制循环在本机，新旧服务器不维护 board。后续从 BasicTS 独立，历史段落不再作为部署指令。
- 当前默认库按独立 Task 和运行登记，SQLite 保存指标和审计摘要。完整原件保留执行机相对路径。日常命令、迁移和复核入口见 [命令参考](docs/commands.md)。本机自动派发入口见 controller 说明，历史等待仍需显式移交。
- 本机工作树是看板入口；`/data2/tanzixin/BasicTS` 仅为新服 worker 的训练仓库。本文件保留整体设计和接手记录。

- 已实现字段以 models.py 为准，未实现设计见 [ER 建模说明](DATA_MODEL.md)：FileLocation、RunRef、Task。两个资源约束压平，全部执行统一为 runs。当前运行引用留待队列功能阶段设计。来源位置统一由 source_path 和 entry_key 表示。

## 实验源码版本与部署（2026-12-28 观察与建议）

本节记录已核实的运行方式和待讨论的改进方向，尚未实施新的代码包协议、存储结构或数据库字段。当前调度行为仍以 [controller 说明](docs/board_controller.md)和[单次 worker](deepsink/worker.py)为准。

### 已核实的现状

- **根仓库、实验快照与运行实例分别追溯。** 服务器根目录的 Git HEAD 说明该仓库的提交基准；实验使用的源码由执行定义的 `cwd`、配置入口及文件摘要确定；具体启动由运行令牌、命令和回执确定。提交时间、快照准备时间和训练启动时间不能互相替代，目录中的日期也不能单独证明代码内容。
- **正式任务从已准备的快照执行。** BasicTS 的部署脚本在 `logs/<批次>/source/` 准备代码，可从已核验的旧快照派生，再覆盖本批次所需文件。源码和数据等摘要登记到执行定义后，DeepSink 分配服务器与 GPU；worker 启动前复核登记文件，拒绝覆盖既有输出，按指定工作目录执行训练，再调用审计命令。审计覆盖范围由项目入口决定，worker 的成功回执不直接等同于正式结果准入。
- **根仓库日期不能代表快照版本。** BasicTS 忽略 `logs/`，其中的快照更新不会改变根仓库 HEAD，也不会出现在仅检查已跟踪文件的改动列表中。为保持配对实验条件一致，新启动的任务可以继续采用较早冻结的代码；是否应包含后续修复仍需按实验目的核对。
- **现场例子仅代表该次采样。** 北京时间 2026-12-28 06:45–06:47，通过 Windows SSH 只读核对两服：
  - 新服 `tanzixin@172.18.167.150:51198`，根目录 `/data2/tanzixin/BasicTS` 的 HEAD 为 `d66c83d`（12 月 19 日）。CA 双卡测速训练进程 PID `2990246` 的工作目录是 `logs/engineering_ca/ca_speed_1epoch_20261227b/source`，命令使用 `configs.ca_speed_dual`；该批次 `manifest.json` 的创建时间为 12 月 27 日 21:28。其启动脚本为研究工作区的 `scripts/ca_speed_20261227/deploy.py`，采用专项后台启动方式。
  - 旧服 `tanzixin@172.18.167.114:51199`，根目录 `/home/tanzixin/BasicTS` 的 HEAD 为 `520bdfa`（12 月 8 日）。`logs/board_worker/6038898d46f04ca29e4a0967235b34e4/receipt.json` 记录 SD mixture 对照于 12 月 27 日 08:20 启动；同目录 `request.json` 指定 `logs/strict_ablation_SD/paper_matrix_20261221a/source`，登记 1007 项文件摘要。该回执的历史 `running` 状态不能单独证明采样时训练子进程仍活跃。
  - 两服均有 `logs/strict_ablation_SD/backbones_20261226a/` 下的源码和准备记录；文件存在证明执行入口已准备，实际启动情况另查运行回执。这些服务器路径均相对各自根目录，不是本机同名文件的状态声明。

### 现有保障与待解决问题

- **保留独立快照与摘要校验。** 它们适合长时间训练、多随机种子和配对消融，也能记录未提交代码的实际内容。Git 负责开发历史，文件清单与摘要确认执行输入，两者应关联。
- **版本展示和来源记录分散。** 当前需要结合 HEAD、快照目录、执行定义、准备记录和回执解释实际版本，用户容易将根仓库日期误读为训练代码日期。尚缺统一、直观的源码身份展示。
- **从旧快照派生存在漏带修复的风险。** 复制旧 `source/` 再替换部分文件，不会自动包含本机后来修复的模型、runner 或指标代码。应记录父快照、覆盖文件及选取理由；本次未证实已有实验因漏带修复而失效，不据此否定历史结果。
- **摘要校验不等于文件不可修改或环境完全复现。** 当前快照仍是普通可写目录。启动前校验和部分项目的结束校验能发现登记文件的变更，但不能阻止修改，也不能单独覆盖外部依赖、未登记导入和解释器环境。已见解释器与 Torch 等记录，完整环境覆盖程度需按批次核对。
- **部署逻辑和启动记录需要收拢。** 正式任务走 DeepSink，部分工程测速由专项脚本启动；各批次还会复制部署逻辑。两类任务的实验语义可以不同，但来源记录、资源占用、启动与退出回执宜采用共同入口。正式链路的校验和资源准入保障不能直接推广到所有专项脚本。

### 建议的职责与实施顺序

1. **先统一记录和展示。** 为代码包登记来源提交、未提交改动或派生补丁、父快照、文件清单与内容摘要；未知来源明确留空，不把目录日期补成代码版本。每次运行关联代码包身份、生效配置摘要、数据版本或校验信息、解释器与依赖信息、实际命令。看板区分代码准备与训练启动时间，并标明正式训练或工程测速。代码包身份不替代 `task_id`、`run_id` 或派发令牌。
2. **再统一打包、部署与发布。** 复用通用的传输、校验、登记和回执逻辑，项目脚本保留实验特有的配置生成、预检和审计。代码包发布后保持只读，修复生成新包；同一代码包可以被多个 seed 或运行引用，配置与输出分别绑定。只读机制、文件清单覆盖范围和依赖记录形式仍待设计。
3. **按职责分工。** DeepSink 负责通用来源登记、代码包定位、派发及运行追溯；BasicTS 适配层负责模型配置、生效参数核对、数据与缓存校验、恢复及实验审计。调度时执行已登记版本，不自动换成本机最新版；实验准备时明确选取版本及配对依据。
4. **最后考虑目录与复用优化。** 可讨论将源码包与日志分开，例如独立的 `artifacts/source/<内容摘要>/`，但路径尚未定案。迁移时保留历史证据和已有运行路径，不因去重或整理目录破坏追溯；缓存复用仍遵守项目指纹机制。
5. **验收关注可解释与一致性。** 用户能直接从某次运行找到实际源码、配置、环境和来源差异；本机修改不影响已发布代码包；文件与登记摘要不符时拒绝启动；同组任务使用计划指定的版本；历史信息缺失时保持缺项；工程测速与正式结果的记录清楚区分。后续字段及迁移方案确定后，再更新数据模型和操作文档。

## DeepSink 独立仓库迁移计划

迁移已完成，见[迁移记录](#从-basicts-独立迁移记录2026-12-12)。以下保留原迁移步骤。高级调度和实验生命周期扩展仍在 [Future](#future--自动调度与实验生命周期) 中单独规划。

### 迁完后，文件放在哪里

- **DeepSink 代码**放在 `BasicTS/board/`，这里是独立 Git 仓库。BasicTS 在根 `.gitignore` 中忽略 `/board/`。在父目录运行 `git status` 查看 BasicTS，在父目录运行 `git -C board status` 查看 DeepSink。重新搭建工作区时分别克隆两个仓库。
  - `board/deepsink/` 放 Python 包、CLI、controller 和 worker；`board/frontend/` 放 Vue 前端；`board/adapters/basicts/` 放 BasicTS 专用的实验入口、扫描规则和审计适配。看板的通用测试、设计稿、帮助、README 和梗图随代码迁移。
- **研究材料**由 BasicTS 维护，包括训练配置、实验协议、历史证据、项目专用集成测试和 `docs/RESEARCH_BOARD.md` 导出快照。两台执行机继续保存各自的日志、权重、缓存和回执，沿用原执行机编号与证据路径。
- **本机状态**放在 DeepSink 忽略的 `board/.local/` 下，包括 `db.sqlite3`、连接配置、扫描包和导出文件。数据库迁移使用 SQLite 一致性备份；Git 仅用于发布代码、文档和配置示例。旧数据库在 BasicTS 历史提交中的版本仍可追溯。

### 执行顺序

1. **盘点工作树，留存基线。** 记录 BasicTS 的来源提交、已修改和未跟踪的看板文件，特别核对 controller、worker、适配器、前端组件和测试。保存本机配置、资料链接基址及数据库备份。按主键记录八张表的行数和内容摘要，包括队列顺序、移交回执和派发令牌；正式切换时重新取样。
2. **建立子仓。** 取得远程地址后克隆至 `BasicTS/board/`，沿用远程已有分支和提交。以核对过的工作树创建首个迁移提交，注明 BasicTS 来源提交及随迁改动。先核对待提交文件，排除真实连接配置、运行数据、依赖目录和构建产物。旧代码历史留在 BasicTS。
3. **迁代码并接通路径。** 在 `pyproject.toml` 注册 `deepsink` 入口，支持从 BasicTS 根目录运行 `python -m pip install -e ./board`；迁移目标包括 `deepsink web`、`deepsink plan list`、`deepsink queue list`、`python -m deepsink.scan remote` 和 `deepsink controller run`。
   - 显式区分程序目录、BasicTS 工作区和本机数据目录。计划中的相对链接及 `/files/` 以原研究工作区解析；Markdown 快照写回 BasicTS，CSV 和日志写入本机数据目录。
   - 保留 `./scripts/windows_sysu_ssh.sh` 工作区入口，改为读取迁后的本机连接配置，沿用现有 SSH 认证。同步修改扫描包、帮助页、前端构建和测试中的旧路径，核对结果对比依赖 `llm_tfp`。
4. **用副本演练。** 将一致性备份放入隔离的数据目录，使用独立端口和临时导出目标，关闭自动派发。比较新旧版计划原文、任务与运行编号、接续关系、队列和结果；通过只读采样核对两服连接，用临时产物检查 Excel、CSV、LaTeX 和资料链接。运行 Python、前端与 BasicTS 文档入口测试，执行前端构建。
5. **交接唯一写入端。** 停止旧 controller 新增派发，等待当前轮次结束并确认旧锁释放。暂停旧网页和 CLI 写入，等待进行中的同步导入结束，再通过 SQLite backup API 生成最终快照。将快照恢复至新库，核对逐表摘要、外键和完整性。不同数据库路径各有自己的锁，切换期间只运行一套 controller。远端已启动的 worker 可继续执行。
6. **接管并验收。** 先按原服务器和令牌核对正在执行或回执未明的派发，再恢复队列轮询。确认同一任务只认领一次，未明回执仍可追溯到原 worker。对已有的排队任务检查顺序、同机约束、GPU 门槛和等待原因；待其正常启动后核对回执及原任务归属。用全新克隆和示例配置验证独立安装，以本机集成环境验证实际两服访问。
7. **发布与收尾。** 先推送 DeepSink 的迁移提交，核对远程可检出。再更新 BasicTS 的 AGENTS、文档入口和测试命令，移除旧实现，取消跟踪原控制库并清理旧的 Git 忽略例外。迁移记录写明两个仓库的提交号、切换时间、备份位置及验证结果。

### 回滚

- **新库尚无业务写入或派发**：关闭新入口，确认新 controller 已退出，用最终快照和旧代码恢复原入口，核对队列后恢复轮询。
- **新库已有写入或派发**：先停新 controller 和所有本机写入，备份最新库，逐项核对新增或未决令牌及远端回执。以保留这些变更的最新状态恢复服务；若旧版无法读取该状态，继续暂停派发，在新版修复。旧快照仅作核对基线，避免遗漏切换后已启动的实验。

## Vue 看板评审待办（2026-12-11，2026-12-12 增补）

以下问题已在评审或实际使用中复现；已完成的条目保留原验收说明和实现记录，未勾选的仍需修复。

- [ ] **P1 开发代理的写请求返回 403**
  - 复现时，`5173` 页面可以读取任务库，`POST /api/queue` 返回 403。相同的无效参数请求直接访问 `8765` 时返回参数校验错误 400。代理改写了 Host，浏览器 Origin 仍指向开发端口，后端要求两者一致。
  - 影响计划新增、编辑和删除，队列更新及实验记录同步。
  - 修复方向为对齐开发代理与后端的同源校验，覆盖合法本机来源和非法来源的处理。
  - 验收覆盖 `5173` 与 `8765` 的计划保存、队列调整和记录同步，核对合法请求进入业务处理，无效参数返回对应校验错误。[代理配置](frontend/vite.config.js) · [请求校验](deepsink/web/__main__.py)
- [ ] **P2 同目录的新进程可能关联到旧运行**
  - 复现条件为同一清单目录已有 `audit_passed` 的旧 run，新 PID 使用该目录下的新日志。日志未精确匹配时，目录回退逻辑将该任务最近一次运行的 `run_id` 一并回填给新进程。
  - 页面可能将新进程与旧运行的 200 轮进度、指标及审计一起展示。
  - 修复方向为按具体日志或执行证据确定 `run_id`，目录唯一性用于确定任务归属。运行依据缺失时标记待关联。
  - 验收覆盖精确日志匹配、同目录多次运行和多个候选。新日志的运行归属待确认时，页面按本次已确认的证据展示进度与指标，缺项显示待关联。[现场关联](deepsink/web/service.py) · [活跃任务展示](frontend/src/shared.js)
- [ ] **P2 旧训练状态在成功空采样后仍计入活跃数量**
  - 复现条件为数据库最近状态是 `training_started`，更晚的现场采样成功且进程列表为空。当前合并逻辑先加入历史运行，后续仅增加或更新现场进程，旧记录仍留在活跃列表。
  - 工作台和队列的活跃数量可能与服务器页的现场训练进程数量矛盾。
  - 修复方向为结合采样先后和采样结果更新活跃判定，缺少明确结束证据的旧训练显示待核验，并保留原采样时间。
  - 验收覆盖现场进程存在、较新的成功空采样、连接失败，以及缓存准备和等待 GPU 等阶段。工作台与队列使用一致的活跃判定，连接失败时展示上次样本及时间。[活跃任务合并](frontend/src/shared.js) · [工作台计数](frontend/src/App.vue) · [服务器进程展示](frontend/src/Monitor.vue)
- [x] **P3 同步回执的「待核对」条数与库内归属待核对记录数不一致**
  - 问题：进行中任务页同步回执里的「N 条待核对」统计本次扫描中需要人工核对的来源条数，点进去的任务页按库内 `output_ambiguous` 记录计数，两者口径不同，数字通常不相等。
  - 影响：无法从回执定位具体哪些来源还没核对，也无法确认核对后数字是否收敛。
  - 需要做什么：把每次同步需要核对的来源清单落库，记录服务器、来源路径和采样时间；在任务页单列「待核对来源」视图，回执数字与列表同源。
  - 验收覆盖同步产生的待核对来源、人工确认归属后的状态变化，以及回执数字与清单条数一致。[同步回执](frontend/src/Queue.vue) · [归属判定](frontend/src/shared.js)
  - 已实现（2026-12-28）：新表 `review_items` 由 `review_store.py` 维护，随导入事务写入，按服务器、来源路径、来源条目键和原因生成稳定 `review_id`；首次发现时间固定，重扫只更新最近采样时间与证据文件，人工处理过的记录保持已处理。回执数字改取该服待处理条数，任务页「待核对来源」视图读取同一份记录，可标记已处理、恢复待核对并展开来源文件。命令 `deepsink review list/resolve/reopen` 与页面共用。[来源记录](deepsink/review_store.py) · [任务页](frontend/src/Tasks.vue)
- [x] **P3 任务页分页与展开状态未写回地址**
  - 问题：任务页的分页页码和行内展开（查看每条运行）状态只保存在组件内，地址里没有对应参数。
  - 影响：刷新、后退或把地址发给别人后回到第一页并收起明细，无法复现同一视图。
  - 需要做什么：把页码和展开项写进地址参数，切换筛选时按现有逻辑重置，并与其他页面的 `navigate` 写地址方式保持一致。
  - 验收覆盖翻页、展开后刷新、复制地址重开，以及切换筛选后的默认页码。[任务页](frontend/src/Tasks.vue) · [路由](frontend/src/App.vue)
  - 已实现（2026-12-28）：任务页改为结果页那套 `applyQuery`/`paramsOf` 写法，`tasksQuery.js` 统一读回放与写回：筛选（含 `server` 参数）、`page`、`view`、`rstatus` 和展开来源的 `open` 都在地址栏，默认值不写参数；切换筛选回到第一页并收起展开项，行内运行明细仍看任务详情弹窗。任务表的运行明细此前已移入详情弹窗，页面上的展开状态对应「待核对来源」行内的来源文件。[地址状态](frontend/src/tasksQuery.js)

## Future · 自动调度与实验生命周期

远期设想，暂缓实施。独立拆仓只需迁移现有能力。当前行为以 [controller 说明](docs/board_controller.md) 为准。

### 从一份计划生成一批实验

- 从模板或已有任务克隆配置，按数据集、模型条件和 seed 展开实验矩阵。提交前逐项展示配置差异、可复用的基准、冲突的输出目录及预计 GPU 时长。只为确认要跑的组合建任务，共享基准直接关联原任务。
- 由项目适配器逐台预检代码与数据版本、环境、磁盘、显存和缓存指纹。每个组合列出可用执行机及其余机器的阻塞原因。修正后只复查受影响的目标。
- 在计划里用依赖图查看哪些实验可以并行。把“前序成功”“前序结束”“产物核验通过”和“审计通过”分别作为触发条件。同机配对仅约束执行位置，两组独立训练可并行，双方审计通过后才生成正式配对结论。

### 让调度器看见整条队列

- 先按服务器范围、同机约束、依赖、显存和预留卡数筛选，再按队列优先级、等待时长和可选资源分配。比如 A 可用双服，B 仅能用新服，两服各有一张合格卡时，优先安排 A 去旧服、B 去新服。每次派发前仍复核资源并持锁。
- 在网页按服务器设置维护窗口、禁用卡和预留卡数，按计划设置并发上限与 GPU 小时预算。满足硬约束后，优先复用通过项目指纹校验的缓存，或选择显存余量更合适的卡。
- 按模型、数据集、批量大小和 GPU 型号统计峰值显存、缓存准备时间及每轮耗时。队列显示阻塞原因、估计开跑和完成区间、样本数与采样时间。样本不足时只展示已知条件。

### 从派发到结果入库

- 任务详情分别展示调度、执行和结果状态。例如旧监督进程已移交、任务正在等卡时，主状态显示“等待 GPU”，移交记录保留原始阶段。训练结束后可同时显示“执行完成、指标已入库、审计待核验”。
- 本机 controller 按派发令牌核对回执，按运行增量采集指标和审计，复用现有扫描、预览和导入规则。重复采集只更新同一次运行。入库后刷新计划对比、列出缺项，按依赖条件放行后续任务。全量扫描用于补漏。
- 时间线串联预检、排队、认领、执行、评估、审计和入库事件，附执行机、时间和证据路径。可按计划订阅完成、失败或需要人工处理的事件，合并同一异常的重复通知。

### 中断后从哪一步继续

- **启动前资源变化**。收到明确的未启动回执后重新选卡。SSH 断线或本机重启时先向原执行机核对同一令牌，结果不明时保留认领并提示核对，避免重复训练。
- **执行异常**。结合进程、GPU 活动与日志更新时间判断停滞。显存不足、磁盘不足或数值异常时保存现场，列出可操作的修复建议。资源重选、连接重试和采集重试分别设置退避与次数上限。
- **暂停、终止与重跑**。按项目适配器能力提供操作。允许暂停的任务在可恢复的检查点落盘后释放资源，接续另建运行并通过 `resumed_from` 指向原运行。需从头训练的任务经确认后使用独立运行标签和输出目录。
- **审计或采集失败**。复用已有产物，只重试失败环节。BasicTS 适配器核对验证集选优、最终测试次数和接续许可，重新采集或核验时禁止重复执行最终测试。

### 将来如何验收

- 先用一对同机实验走通创建、预检、并行派发、审计和对比。模拟回包丢失、控制端重启与重复采集，核对每次启动只有一份运行记录，且能追溯原件。
- 再用跨服实验矩阵验证资源匹配、预算和长时间等待的任务。比较排队时长、GPU 空闲时长和预计完成时间的误差，再决定启用哪些策略。

## 用 board 维护研究状态和索引（2026-12-10 已实现）

第一版已在现有 SQLite 库上增加 `plans` 和 `plan_tasks` 两张表。打开一份 plan 时，board 同时展示当前正文和关联任务在最近采样中的运行情况。从 task 详情也可以反查它参与了哪些 plan。19 份计划和 88 条任务关联已迁移，原有任务、运行与服务器内容经摘要核对一致。[操作入口](docs/commands.md#研究计划) · [迁移核验](../docs/experiments/evidence/board/plan_migration_20261210/README.md)

### 录入与编辑

- `plans` 保存 `plan_id`、`title`、`status`（进行中或已完成）、`source_path`（从仓库文件录入时的相对路径，可空）、`original_body`（首次录入的 Markdown 原文）和 `body`（可编辑正文）。新建时把同一份输入同时写入原文和正文。之后可以编辑标题、正文和办理状态，随时查看录入原文。
- `started_at` 保存计划实际起始日期或带时区时间，可编辑和清空。历史资料没有准确时刻时只填日期，无法确认时为空。计划中复用的早期 baseline 不决定该计划的起始时间。
- 从文件录入时只读源文件，编辑操作只写 board。原文和来源路径在首次录入时固定。导入的正文以来源文件所在目录解析相对链接，直接在 board 新建的正文以仓库根目录解析。迁移自两份待退役入口的链接应在可编辑正文中改指最终资料位置。
- `plan_tasks(plan_id, task_id)` 用两个外键组合作主键，表达“这份研究计划会用到这个 Task”。它不表示 Task 最初由哪份计划创建，创建来源仍由现有 Task 的 manifest 路径追溯。真实例子是 12 月 1 日的尺度方案启动 `gla_multi_no_smoother_seed_43`，其现有 `task_id` 为 `task-810bf5d1552c514fbe6b04c3e23525ad`。12 月 2 日的 reliability 方案没有重跑它，而是把它当作同机、同 seed 的三尺度配对基准，并在清单的 `paired_multi_audit` 引用其审计。因此同一个 task_id 在两份 plan 中各有一条关联，不会复制任务或运行。清单条目依原始来源匹配到现有 task_id。[尺度方案](../docs/experiments/gla_smoother_scale_new_20261201.md) · [reliability 配对基准](../docs/experiments/gla_candidate_reliability_new_20261202.md) · [审计引用](../docs/experiments/gla_candidate_reliability_new_20261202.json)

### 打开一份 plan 能看到什么

- 正文写研究目的、比较口径、下一步和人的结论。用到额外的专题报告、阶段快照或公共协议时，在对应句子附普通 Markdown 链接。引用资料按需填写，省去 `result`、`evidence`、`reference` 分类字段及资料关联表。
- 关联任务按 `plan_tasks → tasks → runs` 读取。运行的轮次、状态、指标、审计摘要、日志及原件路径沿用现有字段，按所属运行和采样时间展示。暂无审计的运行显示待核验。研究者能在下次导入采样后看到新的运行数据，编辑 plan 只改变研究记录。[运行表](deepsink/task_store.py) · [正式结果准入规则](../docs/strict_v3_ablation_protocol.md)
- 例如“旧服 SD 的 V3/GWNet 三种子主对比”可关联两种方法的 seed 42 基准和 seed 43、44 的四项任务。最初正文写明按相同 seed 配对、收齐审计后报告均值和样本标准差。后续可以补入配对结论和专题报告链接。每个任务各自的 MAE 和审计文件通过任务列表查看。[原始计划及配对口径](../docs/experiments/sd_main_multiseed_old_20261207.md)

### 最终实施顺序

旧文档的读取、内容整理、来源解释、任务匹配及迁移编排放在 `scan/`。当前库的建表、字段校验、CRUD、关联及查询放在 `board/`。下面的步骤已完成，来源缺项在对应 plan 和迁移记录中保留。

1. 明确迁移输入和建表。
   - 记录旧状态页、索引及其关联方案、结果文件的来源提交和内容摘要，在当前数据库副本上实施迁移。
   - 沿用上文的 `plans` 字段和 `plan_tasks` 多对多关联。首次正文作为原文固定，日常修改写到可编辑正文。共享 baseline 使用同一 task_id。
2. 实现 board 的 plan 数据接口。
   - 新增 `board/plan_store.py`，负责两张表的创建和升级、创建计划、编辑标题/正文/状态、查询录入原文、关联或解除关联任务、按 task 反查计划。
   - 复用现有连接和写事务，校验关联 task 存在，批量失败时回滚。重复录入沿用既定 plan_id，重扫后保留人工编辑内容。原始内容通过创建接口录入，编辑接口只接收可编辑字段。
3. 在 scan 整理旧文档。
   - 复用已实现的 `scan/research_docs.py` 读取标题、原文、列表、来源行号和链接。新增 `scan/plan_migration.py`，将旧入口条目和引用的执行方案整理为待录入 plan。
   - 同一研究计划在状态页和索引的重复条目合并，保留原始文字和来源。正文补入已有下一步、结论及普通 Markdown 链接。代码、协议和归档目录的公共导航归到文档导览。
4. 在 scan 匹配现有 Task 并预览。
   - 使用服务器、manifest 路径与条目、日志、输出及审计引用，匹配现有 task_id。例如 reliability 方案的 `paired_multi_audit` 可匹配到尺度方案的同一个三尺度 baseline。
   - 输出 plan 草稿、来源条目到 plan_id 的映射、确定的 task 关联和待核对原因。归属不明确时记录原件及候选，按证据修正映射。仅凭配置、名称或 seed 相同不足以合并。
   - 迁移编排调用 `board/plan_store.py` 完成数据库操作。这样源文档处理可以独立运行，日常 plan 操作也可独立于 scan 运行。
5. 接入日常命令。
   - 在 `board/main.py` 接入 `plan create/list/show/edit/link/unlink`，提供按在办/收尾状态筛选、查看录入原文及按 task_id 反查。
   - `show` 复用现有 Task/Run 查询，列出关联任务的最近采样状态、轮次、指标和审计路径，并显示各自时间。计划状态由研究者编辑。
   - 在 scan 入口接入文档迁移预览及导入，复用同一份核对后的映射。迁移 JSON 和处理结果按本次迁移留档。
6. 通过回归后迁移实际数据。
   - 验证原文固定、正文可编辑、同一 baseline 关联两份计划、重复导入幂等、无效关联回滚、导入后人工正文保留，以及 plan 查询可以独立于 scan 运行。
   - 在副本上核对旧文档中每个在办条目和已有结论均有去向，链接可追溯。有关的疑点逐项查清或在 plan 中保留待核验说明。
   - 核对副本中现有 task/run 的编号、指标和队列控制字段，再使用同一迁移包写入当前库。与本次迁移无关的历史来源疑点继续按现有回执追踪。[既有待核对记录](../docs/experiments/evidence/board/migration_review.json)
7. 切换日常入口。
   - 更新 AGENTS、board README、文档导览、实验协议及活跃文档里的入口。状态查询改为在办 plan 列表，研究索引改为全部 plan 及其关联任务。
   - 按仓库归档约定迁移两份旧入口文件，登记来源提交、归档原因和旧路径映射，移除原位置的两个 Markdown。旧条目间链接在可编辑正文中改到对应 plan 或归档来源，完整原文可从首次录入内容和归档追溯。
   - 替换两份旧文档的篇幅测试，检查 plan 关联、入口和迁移覆盖，更新测试说明。后续工作流程为实验采样导入、按需编辑 plan、查询关联任务，再经 Git 共享。

### 预计代码改动

- 新增两个业务模块。
  - `plan_store.py`，约 180–260 行，负责 plan 的表结构和当前库操作。
  - `scan/plan_migration.py`，约 160–260 行，负责旧文档整理、task 匹配、迁移预览与导入编排。
- 修改四个现有业务文件。
  - `main.py`，约增加 60–100 行，接入 plan 命令、展示和反查。
  - `scan/__main__.py`，约增加 25–45 行，接入文档迁移命令。
  - `models.py`，约增加 20–35 行，定义 Plan 字段及中文说明。
  - `task_store.py`，约增加 10–25 行，接入新表的建库和升级。
- 测试主要新增 `test_plans.py`、`test_plan_migration.py`，并将旧篇幅测试替换为入口与迁移覆盖检查，预计 200–350 行。复用已有文档读取和任务查询。
- 业务代码预计增加约 450–750 行，含测试约 650–1,100 行。实际差异以实现后为准，人工整理的 plan 正文、迁移映射 JSON、数据库二进制变化和文档切换另计。

## scan 与历史导入拆分（2026-12-10）

- 只新增 `deepsink/scan/` 一个子目录，集中保存来源采集、历史提取及导入。当前库的持续 CRUD 放在 `task_store.py`，依赖方向为 `scan/importer.py → task_store.py`。
- 目录内职责
  - `__main__.py` 提供 `deepsink scan` 的 local/remote 入口，`local.py` 扫描本机实验文件，`remote.py` 负责 SSH 收集及远端临时包。
  - `report.py` 定义扫描报告、校验和摘要，`legacy_db.py` 访问旧扫描库，`extract.py` 辨认历史任务与运行，`importer.py` 负责预览、去重、接续绑定、冲突和批量事务。
  - `research_docs.py` 提供可独立调用的 `read_research_index(path)` 和 `read_research_status(path)`，保留标题、列表层级、原文、来源行号与链接。状态条目涉及多项实验时先保留完整上下文，后续入库再按证据关联任务。
- 写入边界
  - 历史导入解释采样缺项、改名、旧采样及运行归属，通过当前库接口在同一事务内写入，只更新来源负责的字段。
  - 当前 CRUD 按明确任务或运行 ID 更新字段。省略字段表示保留，显式 `None` 表示清空可空字段；队列与当前运行引用由日常操作维护。
  - 当前库自身表结构升级归 `task_store.py`；依赖历史报告或附件恢复内容的迁移归 `scan/`。
- 已实现来源迁移、现有命令入口、独立文档提取及当前库写入接口。回归覆盖远端临时包、重复导入、跨服接续、时间语义、事务回滚和依赖隔离。文档入库映射及计划查询已落地。[调用方法](docs/commands.md#python-接口与写入边界) · [文档提取](docs/commands.md#提取研究索引和状态页)

## 目标与数据来源

- 支持多任务进度/结果查询、按配置筛选、实验结果对比与导出、队列增删和调序。
- 一项任务对应一次可辨认的独立实验运行，稳定 task_id 绑定已有来源引用。
  - 来源可以是 manifest 的 job、工程条件、checkpoint/run 目录，或历史日志/结果文档中的可定位记录。
  - `source` 用 server_id、path 与可选 entry_key 定位，entry_key 可取 job 名、工程条件、文档节或记录索引。
  - 同一配置的独立重复运行独立登记。历史合并日志无法区分的运行边界暂记待关联，保留原记录。
  - 同一任务跨服续训继续沿用 task_id，通过runs中各执行记录追溯。
  - 三个 seed 对应三项 job，可以按原 manifest/run 分组查询。
  - 同配置的独立重复运行有独立 job/run 引用。
- 近期正式实验已有 manifest/job 可复用，工程 manifest 和历史实验存在不同记录结构，覆盖评估见下文。
- 实验信息直接读取已有文件。
  - 实验名称、数据集、seed、条件、输出路径和运行预算
    - 优先读 `manifest.json` 的公共字段与 `jobs` 项，字段差异由读取器适配。
  - 完整配置和模型
    - 读 manifest 指定的冻结 config、`runtime_root` 和 checkpoint 目录的 `cfg.txt`。
    - 模型入口取实际配置的 `MODEL.ARCH`，源码取对应冻结 source。
    - 已启动实验的实际配置以该 run 的 `cfg.txt` 及原执行记录核对。
    - 尚未启动的任务在其指定环境中解析原 config，并应用 manifest 指定的 seed/run_tag。
  - 源码、数据与缓存完整性
    - 引用 manifest 已记录的 SHA256、缓存参数和指纹，通过已有项目 API 校验。
  - 运行状态、执行机、GPU、环境和命令
    - 读 `<job>_worker_state.json`、`<job>_events.jsonl` 和现场进程采样。
    - 既有 phase 字符串由读取器归一为展示状态，保留原始值。
  - 训练进度和 ETA
    - 读原训练日志和数字轮次 checkpoint。
    - 分别显示当前训练轮次、已验证轮次和可恢复轮次。
    - ETA 使用最近完整轮次间隔，恢复训练时排除停机间隔。
  - 最终指标和准入状态
    - 读 checkpoint 下的 `test_metrics.json` 和 `<job>.audit.json`。
    - 显示已产生的指标，同时展示审计结果及来源；历史证据缺失时标记待核验。
  - 暂停与续训
    - 引用原暂停回执、checkpoint、best-val 与旧日志，新执行追加事件和独立训练日志。
- 对缺 manifest 的历史实验，通过现有 cfg.txt、日志、checkpoint 目录或结果文档登记引用。
  - 保留证据缺项，查询时展示来源局限。
  - 缺失字段为空，现有来源有冲突时显示双方来源，实际运行配置优先于计划。
  - 有指标、完成证据和可重新调度分别从已有文件判断。缺命令、环境或恢复文件时仍可查询原记录。
  - 仅有文档结果且未关联到运行时，按文档位置登记为待关联历史记录。
- 筛选索引与远端轻量快照均从上述来源生成，记录采样时间，可删除后重建。
  - 远端不可达时，展示最后采样时间及访问错误，避免将访问失败当作任务失败。

## 最小新增数据

- 早期任务控制方案如下，队列实现时再核对。现有实现另存基础筛选字段，运行列表通过 `runs.task_id` 关联。Task 的 min_free_mib 通常为 None。
  - task_id：独立实验编号。
  - source：FileLocation类型的实验定义来源；server_id、path、entry_key定位已有文件条目。
  - runs：Run数组，统一包含原运行和后续接续；Run仅保存run_id与location，location也是FileLocation。
  - queue_order：可空队列顺序。
  - allowed_server_ids：可空允许服务器列表。
  - min_free_mib：可空最低显存覆盖值；默认读取已有来源要求，变更需实测预检依据。
  - 当前运行引用暂不纳入字段；队列实现时结合启动和恢复流程设计。
- 原文件保存实际配置、运行状态、命令、进程、日志、恢复来源、权重与结果。
- 队列实现时再定义新增Run和出队的事务边界，以及启动失联后的幂等恢复方式。
- 数据库位置为.local/db.sqlite3。
- CLI 入口为 `deepsink`。存储模块分为 task_store、scan_store 和 db，均位于 deepsink/。
- 实现顺序为只读查询、登记与队列编辑、结果对比导出、双服调度；模块按需增加，运行记录不放源码目录。

## SQLite 的用途与边界

- 保留 SQLite 用于队列修改与调度认领的原子更新。
  - CLI 正在移动/移除任务时，调度器可能同时认领任务。
  - 一个事务完成队列状态检查、生成认领令牌和出队。
  - 同一任务同时最多一个有效认领，批量编辑全量验证后提交。
- Python 标准库已提供 sqlite3，数据库文件仅保存在本机，网页后端和 CLI 共用；两服不维护或同步控制库。
- 离线查询从 SQLite 读取指标与必要元信息。核对完整配置、权重、审计和历史日志时按路径访问执行机。
- JSON 加文件锁和原子替换同样能实现该控制状态，但需自行实现并发更新与崩溃提交语义。
  - 当前采用 SQLite 减少这部分锁与文件提交代码。
- SQLite 提供集中控制事务，远端启动的幂等性由认领令牌、任务/卡锁及执行回执共同保证。
  - SSH 回包不确定时保留认领，先核对原执行回执。
  - 确认该次未启动或已终止后才能重新安排。

## 队列与双服准入

2026-12-12 已增加本机 controller 的认领、单次派发与回执核对。跨服目标须事先准备并登记执行定义；历史接管和暂停续训不自动执行。[队列使用方法](docs/commands.md#实验队列)

- 按 queue_order 调度当前有合格目标的任务，展示前置任务的等待原因。
- 批量入队、移出和移动在一个事务中完成，所选任务保持内部顺序。
- 移出队列后，实验查询继续显示原运行状态。
  - 未启动任务为待安排，暂停任务继续显示暂停。
- 队列认领记录与服务器执行回执关联，避免两套调度重复启动。
- 旧服所有满足显存要求的空闲卡可接任务。
- 新服启动单卡任务前至少有三张空闲卡，启动后保留两卡。
  - 空闲检查计算进程、显存和任务持有的卡锁。
  - 每次启动前重新采样并在服务器锁内检查，任务锁和卡锁覆盖执行全程。
  - 用户最初指定等新服 GPU1/4 或旧服空闲接续，后续统一队列规则允许任意满足策略的卡。
  - 两卡保留属于启动准入规则，其他用户后来占卡时，已运行实验继续执行。
- 跨服准备
  - 从原 manifest 指定的冻结 source 打包代码，重建目标 datasets/logs/checkpoints 符号链接。
  - 按原哈希检查数据、源码，校验目标模型能严格加载检查点及输出目录。
  - 每服通过冻结项目 API 校验或构建检索缓存。
  - 续训保留旧日志和 best-val，新日志从数字轮次 checkpoint 接续。
- 唯一本机 controller 通过 `scripts/windows_sysu_ssh.sh` 分别访问两服。
  - SQLite、计划、队列、资源策略与派发记录只在本机；服务器之间无控制通信。
  - 服务器仅保存单次 worker 执行包和原始证据，不运行 board 或选择后续任务。
  - 本机离线时，已启动的 worker 继续，新增派发与采样等待本机恢复。
  - 新服为 `tanzixin@172.18.167.150:51198`，仓库 `/data2/tanzixin/BasicTS`，环境 `/data2/tanzixin/miniconda3/envs/basicts/bin/python`。
  - 旧服为 `tanzixin@172.18.167.114:51199`，仓库 `/home/tanzixin/BasicTS`，环境 `/home/tanzixin/miniconda3/envs/moment_work/bin/python`。

## CLI 与导出

- `deepsink list --dataset SD --seed 44`
  - 同类重复参数取并集，类别之间取交集，`--where key=value` 查询实际配置字段。
- `deepsink show TASK1 TASK2`
  - 显示原配置、执行来源、进度、ETA、结果和审计证据。
- `deepsink queue list`
- `deepsink queue add TASK1 TASK2`
- `deepsink queue remove TASK1 TASK2`
- `deepsink queue move TASK1 TASK2 --before TASK3`
- `deepsink export --dataset SD --seed 42 --output PATH --format comparison`
  - `export` 的 `xlsx`、`csv` 格式导出任务明细，`comparison` 格式由 `comparison.py` 读取 SQLite 指标，默认只生成对比 Excel；`--extra csv json` 按需附带兼容 CSV 和来源 JSON，也可只选一种。可用 `--comparison-format latex` 生成 LaTeX 表；默认只取 overall，可用 `--horizon` 指定单步。
  - 缺少完整指标的运行列入跳过原因；保留各运行的状态和审计，导出不重新判断准入，不合并 seed 或服务器。
  - 复用底层结果库的 `Results` 和展示逻辑。安装与 Python 接口见 [命令参考](docs/commands.md#实验结果对比与导出)。
  - `--plan planA planB ...` 按计划关联筛选，Excel 为每个计划单独建 sheet，共享 baseline 在各表复用。CSV/LaTeX 按任务并集导出；指定 `--extra json` 时，原计划编号、sheet 名及分组来源写入 sources.json。
- 结果对比的底层依赖
  - 实际路径为本地 `/mnt/d/_lr580_desktop/research/llm_tfp`，与本地 BasicTS 同级。
  - 格式依据为 `README.md`、`main.py` 和 `utils/baselines/v3.csv`。
  - 列顺序为 `model,dataset,mae,mape,rmse,split,inLen,outLen,tags,horizon,source`。
  - MAPE 原值为比例，导出乘100；overall 对应 horizon 空值，h3/h6/h12 对应3/6/12。
  - 原脚本的 v3 场景按 SD/GBA/GLA/CA 展示 MAE/MAPE/RMSE；看板目前导出所选运行，不自动混入 `main.CASES['v3']` 的参考模型或本地 `v3.csv`。
  - 条件、seed、执行来源和续训标记保留在显示名及来源中，避免同名覆盖。
  - 跨服结果分别呈现，三种子配对统计沿用现有研究协议。

## comparison 名称与条件维护

- 默认展示
  - Model、Condition 定义方案，各数据集横向并排。单元格批注记录贡献该数值的 run_id、seed、服务器和输入输出窗口。
  - Model 和 Condition 直接读取 tasks.model、tasks.condition，缺失条件留空，长文本换行。导出不翻译模型名、条件编号或配置路径。
  - comparison_layout.py 在每个 plan 内按方案与数据集填充指标。单格有多个来源时默认按 seed、run_id 展开。plan 正文可声明额外因素或预先确认的重复种子，见 [导出规则](docs/commands.md#实验结果对比与导出)。
  - CSV 和 Python Results 提供逐运行明细。`--labels full` 可查看包含运行编号的完整标签。
- condition 作为整理后的业务数据
  - 直接编辑现有 Task.condition / tasks.condition。首次导入或缺值时从清单补充，已有非空条件由 board 维护，重导入保留。
  - 短名称保留实际条件组合，例如“单尺度，去 smoother”和“去 smoother，去 reliability”。A0–A6 的编号解释写在 plan，完整配置沿任务和运行原件路径追溯。
  - 2026-12-10 已直接简化 82 条条件、补齐 48 条有依据的缺值。[修改清单与完整性核对](../docs/experiments/evidence/board/condition_cleanup_20261210/README.md)
  - 对比布局直接使用入库字段。首版 comparison_labels.py 及其硬编码名称表已移除。
- 筛选与身份
  - board 的 --model 和 load_results(models=...) 按数据库模型字段筛选；llm_tfp 的 flit(models=...) 按 Result.model 精确匹配。
  - Result.model 含完整运行编号。完整标签视图继续使用 llm_tfp.dataset_view，默认视图由 board 先解析同格重复，再交给 llm_tfp 排版。
- display_name 方案（暂缓，未实现）
  - 如以后恢复，在现有 Task 上增加可空 display_name，Model 列使用 display_name or model。支持中英文、批量修改和清空，扫描保留人工值。
  - 仅作为设计记录，当前未新增数据库字段、编辑命令或模型实体。

## 历史覆盖评估与任务实例

- 评估采样为 2026-12-08 15:15—15:18，北京时间。
  - 新服实际目标为 `tanzixin@172.18.167.150:51198`，仓库 `/data2/tanzixin/BasicTS`。
  - 旧服实际目标为 `tanzixin@172.18.167.114:51199`，仓库 `/home/tanzixin/BasicTS`。
  - 只读遍历两服 `logs/` 的 manifest 与运行记录、`checkpoints/` 的目录和轻量配置/指标，跳过检索缓存和冻结源码副本。
  - 抽查研究索引及旧服根目录的 `recent_trainings.json`、`latest_experiments_20.csv`、`实验结果.md`。
- 物理文件统计
  - 新服发现 18 份 manifest，其中 8 份带 jobs、10 份采用顶层单任务或 conditions/order/phases 等工程结构。jobs 条目共 56 个，含计划和续训记录。
  - 旧服发现 14 份 manifest，jobs 条目共 40 个，含 resume 重复引用。
  - 新服 checkpoint 候选输出目录 52 个，其中 cfg.txt 为 45 个、test_metrics.json 为 42 个，同时有两者 37 个。
  - 旧服 checkpoint 候选输出目录 257 个，其中 cfg.txt 为 248 个、test_metrics.json 为 213 个，同时有两者 204 个。
  - 合计 309 个候选输出目录，293 份 cfg.txt、255 份指标 JSON，同时有两者 241 个。只有配置的 52 个、只有指标的 14 个、两者均缺而有权重的 2 个。
  - 目录按直接包含 cfg.txt、test_metrics.json、.pt 或 .pth 计数。有指标目录数只表示存在结果文件，最终训练完成与评估口径另读日志/审计。
  - 293 份 cfg.txt 中 160 份未出现 seed 字段，是否能从其他记录取回需逐项核对，缺项保持为空。
  - 上述均为物理来源计数。续训 manifest、跨服迁移、失败重试和同目录多份训练日志使其不能直接换算为独立任务数。
- 实际任务实例，以下短名称仅用于说明，尚未登记 task_id
  - 新服 GLA 去 smoother/reliability、seed43
    - source 指向 `logs/strict_ablation_GLA/gla_candidate_reliability_seed43_new_20261202/manifest.json` 中的 `gla_no_smoother_no_reliability_seed_43`。
    - dataset、seed、config、checkpoint 等读原 job 与公共字段。暂停与156轮检查点引用 `pause_resume_20261208.json`。
    - 将来跨服接续追加 runs，继续沿用任务 ID。
  - 旧服 SD graphmeta、seed42
    - source 指向 `logs/strict_ablation_SD/sd_graphmeta_seed42_old_20261206_v2/manifest.json` 中的 `sd_graphmeta_seed_42`。
    - 指标读该 job 指定目录的 `test_metrics.json`，overall MAE 为 18.19802676474761；审计读同 run 的 `sd_graphmeta_seed_42.audit.json`。
  - 旧服历史 ChronoWaveNet / SD
    - source 可直接指向 `checkpoints/ChronoWaveNet/SD_200_12_12/e4a2f13712e513e06a907d9c23eed2d3`。
    - cfg.txt 给出模型、数据集、窗口和预算，test_metrics.json 给出 overall MAE 19.039580168906475。该 cfg 未写 seed，原 manifest/job 缺失，保留缺项。
    - 同目录有多份训练日志，失败与后续启动的关系按日志保留，最终指标对应哪次执行需进一步关联。
  - 新服 SD 五轮缓存常驻工程对照
    - 来源为 `logs/engineering_sd/residency_5epoch_seed42_20261204/manifest.json`，conditions 为 baseline/resident。
    - 两个条件各是一项任务，分别引用 baseline/resident 的原日志、audit、finished 和 checkpoint。比较关系沿用同一 run 目录及 comparison.json。
    - 同卡并发短测 `logs/engineering_sd/gwnet_sd_same_gpu_seed42_20261208_150342/manifest.json` 的 solo、dual_a、dual_b 同样可查询建模。
      - 原 phases 包含先单跑、再同卡并发两项。重跑时需复用原 worker 的成组执行语义，普通独占单任务调度不足以复现该并发条件。
- 覆盖结论
  - 扫描到的 manifest/job、工程条件、checkpoint 目录、日志及文档记录均有可引用的来源，放宽 source 后可以登记查询。
  - 原先把来源固定为 manifest/job 的限定无法覆盖全部历史实验，本次已修订该限定。
  - 全部历史独立实验的唯一对应关系尚未逐条核验，当前无法给出精确任务总数或确认一对一全量导入完成。
  - 数据集、seed、配置、原代码版本、执行环境、GPU、最终测试次数、审计和恢复能力允许缺项。字段未知不自动补默认值。
  - 历史部分指标只有 overall，h3/h6/h12 留空。历史逐轮测试、早停、短测沿用自己的实际口径。
  - resume/migration 有明确记录时合并为同一任务的执行引用；仅配置或 MD5 相同不足以自动合并。
  - 只有结果笔记、合并日志且缺少唯一 run 关联的记录先标待关联。缺模型/配置或环境时可展示已有指标，自动重跑所需输入另行核验。

## 本轮已执行事项与接手证据

- 新服 GPU5 可靠性实验已于 12月8日14:42 暂停，用户授权等待资源后接续。
  - 原 manifest 为 `logs/strict_ablation_GLA/gla_candidate_reliability_seed43_new_20261202/manifest.json`。
  - job 为 `gla_no_smoother_no_reliability_seed_43`。
  - 暂停回执为同目录 `pause_resume_20261208.json`。
  - 当前状态为同目录 `<job>_worker_state.json`，事件为 `<job>_events.jsonl`。
  - 检查点路径、SHA256、best-val、旧日志及原进程信息均引用该回执与 manifest。
  - 最后完整 checkpoint 为156轮，日志进入157轮，接续尚需44轮。
  - 已先停止监督器1502375，再停止训练进程组1498589，核验无非僵尸后代。
  - 用户本轮续训授权覆盖该 run 先前从头训练的约定，需要在接续事件和最终审计记录。
  - 原 checkpoint 缺完整 RNG/数据加载器状态，接续与连续训练可能存在逐位差异。
- 该任务原 manifest 的显存门槛24576MiB高于旧服24GB卡实际可用值。
  - 按实际训练批量预检确定兼容目标的显存约束，保留预检证据。
  - 旧服已有对应 GLA 缓存目录，仍需项目 API 严格校验。
- 新服 GPU0/1 的 SD seed44 已运行，旧服两个等待监督器仍需核验接管。
  - 旧服 manifest 为 `logs/main_comparison_SD/sd_v3_gwnet_seeds43_44_old_20261207/manifest.json`。
  - 新服现有日志为 `logs/main_comparison_SD/v3_44.log` 与 `gwnet_44.log`，实际训练沿用旧 run 标签。
  - 本地 `outputs/sd_newserve_queue_20261208/plan.md` 记为从旧服队列迁移。
  - 接管前核对新服实际配置和输出目录，并确认旧监督器没有训练子进程。
- 暂停任务接续完成时，沿用原严格审计项目，并合并旧/新日志、记录实际恢复次数。
  - 训练1至200轮、200次验证、本 run best-val 加载、一次最终测试、有限指标和完整性检查。
- 本地执行端草稿为 `/home/lr580/botmux-workspace/research_queue/node.py`。
  - 待修正数字轮次排序、卡锁计入空闲数、进程身份核验和失败重试目录等问题。
  - 尚未部署为生产调度入口。

## 实现与验收清单

- [x] 定位独立结果库并读取 v3 格式。
- [x] 核验暂停检查点，保存设计与接手信息。
- [x] 对照已有文件简化模型，限定新增存储为任务引用与队列控制。
- [x] 建立 deepsink/models.py 的 ServerConfig、FileLocation、RunRef、Task 数据类及目录文档。
- [ ] 实现既有 manifest/state/log/metrics/audit 读取器与可重建筛选索引。
- [ ] 实现任务登记、多任务查询、筛选及事务队列。
- [x] 通过 `comparison.py` 接入独立结果库，统一为 `export --format comparison`，支持兼容 CSV、Excel/LaTeX，并用真实 SD seed42 结果核验；自动合并参考模型另行实现。
- [ ] 完善执行端锁、进程身份、检查点排序与重试恢复。
- [ ] 准备暂停任务双服目标，核验源码、数据、缓存和检查点兼容性。
- [ ] 实现并安装定期中继，验证资源规则、认领幂等与失联处理。
- [ ] 核验并接管旧服等待监督器，保存变更证据。
- [ ] 运行队列并发、调序、资源规则与导出的必要回归检查。
- [ ] 按本文 12 月 10 日设计迁移研究状态与索引，核验资料与任务关联后切换入口和测试。
- [ ] 回传命令、部署位置、真实比较表及中继运行依赖。

## 现有任务导入与查询：提取方案（2026-12-08）

只读扫描和 Task 登记已实现。以下保留最初的扫描证据和分阶段计划，当前实现入口见 README。

### 本次验证范围与结果

- 新服目标tanzixin@172.18.167.150:51198，仓库/data2/tanzixin/BasicTS，采样北京时间16:53:01。
- 旧服目标tanzixin@172.18.167.114:51199，仓库/home/tanzixin/BasicTS，采样北京时间16:53:08。
- 经Windows原生SSH中继只读扫描logs中的manifest、worker状态，checkpoints中的配置与指标，排除冻结源码及检索缓存目录。不加载权重、不执行配置模块、不启动训练。
- 新服18份manifest、56个jobs条目、54个候选输出目录、47份cfg、45份指标；旧服14份manifest、40个jobs条目、257个候选输出目录、248份cfg、213份指标。
- 合计311个输出目录，295份配置、258份指标。244个目录同时有配置和指标，51个只有配置，14个只有指标，2个只有权重等记录。物理来源数有重叠，不能作为独立任务数。
- 295份配置中160份没有ENV.SEED/SEED；其他来源是否能补回须逐项关联，不能默认42。
- 旧服8个jobs条目没有name，提供config、seed、cmd、log等。读取器不能限定jobs[].name。
- 两服各发现4组多个manifest条目引用同一checkpoint目标，包括明确resume清单。需把原执行与接续关联，不能重复计成独立实验。相同目标本身只提示关联，合并仍核对resume字段、日志及配置。
- 10份新服manifest没有jobs，包括conditions、order、phases、顶层单次实验以及纯工程探查。目录下有manifest不等于一项完整训练任务。

### 按依赖顺序实现

1. 来源发现。
   - 扫描manifest、配置/指标所在输出目录、运行状态/日志入口，再沿研究索引定位尚未关联的文档结果。
   - 首先产出来源清单及读取失败清单，保证文件没有静默丢失；无法辨认的来源保留待关联条目。
2. 文件提取与关联。
   - 扫描统一用 JSON Pointer 定位清单条目（如 #/jobs/0），无 name 也保留原位置。生成展示名不等于稳定身份；入库前另行确认来源与身份，不能仅用 config+seed 合并。
   - 工程conditions/order/phases展开为条件记录；并发阶段关系保留在来源，查询不等于支持自动重跑这种组任务。
   - 顶层独立实验单独读取；只有前后向检查、微基准的来源按实际类别展示，不能伪装成200轮精度实验。
   - manifest给出计划与关联入口；cfg.txt给出实际展开配置；日志和state给出执行证据；metrics和audit给出结果与核验。
   - checkpoint可能指向父目录，解析下层cfg时先用原日志和清单限定目标；有多个匹配时报告冲突，不选mtime最新的文件凑数。
   - 已被清单关联的配置目录补充同一实验的信息，不再额外登记另一任务。
   - resume以明确恢复来源及配置/seed/日志证据归入同一任务的多个RunRef；仅配置相同、哈希相同或输出目录相同不足以确认是接续。
   - 历史目录可先登记source。多份训练日志无法划定执行边界时保留待关联，不虚构多次运行。
3. RunInfo及查询。
   - RunInfo承载本次采集到的运行编号、展示名、数据集、seed、模型及选定配置、阶段/进度、进程证据、指标与审计、采样时间、字段来源和读取错误。
   - 将缺失值、读取错误、过期采样、矛盾证据区分开。缺少seed或审计不会阻止登记及查询，但影响相应筛选/结论。
   - 完成状态与结果存在性分开。旧manifest中的state=queued只是计划记录；metrics存在也不能证明严格实验已完成。是否正在运行须结合当前进程身份和新鲜执行记录。
   - 当前轮、已验证轮和可恢复轮分开；ETA只在有足够有效轮次耗时且处于训练时估计，排除暂停间隔。
4. 登记与持久存储。
   - 本机.local/db.sqlite3保存Task及其RunRef等控制数据，UUID首次登记后保持稳定。
   - 同一可定位来源重复sync应幂等。维护来源到已登记任务/运行的关联，不使用数据集+seed作唯一键。
   - 导入默认queue_order=None；发现原有运行只读取，不把它自动认领为新调度器管理，也不启动任何任务。
   - 本机.local/logs/research_board/cache/<server>.json保存可重建的轻量查询采样，供本机查询及离线查看；包含采样时间及逐项来源。原配置、日志、权重和指标仍是事实来源，缓存不独立编辑。
   - 缓存只保留查询所需字段和指标摘录；完整配置、日志与权重仍按原位置读取。删除缓存不删除任务身份或原实验。
   - 一个服务器采集失败时保留其上次成功样本并标记访问错误及时间，不能用空结果覆盖全部记录或认定任务失败。
5. CLI与验收。
   - 首先做scan预览，显示发现、匹配、冲突、缺项与待关联清单；核对后再sync登记，之后list/show均能使用同一来源映射。
   - 目标命令为deepsink list --dataset SD --seed 42；show可接多个任务ID；--where查询实际配置标量。
   - 同字段多值取并集，不同字段条件取交集；默认包含缺项记录，指定seed条件只匹配有该seed证据的记录；多任务show逐项报告错误。
   - refresh由本机 controller 通过Windows SSH分别采集两服，轻量结果只写本机数据库，不向新服传送控制状态。
   - 覆盖清单需对本次发现的所有来源给出去向：已登记、已关联、待关联或明确非训练记录。全部来源可追溯不等于已证实所有独立实验边界。
   - 验证重复同步ID稳定，原运行+resume没有重复实验，未知字段不伪造，单服不可达不会抹掉记录，并抽查查询指标与原文件逐项一致。

### 文件职责

- models.py 定义服务器、文件定位、任务和运行数据类；RunInfo 在查询阶段按实际需要增加。
- [scan/](deepsink/scan/) 集中保存来源采集、报告、文档提取和历史导入。local 扫描当前机器，remote 通过 Windows SSH 包装器在远端显式调用 local；main.py scan 复用本机扫描参数和执行函数。
- [task_store.py](deepsink/task_store.py) 提供当前任务库读写；[历史导入器](deepsink/scan/importer.py) 解释扫描归属，[旧扫描库](deepsink/scan/legacy_db.py) 提供兼容查询和迁移输入。数据库连接和事务由 [db.py](deepsink/db.py) 管理。
- query.py负责条件组合、多任务查询及展示，不自行猜测源格式。
- main.py接入scan、sync、list、show与refresh入口。queue、export、runner在查询闭环验收后继续实现。


## 扫描阶段的实现范围

- 已落地的命令、原文件范围、报告结构、错误处理和复现方式均以 [README](README.md) 及对应代码为准。
- 扫描器长期保留。新旧服务器分别采样，不把物理来源总数当成独立任务数。
- 扫描之后由提取器和任务库完成登记。实时进程核验、日志进度/ETA 和训练调度仍待实现。
- 唯一入口在本机；两服仅按需运行临时扫描依赖与独立单次 worker，不部署 board 服务或控制库。

## 旧扫描库与迁移输入

- 扫描器读取清单、配置、指标、状态和审计，每份文本上限为 16 MiB。日志、事件和权重按文件位置建立索引。扫描 JSON 不记录版本号，位置只保存服务器编号及相对路径，查询时计算摘要和备注。已读取文本的 SHA256 保存在对应来源条目中。不提供旧结构兼容。[扫描实现](deepsink/scan/local.py)
- 旧 SQLite 用六张表保存和选择采样，在迁移时可通过 `--from-db` 读取。[旧库定义](deepsink/scan/legacy_db.py) · [当前任务库](deepsink/task_store.py)
  - `servers` 只有 `server_id`、`repo_root` 两列。`reports` 保存报告编号、服务器外键、采样时间和错误数。`latest_reports` 为每个服务器指向当前采用的报告。入库时仅以更新的结束时间及零错误数更新该指针。
  - `records` 保存扫描摘录、字段来源、文件引用和筛选索引。`sources` 保存原文件的位置和属性。`issues` 保存读取错误、缺失引用和关联歧义。
  - 一次 `import` 在一个事务中写入整批报告。扫描时指定 `--include-config` 可以保留可解析的配置字段，入库时剔除 `config_values`，保留常用索引及原配置文件位置。数据库采用 DELETE 日志模式；事务提交并关闭连接后可做本机备份，控制库不在服务器间共享。
- Excel 和 CSV 共用六张导出表的列定义。CSV 使用 UTF-8 BOM。Excel 把超长文本拆到同一行的 `_part_2` 等续列，读取这些 JSON 字段时先按序拼接。纳秒时间戳以文本写入 Excel，以保留精度。[旧库导出](deepsink/scan/legacy_db.py) · [共用格式写入](deepsink/export.py)
- 扫描记录用 `ScanRecord` 表示。当前导出使用 tasks、runs、metrics、plans、plan_tasks 五张表。运行归并规则见[任务提取器](deepsink/scan/extract.py)。

## 从 BasicTS 独立：迁移记录（2026-12-12）

- 位置与边界
  - 新仓在 BasicTS 工作区内：`board/`，BasicTS 根 `.gitignore` 忽略 `/board/`，两仓各自维护提交历史。
  - 程序目录是 `board/`，包含 `deepsink/`（包）、`frontend/`、`adapters/basicts/`、`tests/`、`docs/`；研究工作区由 `DEEPSINK_WORKSPACE` 指定，默认 `board/` 的上级目录。
  - 本机数据目录由 `DEEPSINK_LOCAL_DIR` 指定，默认 `board/.local/`：控制库 `db.sqlite3`、导出 `exports/`、采样材料 `logs/research_board/scans/`、连接配置 `servers.json` 均由本机维护。
- 代码
  - 包名由 `scripts.board` 改为 `deepsink`，命令入口为 `deepsink`（`python -m deepsink`）；原 `python -m scripts.board.main` 不再维护。
  - Web 入口 `deepsink web --port 8765`：`/api/*` 提供接口，`/files/*` 读研究工作区（计划正文里的结果、证据、协议），`/docs/*` 读本仓库 `docs/`。
  - 服务器连接配置迁到 `board/.local/servers.json`，`servers.example.json` 只保留字段结构；`scripts/windows_sysu_ssh.sh` 随代码迁入本仓，BasicTS 的同名脚本改为转发。
  - BasicTS 专属的迁移证据检查（计划原文、来源摘要、共享 baseline）从 `tests/docs_test` 迁到 `tests/test_basicts_entry_points.py`，缺本机控制库时跳过。
- 数据
  - 控制库用 SQLite backup 从 `scripts/board/db.sqlite3` 复制到 `board/.local/db.sqlite3`：`integrity_check` 为 ok，tasks 319、runs 296、metrics 668、plans 26、plan_tasks 169，与源库一致。
  - `exports/` 随库迁到 `board/.local/exports/`；`docs/RESEARCH_BOARD.md` 快照由新库重新导出，页头标注 `board/.local/db.sqlite3`。
  - 旧目录 `scripts/board/` 已移出 BasicTS 索引并在本机保留副本，仅作回查；不作为任何命令的入口。
- 提交
  - DeepSink：`a3017b6` 迁入控制库与调度；`7cb4193` 迁移通用测试；`059f949` 迁入前端与看板文档并改命令路径；`913e46e` 迁入 BasicTS 证据检查；`f44d996` 本记录；`7a7e2f4` 快照说明断言对齐；`29c3860` 开发代理转发 `/docs`。
  - BasicTS：`36db715` 更新入口、协议链接、SSH 包装器与 .gitignore；`daa04b0` 把旧实现与旧测试移出索引。
- 核验
  - `python -m unittest discover -s tests -t .`：220 项通过，8 项跳过。
  - BasicTS `python -m unittest tests.docs_test.test_board_entry_points`：通过。
  - 前端 `npm ci`、`npm test`、`npm run build`：通过。
  - 同一控制库下新旧代码的 `/api/board` 与 `/api/comparison` 返回逐字节一致；两服现场采样、计划页与结果页在 5173 开发代理下冒烟通过。
