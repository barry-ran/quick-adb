#!/usr/bin/env bash
# 准备本次提交的源码副本。仅在该副本上应用发行版补丁，不修改工作区。
set -euo pipefail

out=${1:?请指定空的构建目录}
target=${2:?请指定目标架构}
patches=${3:?请指定 android-tools 补丁仓库}
root=$(git rev-parse --show-toplevel)
commit=$(git rev-parse HEAD)
build=qm.dev
if [[ ${GITHUB_REF_TYPE:-} == tag ]]; then
    [[ $GITHUB_REF_NAME =~ ^37\.0\.1-qm\.[0-9]+$ ]] || {
        echo "版本标签应为 37.0.1-qm.数字" >&2
        exit 1
    }
    build=${GITHUB_REF_NAME#37.0.1-}
fi
expected=376103af28f505d73b3a7fceec21d3c3af549c43
[[ $(git -C "$patches" rev-parse HEAD) == "$expected" ]] || {
    echo "android-tools 补丁版本不匹配" >&2
    exit 1
}

case "$target" in
    windows-x86) triple=i686-pc-windows-gnu ;;
    linux-x86_64) triple=x86_64-unknown-linux-gnu ;;
    arm64) triple=aarch64-apple-darwin; export MACOSX_DEPLOYMENT_TARGET=11.0 ;;
    x86_64) triple=x86_64-apple-darwin; export MACOSX_DEPLOYMENT_TARGET=10.14 ;;
    *) echo "不支持的目标 $target" >&2; exit 1 ;;
esac

mkdir -p "$out"
src="$out/qm-source"
mkdir "$src"
git -C "$root" archive "$commit" | tar -xf - -C "$src"
# 使用独立的 Git 上下文，避免 git apply 忽略位于当前工作树之外的路径。
git init -q "$src"
for patch in "$patches"/patches/adb/*.patch; do
    echo "应用 ${patch##*/}"
    git -C "$src" apply --whitespace=nowarn "$patch"
done
cp "$src/scripts/adb/Cargo.lock" "$src/client/adbmdns/Cargo.lock"
printf '%s\n' "$commit" > "$out/commit"
printf '%s\n' "$build" > "$out/build"
rustup target add "$triple"
cargo build --locked --release --target "$triple" \
    --manifest-path "$src/client/adbmdns/Cargo.toml" --target-dir "$out/cargo-target"
cp "$out/cargo-target/$triple/release/libadbmdns_bridge.a" "$out/libadbmdns_bridge.a"
(
    cd "$src/client/adbmdns"
    python3 "$root/scripts/adb/licenses.py"
) > "$out/rust-licenses.txt"
