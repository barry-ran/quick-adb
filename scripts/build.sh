#!/bin/sh
# 改编自 DIYgod/pinky v2026.1229.7 scripts/adb.sh（Apache-2.0）。
# 使用 qm-34.0.4 当前提交和 android-tools 34.0.4 的基础库。
set -eu

ANDROID_TOOLS_VERSION=34.0.4
ANDROID_TOOLS_SHA256=7a22ff9cea81ff4f38f560687858e8f8fb733624412597e3cc1ab0262f8da3a1
ANDROID_TOOLS_URL=https://github.com/nmeum/android-tools/releases/download/$ANDROID_TOOLS_VERSION/android-tools-$ANDROID_TOOLS_VERSION.tar.xz

# BoringSSL 和 fmt 来自 android-tools，其余库单独校验。
LIBUSB_VERSION=1.0.27
LIBUSB_SHA256=ffaa41d741a8a3bee244ac8e54a72ea05bf2879663c098c82fc5757853441575
LIBUSB_URL=https://github.com/libusb/libusb/releases/download/v$LIBUSB_VERSION/libusb-$LIBUSB_VERSION.tar.bz2
PROTOBUF_VERSION=3.21.12
PROTOBUF_SHA256=4eab9b524aa5913c6fffb20b2a8abf5ef7f95a80bc0701f3a6dbb4c607f73460
PROTOBUF_URL=https://github.com/protocolbuffers/protobuf/releases/download/v21.12/protobuf-cpp-$PROTOBUF_VERSION.tar.gz
BROTLI_VERSION=1.2.1
BROTLI_SHA256=98d35d11a78dc453aebb7d10c3748f3f73ff78c8267c0dc697b8631f67bf7e8f
BROTLI_URL=https://github.com/google/brotli/archive/refs/tags/v$BROTLI_VERSION.tar.gz
LZ4_VERSION=1.10.0
LZ4_SHA256=537512904744b35e232912055ccf8ec66d768639ff3abe5788d90d792ec5f48b
LZ4_URL=https://github.com/lz4/lz4/releases/download/v$LZ4_VERSION/lz4-$LZ4_VERSION.tar.gz
ZSTD_VERSION=1.5.7
ZSTD_SHA256=eb33e51f49a15e023950cd7825ca74a4a2b43db8354825ac24fc1b7ee09e6fa3
ZSTD_URL=https://github.com/facebook/zstd/releases/download/v$ZSTD_VERSION/zstd-$ZSTD_VERSION.tar.gz
ZLIB_VERSION=1.3.2
ZLIB_SHA256=d7a0654783a4da529d1bb793b7ad9c3318020af77667bcae35f95d0e42a792f3
ZLIB_URL=https://github.com/madler/zlib/releases/download/v$ZLIB_VERSION/zlib-$ZLIB_VERSION.tar.xz

# Windows: AOSP's USB libraries and their header, from the git repository
# (gitiles serves a file's bytes in base64 with ?format=TEXT).
AOSP_DEVELOPMENT=https://android.googlesource.com/platform/development/+/refs/tags/platform-tools-34.0.4
ADBWINAPI_DLL_SHA256=d60103a5e99bc9888f786ee916f5d6e45493c3247972cb053833803de7e95cf9
ADBWINUSBAPI_DLL_SHA256=25207c506d29c4e8dceb61b4bd50e8669ba26012988a43fbf26a890b1e60fc97
ADBWINAPI_DEF_SHA256=99a718cb83509a19540411e764d88499de48246f3f0709dfac79871e2023db00
ADB_API_H_SHA256=11b9d11e6b0e7725ade38353cbac431376c8017f368229d5437e8d492aa24f16

