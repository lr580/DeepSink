"""读取实验清单的 JSON Pointer，并为扫描和资源预览计算同一种任务定义摘要。"""

import hashlib
import json


def pointer_entry(manifest, pointer):
    """读取清单中指定的对象或数组元素。"""
    item = manifest
    for token in pointer[2:].split('/'):
        key = token.replace('~1', '/').replace('~0', '~')
        item = item[int(key)] if isinstance(item, list) else item[key]
    return item


def definition_digest(manifest, pointer):
    """散列公共定义和单个条目，忽略任务名及同清单其他条目的变化。"""
    common, item = {}, manifest
    if pointer and pointer.startswith('#/'):
        group = pointer[2:].split('/', 1)[0].replace('~1', '/').replace('~0', '~')
        common = {k: v for k, v in manifest.items() if k != group}
        item = pointer_entry(manifest, pointer)
    if isinstance(item, dict):
        item = {k: v for k, v in item.items() if k != 'name'}
    data = json.dumps([common, item], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()
