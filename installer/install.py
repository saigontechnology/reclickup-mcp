"""reclickup-mcp + clickup-user-story updater for Claude Desktop (Windows; macOS works too).

Run by Update-ReClickup.bat:  uv run --no-project --python 3.12 --with cryptography install.py
Next to this file: reclickup-mcp.tar.gz and clickup-user-story.zip.

What it does, for every Claude Desktop found on this computer:
  * official Desktop (claude.ai account; Windows %APPDATA%\\Claude or the Store app's LocalCache\\Roaming\\Claude)
  * gateway Desktop (third-party inference; %LOCALAPPDATA%\\Claude-3p)
1. closes Claude Desktop (it reloads MCP servers and skills only on start, and on Windows it locks its sign-in file);
2. copies reclickup-mcp.tar.gz to a fixed folder, clears uv's cached build and builds the new one;
3. writes the "reclickup-mcp" entry of each claude_desktop_config.json (other servers, env and settings are kept;
   a backup is written next to it);
4. installs the skill: gateway -> copied into the Desktop's local skills plugin; official -> uploaded to the
   signed-in claude.ai account with the Desktop's own session (what Customize > Skills > Upload does), and if
   that is not possible, the zip is shown so the user can upload it by hand;
5. reopens Claude Desktop if it was running.
"""
import base64, datetime, glob, json, os, platform, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request, uuid, zipfile

IS_WIN = sys.platform == "win32"
HERE = os.path.dirname(os.path.abspath(__file__))
TARBALL = os.path.join(HERE, "reclickup-mcp.tar.gz")
SKILL_ZIP = os.path.join(HERE, "clickup-user-story.zip")
SKILL = "clickup-user-story"
SERVER = "reclickup-mcp"
PY = "3.12"          # pin: a broken uv-managed 3.9 on one PC made the default choice fail ("Unable to create process")
HOME = os.path.expanduser("~")
LOCAL = os.environ.get("LOCALAPPDATA", os.path.join(HOME, "AppData", "Local"))
ROAMING = os.environ.get("APPDATA", os.path.join(HOME, "AppData", "Roaming"))
STATE = os.path.join(LOCAL, "reclickup") if IS_WIN else os.path.join(HOME, ".reclickup", "pkg")
LOG = os.path.join(STATE, "update.log")
STATUS = os.path.join(STATE, "status.json")      # last run's result; reclickup_version (MCP tool) reads it
DRY = "--dry-run" in sys.argv
NO_CLOSE = "--no-close" in sys.argv          # tests: leave Desktop alone
FORCE = "--force" in sys.argv                # reinstall even when this version is already installed
YES = "--yes" in sys.argv                    # close a running Desktop without asking

try:
    sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
except Exception: pass
os.makedirs(STATE, exist_ok=True)
_log = open(LOG, "a", encoding="utf-8")


def _run(*a, **kw):
    """subprocess.run, but on Windows every child gets its own hidden console (CREATE_NO_WINDOW): PowerShell 5.1 started
    inside our chcp-65001 window switches that window to the raster font, which has no Vietnamese letters (ậ -> ?)."""
    if IS_WIN: kw.setdefault("creationflags", 0x08000000)
    return subprocess.run(*a, **kw)


# ------------------------------------------------------------------------------------------- console UI
def _console_font(k, h):
    """The old raster font ("Raster Fonts"/Terminal) has no Vietnamese letters (ậ ả ờ show as ?): switch THIS window to
    Consolas. Only the current window changes, not the user's console defaults."""
    import ctypes
    class COORD(ctypes.Structure): _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]
    class FONT(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("nFont", ctypes.c_ulong), ("dwFontSize", COORD), ("FontFamily", ctypes.c_uint),
                    ("FontWeight", ctypes.c_uint), ("FaceName", ctypes.c_wchar * 32)]
    f = FONT(); f.cbSize = ctypes.sizeof(FONT)
    if not k.GetCurrentConsoleFontEx(h, False, ctypes.byref(f)): return
    if f.FaceName.startswith(("Consolas", "Cascadia", "Courier New", "MS Gothic", "NSimSun")): return
    f.nFont = 0; f.dwFontSize = COORD(0, 16); f.FontFamily = 54; f.FontWeight = 400; f.FaceName = "Consolas"
    k.SetCurrentConsoleFontEx(h, False, ctypes.byref(f))


def _enable_vt():
    """Windows 10 conhost shows ANSI colours only after ENABLE_VIRTUAL_TERMINAL_PROCESSING is set."""
    if not IS_WIN: return True
    try:
        import ctypes
        k = ctypes.windll.kernel32; h = k.GetStdHandle(-11); m = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(m)): return False
        try: _console_font(k, h)
        except Exception: pass
        return bool(k.SetConsoleMode(h, m.value | 4))
    except Exception: return False


TTY = sys.stdout.isatty()
COLOR = TTY and not os.environ.get("NO_COLOR") and _enable_vt()
FANCY = not IS_WIN or bool(os.environ.get("WT_SESSION"))       # conhost's Consolas has no ✓ ✗ or braille
SYM = {"ok": "✓" if FANCY else "√", "bad": "✗" if FANCY else "×", "skip": "–", "dot": "•",
       "spin": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if FANCY else "|/-\\"}
WIDTH = 72


def _c(code):
    return lambda t: f"\033[{code}m{t}\033[0m" if COLOR else str(t)