usage="scripts/build.sh <prefix> <arm64|x86_64|windows-x86|linux-x86_64>"
prefix=${1:?$usage}
target=${2:?$usage}
case $prefix in /*) ;; *) prefix=$(pwd)/$prefix ;; esac
here=$(cd "$(dirname "$0")" && pwd)
stage=$(dirname "$prefix")
sources=$stage/adb-sources
commit=$(cat "$stage/commit")
build="$(cat "$stage/build")+$(printf '%.12s' "$commit")"
test -s "$stage/qm-source/adb.cpp"

sha256() {
	if command -v shasum >/dev/null 2>&1; then
		shasum -a 256 "$1" | cut -d' ' -f1
	else
		sha256sum "$1" | cut -d' ' -f1
	fi
}

# GitHub 发行包下载临时失败时，改走 GitHub API。
gh_fetch() {
	case $1 in
	https://github.com/*/*/releases/download/*/*) ;;
	*) return 1 ;;
	esac
	command -v gh >/dev/null 2>&1 || return 1
	path=${1#https://github.com/}
	rest=${path#*/releases/download/}
	echo "Downloading ${rest#*/} through GitHub's API"
	gh release download "${rest%%/*}" --repo "${path%%/releases/download/*}" \
		--pattern "${rest#*/}" --output "$2" --clobber
}

# 进入容器前下载并校验。Gitiles 文件需要先做 Base64 解码。
fetch() {
	url=$1 want=$2 file=$3 aosp=${4:-}
	if [ -f "$file" ] && [ "$(sha256 "$file")" = "$want" ]; then
		return
	fi
	echo "Downloading $url"
	tries=0
	until curl -fsSL --retry 3 -o "$file.part" "$url" || gh_fetch "$url" "$file.part"; do
		tries=$((tries + 1))
		if [ $tries -ge 5 ]; then
			echo "build.sh: could not download $url" >&2
			rm -f "$file.part"
			exit 1
		fi
		sleep $((tries * 5))
	done
	if [ -n "$aosp" ]; then
		base64 -d <"$file.part" >"$file.raw" 2>/dev/null || openssl base64 -d -A <"$file.part" >"$file.raw"
		mv "$file.raw" "$file.part"
	fi
	got=$(sha256 "$file.part")
	if [ "$got" != "$want" ]; then
		echo "build.sh: ${file##*/} has SHA-256 $got, want $want" >&2
		rm -f "$file.part"
		exit 1
	fi
	mv "$file.part" "$file"
}

mkdir -p "$sources"
fetch "$ANDROID_TOOLS_URL" "$ANDROID_TOOLS_SHA256" "$sources/android-tools-$ANDROID_TOOLS_VERSION.tar.xz"
fetch "$LIBUSB_URL" "$LIBUSB_SHA256" "$sources/libusb-$LIBUSB_VERSION.tar.bz2"
fetch "$PROTOBUF_URL" "$PROTOBUF_SHA256" "$sources/protobuf-cpp-$PROTOBUF_VERSION.tar.gz"
fetch "$BROTLI_URL" "$BROTLI_SHA256" "$sources/brotli-$BROTLI_VERSION.tar.gz"
fetch "$LZ4_URL" "$LZ4_SHA256" "$sources/lz4-$LZ4_VERSION.tar.gz"
fetch "$ZSTD_URL" "$ZSTD_SHA256" "$sources/zstd-$ZSTD_VERSION.tar.gz"
fetch "$ZLIB_URL" "$ZLIB_SHA256" "$sources/zlib-$ZLIB_VERSION.tar.xz"
if [ "$target" = windows-x86 ]; then
	fetch "$AOSP_DEVELOPMENT/host/windows/prebuilt/usb/AdbWinApi.dll?format=TEXT" "$ADBWINAPI_DLL_SHA256" "$sources/AdbWinApi.dll" 1
	fetch "$AOSP_DEVELOPMENT/host/windows/prebuilt/usb/AdbWinUsbApi.dll?format=TEXT" "$ADBWINUSBAPI_DLL_SHA256" "$sources/AdbWinUsbApi.dll" 1
	fetch "$AOSP_DEVELOPMENT/host/windows/prebuilt/usb/AdbWinApi.def?format=TEXT" "$ADBWINAPI_DEF_SHA256" "$sources/AdbWinApi.def" 1
	fetch "$AOSP_DEVELOPMENT/host/windows/usb/api/adb_api.h?format=TEXT" "$ADB_API_H_SHA256" "$sources/adb_api.h" 1
