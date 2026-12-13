"""执行机上的只读进程采样，与 queue_probe 一起通过标准输入运行。"""

import os
import json
import re
import subprocess
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def proc_start(pid):
    """ 按 /proc/<pid>/stat 第 22 字段与 /proc/stat 的 btime 换算进程启动时间（UTC）；取不到返回空串。 """
    try:
        tail = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
        ticks = int(tail[19])
        btime = next(int(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
        return datetime.fromtimestamp(btime + ticks / os.sysconf('SC_CLK_TCK'), timezone.utc).isoformat()
    except (OSError, ValueError, IndexError, StopIteration):
        return ''


def proc_meta(pid):
    """ 读取进程名与属主；进程名优先取 cmdline 首项（setproctitle 后为完整标题），取不到回落 comm。 """
    comm = ''
    try:
        comm = (Path('/proc') / str(pid) / 'comm').read_text().strip()
    except OSError:
        pass
    name = ''
    try:
        argv = (Path('/proc') / str(pid) / 'cmdline').read_bytes().decode(errors='replace').split('\0')
        name = argv[0].strip()
    except (OSError, IndexError):
        name = ''
    user = ''
    try:
        import pwd
        for line in (Path('/proc') / str(pid) / 'status').read_text().splitlines():
            if line.startswith('Uid:'):
                user = pwd.getpwuid(int(line.split()[1])).pw_name
                break
    except (OSError, ImportError, KeyError, IndexError, ValueError):
        user = ''
    return dict(comm=comm, proc=name or comm, user=user, started_at=proc_start(pid))


def memory_snapshot():
    """ 按 /proc/meminfo 换算整机内存（MiB）；关键字段取不到时返回 None。 """
    values = {}
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            key, _, value = line.partition(':')
            values[key] = int(value.split()[0])
    except (OSError, ValueError, IndexError):
        return None
    total = values.get('MemTotal')
    available = values.get('MemAvailable')
    if not total or available is None:
        return None
    return dict(total_mib=total // 1024, available_mib=available // 1024, used_mib=(total - available) // 1024)


def disk_snapshot(root):
    """ 用 df -P -B1 读取仓库所在磁盘的总量与可用量（字节）；失败返回 None。 """
    try:
        output = subprocess.check_output(['df', '-P', '-B1', str(root)], universal_newlines=True, timeout=8).splitlines()
        fields = output[-1].split()
        return dict(total_bytes=int(fields[1]), free_bytes=int(fields[3]))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def epoch_span(samples):
    """按日志里各轮开始时间算最近 3 轮的平均单轮耗时；不足 3 轮时用已有间隔，没有有效间隔返回 None。"""
    try:
        times = [datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S,%f') for stamp in samples]
    except (TypeError, ValueError):
        return None
    gaps = [(later - earlier).total_seconds() for earlier, later in zip(times, times[1:])]
    gaps = [gap for gap in gaps if gap > 0][-3:]
    return round(sum(gaps) / len(gaps), 3) if gaps else None


def log_progress(root, log, entry):
    """从当前进程输出和阶段证据识别建库，并有界读取轮次或建库批次。"""
    phase = 'cache_preparing' if Path(entry).name == 'prepare_rag_cache.py' else 'training_started'
    path = root / log
    if not log:
        return dict(phase=phase)
    for state in path.parent.glob('*_worker_state.json'):
        try:
            value = json.loads(state.read_text())
            if value.get('phase') == 'cache_preparing' and value.get('cache_log') in (log, str(path)):
                phase = 'cache_preparing'
                break
        except (OSError, ValueError, AttributeError):
            continue
    try:
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - (65536 if phase == 'cache_preparing' else 2 * 1024 ** 2)))
            text = stream.read().decode(errors='replace')
        if phase == 'cache_preparing':
            batches = re.findall(r'RAG cache\[(train|valid|test)\]:[^\r\n]*?(\d+)\s*/\s*(\d+)\s*\[([0-9:]+)(?:<([^,\]]+))?', text)
            if batches:
                mode, completed, total, elapsed, remaining = batches[-1]
                completed, total = int(completed), int(total)
                if 0 <= completed <= total and total > 0:
                    return dict(phase=phase, cache_progress=dict(mode=mode, completed=completed, total=total, percent=round(100 * completed / total, 1), elapsed=elapsed, remaining=remaining))
            return dict(phase=phase)
        epochs = re.findall(r'Epoch\s+(\d+)\s*/\s*(\d+)', text)
        if epochs:
            epoch, budget = map(int, epochs[-1])
            # 轮次行带日志时间戳时才能算单轮耗时；取最近 4 行得到最多 3 个间隔。
            stamps = re.findall(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})[^\r\n]*?Epoch\s+\d+\s*/\s*\d+', text)
            # 每轮训练结束时打印 Result <train>；最近一条的时间即上一轮训练结束时间。
            finished = re.findall(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d{3} - [^\r\n]*?Result <train>:', text)
            return dict(phase=phase, epoch=epoch, epoch_budget=budget, epoch_seconds=epoch_span(stamps[-4:]), epoch_finished_at=finished[-1] if finished else None)
    except OSError:
        pass
    return dict(phase=phase)


def live_snapshot(root):
    """识别仓库内的训练进程，并保留尚无法关联任务的 GPU 计算进程。"""
    from pathlib import PurePath
    if __package__:
        from ..queue_probe import gpu_snapshot
    else:
        gpu_snapshot = globals()['gpu_snapshot']
    cards = gpu_snapshot(details=True)
    by_pid = defaultdict(list)
    for card in cards:
        for pid in card['pids']:
            by_pid[pid].append(card['gpu'])
    root = Path(root).resolve()
    seen = {}
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal():
            continue
        pid = int(proc.name)
        try:
            cwd = (proc / 'cwd').resolve(strict=True)
            if cwd != root and root not in cwd.parents:
                continue
            argv = (proc / 'cmdline').read_bytes().decode(errors='replace').rstrip('\0').split('\0')
            meta = proc_meta(pid)
            titled = argv[0].endswith('@BasicTS')
            entry = next((arg for arg in argv[1:] if arg == 'experiments.train' or PurePath(arg).name == 'prepare_rag_cache.py' or (PurePath(arg).name.startswith(('train', 'resume')) and arg.endswith('.py'))), None)
            if not titled and (not entry or 'python' not in Path(argv[0]).name.lower()):
                continue
            entry = entry or argv[0]
            config = next((argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg in ('-c', '--cfg', '--config')), '')
            parent = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[1])
            log = ''
            for fd in ('1', '2'):
                try:
                    output = (proc / 'fd' / fd).resolve(strict=True)
                    if root in output.parents and output.suffix in ('.log', '.out', '.txt'):
                        log = output.relative_to(root).as_posix()
                        break
                except OSError:
                    pass
            seen[pid] = dict(pid=pid, parent=parent, config=config, entry=entry, log_path=log, gpus=[], training=True, **meta)
        except (OSError, ValueError, IndexError):
            continue
    # DataLoader 子进程继承相同命令行；按训练父进程汇总 GPU，避免重复展示。
    processes = {}
    for pid, item in seen.items():
        lead = item
        while lead['parent'] in seen:
            lead = seen[lead['parent']]
        processes[lead['pid']] = lead
        lead['gpus'] = sorted(set(lead['gpus']).union(by_pid.get(pid, [])))
    for pid, cards_used in by_pid.items():
        if pid not in seen:
            processes[pid] = dict(pid=pid, entry='', config='', log_path='', gpus=cards_used, training=False, **proc_meta(pid))
    for item in processes.values():
        if item['training']:
            item.update(log_progress(root, item['log_path'], item['entry']))
    return dict(gpus=cards, processes=list(processes.values()), memory=memory_snapshot(), disk=disk_snapshot(root), sampled_at=datetime.now(timezone.utc).isoformat())
