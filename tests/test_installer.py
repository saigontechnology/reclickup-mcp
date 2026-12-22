"""installer/install.py: config merge and the gateway skill install, in a temp HOME (no Desktop, no network)."""
import importlib.util, json, os, shutil, sys, tempfile, unittest, zipfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(home):
    os.environ.update({"HOME": home, "USERPROFILE": home, "LOCALAPPDATA": os.path.join(home, "Local"), "APPDATA": os.path.join(home, "Roaming")})
    spec = importlib.util.spec_from_file_location("rc_install", os.path.join(ROOT, "installer", "install.py"))
    m = importlib.util.module_from_spec(spec); sys.argv = ["install.py"]; spec.loader.exec_module(m); return m


class Installer(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(); self.old = dict(os.environ); self.I = load(self.home)
    def tearDown(self):
        os.environ.clear(); os.environ.update(self.old); shutil.rmtree(self.home, ignore_errors=True)

    def test_config_keeps_everything_else(self):
        p = os.path.join(self.home, "claude_desktop_config.json")
        open(p, "w", encoding="utf-8-sig").write(json.dumps({"deploymentMode": "3p", "preferences": {"x": 1},
            "mcpServers": {"refigma-mcp": {"command": "cmd"}, "reclickup-mcp": {"command": "old", "env": {"RECLICKUP_CLICKUP_TOKEN": "t"}}}}))
        self.I.write_config(p, "/bin/uvx", "/pkg/reclickup-mcp.tar.gz")
        c = json.load(open(p, encoding="utf-8"))
        self.assertEqual(c["deploymentMode"], "3p"); self.assertEqual(c["preferences"], {"x": 1}); self.assertIn("refigma-mcp", c["mcpServers"])
        e = c["mcpServers"]["reclickup-mcp"]
        self.assertEqual(e["args"], ["--python", "3.12", "--from", "/pkg/reclickup-mcp.tar.gz", "reclickup-mcp"])
        self.assertEqual(e["env"], {"RECLICKUP_CLICKUP_TOKEN": "t"})
        self.assertTrue([f for f in os.listdir(self.home) if f.startswith("claude_desktop_config.json.bak-reclickup-")])

    def test_gateway_skill_is_merged_into_the_local_plugin(self):
        gw = os.path.join(self.home, "Claude-3p"); store = os.path.join(gw, "local-agent-mode-sessions", "05c3b859", "00000000")
        other = os.path.join(store, "cowork_plugins", "marketplaces", "local-desktop-app-uploads", "claude-ai-skills", "skills", "docs")
        os.makedirs(other); open(os.path.join(other, "SKILL.md"), "w").write("x")
        os.makedirs(os.path.join(gw, "local-agent-mode-sessions", "skills-plugin", "a", "b"))
        z = os.path.join(self.home, "s.zip")
        with zipfile.ZipFile(z, "w") as f: f.writestr("clickup-user-story/SKILL.md", "skill"); f.writestr("clickup-user-story/scripts/a.py", ""); f.writestr("clickup-user-story/VERSION", "9.9.9+t\n")
        self.I.SKILL_ZIP = z
        self.assertEqual(self.I.bundle_version(), "9.9.9+t")
        self.assertEqual(self.I.install_skill_gateway(gw), "ok"); self.assertEqual(self.I.install_skill_gateway(gw), "ok")   # twice: idempotent
        sk = os.path.join(os.path.dirname(other), "clickup-user-story")
        self.assertTrue(os.path.exists(os.path.join(sk, "scripts", "a.py"))); self.assertTrue(os.path.exists(os.path.join(other, "SKILL.md")))
        ins = json.load(open(os.path.join(store, "cowork_plugins", "installed_plugins.json")))
        self.assertEqual(list(ins["plugins"]), ["claude-ai-skills@local-desktop-app-uploads"])
        self.assertFalse(os.path.exists(os.path.join(gw, "local-agent-mode-sessions", "skills-plugin", "a", "b", "cowork_plugins")))

    def test_unused_gateway_folder_is_not_listed(self):
        sup = os.path.join(self.home, "Library", "Application Support")
        os.makedirs(os.path.join(sup, "Claude")); gw = os.path.join(sup, "Claude-3p")
        os.makedirs(os.path.join(gw, "local-agent-mode-sessions", "skills-plugin", "a"))      # Desktop's own cache only
        json.dump({"mcpServers": {}}, open(os.path.join(gw, "claude_desktop_config.json"), "w"))
        self.assertEqual([k for k, _ in self.I.desktops()], ["official"])
        json.dump({"deploymentMode": "3p"}, open(os.path.join(gw, "claude_desktop_config.json"), "w"))
        self.assertEqual([k for k, _ in self.I.desktops()], ["official", "gateway"])

    def test_one_desktop_done_is_success(self):
        def run(res):
            res["mcp_version"] = "9"; res["desktops"] += [{"kind": "official", "path": "o", "config": "ok", "skill": "ok", "skill_version": "9"},
                                                          {"kind": "gateway", "path": "g", "config": "ok", "skill": "boom", "skill_version": None}]
            return 0
        self.I.run = run
        self.I.main()
        st = json.load(open(self.I.STATUS, encoding="utf-8"))
        self.assertTrue(st["ok"])

    def test_summary_writes_status_json_that_the_mcp_tool_reads(self):
        res = {"time": "t", "ok": True, "computer": "PC", "user": "ba", "package_version": "9.9.9+t", "mcp_version": "9.9.9+t",
               "browser_tools": 21, "desktops": [{"kind": "official", "path": "p", "config": "ok", "skill": "skipped", "skill_version": None},
               {"kind": "gateway", "path": "g", "config": "ok", "skill": "ok", "skill_version": "9.9.9+t"}], "errors": [], "log": "l"}
        self.I.summary(res)
        self.assertEqual(json.load(open(self.I.STATUS, encoding="utf-8"))["desktops"][1]["skill_version"], "9.9.9+t")
        sys.path.insert(0, os.path.join(ROOT, "reclickup_mcp"))
        import server
        old = server.updater_state_dir
        server.updater_state_dir = lambda: self.I.STATE
        try: info = server.version_info()
        finally: server.updater_state_dir = old
        self.assertEqual(info["last_update"]["package_version"], "9.9.9+t")
        self.assertEqual(info["reclickup_mcp"]["version"], server.VERSION)

    def test_second_run_says_up_to_date(self):
        I = self.I; os.makedirs(I.STATE, exist_ok=True)
        z = os.path.join(self.home, "s.zip")
        with zipfile.ZipFile(z, "w") as f: f.writestr("clickup-user-story/SKILL.md", "s"); f.writestr("clickup-user-story/VERSION", "1.0+a\n")
        tar = os.path.join(self.home, "p.tar.gz"); open(tar, "wb").write(b"pkg-a")
        I.SKILL_ZIP, I.TARBALL = z, tar
        gw = os.path.join(self.home, "Claude-3p"); os.makedirs(os.path.join(gw, "local-agent-mode-sessions", "acc", "org", "cowork_plugins"))
        found, pkg = [("gateway", gw)], os.path.join(I.STATE, "reclickup-mcp.tar.gz")
        self.assertEqual(I.up_to_date(found, "/bin/uvx")[1], "máy chưa cài lần nào")
        shutil.copyfile(tar, pkg); I.write_config(os.path.join(gw, "claude_desktop_config.json"), "/bin/uvx", pkg)
        self.assertEqual(I.install_skill_gateway(gw), "ok")
        json.dump({"ok": True, "package_version": "1.0+a", "time": "t0", "desktops": [{"kind": "gateway", "path": gw, "config": "ok",
                   "skill": "ok"}]}, open(I.STATUS, "w"))
        last, why = I.up_to_date(found, "/bin/uvx"); self.assertTrue(last, why)
        # a new package version, or a skill copy that is not this version -> update again
        with zipfile.ZipFile(z, "w") as f: f.writestr("clickup-user-story/SKILL.md", "s"); f.writestr("clickup-user-story/VERSION", "1.1+b\n")
        self.assertIn("gói này là 1.1+b", I.up_to_date(found, "/bin/uvx")[1])
        with zipfile.ZipFile(z, "w") as f: f.writestr("clickup-user-story/SKILL.md", "s"); f.writestr("clickup-user-story/VERSION", "1.0+a\n")
        sk = I.gateway_skill_dir(os.path.join(gw, "local-agent-mode-sessions", "acc", "org")); open(os.path.join(sk, "VERSION"), "w").write("0.9\n")
        self.assertIn("skill", I.up_to_date(found, "/bin/uvx")[1])

    def test_busy_desktop_gets_a_loud_warning(self):
        import io, contextlib
        I = self.I; I.desktop_activity = lambda: (45, 1); buf = io.StringIO()
        with contextlib.redirect_stdout(buf): go = I.confirm_close()          # no console to ask -> goes on, but warns
        self.assertTrue(go)
        self.assertIn("ĐANG LÀM VIỆC", buf.getvalue()); self.assertIn("1 phiên Claude Code / Cowork", buf.getvalue())
        I.desktop_activity = lambda: (0, 0); buf = io.StringIO()
        with contextlib.redirect_stdout(buf): I.confirm_close()
        self.assertNotIn("ĐANG LÀM VIỆC", buf.getvalue()); self.assertIn("Claude Desktop đang mở", buf.getvalue())


if __name__ == "__main__": unittest.main()