fi

# 在宿主的临时目录处理已经校验的上游文件；不依赖 manylinux 容器的 patch 工具。
if [ "$target" != windows-x86 ] && [ -z "${ADB_IN_CONTAINER:-}" ]; then
	socket_src=socket_network_client_unix.cpp
	tar -xJOf "$sources/android-tools-$ANDROID_TOOLS_VERSION.tar.xz" \
		"android-tools-$ANDROID_TOOLS_VERSION/vendor/core/libcutils/$socket_src" > "$stage/$socket_src"
	patch -f -F 0 "$stage/$socket_src" < "$here/adb/posix-connect.patch"
fi

# 两个交叉平台任务共用 Ubuntu runner，以容器隔离工具链。
case $target in
windows-x86 | linux-x86_64)
	if [ -z "${ADB_IN_CONTAINER:-}" ]; then
		case $target in
		windows-x86)
			image=ubuntu:24.04
			install="apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ca-certificates xz-utils bzip2 make perl golang-go patch cmake ninja-build g++ nasm g++-mingw-w64-i686-posix gcc-mingw-w64-i686-posix binutils-mingw-w64-i686 mingw-w64-i686-dev >/dev/null"
			;;
		linux-x86_64)
			# 固定 glibc 2.17 的 x86_64 构建环境，避免依赖 runner 上的新 glibc。
			image=quay.io/pypa/manylinux2014_x86_64@sha256:f81113e126974508e12937930bb5a5bcee46584068c63bad39b0c2f55b9ed302
			install="cmake --version && make --version && g++ --version"
			;;
		esac
		if ! docker info >/dev/null 2>&1; then
			echo "build.sh: Docker is required for $target" >&2
			exit 1
		fi
		set --
		if [ "$target" = linux-x86_64 ]; then
			set -- -v "$(go env GOROOT):/opt/qm-go:ro" -e GOROOT=/opt/qm-go
		fi
		exec docker run --rm --platform linux/amd64 "$@" \
			-e ADB_IN_CONTAINER=1 -e QM_INSTALL_PACKAGES="$install" -e TARGET="$target" \
			-e OUT="/out/$(basename "$prefix")" -e OWNER="$(id -u):$(id -g)" \
			-v "$here/build.sh:/qm/build.sh:ro" -v "$here/adb:/qm/adb:ro" -v "$(dirname "$prefix"):/out" \
			"$image" sh -c '
				set -e
				sh -c "$QM_INSTALL_PACKAGES"
				status=0
				sh /qm/build.sh "$OUT" "$TARGET" || status=$?
				chown -R "$OWNER" "$OUT" "$OUT-work" 2>/dev/null || true
				exit $status'
	fi
	;;
esac

if ! command -v cmake >/dev/null 2>&1; then
	echo "build.sh: building adb needs CMake 3.22 or later (brew install cmake)" >&2
	exit 1
fi
if command -v ninja >/dev/null 2>&1; then
	generator=Ninja
else
	generator="Unix Makefiles"
fi

