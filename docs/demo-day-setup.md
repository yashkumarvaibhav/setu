# Demo-day setup: several laptops, one command each

For laptops on the same Wi-Fi, any mix of Windows and Linux (macOS works like Linux).
Each laptop runs one command. A registry laptop starts its databases and prints a *join
code*; the console laptop collects the codes and attaches every registry, with its write
key, without anyone opening the Sources page. This only automates the commands in the
[README runbook](../README.md#four-laptop-demo--windows-linux-or-macos-with-docker); if a
script misbehaves on the day, those commands still work by hand.

| | Windows (PowerShell or cmd) | Linux / macOS |
|---|---|---|
| Command | `bin\setu-demo.cmd` | `bash bin/setu-demo.sh` |
| Options | `-Project x -Ip 10.0.0.5 -From file -Rebuild -NoBuild -OpenFirewall` | `--project x --ip 10.0.0.5 --from file --rebuild --no-build` |

Below, `setu-demo` stands for whichever command row applies to that laptop.

## Every laptop needs

- Git, the repository at **the same commit** (`git pull` everywhere), and Docker with
  Compose v2: Docker Desktop in Linux-container mode on Windows, Docker Engine on Linux.
  Python, uv, Tesseract and the databases are not installed on the host.
- Docker running. On Linux, your user in the `docker` group.

The first command builds the image (several minutes, once). It rebuilds when your checkout
changes, and prints `code <commit>`: **all laptops should print the same commit.**

## Layout used below

| Laptop | Runs | Command |
|---|---|---|
| A (console) | main, anpr, theft | `setu-demo console` |
| B | insurance (MariaDB starts with it) | `setu-demo host insurance` |
| C | rto (PostgreSQL starts with it) | `setu-demo host rto` |
| D | morth | `setu-demo host morth` |

Any other split works: `host anpr theft`, or everything on one laptop with
`console anpr theft insurance rto morth`.

## Steps

**1. Registry laptops (B, C, D), at the same time.** Run the `host` command. When it
finishes it prints one line per registry:

```
SETU1:insurance:192.168.1.23:AbC...43 characters...
```

That line is the join code: registry, this laptop's Wi-Fi address and its write key. It is
a secret (the key lets the console write to that registry). Send it **privately** to the
person on laptop A, and do not post it in a group chat that others can see or screenshot it.
It is also saved in `.demo/join-<registry>.txt` (`.demo/` is git-ignored).

**2. Console laptop (A).** Put the received lines, one per line, in any file named
`.demo/join*.txt` (or pass `-From file` / `--from file`), then run:

```
setu-demo console
```

It creates the operator login if there is none and **prints the password once: write it
down**. It starts main, anpr and theft, attaches the registries it can read from the join
files and its own, asks (hidden) for any code still missing, and ends with the sources table.
The attach that completes all five builds the mappings and dashboard counts once, about two
minutes. Open <http://127.0.0.1:7200> and log in as `admin`.

**3. A laptop was late, or its address changed.** Run `host` on it again (it prints a fresh
code), update the line on the console, then:

```
setu-demo join
```

`join` only attaches; it is safe to repeat.

`setu-demo status` shows what is running and which registries answer; `setu-demo down`
stops everything and keeps the data.

## Do this once, before the day: start clean

Volumes created before Part C have no context tables, and old ports may still be held.
Use a **new project name on every laptop**, which gives fresh data for all parts:

```
setu-demo host insurance --project setu-day      # likewise console / join / status / down
```

Use the same `--project` for every later command on that laptop. If an older `setu-demo`
stack is running, the script stops and tells you the exact `down` command (it keeps that
data). Deleting data is never automatic; to reset a laptop deliberately:
`docker compose -p setu-day -f compose.demo.yaml --profile "*" down -v`.

## College Wi-Fi: what goes wrong

The console reaches each registry at `<that laptop's IP>:<port>` (7101 anpr, 7102 insurance,
7103 rto, 7104 theft, 7105 morth). If it cannot, `join` says
`rto: no answer from 10.x.x.x:7103` and carries on with the others.

- **Wi-Fi client isolation.** Many campus networks stop laptops talking to each other even
  on the same network. Pings may work while the ports do not. Test from the console laptop:
  `curl http://<ip>:7102/health` (PowerShell: `Invoke-WebRequest http://<ip>:7102/health`).
  If that fails and the firewall is fine, move all laptops to one phone hotspot or a small
  travel router, or install Tailscale on each (its `100.x` addresses are accepted; pass
  `--ip` with the Tailscale address).
- **Windows firewall.** From an *administrator* PowerShell, add `-OpenFirewall` to the
  `host` / `console` command. It allows only the registry ports from the local subnet and
  nothing else. Never turn the firewall off.
- **Linux firewall.** Docker publishes the ports itself; if a Linux laptop still refuses,
  check `sudo ufw status` or `sudo firewall-cmd --list-all`.
- **Wrong address** (VPN, Ethernet and Wi-Fi both up): the script prints the address it
  chose; override with `-Ip` / `--ip`.
- **Sleep.** Turn off sleep and lid-close suspend, or a registry vanishes mid-demo.
- **A registry is slow to start.** ANPR generates plate images on first start (several
  minutes). `host` waits until it is healthy before printing the code.

## What the scripts do not do

They do not edit config files, open Sources for you, or touch another laptop. The write key
travels from `host` to you to the console only as the join code, and into the console's
container on standard input, never as a command-line argument. They never delete volumes.
They have been exercised against a stand-in for `docker` on Windows PowerShell 5.1 and 7 and
on bash, not yet on real laptops: **do one full rehearsal on the actual laptops and network
before demo day.**