bold, dim, green, red, yellow, cyan = _c("1"), _c("2"), _c("32"), _c("31"), _c("33"), _c("36")
_ANSI = __import__("re").compile(r"\033\[[0-9;]*m")


def log(line): _log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + _ANSI.sub("", line) + "\n"); _log.flush()
def out(line=""): print(line, flush=True); log(line)
def ok(m): out(f"      {green(SYM['ok'])} {m}")
def warn(m): out(f"      {yellow('!')} {yellow(m)}")
def fail(m): out(f"      {red(SYM['bad'])} {red(m)}")
def say(m): out(f"      {dim(SYM['skip'])} {m}")
def detail(m): log("          " + m)                             # full paths etc.: the log only


_step = [0]
STEPS = 7


def step(title):
    _step[0] += 1; out(); out(f"  {cyan(f'[{_step[0]}/{STEPS}]')} {bold(title)}")


def short(path):
    """~/... and %LOCALAPPDATA%\\... instead of the full path."""
    if IS_WIN and path.lower().startswith(LOCAL.lower()): return "%LOCALAPPDATA%" + path[len(LOCAL):]
    if IS_WIN and path.lower().startswith(ROAMING.lower()): return "%APPDATA%" + path[len(ROAMING):]
    return "~" + path[len(HOME):] if path.startswith(HOME) else path


def label(kind, path):
    """Official · Claude-Official / Official · Store app / Gateway · Claude-3p"""
    tag = "Store app" if IS_WIN and ("\\Packages\\" in path or "\\Claude-Data\\" in path) else os.path.basename(path)
    return f"{'Official' if kind == 'official' else 'Gateway'} · {tag}"


def pad(text, width, paint=lambda t: t):
    return paint(text) + " " * max(1, width - len(text))


class working:
    """A spinner + elapsed seconds on one line while something slow runs (only in a real console)."""
    def __init__(self, text): self.text = text
    def __enter__(self):
        import threading
        self.stop, self.t0 = threading.Event(), time.time()
        if TTY:
            self.th = threading.Thread(target=self._run, daemon=True); self.th.start()
        return self
    def _run(self):
        i = 0
        while not self.stop.wait(0.1):
            sys.stdout.write(f"\r      {cyan(SYM['spin'][i % len(SYM['spin'])])} {self.text} {dim(str(int(time.time() - self.t0)) + 's')} ")
            sys.stdout.flush(); i += 1
    def __exit__(self, *a):
        self.stop.set()
        if TTY:
            self.th.join(); sys.stdout.write("\r\033[K" if COLOR else "\r" + " " * WIDTH + "\r"); sys.stdout.flush()


# ------------------------------------------------------------------------------------------- where Desktop lives
def desktops():
    """[(kind, data_dir)] for every Claude Desktop data folder on this computer. kind: official | gateway."""
    out = []
    if IS_WIN:
        cands = [("official", os.path.join(ROAMING, "Claude"))]            # installer (exe) build
        # Store (MSIX) build: newer versions keep config, sign-in and Cowork in %LOCALAPPDATA%\Claude-Data\<package>\
        # (see the README.txt there); older ones in the package's LocalCache\Roaming\Claude. Only the one in use counts:
        # a config written to the other one is never read.
        store = {os.path.basename(d).lower(): d for d in glob.glob(os.path.join(LOCAL, "Claude-Data", "claude_*")) if os.path.isdir(d)}
        for p in glob.glob(os.path.join(LOCAL, "Packages", "Claude_*")):
            store.setdefault(os.path.basename(p).lower(), os.path.join(p, "LocalCache", "Roaming", "Claude"))
        cands += [("official", d) for d in store.values()]
        cands += [("gateway", os.path.join(LOCAL, "Claude-3p"))]
    else:
        sup = os.path.join(HOME, "Library", "Application Support")
        cands = [("official", os.path.join(sup, "Claude")), ("official", os.path.join(sup, "Claude-Official")),
                 ("gateway", os.path.join(sup, "Claude-3p"))]
    for kind, d in cands:
        if os.path.isdir(d) and (kind == "official" or gateway_in_use(d)): out.append((kind, d))
    return out


def gateway_in_use(d):
    """Claude-3p is created on some PCs that never use the gateway: count it only if it is set to 3p or has Cowork data."""
    try:
        if read_json(os.path.join(d, "claude_desktop_config.json")).get("deploymentMode") == "3p": return True
    except Exception: pass
    return any(os.path.isdir(s) and os.path.basename(os.path.dirname(s)) not in ("skills-plugin", "plugin-cache")
               for s in glob.glob(os.path.join(d, "local-agent-mode-sessions", "*", "*")))


def find_uvx():
    for name in (["uvx.exe", "uvx"] if IS_WIN else ["uvx"]):
        p = shutil.which(name)
        if p: return os.path.abspath(p)
    for p in [os.path.join(HOME, ".local", "bin", "uvx.exe" if IS_WIN else "uvx"), "/opt/homebrew/bin/uvx", "/usr/local/bin/uvx"]:
        if os.path.isfile(p): return p
    return None


