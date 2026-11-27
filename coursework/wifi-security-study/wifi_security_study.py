"""Wireless-security practices study (CSE434P CIA 1 Component 2, Topic 15).

Three passive / local experiments, stdlib only, nothing is attacked:

  A. LINK AUDIT      what protection the current Wi-Fi link reports (netsh, read-only).
                     SSID / BSSID / profile name are deliberately NOT recorded.
  B. PASSPHRASE COST time WPA2-PSK key derivation (PBKDF2-HMAC-SHA1, 4096 rounds, 32 bytes)
                     on this machine, verify it against the IEEE 802.11i test vector, then
                     compute exhaustive-search times for different passphrase styles.
  C. BEYOND THE RADIO  Wi-Fi encryption ends at the access point. Do public sites enforce
                     HTTPS / TLS 1.3 / HSTS, and is encrypted DNS (DoT) reachable from here?

Run:  python -I wifi_security_study.py   -> results.json
"""
import hashlib
import http.client
import json
import multiprocessing as mp
import os
import random
import socket
import ssl
import statistics as st
import struct
import subprocess
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------------ A. link audit
def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, shell=False, timeout=60).stdout


def link_audit():
    out = {}
    iface = run(["netsh", "wlan", "show", "interfaces"])
    for line in iface.splitlines():
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        if k in ("State", "Radio type", "Authentication", "Cipher", "Band", "Network type"):
            out[k] = v
    scan = run(["netsh", "wlan", "show", "networks", "mode=bssid"])
    out["visible_networks"] = sum(1 for l in scan.splitlines() if l.strip().startswith("SSID ") and "BSSID" not in l)
    for line in scan.splitlines():
        if line.strip().startswith("Radio type"):
            out["AP radio type"] = line.split(":", 1)[1].strip()
            break
    fw = run(["powershell", "-NoProfile", "-Command",
              "Get-NetFirewallProfile | Select-Object Name,Enabled | ConvertTo-Json -Compress"])
    try:
        out["firewall"] = {p["Name"]: bool(p["Enabled"]) for p in json.loads(fw)}
    except Exception:
        out["firewall"] = {}
    return out


