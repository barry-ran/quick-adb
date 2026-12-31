"""Exercise the packaged host on loopback, without using the system ADB server."""
import argparse
import asyncio as aio
from contextlib import AsyncExitStack, asynccontextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import statistics
import struct
import subprocess
import tempfile
import time

HOST = "127.0.0.1"
HEADER = struct.Struct("<6I")
TOKEN = struct.Struct(">IIQ")
LIMIT = 1024 * 1024
clock = time.perf_counter_ns


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def packet(command, local, remote, payload=b""):
    code = int.from_bytes(command, "little")
    return HEADER.pack(code, local, remote, len(payload), 0, code ^ 0xffffffff) + payload


async def receive(reader):
    code, local, remote, length, _, magic = HEADER.unpack(await reader.readexactly(24))
    require(code ^ magic == 0xffffffff and length <= LIMIT, "invalid ADB header")
    return code.to_bytes(4, "little"), local, remote, await reader.readexactly(length)


async def string(reader):
    return await reader.readexactly(int(await reader.readexactly(4), 16))


async def command(reader, writer, request):
    data = request.encode()
    writer.write(f"{len(data):04x}".encode() + data)
    status = await reader.readexactly(4)
    if status == b"FAIL":
        raise RuntimeError(f"{request}: {await string(reader)!r}")
    require(status == b"OKAY", f"unexpected status {status!r}")


async def query(port, request):
    reader, writer = await aio.open_connection(HOST, port)
    try:
        await command(reader, writer, request)
        result = await string(reader)
        require(not await reader.read(1), "trailing host reply")
        return result
    finally:
        writer.close()