# What the target is: the CMake flags of a build for it, and whether this
# machine runs its programs (else protoc is built once more, for here).
case $target in
windows-x86)
	# 32-bit, as AdbWinApi.dll is, with SSE2 (which BoringSSL's assembly
	# needs, and every processor Windows 8 or later runs on has).
	cross=i686-w64-mingw32-
	flags="-DCMAKE_SYSTEM_NAME=Windows -DCMAKE_SYSTEM_PROCESSOR=x86
	-DCMAKE_C_FLAGS=-msse2 -DCMAKE_CXX_FLAGS=-msse2
	-DCMAKE_C_COMPILER=${cross}gcc-posix -DCMAKE_CXX_COMPILER=${cross}g++-posix
	-DCMAKE_RC_COMPILER=${cross}windres -DCMAKE_DLLTOOL=${cross}dlltool
	-DCMAKE_AR=$(command -v ${cross}ar) -DCMAKE_RANLIB=$(command -v ${cross}ranlib)
	-DCMAKE_ASM_NASM_COMPILER=nasm
	-DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER"
	native=
	what="Windows, 32-bit (x86), as Google's adb.exe"
	exe=adb.exe
	jobs=$(nproc)
	;;
linux-x86_64)
	flags="-DCMAKE_POSITION_INDEPENDENT_CODE=ON -DGO_EXECUTABLE=/opt/qm-go/bin/go"
	native=1
	what="Linux x86_64, glibc, PIE"
	exe=adb
	jobs=$(nproc)
	;;
*)
	if [ "$(uname -s)" != Darwin ]; then
		echo "build.sh: adb is built for macOS (arm64, x86_64), windows-x86 or linux-x86_64" >&2
		exit 2
	fi
	host=$(uname -m)
	case ${target:-$host} in
	arm64 | aarch64) arch=arm64 ;;
	x86_64) arch=x86_64 ;;
	*)
		echo "build.sh: no macOS build for the processor $target (arm64 or amd64)" >&2
		exit 2
		;;
	esac
	# 以 Google 同版本通用包中各切片的部署版本为基线。
	if [ "$arch" = arm64 ]; then
		min=11.0
	else
		min=10.13
	fi
	flags="-DCMAKE_OSX_ARCHITECTURES=$arch -DCMAKE_OSX_DEPLOYMENT_TARGET=$min"
	native=
	if [ "$arch" = "$host" ]; then
		native=1
	fi
	what="macOS $min and later, $arch"
	exe=adb
	jobs=$(sysctl -n hw.ncpu)
	;;
esac

work=$prefix-work
mkdir "$work"
for f in "android-tools-$ANDROID_TOOLS_VERSION.tar.xz" "zlib-$ZLIB_VERSION.tar.xz"; do
	tar -xJf "$sources/$f" -C "$work"
done
for f in "protobuf-cpp-$PROTOBUF_VERSION.tar.gz" "brotli-$BROTLI_VERSION.tar.gz" "lz4-$LZ4_VERSION.tar.gz" "zstd-$ZSTD_VERSION.tar.gz"; do
	tar -xzf "$sources/$f" -C "$work"
done
tar -xjf "$sources/libusb-$LIBUSB_VERSION.tar.bz2" -C "$work"
tree=$work/android-tools-$ANDROID_TOOLS_VERSION
# 将依赖包自带的 adb 整个移出构建树，避免旧源码或已删除的文件混进产物。
mv "$tree/vendor/adb" "$work/unused-adb"
mkdir "$tree/vendor/adb"
cp -R "$stage/qm-source/." "$tree/vendor/adb/"
if [ "$target" = windows-x86 ]; then
	# MSYS2's fixes for mingw-w64 (scripts/adb/windows.patch says which).
	patch -d "$tree" -p1 -F 0 -f <"$here/adb/windows.patch"
	mkdir -p "$work/adbwinapi"
	cp "$sources/adb_api.h" "$sources/AdbWinApi.def" "$work/adbwinapi/"
else
	cp "$stage/socket_network_client_unix.cpp" "$tree/vendor/core/libcutils/"
fi

