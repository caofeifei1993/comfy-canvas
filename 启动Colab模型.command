#!/bin/zsh
set -eu
cd "${0:A:h}"
./启动测试画布.command --background
.venv/bin/colab usage
read "gpu?GPU 型号（L4、G4、A100，留空取消）  "
[[ -n "$gpu" ]] || exit 0
read "mode?输入 1 接入已有实例，输入 2 申请新实例。到预算将释放该实例，留空取消  "
case "$mode" in
  1) action=attach ;;
  2) action=start ;;
  *) exit 0 ;;
esac
read "units?本次最多使用多少个计算单元？留空取消  "
[[ -n "$units" ]] || exit 0
read "plan?启动方案（turbo8、turbo4、pika6、ref2va、all、studio 本机同款，默认 turbo8）  "
case "${plan:-turbo8}" in
  studio) groups=(turbo8 turbo4 pika6 ref2va effects) ;;
  all) groups=(turbo8 turbo4 pika6 ref2va) ;;
  turbo8|turbo4|pika6|ref2va) groups=("${plan:-turbo8}") ;;
  *) echo "无效方案"; exit 1 ;;
esac
read "cache?允许 Colab 挂载 Google Drive 并缓存模型吗？输入 y 启用，最多约 66.24 GiB  "
options=()
if [[ "${cache:l}" == y ]]; then options+=(--drive); fi
.venv/bin/python -Bu colab_deploy.py "$action" --gpu "${gpu:u}" --units "$units" --groups "${groups[@]}" "${options[@]}"
