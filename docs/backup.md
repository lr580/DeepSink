# 本机数据备份

- [备份脚本](../scripts/backup_local.py) 每次生成独立 ZIP，默认保存在 `board/backups/`，不纳入 Git，也不放进 `.local/`，避免递归备份。
  - 包含数据库、配置、导出、采样日志及其他普通文件，归档内有逐文件 SHA256 和采集区间；同名校验文件与上传回执放在归档旁边。
  - SQLite 使用在线备份接口并检查完整性，无需停止 controller。其余文件按次复制，不保证配置、日志和数据库处在同一个事务时刻。
  - controller 的锁、现场状态、停止请求和 SQLite 事务旁文件不用于恢复；数据库的已提交事务由备份接口包含。
  - 支持 `DEEPSINK_LOCAL_DIR` 指定源目录，`--output-dir` 指定本地归档目录。
- 以下命令从 BasicTS 根目录执行，使用现有看板环境；独立安装时改用自己的 Python。远端路径为建议值，可按需指定。

  ```powershell
  .\logs\board-python\Scripts\python.exe -X utf8 board/scripts/backup_local.py --local-only
  .\logs\board-python\Scripts\python.exe -X utf8 board/scripts/backup_local.py --remote new=/data2/tanzixin/backups/deepsink --remote old=/home/tanzixin/backups/deepsink
  ```

- 同一个归档经现有 SSH 包装器分别上传，使用 `.local/servers.json` 和已有 OpenSSH 认证。远端检查大小与 SHA256 后原子发布，不覆盖已有归档。
  - 服务器只保存离线 ZIP 和校验文件，不解压或接入 worker，不运行控制数据库。
  - 一台失败仍尝试另一台，本地归档始终保留；退出码为 1 表示有失败，同名 `.zip.receipt.json` 记录逐台结果。
  - 当前每次执行保留全部历史，不自动清理。现有完整备份约 2 MiB，先观察采样日志增长，积累后可采用最近 30 次、每月一份的保留策略。
- 恢复步骤。
  - 先停止本机 controller 和 Web 后端，保留当前 `.local/`，校验 ZIP 的 SHA256，再解压到新目录，检查 `manifest.json` 中各文件摘要及数据库完整性。
  - 按本机环境核对 `config.json` 和 `servers.json`；代码和计划所引用的工作区资料仍由各自仓库备份。
  - 数据库快照可能早于后续派发。重新开启调度前，与双服核对快照之后的 worker、输出和派发令牌，补齐控制记录，不能直接按旧队列启动。