@asynccontextmanager
async def server(exe, trace):
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    require(port != 5037, "reserved port")
    with tempfile.TemporaryDirectory() as home, open(Path(home) / "trace.log", "wb") as log:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ADB_", "ANDROID_ADB_"))}
        env.update(HOME=home, USERPROFILE=home, ANDROID_USER_HOME=home,
                   ADB_USB="0", ADB_EMU="0", ADB_MDNS="0", ADB_MDNS_AUTO_CONNECT="0")
        if trace:
            env["ADB_TRACE"] = "fdevent"
        proc = subprocess.Popen([str(exe), "-L", f"tcp:localhost:{port}", "server", "nodaemon"],
                                env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(100):
                require(proc.poll() is None, f"server exited: {proc.returncode}")
                try:
                    version = await aio.wait_for(query(port, "host:version"), 5)
                    break
                except ConnectionRefusedError:
                    await aio.sleep(.1)
            else:
                raise TimeoutError("server startup")
            require(int(version, 16) == 41, "wrong protocol")
            require(not await aio.wait_for(query(port, "host:devices"), 5), "unexpected devices")
            yield port, log, proc
            require(proc.poll() is None, f"server exited: {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


class Device:
    def __init__(self, index):
        self.index = index
        self.writers = []
        self.control = bytearray()

    def close(self):
        for writer in self.writers:
            writer.close()
        self.writers.clear()

    @asynccontextmanager
    async def listener(self):
        queue = aio.Queue()

        def accept(reader, writer):
            self.writers.append(writer)
            queue.put_nowait((reader, writer))

        listener = await aio.start_server(accept, HOST, 0)
        try:
            yield listener.sockets[0].getsockname()[1], queue
        finally:
            # Active transports outlive the listening socket.
            listener.close()

    async def connect(self, port, endpoint):
        number, queue = endpoint
        self.serial = f"{HOST}:{number}"

        async def handshake():
            self.reader, self.wire = await queue.get()
            cmd, _, maximum, _ = await receive(self.reader)
            require(cmd == b"CNXN" and maximum >= LIMIT, "unexpected handshake")
            self.send(b"CNXN", 0x01000001, LIMIT, b"device::ro.product.model=QM;features=;\x00")

        async def register():
            result = await query(port, f"host:connect:{self.serial}")
            require(result.startswith(b"connected to"), f"host:connect failed: {result!r}")

        # Report a rejected host:connect immediately instead of waiting for a missing CNXN.
        tasks = [aio.create_task(fn()) for fn in (handshake, register)]
        try:
            await aio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await aio.gather(*tasks, return_exceptions=True)

    async def tunnel(self, port):
        self.name = f"localabstract:scrcpy_{self.index:08x}"
        async with self.listener() as (target, incoming):
            await self.reverse(port, self.serial, f"forward:{self.name};tcp:{target}")
            for local in (1, 2):
                self.send(b"OPEN", local, 0, f"tcp:{target}\x00".encode())
                cmd, remote, dest, _ = await receive(self.reader)
                require(cmd == b"OKAY" and dest == local, "reverse open failed")
                self.attach(local, remote, await incoming.get())
            await self.reverse(port, self.serial, f"killforward:{self.name}")

    async def reverse(self, port, serial, operation):
        reader, writer = await aio.open_connection(HOST, port)
        try:
            await command(reader, writer, f"host:transport:{serial}")
            service = f"reverse:{operation}"
            request = aio.create_task(command(reader, writer, service))
            try:
                cmd, remote, _, data = await receive(self.reader)
                require(cmd == b"OPEN" and data.rstrip(b"\x00").decode() == service, "bad reverse")
                self.send(b"OKAY", 3, remote)
                await request
                self.send(b"WRTE", 3, remote, b"OKAY")
                require(await reader.readexactly(4) == b"OKAY", "reverse rejected")
                require((await receive(self.reader))[0] == b"OKAY", "reverse ack missing")
                self.send(b"CLSE", 3, remote)
                require((await receive(self.reader))[0] == b"CLSE", "reverse close missing")
                require(not await reader.read(1), "trailing reverse reply")
            finally:
                request.cancel()
                await aio.gather(request, return_exceptions=True)
        finally:
            writer.close()

    def attach(self, local, remote, client):
        if local == 1:
            self.video_id, (self.video, _) = remote, client
        else:
            self.control_id, (_, self.host) = remote, client

    def send(self, *args):
        self.wire.write(packet(*args))

    async def reply(self, token, data, chunk):
        while len(self.control) < len(token):
            cmd, remote, local, payload = await receive(self.reader)
            require((cmd, remote, local) == (b"WRTE", self.control_id, 2), "bad control stream")
            self.control.extend(payload)
            self.send(b"OKAY", 2, remote)
        require(self.control == token, "wrong command or sequence")
        self.control.clear()
        arrived = clock()
        await self.transmit(token, data, chunk)
        return arrived

    async def transmit(self, token, data, chunk):
        frame = token + data
        for start in range(0, len(frame), chunk):
            self.send(b"WRTE", 1, self.video_id, frame[start:start + chunk])
            cmd, remote, local, _ = await receive(self.reader)
            require((cmd, remote, local) == (b"OKAY", self.video_id, 1), "bad video ack")

    async def read(self, token, data):
        require(await self.video.readexactly(len(token)) == token, "wrong response or sequence")
        first = clock()
        body = await self.video.readexactly(len(data))
        end = clock()
        require(body == data, "corrupt frame")
        return first, end


def percentile(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1]


def metrics(rows):
    result = {}
    for key in ("send", "control", "first", "total", "scheduled"):
        if key not in rows[0]:
            continue
        values = [r[key] for r in rows]
        for pct in (50, 95, 99, 100):
            result[f"{key}P{pct}Ms"] = round(percentile(values, pct / 100), 3)
    return result


async def burst(devices, seq, data, chunk, due):
    tokens = [TOKEN.pack(d.index, seq, 0x514d54455354) for d in devices]
    start = clock()
    for d, token in zip(devices, tokens):
        d.host.write(token)
    sent = clock()
    jobs = [d.reply(t, data, chunk) for d, t in zip(devices, tokens)]
    jobs.extend(d.read(t, data) for d, t in zip(devices, tokens))
    results = await aio.gather(*jobs)
    rows = []
    for d, arrived, (first, end) in zip(devices, results, results[len(devices):]):
        rows.append(dict(seq=seq, device=d.index, send=(sent-start)/1e6,
                         control=(arrived-start)/1e6, first=(first-start)/1e6,
                         total=(end-start)/1e6, scheduled=(end-due)/1e6))
    return rows



async def run(exe, count, bursts, trace=False, interleaved=False):
    devices = [Device(i) for i in range(count)]
    data = bytes(range(256)) * 64
    async with server(exe, trace) as (port, log, proc):
        try:
            # ADB uses host:port as the serial. POSIX can reassign a closed listening
            # port while its accepted socket is still alive. Reserve every device's
            # listener until all registrations finish, then release before timing.
            async with AsyncExitStack() as listeners:
                endpoints = [await listeners.enter_async_context(d.listener()) for d in devices]
                require(len({p for p, _ in endpoints}) == count, "duplicate mock serial")
                for device, endpoint in zip(devices, endpoints):
                    try:
                        await aio.wait_for(device.connect(port, endpoint), 15)
                        if interleaved:
                            await aio.wait_for(device.tunnel(port), 15)
                    except Exception as exc:
                        raise RuntimeError(f"device {device.index+1}/{count}, port {endpoint[0]}, "
                                           f"server exit {proc.poll()}: {exc!r}") from exc
            # Legacy POSIX connect uses fd_set. Register the same transports first
            # on both builds so the baseline can reach the 500-device timing phase.
            if not interleaved:
                for device in devices:
                    await aio.wait_for(device.tunnel(port), 15)
            online = (await aio.wait_for(query(port, "host:devices"), 10)).splitlines()
            require(sorted(online) == sorted(f"{d.serial}\tdevice".encode() for d in devices),
                    "wrong inventory")
            await aio.wait_for(burst(devices, 0, data, 65536, clock()), 30)
            offset = os.fstat(log.fileno()).st_size
            samples = []
            origin = clock()
            for seq in range(1, bursts + 1):
                due = origin + (seq - 1) * 200_000_000
                await aio.sleep(max(0, (due - clock()) / 1e9))
                samples.extend(await aio.wait_for(burst(devices, seq, data, 65536, due), 30))
            require(len(samples) == count * bursts, "missing replies")
            result = dict(verified=len(samples), **metrics(samples))
            if trace:
                await aio.sleep(.05)
                end = os.fstat(log.fileno()).st_size
                # Do not seek the server's output handle while it is writing.
                with open(log.name, "rb") as snapshot:
                    snapshot.seek(offset)
                    section = snapshot.read(end - offset)
                    matches = re.findall(rb"host batch: ready=(\d+) dispatched=(\d+)", section)
                batches = [(int(n), int(k)) for n, k in matches]
                require(batches and all(0 < k <= min(n, 32) for n, k in batches), "bad batch log")
                result["max_callbacks"] = max(k for _, k in batches)
                require(result["max_callbacks"] > 1, "no batch dispatched multiple callbacks")
            return result
        finally:
            for device in devices:
                device.close()
            await aio.sleep(0)


def identify(folder):
    exe = (folder / ("adb.exe" if os.name == "nt" else "adb")).resolve(strict=True)
    version = subprocess.check_output([str(exe), "version"], timeout=10).decode().splitlines()[1]
    return exe, dict(version=version, sha256=hashlib.sha256(exe.read_bytes()).hexdigest())


async def wait_for_ports():
    # A 500-device round opens thousands of short-lived loopback connections.
    # Never include the wait in timing or change system-wide TCP configuration.
    if os.name != "nt":
        return
    netstat = Path(os.environ["SystemRoot"]) / "System32" / "netstat.exe"
    for _ in range(48):
        output = subprocess.check_output([str(netstat), "-an", "-p", "tcp"], timeout=15)
        if sum(b"127.0.0.1:" in line and b"TIME_WAIT" in line
               for line in output.splitlines()) < 14000:
            return
        await aio.sleep(5)
    raise TimeoutError("loopback ports still under pressure")


async def main(args):
    if os.name != "nt":
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = max(1024, args.devices * 5 + 128)
        if soft != resource.RLIM_INFINITY and soft < target:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))

    candidate, new = identify(args.directory)
    await wait_for_ports()
    smoke = await run(candidate, 64, 2, trace=True)
    print("Batch smoke:", new["version"], smoke["verified"], smoke["max_callbacks"], flush=True)
    if not args.baseline:
        return

    if os.name != "nt":
        # Independent gate: the candidate must also support the normal order,
        # where late TCP connects see fds above FD_SETSIZE. Never count this as A/B.
        result = await run(candidate, args.devices, 1, interleaved=True)
        print("Interleaved candidate verified:", result["verified"], flush=True)

    baseline, old = identify(args.baseline)
    require(old["sha256"] != new["sha256"], "identical executables")
    report = dict(setup="transports-first", devices=args.devices, bursts=args.bursts, baseline=old, candidate=new, runs=[])
    for i in range(args.repeat):
        pair = [("baseline", baseline), ("candidate", candidate)]
        for label, exe in (pair if i % 2 == 0 else reversed(pair)):
            await wait_for_ports()
            print("Starting", label, i+1, args.devices, flush=True)
            try:
                result = await run(exe, args.devices, args.bursts)
            except Exception as exc:
                report["failure"] = dict(pair=i+1, build=label, reason=repr(exc))
                args.output.write_text(json.dumps(report, indent=2), encoding="utf8")
                raise
            report["runs"].append(dict(pair=i+1, build=label, **result))
            print(label, i+1, "control/total P95 ms:", result["controlP95Ms"],
                  result["totalP95Ms"], flush=True)
            args.output.write_text(json.dumps(report, indent=2), encoding="utf8")
    for metric in ("controlP95Ms", "totalP95Ms", "scheduledP95Ms"):
        medians = [statistics.median(r[metric] for r in report["runs"] if r["build"] == label)
                   for label in ("baseline", "candidate")]
        print(metric, "baseline/candidate:", *medians)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--output", type=Path, default=Path("dispatch.json"))
    parser.add_argument("--devices", type=int, default=500)
    parser.add_argument("--bursts", type=int, default=10)
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    if not (1 <= args.devices <= 500 and 1 <= args.bursts <= 100 and 1 <= args.repeat <= 10):
        parser.error("devices 1..500, bursts 1..100, repeat 1..10")
    if args.baseline and args.output.exists():
        parser.error("choose a new output file")
    aio.run(main(args))
