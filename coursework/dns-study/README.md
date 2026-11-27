# DNS resolution time study (CSE434P CIA 1, Component 2, Topic 7)

| File | What it is |
|---|---|
| `dns_bench.py` | Sends raw DNS queries over UDP to 5 resolvers, writes `results.csv` |
| `results.csv` | The 700 raw measurements |
| `analyse.py` | Prints summary statistics, writes `stats.json` |
| `build_poster.py` | Builds `poster.html` (charts + numbers come from `results.csv`) |
| `DNS_Resolution_Poster.pdf` / `poster.png` | The finished A1 poster |

Re-run everything (from this folder, using the project venv; standard library only):

    ..\..\backend\.venv\Scripts\python.exe -I dns_bench.py
    ..\..\backend\.venv\Scripts\python.exe -I analyse.py
    ..\..\backend\.venv\Scripts\python.exe -I build_poster.py
    & "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --headless=new --no-pdf-header-footer --print-to-pdf="$PWD\DNS_Resolution_Poster.pdf" "file:///$($PWD -replace '\\','/')/poster.html"

The campus resolver IP (`172.16.32.211`) is the Wi-Fi's default DNS at measurement time;
change `SERVERS` in `dns_bench.py` if you re-run on another network.