# ------------------------------------------------------------------------------------------- close / reopen Desktop
def desktop_processes():
    """Claude Desktop processes (not the Claude Code CLI, which is also claude.exe on Windows)."""
    procs = []
    if IS_WIN:
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='claude.exe'\" | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.ParentProcessId)|$($_.ExecutablePath)\" }")
        r = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            pid, ppid, path = (line.split("|", 2) + ["", ""])[:3]
            if "\\WindowsApps\\Claude_" in path or "\\AnthropicClaude\\" in path:
                procs.append((int(pid), int(ppid or 0), path))
    else:
        r = _run(["pgrep", "-f", "/Applications/Claude.app/Contents/MacOS/Claude"], capture_output=True, text=True)
        procs = [(int(p), 0, "Claude.app") for p in r.stdout.split()]
    return procs


BUSY_CPU = 10          # % of one core for the whole Desktop tree; idle measured at ~0.1 %, a streaming reply is far above


def desktop_activity():
    """(cpu % of one core used by the Desktop and its children over ~2 s, number of Claude Code / Cowork sessions open).
    A reply being written or a Cowork task running shows as CPU; Code/Cowork sessions are claude-code child processes."""
    if IS_WIN:
        ps = r"""
$all = @(Get-CimInstance Win32_Process)
$ids = @{}
$all | ? { $_.Name -eq 'claude.exe' -and ($_.ExecutablePath -like '*\WindowsApps\Claude_*' -or $_.ExecutablePath -like '*\AnthropicClaude\*') } | % { $ids[[int]$_.ProcessId] = 1 }
do { $n = $ids.Count; $all | ? { $ids.ContainsKey([int]$_.ParentProcessId) } | % { $ids[[int]$_.ProcessId] = 1 } } while ($ids.Count -ne $n)
$agents = @($all | ? { $ids.ContainsKey([int]$_.ProcessId) -and $_.ExecutablePath -match '\\claude-code(-vm)?\\' }).Count
$k = @($ids.Keys)
$a = (Get-Process -Id $k -EA 0 | Measure-Object CPU -Sum).Sum; Start-Sleep -Milliseconds 2000
$b = (Get-Process -Id $k -EA 0 | Measure-Object CPU -Sum).Sum
"$([int](($b - $a) / 2 * 100)) $agents"
"""
        r = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=60)
        try: cpu, agents = r.stdout.split()[-2:]; return int(cpu), int(agents)
        except Exception: return 0, 0
    def tree():
        rows = []
        for l in _run(["ps", "-A", "-o", "pid=,ppid=,%cpu=,command="], capture_output=True, text=True).stdout.splitlines():
            a = l.split(None, 3)
            if len(a) == 4: rows.append((int(a[0]), int(a[1]), float(a[2]), a[3]))
        ids = {p for p, _, _, c in rows if c.startswith("/Applications/Claude.app/Contents/MacOS/Claude")}; n = -1
        while n != len(ids): n = len(ids); ids |= {p for p, pp, _, _ in rows if pp in ids}
        return [r for r in rows if r[0] in ids]
    t = tree(); time.sleep(2); t2 = tree()                 # ps %cpu is a recent average; take the higher of two looks
    cpu = max(sum(r[2] for r in t), sum(r[2] for r in t2))
    agents = sum(1 for r in t2 if "/claude-code/" in r[3] or "claude-code-vm" in r[3])
    return int(cpu), agents


def _key():
    """One key press (no Enter needed); '' when there is no console to ask."""
    if not sys.stdin or not sys.stdin.isatty(): return ""
    try:
        if IS_WIN:
            import msvcrt; return msvcrt.getwch()
        import termios, tty
        fd = sys.stdin.fileno(); old = termios.tcgetattr(fd)
        try: tty.setraw(fd); return sys.stdin.read(1)
        finally: termios.tcsetattr(fd, termios.TCSADRAIN, old)
    except Exception:
        return (input() or " ")[0]


def confirm_close():
    """Desktop is open: warn (louder if it looks busy) and ask. True = go on and close it."""
    if DRY or NO_CLOSE or YES: return True
    with working("Claude Desktop đang mở, kiểm tra xem có phiên nào đang chạy"):
        cpu, agents = desktop_activity()
    detail(f"Desktop activity: cpu={cpu}% agents={agents}")
    busy = cpu >= BUSY_CPU or agents > 0
    out()
    if busy:
        why = []
        if cpu >= BUSY_CPU: why.append("Claude đang trả lời hoặc đang chạy tác vụ")
        if agents: why.append(f"có {agents} phiên Claude Code / Cowork đang mở")
        out(f"      {red(bold('!  CLAUDE DESKTOP ĐANG LÀM VIỆC'))}  {red('(' + '; '.join(why) + ')')}")
        out(f"      {yellow('Cập nhật sẽ đóng Claude Desktop: câu trả lời / tác vụ đang chạy sẽ bị DỪNG giữa chừng.')}")
        out(f"      {yellow('Nên đợi Claude chạy xong rồi mới cập nhật.')}")
    else:
        out(f"      {yellow(bold('!  Claude Desktop đang mở'))}")
        out(f"      {yellow('Cập nhật sẽ đóng Claude Desktop rồi tự mở lại. Cuộc trò chuyện vẫn còn, chỉ việc đang chạy bị dừng.')}")
    if not sys.stdin or not sys.stdin.isatty():
        say("Không có cửa sổ để hỏi: tiếp tục"); return True
    out()
    while True:
        sys.stdout.write(f"      {bold('Đóng Claude Desktop và cập nhật ngay?')}  {green('[Y] Có')}   {red('[N] Để sau')}  "); sys.stdout.flush()
        k = (_key() or "n").lower()
        print(k if k.isprintable() else "")
        if k in ("y", "c"): log("user: Y"); return True
        if k in ("n", "\x1b", "\x03", "\r", "\n"): log("user: N"); return False


