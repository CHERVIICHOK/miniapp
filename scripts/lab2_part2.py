import argparse
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener


BASE_URL = "http://127.0.0.1:8082"
MIB = 1024 * 1024


def request(opener, path):
    started = monotonic()

    try:
        with opener.open(BASE_URL + path, timeout=2) as response:
            response.read()
            status = str(response.status)
    except HTTPError as exc:
        status = str(exc.code)
        exc.close()
    except OSError as exc:
        status = type(exc).__name__

    return status, (monotonic() - started) * 1000


def load(workers, seconds):
    started = monotonic()
    deadline = started + seconds

    def load_worker():
        opener = build_opener(ProxyHandler({}))
        results = []
        while monotonic() < deadline:
            results.append(request(opener, "/api/products"))
        return results

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = [
            result
            for client_results in pool.map(lambda _: load_worker(), range(workers))
            for result in client_results
        ]

    elapsed = monotonic() - started
    counts = {}
    latencies = []

    for status, latency in results:
        counts[status] = counts.get(status, 0) + 1
        latencies.append(latency)

    latencies.sort()
    p95 = latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else 0
    ok = counts.get("200", 0)

    print(f"workers={workers} elapsed_s={elapsed:.3f}")
    print(f"requests={len(results)} ok={ok} errors={len(results) - ok}")
    print(f"requests_per_s={len(results) / elapsed:.2f} p95_ms={p95:.2f}")
    print(f"statuses={counts}")


def watch(seconds):
    deadline = monotonic() + seconds

    def watch_path(path):
        opener = build_opener(ProxyHandler({}))

        while monotonic() < deadline:
            status, latency = request(opener, path)
            timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")

            print(f"{timestamp} {path} {status} {latency:.0f} ms", flush=True)

            sleep(0.2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for _ in pool.map(watch_path, ("/", "/api/health")):
            pass


def memory_probe(mib, hold):
    blocks = []
    allocated = 0

    while allocated < mib:
        step = min(4, mib - allocated)

        block = bytearray(step * MIB)
        block[::4096] = b"\x01" * (len(block) // 4096)
        blocks.append(block)

        allocated += step

        print(f"allocated_mib={allocated}", flush=True)

        sleep(0.15)

    print(f"holding_mib={allocated} seconds={hold}", flush=True)
    sleep(hold)
    print("memory_probe_complete", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="operation", required=True)

    load_parser = subcommands.add_parser("load")
    load_parser.add_argument("--workers", type=int, choices=range(1, 17), default=8)
    load_parser.add_argument("--seconds", type=int, choices=range(1, 61), default=30)

    watch_parser = subcommands.add_parser("watch")
    watch_parser.add_argument("--seconds", type=int, choices=range(1, 31), default=15)

    memory_parser = subcommands.add_parser("memory")
    memory_parser.add_argument("--mib", type=int, choices=range(1, 193), default=192)
    memory_parser.add_argument("--hold", type=int, choices=range(1, 16), default=8)

    args = parser.parse_args()

    if args.operation == "load":
        load(args.workers, args.seconds)
    elif args.operation == "watch":
        watch(args.seconds)
    else:
        memory_probe(args.mib, args.hold)


if __name__ == "__main__":
    main()
