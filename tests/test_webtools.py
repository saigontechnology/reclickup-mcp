"""clickup_web_* tools (webapi.py) without network: listing, argument checks, the RATE_LIMIT hint, token cache.
Run: python -m unittest discover -s tests -v"""
import json, os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reclickup_mcp"))
from test_server import Server
import webapi

WEB = {"clickup_web_search", "clickup_web_custom_field", "clickup_web_container", "clickup_web_attachment", "clickup_web_reminder", "clickup_web_chat", "clickup_web_doc", "clickup_web_time", "clickup_web_relation", "clickup_web_list_tasks", "clickup_web_open", "clickup_web_get_task", "clickup_web_create_task", "clickup_web_update_task", "clickup_web_delete_task", "clickup_web_comment"}


class WebTools(unittest.TestCase):
    def test_listed_with_official_tools(self):
        s = Server()
        try:
            names = {t["name"] for t in s.call_raw("tools/list", {})["result"]["tools"]}
            self.assertTrue(WEB <= names, names)
            self.assertIn("clickup_update_task", names)
        finally: s.close()

    def test_initialize_tells_the_model_about_the_browser(self):
        s = Server()
        try:
            r = s.call_raw("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
            self.assertIn("headless", r["instructions"]); self.assertIn("clickup_web_open", r["instructions"])
            err, text, _ = s.tool("clickup_web_open", {"url": "https://example.com/x"})
            self.assertTrue(err); self.assertIn("app.clickup.com", text)
        finally: s.close()

    def test_rate_limit_error_points_to_web_tools(self):
        s = Server(mode="ratelimit")
        try:
            m = s.call_raw("tools/call", {"name": "clickup_update_task", "arguments": {"task_id": "x"}})["result"]
            self.assertTrue(m["isError"])
            self.assertIn("Daily MCP limit reached", m["content"][0]["text"])
            self.assertIn("clickup_web_update_task", m["content"][-1]["text"]); self.assertEqual(len(m["content"]), 2)
        finally: s.close()

    def test_no_hint_on_normal_result(self):
        s = Server()
        try:
            m = s.call_raw("tools/call", {"name": "clickup_get_task", "arguments": {"task_id": "429"}})["result"]
            self.assertEqual(len(m["content"]), 1)
        finally: s.close()

    def test_argument_errors_need_no_browser(self):
        s = Server()
        try:
            err, text, _ = s.tool("clickup_web_comment", {"action": "update", "task_id": "abc", "text": "x"})
            self.assertTrue(err); self.assertIn("comment_id is required", text)
            err, text, _ = s.tool("clickup_web_update_task", {"task_id": "abc"})
            self.assertTrue(err); self.assertIn("Nothing to update", text)
        finally: s.close()


class TokenCache(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.old = webapi.CACHE; webapi.CACHE = os.path.join(self.d, "webtoken.json")
    def tearDown(self): webapi.CACHE = self.old

    def test_cached_token_used_until_near_expiry(self):
        webapi._save({"111": {"token": "t1", "exp": time.time() + 3600, "host": "https://h"}})
        self.assertEqual(webapi.session("111", time.time() + 50), ("111", "https://h", "t1"))
        self.assertEqual(webapi.default_workspace(), "111")
        grabbed = []
        real = webapi._grab
        webapi._grab = lambda ws, dl: grabbed.append(ws) or ("111", {"token": "t2", "exp": time.time() + 9999, "host": "https://h"})
        try:
            webapi._save({"111": {"token": "t1", "exp": time.time() + 60, "host": "https://h"}})   # expires in 1 min
            self.assertEqual(webapi.session("111", time.time() + 50)[2], "t2")
            self.assertEqual(grabbed, ["111"])
            if os.name != "nt": self.assertEqual(os.stat(webapi.CACHE).st_mode & 0o777, 0o600)
        finally: webapi._grab = real


if __name__ == "__main__": unittest.main()


class DeltaToMarkdown(unittest.TestCase):
    def test_round_trip_and_editor_list_format(self):
        from md2delta import md_to_delta
        from delta2md import delta_to_md
        md = "## Goal\n\n**Bold** and *it*, `code`, [l](https://x.y)\n\n- a\n- b\n\n- [x] done\n\n| No. | Acceptance Criteria |\n|---|---|\n| 1 | **Given** x<br>When y |"
        d = md_to_delta(md, skip_title=False)
        self.assertEqual(md_to_delta(delta_to_md(d), skip_title=False), d)
        ed = {"ops": [{"insert": "x"}, {"insert": "\n", "attributes": {"list": {"list": "bullet"}}}]}   # as ClickUp stores it
        self.assertEqual(delta_to_md(ed), "- x")


class TaskContentAndFix(unittest.TestCase):
    MD = "# M-1-1: Export\n\n| User Story Name | M-1-1 Export |\n| --- | --- |\n| Status | Draft |\n\n# **Acceptance Criteria**\n\n| No. | Acceptance Criteria |\n| --- | --- |\n| 01 | Scenario 1: Xuất file<br>• Given x |\n"

    def test_file_gives_title_and_team_tables(self):
        import webtools
        d = tempfile.mkdtemp(); p = os.path.join(d, "s_DRAFT.md"); open(p, "w", encoding="utf-8").write(self.MD)
        delta, title = webtools.task_content({"markdown_path": p})
        self.assertEqual(title, "M-1-1: Export")
        rep = webtools.table_report({"ops": delta["ops"]})
        self.assertEqual([r["sum"] for r in rep], [840, 840]); self.assertTrue(all(r["ok"] for r in rep))
        self.assertEqual(webtools.task_content({}), (None, None))

    def test_fix_delta_repairs_half_width_tables(self):
        from md2delta import md_to_delta
        from fixdelta import fix_delta
        import webtools
        d = md_to_delta(self.MD)
        for o in d["ops"]:
            te = o["insert"].get("table-embed") if isinstance(o["insert"], dict) else None
            if not te: continue
            for c in te["columns"]: c["attributes"]["width"] = "238"
            for cell in te["cells"].values():
                (cell.get("attributes") or {}).pop("cell-bg-color", None)
                for x in cell["content"]: (x.get("attributes") or {}).pop("bold", None)
        self.assertFalse(any(r["ok"] for r in webtools.table_report(d)))
        fixed, rep = fix_delta(json.dumps(d))
        self.assertEqual([r["new"] for r in rep], [[170, 670], [60, 780]])
        self.assertTrue(all(r["ok"] for r in webtools.table_report(fixed)))

    def test_key_value_table_survives_read_back_bold(self):
        from md2delta import md_to_delta
        from delta2md import delta_to_md
        d = md_to_delta(self.MD)
        self.assertEqual(md_to_delta("# M-1-1: Export\n\n" + delta_to_md(d)), d)   # "**User Story Name**" is still the key-value table
