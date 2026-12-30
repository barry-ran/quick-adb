"""只在独立回环端口验证发布包内的 ADB，不复用或终止系统 ADB。"""

import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid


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


def announcement(instance, service, port):
    """打包一条仅指向本机的 DNS-SD 公告，附带解析地址所需的记录。"""
    def name(value):
        return b"".join(bytes([len(label)]) + label.encode("ascii")
                        for label in value.split(".")) + b"\0"

    def record(owner, kind, data):
        record_class = 1 if kind == 12 else 0x8001
        return owner + struct.pack("!HHIH", kind, record_class, 30, len(data)) + data

    domain = name(f"{service}.local")
    full = name(f"{instance}.{service}.local")
    host = name(f"{instance}.local")
    return (struct.pack("!6H", 0, 0x8400, 0, 1, 0, 3)
            + record(domain, 12, full)
            + record(full, 33, struct.pack("!HHH", 0, 0, port) + host)
            + record(full, 16, b"\x03v=1")
            + record(host, 1, socket.inet_aton("127.0.0.1")))


def stop_publisher(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def register_bonjour(stack, instance, services, port):
    """用系统 DNS-SD 客户端发布只对本机可见的服务及对应 A 记录。"""
    publishers = []
    for index, kind in enumerate(services):
        log = stack.enter_context(tempfile.TemporaryFile())
        host = f"{instance}-{index}.local."
        process = subprocess.Popen(
            ["/usr/bin/dns-sd", "-lo", "-P", instance, kind, "local.", str(port),
             host, "127.0.0.1", "v=1"],
            stdout=log, stderr=subprocess.STDOUT,
        )
        stack.callback(stop_publisher, process)
        publishers.append((kind, process, log))
    return publishers


def publisher_status(publishers):
    for kind, process, log in publishers:
        # 使用 pread，避免改变仍在输出日志的进程的文件偏移。
        details = os.pread(log.fileno(), 4096, 0).decode(errors="replace")
        print(f"Bonjour 注册 {kind}: {details}", flush=True)
        if process.poll() is not None:
            raise RuntimeError(f"DNS-SD 发布进程提前退出 {kind}: {process.returncode}")


def service_rows(data):
    # Bonjour 会在服务类型末尾附加点号。
    rows = set()
    for line in data.decode(errors="replace").splitlines():
        fields = line.split("\t")
        if len(fields) == 3:
            rows.add((fields[0], fields[1].rstrip("."), fields[2]))
    return rows


def check_mdns(exe, env, port, local_only):
    command = [exe, "-H", "127.0.0.1", "-P", str(port)]
    deadline = time.monotonic() + 10
    while not query(port, "host:mdns:check").startswith(b"mdns daemon version"):
        if time.monotonic() >= deadline:
            raise RuntimeError("mDNS 未就绪")
        time.sleep(0.2)
    status = subprocess.check_output([*command, "mdns", "check"], env=env, timeout=10)
    bonjour = sys.platform == "darwin"
    if not status.startswith(b"mdns daemon version") or (b"Openscreen" in status) == bonjour:
        raise RuntimeError(f"mdns check 返回异常 {status!r}")
    print(status.decode().strip(), flush=True)
    if bonjour and not local_only:
        # 检查系统默认浏览入口；测试服务的注册和浏览限定在同一个本机接口。
        subprocess.run([*command, "mdns", "services"], env=env, check=True,
                       stdout=subprocess.DEVNULL, timeout=10)
        return

    instance = "qm-test-" + uuid.uuid4().hex[:12]
    services = ("_adb._tcp", "_adb-tls-connect._tcp", "_adb-tls-pairing._tcp")
    with socket.socket() as listener, ExitStack() as stack:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        target = listener.getsockname()[1]
        if bonjour:
            publishers = register_bonjour(stack, instance, services, target)
        else:
            udp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 0)
            udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        expected = {(instance, kind, f"127.0.0.1:{target}") for kind in services}
        deadline = time.monotonic() + 12
        while True:
            if not bonjour:
                for kind in services:
                    udp.sendto(announcement(instance, kind, target), ("224.0.0.251", 5353))
            time.sleep(0.4)
            found = service_rows(query(port, "host:mdns:services"))
            if expected.issubset(found):
                break
            if time.monotonic() >= deadline:
                if bonjour:
                    publisher_status(publishers)
                actual = [row for row in found if row[0] == instance]
                raise RuntimeError(f"未发现测试服务 {expected.difference(found)}，实际 {actual}")
        if bonjour:
            publisher_status(publishers)
        listing = subprocess.check_output([*command, "mdns", "services"], env=env, timeout=10)
        if not expected.issubset(service_rows(listing)):
            raise RuntimeError("命令行未列出测试服务")
        if query(port, "host:devices-l"):
            raise RuntimeError("禁用自动连接时意外发现已连接设备")

        # 验证按服务名解析到随机端口，不伪装成已配对设备。
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            request = f"host:connect:{instance}._adb._tcp".encode("ascii")
            client.sendall(f"{len(request):04x}".encode("ascii") + request)
            incoming, _ = listener.accept()
            with incoming:
                incoming.settimeout(5)
                with incoming.makefile("rb") as stream:
                    if stream.read(4) != b"CNXN":
                        raise RuntimeError("未收到 ADB 连接请求")
    backend = "Bonjour 本机注册" if bonjour else "OpenScreen 本机组播"
    print(f"已验证 mDNS 检查、三种服务公告、命令行枚举和按名称连接，后端 {backend}")


def check(exe, commit, mdns, local_only=False):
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
                   ADB_EMU="0", ADB_USB="0", ADB_MDNS_AUTO_CONNECT="0")
        env.pop("ADB_MDNS_LOCAL_ONLY", None)
        if local_only:
            env.update(ADB_MDNS_LOCAL_ONLY="1", ADB_TRACE="transport")
        if mdns:
            env.pop("ADB_MDNS", None)
            env.pop("ADB_MDNS_OPENSCREEN", None)
        else:
            env["ADB_MDNS"] = "0"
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
            if mdns:
                check_mdns(exe, env, port, local_only)
            elif b"disabled" not in query(port, "host:mdns:check"):
                raise RuntimeError("ADB_MDNS=0 未生效")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            log.seek(0)
            lines = log.read().decode(errors="replace").splitlines()
            events = [line for line in lines if "mdns" in line.lower() or "Bonjour" in line
                      or "DNSService" in line or "qm-test-" in line]
            print("\n".join(events[-40:] if events else lines[-10:]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("commit")
    args = parser.parse_args()
    executable = args.directory.resolve() / ("adb.exe" if os.name == "nt" else "adb")
    check(executable, args.commit, mdns=False)
    check(executable, args.commit, mdns=True)
    if sys.platform == "darwin":
        check(executable, args.commit, mdns=True, local_only=True)
