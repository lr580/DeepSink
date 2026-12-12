"""在执行机通过标准输入运行，读取显卡、现有卡锁及任务定义。"""

import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    # 独立远程脚本由调用端在本文件前拼入相同的清单模块。
    from .manifest import definition_digest, pointer_entry

def gpu_snapshot(details=False):
    """用设备 UUID 关联计算进程，按设备号及 inode 核对旧 worker 的文件锁。"""
    def query(option):
        output = subprocess.check_output(['nvidia-smi', option, '--format=csv,noheader,nounits'], universal_newlines=True, timeout=12)
        return [[field.strip() for field in line.split(',')] for line in output.splitlines() if line.strip()]

    fields = 'index,uuid,memory.free' + (',name,memory.total,utilization.gpu' if details else '')
    devices = query('--query-gpu=' + fields)
    processes = {}
    for uuid, pid in query('--query-compute-apps=gpu_uuid,pid'):
        processes.setdefault(uuid, []).append(int(pid))
    locks = set()
    for line in Path('/proc/locks').read_text().splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[1] == 'FLOCK':
            major, minor, inode = fields[5].split(':')
            locks.add((os.makedev(int(major, 16), int(minor, 16)), int(inode)))
    cards = []
    for index, uuid, free, *extra in devices:
        gpu = int(index)
        try:
            stat = Path('/tmp/basicts_granularity_gpu_{}.lock'.format(gpu)).stat()
            locked = (stat.st_dev, stat.st_ino) in locks
        except FileNotFoundError:
            locked = False
        card = dict(gpu=gpu, free_mib=int(free), busy=uuid in processes, locked=locked)
        if details:
            name, total, utilization = extra
            card.update(name=name, total_mib=int(total), utilization=int(utilization) if utilization.isdecimal() else None, pids=processes.get(uuid, []))
        cards.append(card)
    return cards


def manifest_memory(manifest, pointer):
    """优先取具体条目，其次取 setup 与清单公共要求，无法核对时留空。"""
    entry = None
    if pointer and pointer.startswith('#/'):
        entry = pointer_entry(manifest, pointer)
    elif pointer:
        jobs = manifest.get('jobs', [])
        if isinstance(jobs, dict):
            entries = [entry for key, entry in jobs.items() if key == pointer or isinstance(entry, dict) and entry.get('name') == pointer]
        else:
            entries = [entry for entry in jobs if isinstance(entry, dict) and entry.get('name') == pointer]
        if len(entries) != 1:
            raise ValueError('无法唯一定位清单条目')
        entry = entries[0]
    for record in (entry, manifest.get('setup'), manifest):
        if isinstance(record, dict):
            for field in ('min_free_mib', 'gpu_min_free_mib'):
                if field in record:
                    value = record[field]
                    if type(value) is not int or value < 0:
                        raise ValueError('清单显存门槛无效')
                    return value
    return None


def probe(root, sources, sample_gpus):
    """每份清单只读一次，缺失清单与 GPU 采样异常分别返回。"""
    root = Path(root).resolve()
    requirements = {}
    documents = {}
    for identity, relative, pointer, expected_digest in sources:
        try:
            path = (root / relative).resolve()
            if root not in path.parents or path.suffix != '.json':
                raise ValueError('缺少可读取的清单')
            if path not in documents:
                documents[path] = json.loads(path.read_bytes().decode('utf-8-sig'))
            manifest = documents[path]
            if expected_digest and definition_digest(manifest, pointer) != expected_digest:
                raise ValueError('任务定义已变化，请重新扫描并核对清单条目')
            requirements[identity] = {'mib': manifest_memory(manifest, pointer)}
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            requirements[identity] = {'mib': None, 'error': str(exc)}
    result = dict(requirements=requirements, sampled_at=datetime.now(timezone.utc).isoformat(), gpus=[])
    if sample_gpus:
        try:
            result['gpus'] = gpu_snapshot()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result['gpu_error'] = str(exc)
    return result
