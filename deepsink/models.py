"""实验看板的数据结构：定义字段、默认值及字段之间的关系。

ServerConfig 描述服务器；FileLocation 定位原文件或文件内条目；Task 与
RunRef 保存登记到任务库的任务、执行摘要及执行机上的原件位置。
扫描数据类及其备注、摘要计算定义在 scan/report.py。

本模块只定义数据结构，不读取原文件、不连接服务器，也不启动实验。
各字段的具体语义写在紧跟字段声明的三引号说明中。
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


@dataclass(frozen=True)
class Plan:
    """可编辑的研究计划及首次录入原文，任务通过关联表引用。"""

    plan_id: str
    """ 计划的稳定编号；迁移重试沿用同一个编号。 """
    title: str
    """ 计划的展示标题，可在录入后修改。 """
    original_body: str
    """ 首次录入的完整原文，创建后固定。 """
    body: str
    """ 当前 Markdown 正文，可补充下一步和结论；文件链接相对于来源目录，无来源时相对于仓库根目录。 """
    status: str = 'active'
    """ active 表示进行中，closed 表示已完成；由研究者维护。 """
    source_path: Optional[str] = None
    """ 首次录入的仓库相对来源路径，创建后固定；直接新建时可为空。 """
    started_at: Optional[str] = None
    """ 计划实际启动的 ISO 日期或带时区时间，可编辑；只有日期时按北京时间记录，None 表示尚未开始或缺少依据。 """
    include_in_comparison: bool = True
    """ 是否纳入准确率对比导出；默认 True，性能优化等不比较预测精度的计划可设为 False。 """


@dataclass(frozen=True)
class ResultView:
    """一条已保存的成果视图：结果页取数状态、展示设置与论文图表归属。"""

    view_id: str
    """ 全局唯一的视图编号；用于地址栏 view_id 参数和接口定位，仅含字母、数字、点、下划线和连字符。 """

    title: str
    """ 视图的展示标题，可在保存后修改。 """

    draft_ref: str = ''
    """ 对应 draft.md 的图表编号或章节定位，如「5.3 节图 3」；空串表示尚未对应图表，非空时全库唯一。 """

    source_kind: str = 'board'
    """ board 表示结果页可按 query 回放取数；script 表示只登记脚本和证据路径，不保证看板能出数。 """

    query: dict = field(default_factory=dict)
    """ 结果页地址栏参数白名单快照，回放时直接还原当前查看方式；空字典表示尚未记录取数状态。 """

    presentation: dict = field(default_factory=dict)
    """ 不随地址栏保存的展示设置，如画图指标与图型；空字典表示沿用页面默认。 """

    provenance: dict = field(default_factory=dict)
    """ 脚本、证据、预览与快照的仓库相对路径，以及保存时的运行引用摘要；空字典表示尚未登记出处。 """

    note: str = ''
    """ 研究者备注，用于说明口径限制或复现注意事项；空串表示没有备注。 """


class BoardStatus(str, Enum):
    """看板状态全集。执行阶段直接采用原件中的字符串，不接受状态别名或中文名称作为输入。

    常见流程为 queued → cache_preparing → cache_ready → waiting_for_gpu → training_started → completed；存在 queued_after 和 preflight_revised 这类队列或预检状态；缓存可复用、无需等卡时可以跳过中间阶段。训练可转为 paused 或 failed，依赖失败可转为 blocked_cache 或 blocked_stage；暂停后的接续另建 RunRef 并通过 resumed_from 关联，旧运行保留 paused。

    这是采样所见的状态，不代表实时进程核验。扫描可直接发现任一阶段，允许跳步；新报告缺项时沿用已有状态。未知原阶段记为 unknown，并在 source_phase 保留原文。defined 仅用于无运行的任务；observed、metrics_available、audit_passed 为看板依据证据生成的结论。正式派发自动审核通过后由完成回执直接登记 audit_passed；历史 completed 本身不证明审核通过。明确失败优先于旧的通过报告；只有对应本次失败、时间及指标核对一致的只读补审计可覆盖该结论，原 source_phase 保留。输出归属冲突时 output_ambiguous 优先并撤下指标。这些是执行与证据变化的说明，不对历史采样强加逐步转换校验。
    """

    DEFINED = 'defined'
    """ 任务只有定义，尚无可辨认的运行；不能作为 RunRef.status。 """
    UNKNOWN = 'unknown'
    """ 执行文件含尚未接入的阶段；原文保留在 source_phase。 """
    OBSERVED = 'observed'
    """ 已有日志、输出或接续依据，但没有明确执行阶段。 """
    QUEUED = 'queued'
    """ 执行文件记录排队；不等同于看板 queue_order 已入队。 """
    QUEUED_AFTER = 'queued_after'
    """ 执行文件记录等待前序任务结束后接续；不证明本运行已经启动。 """
    PREPARING = 'cache_preparing'
    """ 执行文件记录正在准备检索缓存。 """
    CACHE_READY = 'cache_ready'
    """ 执行文件记录缓存就绪，不能推断训练已开始。 """
    WAITING_GPU = 'waiting_for_gpu'
    """ 执行文件记录正在等候 GPU 资源。 """
    TRAINING = 'training_started'
    """ 执行文件记录训练已开始；未核验采样时进程是否仍存活。 """
    PAUSED = 'paused'
    """ 执行文件记录暂停；接续须创建关联原运行的新运行。 """
    COMPLETED = 'completed'
    """ 执行文件记录完成；不保证已有指标或通过审计。 """
    FAILED = 'failed'
    """ 执行文件记录失败；保留既有执行证据。 """
    PREFLIGHT_REVISED = 'preflight_revised'
    """ 执行文件记录这次启动没有进入训练；原因由任务备注保存。 """
    BLOCKED_CACHE = 'blocked_cache'
    """ 执行因依赖的缓存准备失败而阻塞。 """
    BLOCKED_STAGE = 'blocked_stage'
    """ 执行因前序实验阶段失败而阻塞。 """
    METRICS_AVAILABLE = 'metrics_available'
    """ 已有唯一归属的指标原件，但没有更明确阶段或通过的原审计。 """
    AUDIT_PASSED = 'audit_passed'
    """ 已有唯一归属的指标原件且对应原审计明确 passed=True；正式结果准入仍按研究协议。 """
    OUTPUT_AMBIGUOUS = 'output_ambiguous'
    """ 输出被多个候选运行占用；暂不展示该输出的指标。 """

    @classmethod
    def from_source_phase(cls, phase: Optional[str]) -> Optional['BoardStatus']:
        """读取执行原件；只接受精确的枚举值，未知值交由调用方保留原文。"""
        if phase is None:
            return None
        try:
            status = cls(phase)
        except (TypeError, ValueError):
            return cls.UNKNOWN
        if status in (cls.DEFINED, cls.OBSERVED, cls.METRICS_AVAILABLE, cls.AUDIT_PASSED, cls.OUTPUT_AMBIGUOUS):
            return cls.UNKNOWN
        return status

    @classmethod
    def from_evidence(cls, phase: Optional[str], *, has_metrics: bool, audit_passed: bool) -> 'BoardStatus':
        """归属冲突与覆盖原失败的补审计由提取层核对；默认明确失败优先。"""
        if phase == cls.FAILED:
            return cls.FAILED
        if has_metrics and audit_passed:
            return cls.AUDIT_PASSED
        if phase:
            return cls.from_source_phase(phase)
        return cls.METRICS_AVAILABLE if has_metrics else cls.OBSERVED


STATUS_LABELS = {
    'active': '进行中',
    'closed': '已完成',
    'defined': '已定义',
    'unknown': '状态未知',
    'observed': '有执行记录',
    'queued': '已排队',
    'queued_after': '等待前序任务',
    'cache_preparing': '准备缓存',
    'cache_ready': '缓存就绪',
    'waiting_for_gpu': '等待 GPU',
    'training_started': '训练中',
    'paused': '已暂停',
    'completed': '已完成',
    'failed': '失败',
    'preflight_revised': '未训练',
    'blocked_cache': '缓存依赖失败',
    'blocked_stage': '前序阶段失败',
    'metrics_available': '已有结果',
    'audit_passed': '已完成',
    'output_ambiguous': '归属待核对',
}
""" 运行、任务与计划状态的中文标签，作为界面的唯一来源；未知状态由展示层回落原值。 """


def status_label(value: Optional[str]) -> str:
    """按标签表取中文名，表外取值原样返回，空值显示为未知。"""
    if value is None:
        return '未知'
    return STATUS_LABELS.get(value, value)


@dataclass(frozen=True)
class ServerConfig:
    """服务器连接信息与全局空闲卡保留规则。"""

    server_id: str
    """ 全局唯一的服务器代号，如 new、old，供文件定位和任务约束引用。 """

    ssh_target: str
    """ 登录目标，格式为 用户@主机:端口；具体连接由远程执行层负责。 """

    repo_root: str
    """ 该服务器默认的仓库绝对路径；已有文件的位置以 FileLocation 为准。 """

    python_bin: str
    """ 执行机用于扫描的 Python 解释器绝对路径；不依赖远端默认 python 或 Conda 激活状态。 """

    reserved_idle_gpus: int = 0
    """ 单卡任务启动后应保留的空闲 GPU 张数；默认 0，资源预览按新服 2、旧服 0 的配置计算。 """



@dataclass(frozen=True)
class FileLocation:
    """文件、目录或文件内条目的位置，不保存其内容。"""

    server_id: str
    """ 文件所在服务器，必须对应某个 ServerConfig.server_id。 """

    path: str
    """ 相对于 server_id 对应仓库根目录的文件或目录路径。 """

    entry_key: Optional[str] = None
    """ 文件内条目：扫描使用 #/jobs/0 等 JSON Pointer，也兼容清单中的唯一名称；None 表示整个文件或目录。 """



