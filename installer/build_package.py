"""Build dist/ReClickup-Update.zip: the folder a BA unzips and runs (Update-ReClickup-Windows.bat / -Mac.command).
   python3 installer/build_package.py      (needs uv for the sdist)

Every build gets its own version, stamped into the MCP package (pyproject + __version__) and the skill (VERSION file
and the last line of SKILL.md): <pyproject version>+<yyyymmdd>.<hhmm>.g<commit>[.dirty]. The repo itself is not changed:
the stamping happens in a temporary copy of the working tree."""
import datetime, os, re, shutil, subprocess, sys, tempfile, zipfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, "installer")
SKILL = "clickup-user-story"


def git(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout


def build_version():
    base = re.search(r'^version\s*=\s*"([^"]+)"', open(os.path.join(ROOT, "pyproject.toml")).read(), re.M).group(1).split("+")[0]
    sha = git("rev-parse", "--short=7", "HEAD").strip() or "nogit"
    dirty = ".dirty" if git("status", "--porcelain", "--", "reclickup_mcp", "skills", "pyproject.toml").strip() else ""
    return f"{base}+{datetime.datetime.now():%Y%m%d.%H%M}.g{sha}{dirty}"


def stamp(src, ver):
    p = os.path.join(src, "pyproject.toml"); t = open(p).read()
    open(p, "w").write(re.sub(r'^version\s*=\s*"[^"]+"', f'version = "{ver}"', t, count=1, flags=re.M))
    p = os.path.join(src, "reclickup_mcp", "__init__.py"); t = open(p).read()
    open(p, "w").write(re.sub(r'__version__\s*=\s*"[^"]+"', f'__version__ = "{ver}"', t, count=1))
    sk = os.path.join(src, "skills", SKILL)
    open(os.path.join(sk, "VERSION"), "w").write(ver + "\n")
    with open(os.path.join(sk, "SKILL.md"), "a", encoding="utf-8") as f:
        f.write(f"\n\nSkill version: {ver}\n")


def main():
    ver = build_version()
    # ReClickup-Update-v0.1.0-20261222.1053[-dirty].zip, same name for the folder inside (no "+": awkward in links)
    base, _, local = ver.partition("+")
    parts = [p for p in local.split(".") if not p.startswith("g")]
    stem = "ReClickup-Update-v" + base + ("-" + ".".join(x for x in parts if x != "dirty") if parts else "") + ("-dirty" if "dirty" in parts else "")
    global OUT, TOP
    OUT = os.path.join(ROOT, "dist", stem + ".zip"); TOP = stem + "/"
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "src")
        for rel in git("ls-files", "-co", "--exclude-standard").splitlines():   # working tree, as the tests see it
            if not os.path.isfile(os.path.join(ROOT, rel)): continue
            os.makedirs(os.path.dirname(os.path.join(src, rel)), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, rel), os.path.join(src, rel))
        stamp(src, ver)
        subprocess.run(["uv", "build", "--sdist", "-o", tmp], cwd=src, check=True, capture_output=True)
        sdist = next(f for f in os.listdir(tmp) if f.endswith(".tar.gz"))
        skill = os.path.join(tmp, SKILL + ".zip")
        with zipfile.ZipFile(skill, "w", zipfile.ZIP_DEFLATED) as z:
            base = os.path.join(src, "skills")
            for d, dirs, files in os.walk(os.path.join(base, SKILL)):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for f in files:
                    if f.endswith(".pyc") or f == ".DS_Store": continue
                    p = os.path.join(d, f); z.write(p, os.path.relpath(p, base).replace(os.sep, "/"))
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        for old in os.listdir(os.path.dirname(OUT)):                       # keep only this build
            if old.startswith("ReClickup-Update") and old.endswith(".zip"): os.remove(os.path.join(os.path.dirname(OUT), old))
        # BA sees only what to click + the guide; everything else sits in files/
        def put(z, data, name, mode=0o644):
            info = zipfile.ZipInfo(TOP + name, datetime.datetime.now().timetuple()[:6])
            info.external_attr = (0o100000 | mode) << 16; info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
        rd = lambda f: open(f, "rb").read()
        with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
            put(z, rd(os.path.join(HERE, "Update-ReClickup.bat")), "Update-ReClickup-Windows.bat")
            put(z, rd(os.path.join(HERE, "Update-ReClickup.command")), "Update-ReClickup-Mac.command", 0o755)
            put(z, rd(os.path.join(HERE, "HUONG-DAN.txt")), "HUONG-DAN.txt")
            put(z, rd(os.path.join(HERE, "install.py")), "files/install.py")
            put(z, rd(os.path.join(tmp, sdist)), "files/reclickup-mcp.tar.gz")
            put(z, rd(skill), "files/" + SKILL + ".zip")
            put(z, f"reclickup-mcp {ver}\r\n{SKILL} {ver}\r\n".encode(), "files/VERSION.txt")
    print(OUT, os.path.getsize(OUT), "bytes, version", ver)


if __name__ == "__main__":
    main()
