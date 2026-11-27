"""DNS resolution-time benchmark (CSE434P CIA 1, Component 2, Topic 7).

Sends raw DNS queries over UDP (stdlib only) to several resolvers and records
how long each answer takes. Two experiments:

  WARM  - popular domains that every big resolver already has cached.
          Time ~= network round trip to the resolver (cache hit).
  COLD  - a never-seen random label under a real domain
          (e.g. x7f3k9qa.github.com). It cannot be in any cache, so the
          resolver must go and ask the authoritative servers (cache miss).
          The answer is NXDOMAIN; we are timing the work, not the result.

Servers are queried in a random order each round so slow periods of the
Wi-Fi do not unfairly hit one server.

Run:  python -I dns_bench.py            (writes results.csv next to itself)
"""
import csv
import os
import random
import socket
import string
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

SERVERS = {
    "Campus (default)": "172.16.32.211",
    "Google": "8.8.8.8",
    "Cloudflare": "1.1.1.1",
    "Quad9": "9.9.9.9",
    "OpenDNS": "208.67.222.222",
}

WARM_DOMAINS = [
    "google.com", "youtube.com", "wikipedia.org", "amazon.com", "github.com",
    "microsoft.com", "netflix.com", "linkedin.com", "apple.com", "bbc.com",
]
COLD_DOMAINS = ["google.com", "wikipedia.org", "amazon.com", "github.com", "bbc.com"]

WARM_ROUNDS = 10      # per domain, after one discarded warm-up pass
COLD_ROUNDS = 8       # per domain, each with a fresh random label
TIMEOUT_S = 3.0
GAP_S = 0.05          # pause between queries so we are not a burst


def build_query(name: str, qtype: int = 1) -> tuple[bytes, int]:
    qid = random.randrange(0, 65536)
    header = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)  # RD=1, 1 question
    qname = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    return header + qname + struct.pack(">HH", qtype, 1), qid


def query(server_ip: str, name: str) -> tuple[float | None, str]:
    """Return (milliseconds or None on timeout, status text)."""
    packet, qid = build_query(name)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(TIMEOUT_S)
    try:
        start = time.perf_counter()
        sock.sendto(packet, (server_ip, 53))
        while True:
            data, _ = sock.recvfrom(4096)
            elapsed = (time.perf_counter() - start) * 1000.0
            if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == qid:
                break
        rcode = data[3] & 0x0F
        answers = struct.unpack(">H", data[6:8])[0]
        status = {0: "NOERROR", 3: "NXDOMAIN", 2: "SERVFAIL", 5: "REFUSED"}.get(rcode, f"RCODE{rcode}")
        if rcode == 0 and answers == 0:
            status = "NODATA"
        return elapsed, status
    except socket.timeout:
        return None, "TIMEOUT"
    finally:
        sock.close()


def rand_label() -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=12))


def main() -> int:
    random.seed()
    names = list(SERVERS)
    rows = []

    # Quick reachability check so we fail loudly rather than record 700 timeouts.
    for label, ip in SERVERS.items():
        ms, status = query(ip, "example.com")
        print(f"reachability {label:18s} {ip:16s} {status} {ms and round(ms, 1)} ms")
        if ms is None:
            print("  -> unreachable, aborting")
            return 1

    print("warm-up pass (discarded) ...")
    for d in WARM_DOMAINS:
        for label in names:
            query(SERVERS[label], d)
            time.sleep(GAP_S)

    print("WARM experiment ...")
    for rnd in range(1, WARM_ROUNDS + 1):
        for d in WARM_DOMAINS:
            order = names[:]
            random.shuffle(order)
            for label in order:
                ms, status = query(SERVERS[label], d)
                rows.append([time.strftime("%H:%M:%S"), "warm", label, d, rnd,
                             "" if ms is None else f"{ms:.3f}", status])
                time.sleep(GAP_S)
        print(f"  round {rnd}/{WARM_ROUNDS}")

    print("COLD experiment ...")
    for rnd in range(1, COLD_ROUNDS + 1):
        for d in COLD_DOMAINS:
            order = names[:]
            random.shuffle(order)
            for label in order:
                fqdn = f"{rand_label()}.{d}"   # fresh name per server: no shared caches
                ms, status = query(SERVERS[label], fqdn)
                rows.append([time.strftime("%H:%M:%S"), "cold", label, d, rnd,
                             "" if ms is None else f"{ms:.3f}", status])
                time.sleep(GAP_S)
        print(f"  round {rnd}/{COLD_ROUNDS}")

    out = os.path.join(HERE, "results.csv")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "test", "server", "domain", "round", "ms", "status"])
        w.writerows(rows)
    print(f"wrote {len(rows)} measurements to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
