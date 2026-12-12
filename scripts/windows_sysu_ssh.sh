#!/usr/bin/env bash
# 从本机通过 Windows OpenSSH 访问研究服务器，沿用用户已有的 SSH 配置。
set -eu
server_id=new
if [[ ${1:-} == --legacy ]]; then
    server_id=old
    shift
elif [[ ${1:-} == --server ]]; then
    [[ $# -ge 2 ]] || { echo '--server 缺少服务器编号' >&2; exit 2; }
    server_id=$2
    shift 2
fi
[[ $# == 1 ]] || { echo '用法：./scripts/windows_sysu_ssh.sh [--legacy | --server 编号] 远程命令' >&2; exit 2; }
# 由本机连接配置提供地址，脚本只负责调用 Windows OpenSSH；保持任意工作目录可用。
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
board_dir=$(dirname -- "$script_dir")
python_bin=${BOARD_PYTHON_BIN:-python}
connection=$("$python_bin" "$board_dir/deepsink/servers.py" --server "$server_id")
IFS=$'\t' read -r port destination <<< "$connection"
ssh_bin=/c/Windows/System32/OpenSSH/ssh.exe
if [[ ! -x "$ssh_bin" ]]; then
    ssh_bin=/mnt/c/Windows/System32/OpenSSH/ssh.exe
fi
MSYS2_ARG_CONV_EXCL='*' exec "$ssh_bin" -T -o BatchMode=yes -o ConnectTimeout=12 -p "$port" "$destination" "$1"
