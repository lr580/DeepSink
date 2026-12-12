"""GBA 历史等待的单次入口：保留原 worker 的训练与审计，仅接收本机已分配的 GPU。"""

import fcntl
import importlib.util
import os
import subprocess
import sys
import traceback
from pathlib import Path


def main():
    """本脚本由持卡的独立 worker 调用，不选择任务、不等待前序、不自行选卡。"""
    manifest = Path(sys.argv[1]).resolve()
    condition = sys.argv[2]
    source = importlib.util.spec_from_file_location('frozen_gba_worker', manifest.parent / 'worker.py')
    module = importlib.util.module_from_spec(source)
    source.loader.exec_module(module)
    with (manifest.parent / (condition + '.worker.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        worker = module.Worker(manifest, condition)
        def assigned_gpu():
            worker.gpu = int(os.environ['BOARD_GPU'])
            free = subprocess.check_output(['nvidia-smi', '-i', str(worker.gpu), '--query-gpu=memory.free', '--format=csv,noheader,nounits'], text=True)
            worker.event('controller_assigned', gpu=worker.gpu, controller_token=os.environ['BOARD_RUN_TOKEN'])
            return int(free.strip())
        worker.acquire_gpu = assigned_gpu
        try:
            worker.execute()
        except BaseException:
            worker.event('failed', error=traceback.format_exc())
            raise


if __name__ == '__main__':
    main()
