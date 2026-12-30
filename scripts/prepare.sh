#!/usr/bin/env bash
# 准备本次提交的源码副本。仅在该副本上应用发行版补丁，不修改工作区。
set -euo pipefail

out=${1:?请指定空的构建目录}
patches=${2:?请指定 android-tools 补丁仓库}
openscreen=${3:?请指定 OpenScreen 仓库}
root=$(git rev-parse --show-toplevel)
commit=$(git rev-parse HEAD)
build=qm.dev
if [[ ${GITHUB_REF_TYPE:-} == tag ]]; then
    [[ $GITHUB_REF_NAME =~ ^34\.0\.4-qm\.[0-9]+$ ]] || {
        echo "版本标签应为 34.0.4-qm.数字" >&2
        exit 1
    }
    build=${GITHUB_REF_NAME#34.0.4-}
fi
expected=48f85eb367ef13ec7140de7a6776b65631a8f0d8
[[ $(git -C "$patches" rev-parse HEAD) == "$expected" ]] || {
    echo "android-tools 补丁版本不匹配" >&2
    exit 1
}

mkdir -p "$out"
osp_commit=$(git -C "$openscreen" rev-parse HEAD)
[[ $osp_commit == f340a063ea926a35029cbdbde0ccaec74ff94a6d ]] || {
    echo "OpenScreen 与 platform-tools-34.0.4 版本不匹配" >&2
    exit 1
}
mkdir "$out/openscreen"
git -C "$openscreen" archive "$osp_commit" | tar -xf - -C "$out/openscreen"
git -C "$out/openscreen" apply --no-index "$root/scripts/adb/openscreen.patch"
printf '%s\n' "$osp_commit" > "$out/openscreen-commit"
src="$out/qm-source"
mkdir "$src"
git -C "$root" archive "$commit" | tar -xf - -C "$src"
# 使用独立的 Git 上下文，避免 git apply 忽略位于当前工作树之外的路径。
git init -q "$src"
for patch in "$patches"/patches/adb/*.patch; do
    # 保留上游发现、服务查询及无线配对逻辑，0019 仍用于 GCC 的 _Nonnull 兼容。
    case ${patch##*/} in
        0002-adb-disable-mdns-transport-support.patch|0016-adb-disable-mDNS.patch|0017-adb_wifi-remove-mDNS.patch)
            continue
            ;;
    esac
    echo "应用 ${patch##*/}"
    git -C "$src" apply --whitespace=nowarn "$patch"
done
printf '%s\n' "$commit" > "$out/commit"
printf '%s\n' "$build" > "$out/build"
