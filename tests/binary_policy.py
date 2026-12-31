"""检查解压后的 ADB。任何不符合发布基线的属性都必须使任务失败。"""

import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args):
    return subprocess.check_output(args, text=True, env={**os.environ, "LC_ALL": "C"})


def check_pe(data):
    # PE32 的栈和堆字段是四个连续的 DWORD，PE32+ 的布局不同。
    require(data[:2] == b"MZ", "无效的 DOS 文件头")
    pe, = struct.unpack_from("<I", data, 0x3C)
    signature, machine, _, _, _, _, size, flags = struct.unpack_from("<4sHHIIIHH", data, pe)
    opt = pe + 24
    require(signature == b"PE\0\0" and machine == 0x14C, "目标必须是 Windows x86")
    require(size >= 96 and len(data) >= opt + size and data[opt:opt + 2] == b"\x0b\x01",
            "需要完整 PE32 可选头")
    require(flags & 0x02 and not flags & 0x2000, "目标必须是可执行程序")
    require(flags & 0x20, "未启用 LARGEADDRESSAWARE")
    require(not flags & 0x01, "重定位信息已剥离")
    os_major, os_minor, _, _, sub_major, sub_minor = struct.unpack_from("<6H", data, opt + 40)
    subsystem, dll_flags = struct.unpack_from("<HH", data, opt + 68)
    require(subsystem == 3 and (os_major, os_minor, sub_major, sub_minor) == (6, 0, 6, 0),
            f"系统或子系统不符: {os_major}.{os_minor} / {sub_major}.{sub_minor}, {subsystem}")
    for mask, feature in ((0x40, "ASLR"), (0x100, "DEP"), (0x8000, "TSAWARE")):
        require(dll_flags & mask, f"未启用 {feature}")
    reserve, commit, heap, initial = struct.unpack_from("<4I", data, opt + 72)
    require((reserve, commit) == (1048576, 4096), f"线程栈预留/提交异常: {reserve}/{commit}")
    require((heap, initial) == (1048576, 4096), f"堆预留/提交异常: {heap}/{initial}")
    print(f"Windows x86: LAA ASLR DEP TSAWARE, stack={reserve}/{commit}, heap={heap}/{initial}")


def check_windows(exe):
    check_pe(exe.read_bytes())
    # 两个分支均由构建脚本锁定这两份 AOSP USB 库，在最终包上再校验一次。
    script = (Path(__file__).resolve().parents[1] / "scripts/build.sh").read_text(encoding="utf-8")
    for lib in ("AdbWinApi", "AdbWinUsbApi"):
        expected = re.search(rf"^{lib.upper()}_DLL_SHA256=([a-f0-9]{{64}})$", script, re.M)
        data = (exe.parent / (lib + ".dll")).read_bytes()
        require(expected and hashlib.sha256(data).hexdigest() == expected[1], f"{lib}.dll 摘要异常")


def check_elf(report):
    require(re.search(r"Class:\s+ELF64\b", report) and re.search(r"Machine:.*X86-64", report),
            "目标必须是 Linux x86_64")
    require(re.search(r"Type:\s+DYN\b", report) and
            "Requesting program interpreter: /lib64/ld-linux-x86-64.so.2]" in report,
            "需要 glibc 动态加载的 PIE 可执行程序")
    require("GNU_RELRO" in report and "BIND_NOW" in report, "未启用完整 RELRO")
    require(re.search(r"GNU_STACK[^\n]*\sRW\s", report), "需要不可执行栈")
    require(not re.search(r"\((?:RUNPATH|RPATH|TEXTREL)\)", report), "包含非预期的加载路径或文本重定位")
    libs = set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", report))
    allowed = {"libc.so.6", "libm.so.6", "libdl.so.2", "libpthread.so.0",
               "librt.so.1", "libgcc_s.so.1", "ld-linux-x86-64.so.2"}
    require("libc.so.6" in libs and not libs - allowed, f"Linux 动态依赖异常: {sorted(libs)}")
    versions = [tuple(map(int, v.split("."))) for v in re.findall(r"Name: GLIBC_([0-9.]+)", report)]
    require(versions and max(versions) <= (2, 17), f"glibc 依赖超出支持范围: {sorted(versions)}")
    print(f"Linux x86_64: PIE RELRO NX, GLIBC_{'.'.join(map(str, max(versions)))}, {sorted(libs)}")


def check_macos(exe, intel):
    require(set(run("lipo", "-archs", exe).split()) == {"x86_64", "arm64"}, "macOS 通用包架构异常")
    run("codesign", "--verify", "--all-architectures", exe)
    for arch, target in (("x86_64", intel), ("arm64", "11.0")):
        prefix = ("otool", "-arch", arch)
        require("PIE" in run(*prefix, "-hv", exe).split(), f"{arch} 未启用 PIE")
        commands = run(*prefix, "-l", exe)
        match = re.search(r"cmd LC_(?:BUILD_VERSION|VERSION_MIN_MACOSX)\b[^\n]*\n"
                          r"(?:[^\n]*\n){1,3}?\s*(?:minos|version)\s+([0-9.]+)", commands)
        require(match and match[1] == target, f"{arch} 部署目标应为 {target}，实际 {match and match[1]}")
        libs = [line.split()[0] for line in run(*prefix, "-L", exe).splitlines()[1:] if line.strip()]
        require(libs and all(lib.startswith(("/usr/lib/", "/System/Library/")) for lib in libs),
                f"{arch} 动态依赖异常: {libs}")
        print(f"macOS {arch}: PIE, min={target}, signature verified")


def check_package(exe, commit, intel):
    info = (exe.parent / "构建信息.txt").read_text(encoding="utf-8")
    revisions = re.findall(r"^源码提交 (.+)$", info, re.M)
    require(re.fullmatch("[0-9a-f]{40}", commit) and set(revisions) == {commit},
            "包内源码提交与工作流不符")
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    lines = info.splitlines()
    expected = f"{digest}  adb" if sys.platform == "darwin" else f"SHA-256 of {exe.name}: {digest}"
    require(expected in lines, "ADB 文件摘要不匹配")
    if sys.platform == "win32":
        check_windows(exe)
    elif sys.platform == "linux":
        check_elf(run("readelf", "-WhldV", exe))
    elif sys.platform == "darwin":
        check_macos(exe, intel)
    else:
        raise RuntimeError(f"未知系统 {sys.platform}")