@dataclass(frozen=True)
class RunRef:
    """一次运行的标识与记录位置；执行信息由读取器解析。"""

    run_id: str
    """ 全局唯一的运行编号；同次启动重试沿用，另一次接续使用新编号。 """

    location: FileLocation
    """ 必须能唯一定位这次执行；混合多次运行的目录或日志需要进一步消歧。 """
    run_tag: Optional[str] = None
    """ 执行清单中的运行标签，缺失时为空。 """
    output_dir: Optional[str] = None
    """ 执行机上的输出目录，相对于该机仓库。 """
    log_path: Optional[str] = None
    """ 执行机上的原始训练或续训日志路径。 """
    resumed_from: Optional[str] = None
    """ 有明确接续依据时引用前一次运行编号。 """
    status: BoardStatus = BoardStatus.OBSERVED
    """ 最近采样所见的枚举状态，默认 observed；未经现场核验，不允许 defined。 """
    updated_at: Optional[str] = None
    """ 看板最近记录到这次运行发生变化的时间（UTC）；尚未登记时为空。 """
    epoch: Optional[int] = None
    """ 运行状态文件记载的训练轮次；缺少可靠数值时为空。 """
    started_at: Optional[str] = None
    """ 运行状态文件记载的开始时间；带时区时换算成 UTC ISO 字符串，原值缺时区标记则原样保留，缺失或无法解析时为空。 """
    finished_at: Optional[str] = None
    """ 运行日志登记的真实收尾时刻：优先取原审计的完成时间，其次取已停下阶段的状态文件更新时间；缺失时为空，展示层再退回看板记录时间。 """
    config_path: Optional[str] = None
    """ 执行机仓库中的实际配置相对路径，未知时为空。 """
    result_path: Optional[str] = None
    """ 执行机仓库中本次执行的指标原件相对路径。 """
    audit_path: Optional[str] = None
    """ 执行机仓库中的审计原件相对路径。 """
    metrics: Optional[dict] = None
    """ 按原指标范围保存的数值，包括 overall 和各预测步；None 表示尚无可归属的结果。 """
    audit_meta: Optional[dict] = None
    """ 预留：原审计中可用的结论、评估计数、环境及完成时间等标量；核验机制停用，只随运行记录保存，不参与判定或展示。 """
    epoch_budget: Optional[int] = None
    """ 实际配置或任务清单声明的训练总轮次，未知时为空。 """
    input_len: Optional[int] = None
    """ 实际配置中的历史输入步数，未取得时为空。 """
    output_len: Optional[int] = None
    """ 实际配置中的预测步数，未取得时为空。 """
    config_sha256: Optional[str] = None
    """ 实际配置的内容摘要，便于识别原路径上的配置变更。 """
    definition_digest: Optional[str] = None
    """ 清单公共定义与本次执行条目的摘要，忽略任务改名。 """
    source_phase: Optional[str] = None
    """ 执行原件中的 phase 或 state 原文；None 表示没有明确阶段，未知值也原样保留。 """

    def __post_init__(self):
        """内部构造只接受枚举或精确英文值，拼写错误与中文展示名直接报错。"""
        status = BoardStatus(self.status)
        if status == BoardStatus.DEFINED:
            raise ValueError('defined 仅用于没有运行的任务')
        object.__setattr__(self, 'status', status)



