"""根据同一轮只读采样解释全局队列中的单卡资源条件。"""

import json
import subprocess
from pathlib import Path

from . import config
from .servers import SERVERS, remote_command


def sample(server, sources, sample_gpus):
    """通过研究工作区的 SSH 包装器读取来源机清单及候选机 GPU，无需部署远程模块。"""
    script = '\n'.join(Path(__file__).with_name(name).read_text(encoding='utf-8') for name in ('manifest.py', 'queue_probe.py'))
    request = (server.repo_root, sources, sample_gpus)
    script += '\nprint(json.dumps(probe(*' + ascii(request) + ')))\n'
    wrapper = config.SSH_WRAPPER
    response = remote_command(wrapper, server, 'python3 -', stdin=script, timeout=45)
    if response.returncode:
        raise ValueError(response.stderr.strip() or f'SSH 退出码 {response.returncode}')
    return json.loads(response.stdout)


def _candidates(server, idle, memory, wanted_cards=None):
    """预留张数按全部空闲卡计算，候选卡另行核对任务显存门槛；指定了 GPU 就只在其中挑选。"""
    reserve = server.reserved_idle_gpus
    if not idle:
        return [], '没有空闲 GPU'
    if len(idle) <= reserve:
        return [], f'空闲 {len(idle)} 张，须预留 {reserve} 张'
    if wanted_cards:
        idle = {gpu: free_mib for gpu, free_mib in idle.items() if gpu in wanted_cards}
        if not idle:
            return [], '指定的 GPU ' + ','.join(map(str, wanted_cards)) + ' 当前不空闲'
    if memory is None:
        return [], '待核对最低空闲显存'
    cards = sorted(gpu for gpu, free_mib in idle.items() if free_mib >= memory)
    if cards:
        return cards, '候选 GPU ' + ','.join(map(str, cards))
    return [], f'需 {memory} MiB，空闲卡最多 {max(idle.values())} MiB'


def _read_idle_gpus(data, sources):
    """核对服务器回执，提取本轮可供队列中各项任务共用的空闲卡和显存。"""
    if not isinstance(data, dict) or not isinstance(data.get('sampled_at'), str) or not data['sampled_at']:
        raise ValueError('缺少有效的采样时间')
    required = data.get('requirements')
    if not isinstance(required, dict) or set(required) != {source[0] for source in sources}:
        raise ValueError('显存门槛回执与请求任务不匹配')
    for item in required.values():
        if not isinstance(item, dict) or 'mib' not in item or (item['mib'] is not None and (type(item['mib']) is not int or item['mib'] < 0)):
            raise ValueError('任务显存门槛回执无效')
        if 'error' in item and (not isinstance(item['error'], str) or item['mib'] is not None):
            raise ValueError('任务显存门槛与错误回执不一致')
    if not isinstance(data.get('gpus'), list) or ('gpu_error' in data and not isinstance(data['gpu_error'], str)):
        raise ValueError('GPU 采样回执无效')
    seen = set()
    idle = {}
    for card in data['gpus']:
        if not isinstance(card, dict) or any(type(card.get(key)) is not int or card[key] < 0 for key in ('gpu', 'free_mib')):
            raise ValueError('GPU 编号或空闲显存无效')
        if card['gpu'] in seen or any(type(card.get(key)) is not bool for key in ('busy', 'locked')):
            raise ValueError('GPU 编号重复或占用状态无效')
        seen.add(card['gpu'])
        if not card['busy'] and not card['locked']:
            idle[card['gpu']] = card['free_mib']
    return idle


def preview(rows):
    """按全局位置给出首个资源匹配项，每项独立使用同一轮各服采样。"""
    targets = set()
    sources = {}
    entries = [(row, row['allowed_server_ids'] if row['allowed_server_ids'] is not None else SERVERS.keys()) for row in rows]
    for row, allowed in entries:
        targets.update(allowed)
        if allowed and row['min_free_mib'] is None and row['source_path'].endswith('.json'):
            sources.setdefault(row['server_id'], []).append((row['task_id'], row['source_path'], row['entry_key'], row.get('definition_digest')))
    idle_gpus, sampled_at, errors, requirements = {}, {}, {}, {}
    for identity in sorted(targets.union(sources)):
        if identity not in SERVERS:
            errors[identity] = '未配置该服务器'
            continue
        try:
            requested = sources.get(identity, [])
            data = sample(SERVERS[identity], requested, identity in targets)
            idle_gpus[identity] = _read_idle_gpus(data, requested)
            requirements.update(data['requirements'])
            sampled_at[identity] = data['sampled_at']
            if 'gpu_error' in data:
                errors[identity] = data['gpu_error']
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors[identity] = str(exc)
    tasks = []
    for row, allowed in entries:
        requirement = requirements.get(row['task_id'], {})
        memory = row['min_free_mib'] if row['min_free_mib'] is not None else requirement.get('mib')
        notes = []
        if memory is not None and (type(memory) is not int or memory < 0):
            notes.append('任务显存覆盖值无效，须填写非负整数 MiB 或恢复使用清单门槛')
            memory = None
        elif memory is None and requirement.get('error'):
            notes.append('来源清单：' + requirement['error'])
        candidates = {}
        cards = row.get('gpu_ids')
        for identity in allowed:
            if identity not in errors:
                found, reason = _candidates(SERVERS[identity], idle_gpus[identity], memory, cards)
                if found:
                    candidates[identity] = found
            else:
                reason = 'GPU 采样失败' if identity in sampled_at else '未取得服务器采样'
            notes.append(identity + ' ' + reason)
        tasks.append(dict(row, required_mib=memory, candidates=candidates, explanations=notes or ['没有允许的目标服务器']))
    first = next((task['task_id'] for task in tasks if task['candidates']), None)
    return dict(tasks=tasks, first_candidate=first, sampled_at=sampled_at, errors=errors)