def close_desktop():
    procs = desktop_processes()
    if not procs: return None
    exe = procs[0][2]
    if DRY or NO_CLOSE:
        detail(f"(test) would close Claude Desktop ({len(procs)} processes)"); return None
    if IS_WIN:
        pids = {p for p, _, _ in procs}
        roots = [p for p, pp, _ in procs if pp not in pids] or list(pids)
        for p in roots: _run(["taskkill", "/PID", str(p), "/T"], capture_output=True)
        for _ in range(20):
            if not desktop_processes(): break
            time.sleep(0.5)
        for p, _, _ in desktop_processes(): _run(["taskkill", "/F", "/PID", str(p), "/T"], capture_output=True)
    else:
        _run(["osascript", "-e", 'quit app "Claude"'], capture_output=True)
        time.sleep(3)
    ok("Đã đóng Claude Desktop")
    return exe


def reopen_desktop(exe):
    if not exe or DRY or NO_CLOSE: return
    try:
        if IS_WIN and "\\WindowsApps\\" in exe:
            # the package has several apps (Claude, SshAskpass, SshProxy...): take the Start-menu one
            r = _run(["powershell", "-NoProfile", "-Command",
                                "$a=(Get-StartApps | Where-Object { $_.Name -eq 'Claude' } | Select-Object -First 1).AppID; "
                                "if (-not $a) { $a=(Get-AppxPackage -Name Claude | Select-Object -First 1).PackageFamilyName + '!Claude' }; $a"],
                               capture_output=True, text=True)
            aumid = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{aumid}"])
        elif IS_WIN:
            subprocess.Popen([exe], close_fds=True, creationflags=0x00000008)    # DETACHED_PROCESS
        else:
            subprocess.Popen(["open", "-a", "Claude"])
        ok("Đã mở lại Claude Desktop")
    except Exception as e:
        warn(f"Không mở lại được Claude Desktop ({e}); hãy mở lại bằng tay.")