# 生成 libusb 的平台配置和头文件。交叉编译时明确传递目标架构。
echo "Building libusb $LIBUSB_VERSION for $what"
(
    cd "$work/libusb-$LIBUSB_VERSION" || exit 1
    set -- --prefix="$work/libusb" --disable-shared --enable-static
    case $target in
        windows-x86)
            export CC="${cross}gcc-posix"
            set -- "$@" --host=i686-w64-mingw32
            ;;
        linux-x86_64)
            set -- "$@" --disable-udev --with-pic
            ;;
        *)
            export CC=clang CFLAGS="-O2 -arch $arch" LDFLAGS="-arch $arch"
            export MACOSX_DEPLOYMENT_TARGET="$min"
            if [ -z "$native" ]; then
                set -- "$@" --host=aarch64-apple-darwin
            fi
            ;;
    esac
    ./configure "$@" &&
    make -C libusb -j"$jobs" &&
    make -C libusb install
) >"$work/libusb.log" 2>&1 || {
    tail -60 "$work/libusb.log" >&2
    exit 1
}

# configure and build a CMake project: <source> <build> [flags...]
cmake_build() {
	src=$1 bld=$2
	shift 2
	# shellcheck disable=SC2086 # flags splits on purpose
	cmake -S "$src" -B "$bld" -G "$generator" -DCMAKE_BUILD_TYPE=Release $flags "$@" >"$bld.log" 2>&1 || {
		tail -40 "$bld.log" >&2
		echo "build.sh: configuring $src failed; the log is $bld.log" >&2
		exit 1
	}
	# 并行任务中保留彼此独立的编译错误，减少跨平台诊断所需的重跑次数。
	set --
	if [ "$generator" = Ninja ]; then
		set -- -- -k 0
	fi
	cmake --build "$bld" --parallel "$jobs" "$@" >>"$bld.log" 2>&1 || {
		grep -E 'error:|undefined reference|undefined symbol' "$bld.log" | head -40 >&2
		tail -60 "$bld.log" >&2
		echo "build.sh: building $src failed; the log is $bld.log" >&2
		exit 1
	}
}

# protobuf: a static libprotobuf for the target, and protoc for here.
pb=$work/protobuf-$PROTOBUF_VERSION
pbflags="-Dprotobuf_BUILD_TESTS=OFF -Dprotobuf_BUILD_SHARED_LIBS=OFF -Dprotobuf_WITH_ZLIB=OFF
	-DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_POLICY_VERSION_MINIMUM=3.5"
echo "Building protobuf $PROTOBUF_VERSION for $what"
if [ -n "$native" ]; then
	# shellcheck disable=SC2086
	cmake_build "$pb" "$work/protobuf-build" $pbflags -DCMAKE_INSTALL_PREFIX="$work/protobuf"
	protoc=$work/protobuf/bin/protoc
else
	# shellcheck disable=SC2086
	cmake_build "$pb" "$work/protobuf-build" $pbflags -Dprotobuf_BUILD_PROTOC_BINARIES=OFF -DCMAKE_INSTALL_PREFIX="$work/protobuf"
	echo "Building protoc $PROTOBUF_VERSION for this machine"
	(
		flags=
		if [ "$(uname -s)" = Darwin ]; then
			flags="-DCMAKE_OSX_ARCHITECTURES=$(uname -m)"
		fi
		# shellcheck disable=SC2086
		cmake_build "$pb" "$work/protoc-build" $pbflags -DCMAKE_INSTALL_PREFIX="$work/protoc"
		cmake --install "$work/protoc-build" >/dev/null
	)
	protoc=$work/protoc/bin/protoc
fi
cmake --install "$work/protobuf-build" >/dev/null

echo "Building adb $ANDROID_TOOLS_VERSION for $what"
set -- -DADB_BUILD="$build" -DLIBUSB_PREFIX="$work/libusb" -DOPENSCREEN="$stage/openscreen" \
	-DVENDOR="$tree/vendor" -DADB_VERSION="$ANDROID_TOOLS_VERSION" \
	-DPROTOBUF="$work/protobuf" -DPROTOC="$protoc" \
	-DBROTLI_SRC="$work/brotli-$BROTLI_VERSION" -DLZ4_SRC="$work/lz4-$LZ4_VERSION" \
	-DZSTD_SRC="$work/zstd-$ZSTD_VERSION" -DZLIB_SRC="$work/zlib-$ZLIB_VERSION"