@dataclass
class Task:
    """独立实验及其运行记录、队列位置和可选资源限制。"""

    task_id: str
    """ 独立实验的稳定编号；暂停、跨服接续时不变，独立重跑另建任务。 """

    source: FileLocation
    """ 实验定义的原始位置；配置、seed 等从这里读取，不随当前执行位置改变。 """

    runs: list[RunRef] = field(default_factory=list)
    """ 按登记顺序保存原运行和后续接续；每个任务独立持有列表，未运行时可为空。 """

    queue_order: Optional[int] = None
    """ 数值越小越靠前；None 表示未排队，不表示已完成；有当前运行时应为空。 """

    allowed_server_ids: Optional[list[str]] = None
    """ 允许的服务器代号；None 按全局配置，空列表表示没有允许目标。 """

    min_free_mib: Optional[int] = None
    """ 单位 MiB，通常不设置；None 表示无任务级覆盖，调度时读取已有要求。 """

    gpu_ids: Optional[list[int]] = None
    """ 指定使用的 GPU 编号，非空且不重复；None 表示由调度按空闲情况选择。 """

    name: str = ''
    """ 清单中的任务名；仅有输出时使用目录展示名。 """
    dataset: Optional[str] = None
    """ 数据集名称，历史资料缺失时为空。 """
    model: Optional[str] = None
    """ 用于筛选的模型名称。 """
    seed: Optional[int] = None
    """ 独立重复实验的随机种子，未知时为空。 """
    condition: Optional[str] = None
    """ board 维护的简短实验条件，可直接整理；首次导入或缺值时从清单补充，已有值不被重扫覆盖，None 表示未记录。 """
    note: Optional[str] = None
    """ board 维护的任务备注，用于人工核验结论或说明；None 表示未登记，写入后展示在任务详情，计划正文可以引用。 """
    config_path: Optional[str] = None
    """ 任务定义所在服务器上的计划配置相对路径，实际配置见对应运行。 """
    definition_digest: Optional[str] = None
    """ 清单公共定义与本条目的内容摘要，用于辨认改名及定义变化。 """
    config_sha256: Optional[str] = None
    """ 计划配置入口的内容摘要，未取得时为空。 """
    updated_at: Optional[str] = None
    """ 任务本身或所属运行最近一次发生可核验变化的时间（UTC）；尚未登记时为空。 """