# ------------------------------------------------------------------------------------------- reclickup-mcp package
def install_package(uvx):
    dest = os.path.join(STATE, "reclickup-mcp.tar.gz")
    if not DRY: shutil.copyfile(TARBALL, dest)
    uv = os.path.join(os.path.dirname(uvx), "uv.exe" if IS_WIN else "uv")
    if not os.path.isfile(uv): uv = shutil.which("uv") or "uv"
    if DRY: detail(f"(test) would install {dest}"); return dest, "(test)", 0
    # No "uv cache clean": this script runs inside "uv run", which holds the cache lock, so a clean waits for the lock
    # timeout (300 s). --refresh rebuilds the package from the new file anyway.
    with working("Đang tải và build (lần đầu có thể mất 1-2 phút)"):
        r = _run([uvx, "--refresh", "--python", PY, "--from", dest, "python", "-c",
                        "import reclickup_mcp, os; print(reclickup_mcp.__version__, os.path.dirname(reclickup_mcp.__file__))"],
                           capture_output=True, text=True, timeout=600)
        v = _run([uvx, "--python", PY, "--from", dest, "python", "-c",
                            "import reclickup_mcp, os, sys; d = os.path.dirname(reclickup_mcp.__file__); sys.path.insert(0, d); "
                            "import webtools; print(len(webtools.TOOLS) + 2)"], capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        _log.write((r.stderr or "") + (r.stdout or "") + "\n")
        raise RuntimeError("uvx could not build reclickup-mcp (full output in the log):\n" + (r.stderr or r.stdout)[-1500:])
    ver = (r.stdout.strip().split() or ["?"])[0]
    try: n = int(v.stdout.strip())
    except ValueError: n = 0
    if ver != bundle_version():
        raise RuntimeError(f"uvx chạy reclickup-mcp {ver}, không phải bản {bundle_version()} trong gói này")
    if n < 10: raise RuntimeError(f"reclickup-mcp {ver} đã cài nhưng chỉ có {n} browser tool (lỗi khi nạp; xem log)")
    ok(f"reclickup-mcp {bold(ver)}  {dim('·')}  {n} browser tools"); detail(f"{dest} via {uvx} (python {PY})")
    return dest, ver, n


def bundle_version():
    """The version stamped into this package by build_package.py (skill VERSION file; the MCP has the same one)."""
    try:
        with zipfile.ZipFile(SKILL_ZIP) as z: return z.read(SKILL + "/VERSION").decode().strip()
    except Exception: return "unknown"


def read_json(path):
    if not os.path.exists(path): return {}
    raw = open(path, "rb").read()
    if raw.startswith(b"\xef\xbb\xbf"): raw = raw[3:]
    return json.loads(raw.decode("utf-8") or "{}")


def config_entry(path, uvx, pkg):
    """(current reclickup-mcp entry of a Desktop config, the entry it should have)."""
    old = (read_json(path).get("mcpServers") or {}).get(SERVER) or {}
    entry = {"command": uvx, "args": ["--python", PY, "--from", pkg, SERVER]}
    if old.get("env"): entry["env"] = old["env"]                       # keep e.g. RECLICKUP_CLICKUP_TOKEN
    return old, entry


def write_config(path, uvx, pkg):
    cfg = read_json(path)
    servers = cfg.setdefault("mcpServers", {})
    old, entry = config_entry(path, uvx, pkg)
    write_config.change = "đã đúng, không cần đổi" if old == entry else ("đã cập nhật" if old else "đã thêm reclickup-mcp")
    detail(f"{path}: {json.dumps(entry, ensure_ascii=False)}")
    if old == entry: return "ok"
    servers[SERVER] = entry
    if DRY: return "ok"
    if os.path.exists(path):
        shutil.copyfile(path, path + ".bak-reclickup-" + time.strftime("%Y%m%d-%H%M%S"))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
    return "ok"


# ------------------------------------------------------------------------------------------- skill: gateway (local plugin)
UPLOADS, PLUGIN = "local-desktop-app-uploads", "claude-ai-skills"


def gateway_stores(data_dir):
    """<account>/<org> folders; skills-plugin and plugin-cache are the Desktop's own caches, never install there."""
    base = os.path.join(data_dir, "local-agent-mode-sessions")
    stores = [d for d in glob.glob(os.path.join(base, "*", "*"))
              if os.path.isdir(d) and os.path.basename(os.path.dirname(d)) not in ("skills-plugin", "plugin-cache")]
    return [d for d in stores if os.path.isdir(os.path.join(d, "cowork_plugins"))] or stores


def gateway_skill_dir(store):
    return os.path.join(store, "cowork_plugins", "marketplaces", UPLOADS, PLUGIN, "skills", SKILL)


def install_skill_gateway(data_dir):
    stores = gateway_stores(data_dir)
    if not stores:
        return "skipped"         # Claude-3p exists but the gateway was never used here: nothing to install into
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    for store in stores:
        cp = os.path.join(store, "cowork_plugins"); mk = os.path.join(cp, "marketplaces", UPLOADS); pl = os.path.join(mk, PLUGIN)
        if DRY: detail(f"(test) would install the skill into {pl}"); continue
        os.makedirs(os.path.join(mk, ".claude-plugin"), exist_ok=True); os.makedirs(os.path.join(pl, ".claude-plugin"), exist_ok=True)
        mf = os.path.join(mk, ".claude-plugin", "marketplace.json"); m = read_json(mf) or {
            "description": "Locally uploaded plugins via Claude Desktop app", "name": UPLOADS, "owner": {"name": "Local User"},
            "plugins": [], "version": "1.0.0"}
        if not any(p.get("name") == PLUGIN for p in m.get("plugins", [])):
            m.setdefault("plugins", []).append({"name": PLUGIN, "source": "./" + PLUGIN, "version": "0.1.0"})
        json.dump(m, open(mf, "w", encoding="utf-8"), indent=2)
        pf = os.path.join(pl, ".claude-plugin", "plugin.json")
        if not os.path.exists(pf):
            json.dump({"description": "Skills uploaded to Claude Desktop", "name": PLUGIN, "version": "0.1.0"}, open(pf, "w", encoding="utf-8"), indent=2)
        kf = os.path.join(cp, "known_marketplaces.json"); k = read_json(kf)
        k[UPLOADS] = k.get(UPLOADS) or {"installLocation": mk, "lastUpdated": now, "source": {"path": mk, "source": "directory"}}
        json.dump(k, open(kf, "w", encoding="utf-8"), indent=2)
        inf = os.path.join(cp, "installed_plugins.json"); ins = read_json(inf) or {"plugins": {}, "version": 2}
        key = f"{PLUGIN}@{UPLOADS}"; cur = (ins.setdefault("plugins", {}).get(key) or [{}])[0]
        ins["plugins"][key] = [{"installPath": pl, "installedAt": cur.get("installedAt") or now, "lastUpdated": now,
                                "scope": "user", "version": cur.get("version") or "0.1.0"}]
        json.dump(ins, open(inf, "w", encoding="utf-8"), indent=2)
        dst = os.path.join(pl, "skills", SKILL)
        if os.path.exists(dst): shutil.rmtree(dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with zipfile.ZipFile(SKILL_ZIP) as z:
            for n in z.namelist():
                if not n.startswith(SKILL + "/") or n.endswith("/"): continue
                out = os.path.join(pl, "skills", *n.split("/"))
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with open(out, "wb") as f: f.write(z.read(n))
        got = open(os.path.join(dst, "VERSION"), encoding="utf-8").read().strip()
        if got != bundle_version(): raise RuntimeError(f"skill ở {dst} là bản {got}, không phải {bundle_version()}")
        detail(f"skill {got} -> {dst}")
    return "ok"


# ------------------------------------------------------------------------------------------- skill: official (claude.ai account)
def _dpapi(blob):
    import ctypes, ctypes.wintypes as wt
    class BLOB(ctypes.Structure): _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    inp = BLOB(len(blob), ctypes.create_string_buffer(blob, len(blob))); out = BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise RuntimeError("DPAPI could not unwrap the Desktop's key")
    data = ctypes.string_at(out.pbData, out.cbData); ctypes.windll.kernel32.LocalFree(out.pbData)
    return data


def _decrypt(value, data_dir):
    if value[:3] not in (b"v10", b"v11"): return value
    if IS_WIN:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        wrapped = base64.b64decode(read_json(os.path.join(data_dir, "Local State"))["os_crypt"]["encrypted_key"])[5:]
        return AESGCM(_dpapi(wrapped)).decrypt(value[3:15], value[15:], None)
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes, padding
    pw = _run(["security", "find-generic-password", "-ws", "Claude Safe Storage"], capture_output=True, text=True).stdout.strip()
    if not pw: raise RuntimeError('could not read the "Claude Safe Storage" Keychain item')
    key = PBKDF2HMAC(algorithm=hashes.SHA1(), length=16, salt=b"saltysalt", iterations=1003).derive(pw.encode())
    d = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
    raw = d.update(value[3:]) + d.finalize()
    u = padding.PKCS7(128).unpadder(); return u.update(raw) + u.finalize()


def official_session(data_dir):
    import sqlite3
    db = next((p for p in (os.path.join(data_dir, "Network", "Cookies"), os.path.join(data_dir, "Cookies")) if os.path.exists(p)), None)
    if not db: return None
    tmp = tempfile.mkdtemp(prefix="reclickup-")
    try:
        for f in ("", "-journal", "-wal"):
            if os.path.exists(db + f): shutil.copyfile(db + f, os.path.join(tmp, "Cookies" + f))
        con = sqlite3.connect(os.path.join(tmp, "Cookies"))
        rows = con.execute("select name, encrypted_value from cookies where host_key in ('.claude.ai','claude.ai') "
                           "and name in ('sessionKey','lastActiveOrg')").fetchall()
        con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    jar = {}
    for name, v in rows:
        plain = _decrypt(bytes(v), data_dir)
        try: s = plain.decode("ascii"); assert s.isprintable()
        except Exception: s = plain[32:].decode("utf-8", "replace")       # Chromium 130+: 32-byte domain hash first
        jar[name] = s
    return jar if jar.get("sessionKey") else None


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Claude/1.0 Chrome/140.0.0.0 "
      "Electron/38.0.0 Safari/537.36")


def claude_ai(method, path, jar, body=None, ctype=None):
    h = {"cookie": f"sessionKey={jar['sessionKey']}", "anthropic-client-platform": "web_claude_ai", "accept": "application/json",
         "user-agent": UA}
    if ctype: h["content-type"] = ctype
    req = urllib.request.Request("https://claude.ai/api/" + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r: t = r.read().decode("utf-8", "replace"); return json.loads(t) if t else None
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"claude.ai {method} {path.split('?')[0]}: HTTP {e.code} {e.read()[:300].decode('utf-8', 'replace')}")


def install_skill_official(data_dir):
    jar = official_session(data_dir)
    if not jar:
        return "nosession"
    org = jar.get("lastActiveOrg")
    if not org:
        orgs = claude_ai("GET", "organizations", jar) or []
        org = next((o["uuid"] for o in orgs if "chat" in (o.get("capabilities") or [])), None)
    if DRY: detail(f"(test) would upload {SKILL} to claude.ai org {org}"); return "ok"
    data = open(SKILL_ZIP, "rb").read(); b = "----reclickup" + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{SKILL}.skill"\r\nContent-Type: application/zip\r\n\r\n'
            ).encode() + data + f"\r\n--{b}--\r\n".encode()
    claude_ai("POST", f"organizations/{org}/skills/upload-skill?overwrite=true&check_skill_name={SKILL}", jar, body,
              "multipart/form-data; boundary=" + b)
    # Desktop lists a user's own skills as plugins (Customize > Plugins / Skills)
    plugins = claude_ai("GET", f"organizations/{org}/plugins/list-plugins?enabled_only=true", jar) or {}
    if SKILL not in [p.get("name") for p in plugins.get("plugins") or []]:
        raise RuntimeError("upload answered OK but the skill is not in the account's list")
    return "ok"