if [ "$target" = windows-x86 ]; then
	set -- "$@" -DADBWINAPI="$work/adbwinapi"
fi
cmake_build "$here/adb" "$work/adb-build" "$@"

mkdir "$prefix"
cp "$work/adb-build/$exe" "$prefix/$exe"
case $target in
windows-x86)
	${cross}strip "$prefix/$exe"
	cp "$sources/AdbWinApi.dll" "$sources/AdbWinUsbApi.dll" "$prefix/"
	# adb.exe may import Windows' own DLLs and AdbWinApi.dll, nothing else
	# (no libwinpthread-1.dll, no libstdc++-6.dll).
	imports=$(${cross}objdump -p "$prefix/$exe" | sed -n 's/^[[:space:]]*DLL Name: //p' | sort -u)
	echo "adb.exe imports: $(echo "$imports" | tr '\n' ' ')"
	# 检查意外引入的运行库，不代表特定 Windows 版本已通过测试。
	bad=$(echo "$imports" | grep -v -i -E '^(AdbWinApi|kernel32|user32|advapi32|shell32|ole32|oleaut32|ws2_32|userenv|bcrypt|bcryptprimitives|crypt32|iphlpapi|setupapi|winusb|cfgmgr32|ntdll|dbghelp|gdi32|secur32|msvcrt|ucrtbase)\.dll$|^api-ms-win-' || true)
	if [ -n "$bad" ]; then
		echo "build.sh: adb.exe 含有未审核的运行库依赖" >&2
		echo "$bad" >&2
		exit 1
	fi
	;;
linux-x86_64)
	strip "$prefix/$exe"
	# 解包检查还会验证 PIE、动态加载器、依赖和所需的 glibc 符号版本。
	getconf GNU_LIBC_VERSION
	"$prefix/$exe" version
	;;
