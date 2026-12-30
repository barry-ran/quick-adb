"""只在独立回环端口验证发布包内的 ADB，不复用或终止系统 ADB。"""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time


def query(port, service):
    with socket.create_connection(("127.0.0.1", port), timeout=8) as connection:
        request = service.encode("ascii")
        connection.sendall(f"{len(request):04x}".encode("ascii") + request)
        with connection.makefile("rb") as stream:
            status = stream.read(4)
            size = int(stream.read(4), 16)
            body = stream.read(size)
            if status != b"OKAY" or len(body) != size:
                raise RuntimeError(f"{service}: {status!r} {body!r}")
            return body


def check(exe, commit):
    build = "qm.dev"
    if os.environ.get("GITHUB_REF_TYPE") == "tag":
        build = os.environ["GITHUB_REF_NAME"].removeprefix("34.0.4-")
    version = f"{build}+{commit[:12]}"
    info = (exe.parent / "构建信息.txt").read_text(encoding="utf-8")
    if commit not in info or not (exe.parent / "NOTICE.txt").stat().st_size:
        raise RuntimeError("包内构建信息或许可证不完整")
    if os.name == "nt":
        for lib in ("AdbWinApi.dll", "AdbWinUsbApi.dll"):
            if not (exe.parent / lib).stat().st_size:
                raise RuntimeError(f"{lib} 为空")

    with tempfile.TemporaryDirectory() as home, tempfile.TemporaryFile() as log:
        env = os.environ.copy()
        for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_ADDRESS"):
            env.pop(key, None)
        env.update(HOME=home, USERPROFILE=home, ANDROID_USER_HOME=home,
                   ADB_EMU="0", ADB_USB="0", ADB_MDNS="0")
        output = subprocess.check_output([exe, "version"], env=env, text=True, timeout=15)
        print(output, flush=True)
        if f"Version 34.0.4-{version}" not in output.splitlines():
            raise RuntimeError("客户端版本与构建提交不匹配")

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        # socket_spec.cpp 只将 localhost 或省略主机的地址识别为 IPv4 回环监听。
        address = f"tcp:localhost:{port}"
        proc = subprocess.Popen([exe, "-L", address, "server", "nodaemon"],
                                env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while proc.poll() is None:
                try:
                    response = query(port, "host:version")
                    break
                except ConnectionRefusedError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("等待 ADB Server 超时") from None
                    time.sleep(0.2)
            else:
                raise RuntimeError(f"服务提前退出，退出码 {proc.returncode}")
            if int(response, 16) != 41:
                raise RuntimeError(f"ADB 协议版本异常 {response!r}")
            # 34.0.4 没有 server-status，检查服务端实际返回的协议能力。
            if b"shell_v2" not in query(port, "host:host-features").split(b","):
                raise RuntimeError("服务端未报告 shell_v2 能力")
            for service in ("host:devices-l", "host:track-devices-l"):
                if query(port, service):
                    raise RuntimeError(f"隔离服务意外发现设备 {service}")
            print("已验证客户端、服务端、设备枚举和设备变化订阅")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            log.seek(0)
            print(log.read().decode(errors="replace")[-3000:])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("commit")
    args = parser.parse_args()
    check(args.directory.resolve() / ("adb.exe" if os.name == "nt" else "adb"), args.commit)
