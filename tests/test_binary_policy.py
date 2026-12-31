"""用构造的文件头和工具输出验证发布检查的拒绝路径。"""

import struct
import unittest
from unittest.mock import patch

from binary_policy import check_elf, check_macos, check_pe


def windows_header():
    data = bytearray(512)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    struct.pack_into("<4sHHIIIHH", data, 128, b"PE\0\0", 0x14C, 3, 0, 0, 0, 224, 0x122)
    struct.pack_into("<H", data, 152, 0x10B)
    struct.pack_into("<6H", data, 192, 6, 0, 0, 0, 6, 0)
    struct.pack_into("<HH4I", data, 220, 3, 0x8140, 1048576, 4096, 1048576, 4096)
    return data


ELF_REPORT = """
Class: ELF64
Machine: Advanced Micro Devices X86-64
Type: DYN (Position-Independent Executable file)
[Requesting program interpreter: /lib64/ld-linux-x86-64.so.2]
GNU_STACK 0x0 0x0 0x0 0x0 0x0 RW 0x10
GNU_RELRO
(FLAGS) BIND_NOW
(NEEDED) Shared library: [libc.so.6]
Name: GLIBC_2.17
"""


class BinaryPolicyTest(unittest.TestCase):
    def test_windows(self):
        check_pe(windows_header())
        for offset, value in ((132, 0x8664), (150, 0x102), (152, 0x20B),
                              (222, 0x140), (222, 0x8100), (222, 0x8040),
                              (224, 2097152), (228, 8192), (232, 2097152), (236, 8192)):
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                data = windows_header()
                struct.pack_into("<I" if offset >= 224 else "<H", data, offset, value)
                check_pe(data)

    def test_linux(self):
        check_elf(ELF_REPORT)
        for old, new in (("DYN", "EXEC"), ("ld-linux", "ld-musl"), ("RW ", "RWE "),
                         ("BIND_NOW", ""), ("GLIBC_2.17", "GLIBC_2.39"),
                         ("libc.so.6", "libstdc++.so.6")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                check_elf(ELF_REPORT.replace(old, new))

    @patch("binary_policy.run")
    def test_macos(self, run):
        def outputs(arm_version):
            return ["x86_64 arm64", "", "PIE", "cmd LC_VERSION_MIN_MACOSX\ncmdsize 16\nversion 10.13",
                    "adb:\n /usr/lib/libSystem.B.dylib", "PIE",
                    f"cmd LC_BUILD_VERSION\ncmdsize 32\nplatform 1\nminos {arm_version}",
                    "adb:\n /usr/lib/libSystem.B.dylib"]
        run.side_effect = outputs("11.0")
        check_macos("adb", "10.13")
        run.side_effect = outputs("12.0")
        with self.assertRaises(ValueError):
            check_macos("adb", "10.13")


if __name__ == "__main__":
    unittest.main()