def show_zip():
    if DRY: return
    try:
        if IS_WIN: subprocess.Popen(["explorer.exe", "/select,", SKILL_ZIP])
        else: subprocess.Popen(["open", "-R", SKILL_ZIP])
    except Exception: pass


# ------------------------------------------------------------------------------------------- already up to date?
def has_session(data_dir):
    """Is the official Desktop signed in to claude.ai? Only looks for the cookie (no decryption, no Keychain prompt)."""
    import sqlite3
    db = next((p for p in (os.path.join(data_dir, "Network", "Cookies"), os.path.join(data_dir, "Cookies")) if os.path.exists(p)), None)
    if not db: return False
    tmp = tempfile.mkdtemp(prefix="reclickup-")
    try:
        shutil.copyfile(db, os.path.join(tmp, "c"))
        con = sqlite3.connect(os.path.join(tmp, "c"))
        n = con.execute("select count(*) from cookies where host_key in ('.claude.ai','claude.ai') and name='sessionKey'").fetchone()[0]
        con.close(); return n > 0
    except Exception: return True                       # unsure: let the normal run decide
    finally: shutil.rmtree(tmp, ignore_errors=True)


def up_to_date(found, uvx):
    """None, or the last successful result when this exact version is already fully installed for every Desktop found.
    Returns the reason it is not, for the log."""
    ver = bundle_version()
    last = read_json(STATUS) if os.path.exists(STATUS) else {}
    if not last: return None, "máy chưa cài lần nào"
    if last.get("package_version") != ver: return None, f"đang có {last.get('package_version')}, gói này là {ver}"
    if not last.get("ok"): return None, "lần cài trước chưa xong"
    pkg = os.path.join(STATE, "reclickup-mcp.tar.gz")
    if not os.path.isfile(pkg) or open(pkg, "rb").read() != open(TARBALL, "rb").read(): return None, "gói reclickup-mcp đã đổi"
    before = {d["path"]: d for d in last.get("desktops") or []}
    for kind, d in found:
        prev = before.get(d)
        if not prev: return None, f"Desktop mới: {d}"
        old, entry = config_entry(os.path.join(d, "claude_desktop_config.json"), uvx, pkg)
        if old != entry: return None, f"cấu hình đã khác: {d}"
        if kind == "gateway":
            for store in gateway_stores(d):
                try: v = open(os.path.join(gateway_skill_dir(store), "VERSION"), encoding="utf-8").read().strip()
                except OSError: v = None
                if v != ver: return None, f"skill trên máy chưa phải bản này: {store}"
        elif prev.get("skill") == "skipped" and has_session(d):
            return None, f"Desktop official vừa đăng nhập claude.ai: {d}"
        elif prev.get("skill") not in ("ok", "skipped"):
            return None, f"skill official lần trước lỗi: {d}"
    return last, ""