*)
	strip -x "$prefix/$exe"
	# Only the system's libraries, and the processor and macOS asked for.
	bad=$(otool -L "$prefix/$exe" | awk 'NR > 1 { print $1 }' | grep -v -e '^/usr/lib/' -e '^/System/Library/' || true)
	if [ -n "$bad" ]; then
		echo "build.sh: adb needs libraries outside the system:" >&2
		echo "$bad" >&2
		exit 1
	fi
	got=$(lipo -archs "$prefix/$exe")
	if [ "$got" != "$arch" ]; then
		echo "build.sh: adb is for $got, not $arch" >&2
		exit 1
	fi
	minos=$(otool -l "$prefix/$exe" | awk '
		$1 == "cmd" { command = $2 }
		command == "LC_BUILD_VERSION" && $1 == "minos" { print $2; exit }
		command == "LC_VERSION_MIN_MACOSX" && $1 == "version" { print $2; exit }
	')
	if [ "$minos" != "$min" ]; then
		echo "build.sh: adb needs macOS $minos, not $min" >&2
		exit 1
	fi
	if [ -n "$native" ]; then
		"$prefix/$exe" version
	fi
	;;
esac

# The licenses of everything adb.exe or adb holds.
v=$tree/vendor
{
	echo "QuickMirror ADB $ANDROID_TOOLS_VERSION-$build. AOSP platform-tools-34.0.4. Build scripts adapted from DIYgod/pinky (Apache-2.0)."
	license() {
		echo
		echo "================================================================================"
		echo "$1"
		echo "================================================================================"
		echo
		cat "$2"
	}
	license "adb, libbase, libcutils, liblog, libziparchive, libcrypto_utils, diagnose_usb (AOSP), and android-tools' build: Apache License 2.0" "$tree/LICENSE"
	if [ "$target" = windows-x86 ]; then
		echo
		echo "AdbWinApi.dll and AdbWinUsbApi.dll are AOSP's, from platform/development at platform-tools-34.0.4 (host/windows/prebuilt/usb), under the Apache License 2.0 above."
	fi
	license "BoringSSL" "$v/boringssl/LICENSE"
	license "OpenScreen" "$stage/openscreen/LICENSE"
	license "Abseil (OpenScreen)" "$stage/openscreen/third_party/abseil/src/LICENSE"
	license "libusb $LIBUSB_VERSION (LGPL-2.1, static): see 构建信息.txt and scripts/build.sh" "$work/libusb-$LIBUSB_VERSION/COPYING"
	license "fmt" "$v/fmtlib/LICENSE.rst"
	license "Protocol Buffers $PROTOBUF_VERSION" "$pb/LICENSE"
	license "Brotli $BROTLI_VERSION" "$work/brotli-$BROTLI_VERSION/LICENSE"
	license "LZ4 $LZ4_VERSION (lib)" "$work/lz4-$LZ4_VERSION/lib/LICENSE"
	license "Zstandard $ZSTD_VERSION" "$work/zstd-$ZSTD_VERSION/LICENSE"
	case $target in
	arm64 | x86_64 | '') ;;
	*) license "zlib $ZLIB_VERSION" "$work/zlib-$ZLIB_VERSION/LICENSE" ;;
	esac
} >"$prefix/NOTICE.txt"
{
	echo "QuickMirror ADB $ANDROID_TOOLS_VERSION-$build ($what)"
	echo "源码提交 $commit"
	echo "依赖来源"
	echo "  https://android.googlesource.com/platform/external/openscreen/+/$(cat "$stage/openscreen-commit")"
	echo "  $ANDROID_TOOLS_URL"
	echo "    SHA-256 $ANDROID_TOOLS_SHA256"
	echo "  $LIBUSB_URL"
	echo "    SHA-256 $LIBUSB_SHA256"
	echo "  $PROTOBUF_URL"
	echo "    SHA-256 $PROTOBUF_SHA256"
	echo "  $BROTLI_URL"
	echo "    SHA-256 $BROTLI_SHA256"
	echo "  $LZ4_URL"
	echo "    SHA-256 $LZ4_SHA256"
	echo "  $ZSTD_URL"
	echo "    SHA-256 $ZSTD_SHA256"
	case $target in
	arm64 | x86_64 | '') ;;
	*)
		echo "  $ZLIB_URL"
		echo "    SHA-256 $ZLIB_SHA256"
		;;
	esac
	if [ "$target" = windows-x86 ]; then
		echo "  $AOSP_DEVELOPMENT/host/windows/prebuilt/usb/AdbWinApi.dll"
		echo "    SHA-256 $ADBWINAPI_DLL_SHA256"
		echo "  $AOSP_DEVELOPMENT/host/windows/prebuilt/usb/AdbWinUsbApi.dll"
		echo "    SHA-256 $ADBWINUSBAPI_DLL_SHA256"
		echo "  $AOSP_DEVELOPMENT/host/windows/prebuilt/usb/AdbWinApi.def"
		echo "    SHA-256 $ADBWINAPI_DEF_SHA256"
		echo "  $AOSP_DEVELOPMENT/host/windows/usb/api/adb_api.h"
		echo "    SHA-256 $ADB_API_H_SHA256"
	fi
	if [ "$target" = arm64 ] || [ "$target" = x86_64 ]; then
		echo "mDNS 默认使用系统 Bonjour，可选 OpenScreen。"
	else
		echo "mDNS 使用内置 OpenScreen。"
	fi
	echo "未包含 fastdeploy。"
	echo "SHA-256 of $exe: $(sha256 "$prefix/$exe")"
} >"$prefix/构建信息.txt"
echo "adb $ANDROID_TOOLS_VERSION-$build is in $prefix"