# ------------------------------------------------------------------ B. passphrase cost
def pmk(passphrase: bytes, ssid: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha1", passphrase, ssid, 4096, 32)


def _bench(n):
    t = time.perf_counter()
    for i in range(n):
        pmk(b"candidate%06d" % i, b"benchmark-ssid")
    return time.perf_counter() - t


def passphrase_bench():
    vector_ok = pmk(b"password", b"IEEE").hex() == \
        "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e"
    n = 400
    single = n / _bench(n)
    cores = os.cpu_count() or 1
    with mp.Pool(cores) as pool:
        pool.map(_bench, [20] * cores)                       # warm the workers
        t = time.perf_counter()
        pool.map(_bench, [n] * cores)
        multi = n * cores / (time.perf_counter() - t)
    return {"vector_ok": vector_ok, "cores": cores, "single_core_per_s": single, "all_cores_per_s": multi}


# ------------------------------------------------------------------ C. beyond the radio
SITES = ["google.com", "wikipedia.org", "github.com", "amazon.com", "microsoft.com", "apple.com",
         "bbc.com", "linkedin.com", "netflix.com", "youtube.com"]
UA = {"User-Agent": "wifi-security-study/1.0"}


def issuer_of(der):
    """Issuer organisation of a DER certificate (stdlib only, via a temp PEM file)."""
    import tempfile
    path = os.path.join(tempfile.gettempdir(), "wss_cert.pem")
    with open(path, "w") as f:
        f.write(ssl.DER_cert_to_PEM_cert(der))
    d = ssl._ssl._test_decode_cert(path)
    iss = dict(x[0] for x in d["issuer"])
    return iss.get("organizationName") or iss.get("commonName"), d["notAfter"]


def http_to_https(host):
    """Follow up to 4 plain-HTTP redirects; True if we end up on https://."""
    cur_host, path = host, "/"
    status = None
    for _ in range(4):
        c = http.client.HTTPConnection(cur_host, 80, timeout=6)
        try:
            c.request("GET", path, headers=UA)
            resp = c.getresponse()
            status = resp.status
            loc = resp.getheader("Location") or ""
        finally:
            c.close()
        if status in (301, 302, 303, 307, 308) and loc:
            if loc.lower().startswith("https://"):
                return True, status
            if loc.lower().startswith("http://"):
                rest = loc[7:]
                cur_host, _, tail = rest.partition("/")
                path = "/" + tail
                continue
        return False, status
    return False, status


def https_check(host):
    r = {"host": host, "redirects_to_https": None, "cert": None, "issuer": None, "tls": None, "hsts": None}
    try:
        r["redirects_to_https"], r["http_status"] = http_to_https(host)
    except Exception as e:
        r["http_error"] = type(e).__name__
    for verify in (True, False):
        ctx = ssl.create_default_context()
        if not verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        try:
            with socket.create_connection((host, 443), timeout=6) as raw, ctx.wrap_socket(raw, server_hostname=host) as t:
                r["tls"] = t.version()
                r["issuer"], _ = issuer_of(t.getpeercert(binary_form=True))
                r["cert"] = "genuine" if verify else "resigned"
                t.sendall(f"GET / HTTP/1.1
Host: {host}
Connection: close
User-Agent: wifi-security-study/1.0

".encode())
                head = b""
                while b"

" not in head and len(head) < 65536:
                    chunk = t.recv(4096)
                    if not chunk:
                        break
                    head += chunk
                r["hsts"] = b"strict-transport-security" in head.lower()
            break
        except ssl.SSLCertVerificationError:
            continue                      # retry unverified, only to see who issued the certificate
        except Exception as e:
            r["https_error"] = type(e).__name__
            r["cert"] = "failed"
            break
    return r


def dns_packet(name):
    qid = random.randrange(65536)
    q = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    return qid, struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + q + struct.pack(">HH", 1, 1)


def port_open(ip, port, timeout=4):
    try:
        socket.create_connection((ip, port), timeout=timeout).close()
        return True
    except Exception:
        return False


def read_http_body(t):
    data = b""
    while b"

" not in data:
        chunk = t.recv(4096)
        if not chunk:
            break
        data += chunk
    head, _, body = data.partition(b"

")
    n = 0
    for line in head.split(b"
"):
        if line.lower().startswith(b"content-length:"):
            n = int(line.split(b":")[1])
    while len(body) < n:
        body += t.recv(n - len(body))
    return head, body


def doh_check(ip, sni, path):
    """DNS-over-HTTPS: new connection (TCP+TLS+query), then a 2nd query on the same connection."""
    r = {"server": sni, "ip": ip, "dot_853_open": port_open(ip, 853), "ok": 0, "trials": 0}
    first, again = [], []
    for _ in range(5):
        r["trials"] += 1
        try:
            t0 = time.perf_counter()
            raw = socket.create_connection((ip, 443), timeout=5)
            t = ssl.create_default_context().wrap_socket(raw, server_hostname=sni)
            for k in range(2):
                qid, pkt = dns_packet("example.com")
                req = (f"POST {path} HTTP/1.1
Host: {sni}
Content-Type: application/dns-message
"
                       f"Accept: application/dns-message
Content-Length: {len(pkt)}

").encode() + pkt
                ts = time.perf_counter()
                t.sendall(req)
                head, body = read_http_body(t)
                te = time.perf_counter()
                good = head.startswith(b"HTTP/1.1 200") and struct.unpack(">H", body[:2])[0] == qid
                if not good:
                    raise ValueError("bad answer")
                (first if k == 0 else again).append((te - t0) * 1000 if k == 0 else (te - ts) * 1000)
            r["tls"] = t.version()
            r["ok"] += 1
            t.close()
        except Exception as e:
            r["error"] = type(e).__name__
    r["first_ms"] = st.median(first) if first else None
    r["reuse_ms"] = st.median(again) if again else None
    return r


def main():
    res = {"when": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    print("A. link audit ...")
    res["link"] = link_audit()
    print("  ", res["link"])
    print("B. passphrase benchmark ...")
    res["bench"] = passphrase_bench()
    print("  ", res["bench"])
    print("C. HTTPS / TLS survey ...")
    res["sites"] = [https_check(h) for h in SITES]
    for s in res["sites"]:
        print("  ", s)
    print("C. encrypted DNS (DoT port, DoH) ...")
    res["doh"] = []
    for ip, sni, path in [("1.1.1.1", "cloudflare-dns.com", "/dns-query"), ("8.8.8.8", "dns.google", "/dns-query"),
                          ("9.9.9.9", "dns.quad9.net", "/dns-query"), ("208.67.222.222", "doh.opendns.com", "/dns-query")]:
        res["doh"].append(doh_check(ip, sni, path))
        print("  ", res["doh"][-1])
    with open(os.path.join(HERE, "results.json"), "w") as f:
        json.dump(res, f, indent=1)
    print("wrote results.json")


if __name__ == "__main__":
    mp.freeze_support()
    main()