# ------------------------------------------------------------------------------------------- main
def header():
    out()
    out(f"  {bold('ReClickup Updater')}  {dim('·')}  {cyan(bundle_version())}")
    out(f"  {dim('Cập nhật reclickup-mcp và skill ' + SKILL + ' cho Claude Desktop')}")
    out("  " + dim("─" * WIDTH))


def summary(res):
    """Print the result card and keep the result in status.json (the MCP tool reclickup_version shows it in Claude)."""
    good = res["ok"]
    mark = lambda st: (green(SYM["ok"]) if st == "ok" else dim(SYM["skip"]) if st == "skipped" else yellow("!") if good else red(SYM["bad"]))
    out(); out("  " + dim("─" * WIDTH))
    if res.get("cancelled"):
        out("  " + yellow(bold("!  ĐÃ HUỶ CẬP NHẬT")) + dim("  ·  máy chưa bị thay đổi gì"))
        out(); out(f"    {pad('Bản trong gói', 17, dim)}{res['package_version']}")
        out(f"    {pad('Tiếp theo', 17, dim)}Đợi Claude chạy xong, rồi bấm lại file Update-ReClickup")
        out("  " + dim("─" * WIDTH)); out(); return              # status.json keeps the last real result
    if res.get("up_to_date"):
        out("  " + green(bold(f"{SYM['ok']}  ĐÃ LÀ BẢN MỚI NHẤT")) + dim("  ·  không cần cập nhật thêm"))
    else:
        out("  " + (green(bold(f"{SYM['ok']}  CẬP NHẬT THÀNH CÔNG")) if good else red(bold(f"{SYM['bad']}  CẬP NHẬT CHƯA XONG"))))
    out()
    out(f"    {pad('Bản trong gói', 17, dim)}{res['package_version']}")
    mv = res["mcp_version"]
    out(f"    {pad('reclickup-mcp', 17, dim)}" + (f"{green(SYM['ok'])} {mv}  {dim('·')}  {res['browser_tools']} browser tools"
                                                 if mv else f"{red(SYM['bad'])} chưa cài được"))
    if res["desktops"]:
        w = max(len(label(d["kind"], d["path"])) for d in res["desktops"]) + 3
        out(); out(f"    {pad('Claude Desktop', w, dim)}{pad('MCP', 6, dim)}{dim('Skill ' + SKILL)}")
        for d in res["desktops"]:
            sk = d["skill"]
            why = ("tài khoản claude.ai" if d["kind"] == "official" else "trên máy") if sk == "ok" else \
                  (("chưa đăng nhập claude.ai, bỏ qua" if d["kind"] == "official" else "chưa dùng gateway, bỏ qua") if sk == "skipped" else ("xem lưu ý bên dưới" if good else "lỗi, xem bên dưới") if sk else "chưa chạy")
            out(f"    {pad(label(d['kind'], d['path']), w)}{mark(d['config'])}     {mark(sk)} {why if sk != 'skipped' else dim(why)}")
    errs = list(res["errors"]) + [f"{label(d['kind'], d['path'])}: {d[k]}" for d in res["desktops"]
                                  for k in ("config", "skill") if d[k] not in ("ok", "skipped", None)]
    if errs:
        out(); [out(f"    {yellow('!')} {yellow('Lưu ý: ' + e)}" if good else f"    {red(SYM['bad'])} {red(e)}") for e in errs]
    out()
    if res.get("up_to_date"):
        out(f"    {pad('Cài lúc', 12, dim)}{res.get('installed_at') or '?'}  {dim('(Claude Desktop không bị đóng)')}")
        out(f"    {pad('Kiểm tra', 12, dim)}Hỏi Claude: {bold(chr(34) + 'reclickup version?' + chr(34))}")
    elif good:
        out(f"    {pad('Tiếp theo', 12, dim)}Mở cuộc trò chuyện mới trong Claude Desktop")
        out(f"    {pad('Kiểm tra', 12, dim)}Hỏi Claude: {bold(chr(34) + 'reclickup version?' + chr(34))}")
    else:
        out(f"    {pad('Hỗ trợ', 12, dim)}Chụp màn hình này, gửi kèm 2 file bên dưới cho người hỗ trợ")
    out(f"    {pad('Nhật ký', 12, dim)}{short(LOG)}")
    out(f"    {pad('Kết quả', 12, dim)}{short(STATUS)}")
    out(f"    {pad('Máy', 12, dim)}{res['computer']}  {dim('·')}  {res['user']}  {dim('·')}  {res['time']}")
    out("  " + dim("─" * WIDTH)); out()
    if DRY: return
    tmp = STATUS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(res, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATUS)


def main():
    log("=" * 40 + " run " + " ".join(sys.argv[1:]))
    res = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": False, "computer": platform.node(),
           "user": os.environ.get("USERNAME") or os.environ.get("USER") or "?", "package_version": bundle_version(),
           "mcp_version": None, "browser_tools": 0, "desktops": [], "errors": [], "log": LOG}
    res["installed_at"] = res["time"]
    header()
    try:
        return run(res)
    except Exception as e:
        res["errors"].append(f"Lỗi không mong muốn: {e}"); fail(res["errors"][-1]); return 1
    finally:
        # success when at least one Desktop is fully done; a problem with another one is shown as a note
        res["ok"] = not res["errors"] and any(d["config"] == "ok" and d["skill"] in ("ok", "skipped") for d in res["desktops"])
        summary(res)


def run(res):
    for f in (TARBALL, SKILL_ZIP):
        if not os.path.isfile(f): res["errors"].append(f"Thiếu file {os.path.basename(f)}: giải nén cả thư mục rồi chạy lại."); return 2
    step("Tìm Claude Desktop")
    found = desktops()
    if not found:
        res["errors"].append("Không tìm thấy Claude Desktop trên máy này. Cài Claude Desktop, mở một lần, rồi chạy lại."); return 2
    w = max(len(label(k, d)) for k, d in found) + 3
    for kind, d in found:
        out(f"      {dim(SYM['dot'])} {pad(label(kind, d), w)}{dim(short(d))}")
        res["desktops"].append({"kind": kind, "path": d, "config": None, "skill": None, "skill_version": None})
    uvx = find_uvx()
    if not uvx: res["errors"].append("Không tìm thấy uv. Hãy chạy lại file Update-ReClickup."); return 2
    detail(f"uvx: {uvx}")

    step("Kiểm tra bản đang cài")
    last, why = up_to_date(found, uvx) if not FORCE else (None, "--force")
    if last:
        ok(f"Máy đã có đúng bản {bold(bundle_version())} cho mọi Claude Desktop")
        res.update({k: last.get(k) for k in ("mcp_version", "browser_tools", "desktops")})
        res["up_to_date"] = True; res["installed_at"] = last.get("installed_at") or last.get("time")
        _step[0] = STEPS                                  # nothing else to do
        return 0
    say(f"Cần cập nhật ({why})" if why else "Cần cập nhật")

    step("Đóng Claude Desktop")
    if desktop_processes() and not confirm_close():
        res["cancelled"] = True
        say("Đã huỷ: chưa thay đổi gì. Chạy lại file này khi Claude đã chạy xong.")
        _step[0] = STEPS
        return 3
    was = close_desktop()
    if not was: say("Claude Desktop đang không chạy")
    manual = False
    try:
        step("Cài reclickup-mcp")
        try:
            pkg, res["mcp_version"], res["browser_tools"] = install_package(uvx)
        except Exception as e:
            res["errors"].append(str(e)); fail(str(e).splitlines()[0]); return 1
        step("Cấu hình MCP cho Claude Desktop")
        for d in res["desktops"]:
            name = label(d["kind"], d["path"])
            try:
                d["config"] = write_config(os.path.join(d["path"], "claude_desktop_config.json"), uvx, pkg)
                ok(f"{name}: {write_config.change}")
            except Exception as e:
                d["config"] = f"không ghi được cấu hình ({e})"; fail(f"{name}: {d['config']}")
        step(f"Cài skill {SKILL}")
        for d in res["desktops"]:
            name = label(d["kind"], d["path"])
            try:
                if d["kind"] == "gateway":
                    d["skill"] = install_skill_gateway(d["path"])
                    if d["skill"] == "ok": ok(f"{name}: đã cài vào máy")
                    elif d["skill"] == "skipped": say(f"{name}: máy này chưa dùng gateway, bỏ qua")
                    else: fail(f"{name}: {d['skill']}")
                else:
                    with working(f"{name}: đang upload lên claude.ai"):
                        r = install_skill_official(d["path"])
                    if r == "ok": d["skill"] = "ok"; ok(f"{name}: đã upload lên tài khoản claude.ai")
                    else: d["skill"] = "skipped"; say(f"{name}: chưa đăng nhập claude.ai, bỏ qua")
                if d["skill"] == "ok": d["skill_version"] = bundle_version()
            except Exception as e:
                d["skill"] = f"không tự cài được ({e})"; fail(f"{name}: không tự cài được skill"); detail(str(e))
                if d["kind"] == "official": manual = True
    finally:
        step("Mở lại Claude Desktop")
        if was: reopen_desktop(was)
        else: say("Không cần (lúc đầu Desktop không chạy)")
    if manual:
        out(); warn("Upload skill bằng tay: Claude Desktop > Customize > Skills > + > Upload skill")
        warn(f"  chọn {short(SKILL_ZIP)} (thư mục đã được mở sẵn; xoá bản cũ nếu có)")
        show_zip()
    done = [d for d in res["desktops"] if d["config"] == "ok" and d["skill"] in ("ok", "skipped")]
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
