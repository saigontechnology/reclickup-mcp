"""clickup_web_* tools: ClickUp through its own web app (webapi.py), with the session in reclickup's headless Edge.
Not counted against the official MCP's daily call limit. clickup_web_open (a real page in the browser) lives in
server.py because it drives a tab."""
import json, re, time
from datetime import datetime

import webapi
from md2delta import md_to_delta
from delta2md import delta_to_md
import base64, mimetypes, os

NOTE = (" Browser route: ClickUp's web app with the session in reclickup's headless Edge - NOT counted against the "
        "official ClickUp MCP's daily call limit. NOT_LOGGED_IN -> call clickup_relogin.")
WS = {"type": "string", "description": "Workspace id (digits). Optional when a link gives it or only one workspace was used."}
TASK = {"type": "string", "description": "Task id (e.g. 86abc1xyz) or link https://app.clickup.com/t/<workspace>/<task>."}
PRIO = {"type": "string", "enum": ["urgent", "high", "normal", "low", "none"]}
DUE = {"type": "string", "description": "YYYY-MM-DD or YYYY-MM-DD HH:MM (local time), or 'none' to clear."}
USERS = {"type": "array", "items": {"type": ["string", "integer"]}, "description": "User ids, emails, names or 'me'."}
STRS = {"type": "array", "items": {"type": "string"}}


def obj(props, req=()):
    return {"type": "object", "properties": props, "required": list(req)}


TOOLS = [
    {"name": "clickup_web_get_task", "annotations": {"readOnlyHint": True},
     "description": "Read a task: name, status, priority, due date, assignees, tags, list, description as markdown, and its comments (with ids)." + NOTE,
     "inputSchema": obj({"task_id": TASK, "workspace_id": WS, "include_comments": {"type": "boolean", "default": True}}, ["task_id"])},
    {"name": "clickup_web_list_tasks", "annotations": {"readOnlyHint": True},
     "description": "List the tasks of a list (id, name, status, priority, due, assignees, tags, url). Optional filters: statuses, assignee, name text." + NOTE,
     "inputSchema": obj({"list_id": {"type": "string"}, "include_closed": {"type": "boolean", "default": False},
                         "statuses": STRS, "assignee": {"type": "string", "description": "User id, email, name or 'me'."},
                         "search": {"type": "string", "description": "Case-insensitive text in the task name."},
                         "limit": {"type": "integer", "default": 100}, "workspace_id": WS}, ["list_id"])},
    {"name": "clickup_web_create_task",
     "description": "Create a task (or a subtask with parent_task_id) in a list. Description from markdown_path / delta_path / files (preferred: the server reads the file) or inline markdown_description; supports headings, bold, lists, checklists and tables (team style). Optional status, priority, due_date, assignees, tags." + NOTE,
     "inputSchema": obj({"list_id": {"type": "string", "description": "Numeric list id."}, "name": {"type": "string"},
                         "markdown_description": {"type": "string"}, "markdown_path": {"type": "string", "description": "Path of a markdown draft (.md) on the user's computer; preferred over re-typing. Its leading '# Title' names the task when name is not given."},
                         "delta_path": {"type": "string", "description": "Path of a JSON Quill delta (e.g. fix_delta.py output) to use as the description."},
                         "files": STRS, "status": {"type": "string"}, "priority": PRIO,
                         "due_date": DUE, "assignees": USERS, "tags": STRS,
                         "parent_task_id": {"type": "string", "description": "Create it as a subtask of this task."}, "workspace_id": WS}, ["list_id"])},
    {"name": "clickup_web_update_task",
     "description": "Update a task: fix_tables (repair half-width / uncoloured tables in place), name, description (markdown_description, or markdown_path / delta_path / files read from the user's computer; REPLACES the whole description - read it first to edit part of it; edits in place, keeping comments, history and the link), status, priority, due_date, move to list_id, add/remove assignees and tags (tags must exist in the space; create with clickup_web_tag)." + NOTE,
     "inputSchema": obj({"task_id": TASK, "fix_tables": {"type": "boolean", "description": "Repair the task's OWN description tables in place (840px widths, green bold header, bold 'Scenario N' lines); nothing else changes."},
                         "name": {"type": "string"}, "markdown_description": {"type": "string"}, "markdown_path": {"type": "string", "description": "Path of a markdown draft (.md) on the user's computer; preferred over re-typing. Its leading '# Title' names the task when name is not given."},
                         "delta_path": {"type": "string", "description": "Path of a JSON Quill delta (e.g. fix_delta.py output) to use as the description."},
                         "files": STRS, 
                         "status": {"type": "string"}, "priority": PRIO, "due_date": DUE,
                         "list_id": {"type": "string", "description": "Move the task to this list (its new home list)."},
                         "add_assignees": USERS, "remove_assignees": USERS, "add_tags": STRS, "remove_tags": STRS,
                         "workspace_id": WS}, ["task_id"])},
    {"name": "clickup_web_delete_task", "annotations": {"destructiveHint": True},
     "description": "Delete a task (to ClickUp's trash). Only when the user clearly asked to delete it." + NOTE,
     "inputSchema": obj({"task_id": TASK, "workspace_id": WS}, ["task_id"])},
    {"name": "clickup_web_comment",
     "description": "Add, edit or delete a task comment, or reply in a comment's thread. create needs text; reply needs comment_id (the thread's top comment) + text; update needs comment_id + text (replaces it); delete needs comment_id. Ids (and parent_id of replies) come from clickup_web_get_task." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["create", "reply", "update", "delete"]}, "task_id": TASK,
                         "comment_id": {"type": "string"}, "text": {"type": "string"}, "workspace_id": WS}, ["action", "task_id"])},
    {"name": "clickup_web_relation",
     "description": "Add or remove a relation between two tasks. type 'waiting_on' = task_id waits on other_task_id; 'blocking' = task_id blocks other_task_id; 'link' = plain link." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["add", "remove"]}, "task_id": TASK, "other_task_id": TASK,
                         "type": {"type": "string", "enum": ["waiting_on", "blocking", "link"]}, "workspace_id": WS},
                        ["action", "task_id", "other_task_id", "type"])},
    {"name": "clickup_web_tag",
     "description": "Create or delete a tag in a space (to add/remove tags on a task use clickup_web_update_task add_tags/remove_tags), or list a space's tags." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["list", "create", "delete"]}, "space_id": {"type": "string"},
                         "name": {"type": "string"}, "fg_color": {"type": "string"}, "bg_color": {"type": "string"},
                         "workspace_id": WS}, ["action", "space_id"])},
    {"name": "clickup_web_time",
     "description": "Time tracking: 'current' (running timer), 'start' (task_id, description), 'stop', 'add' a manual entry (task_id, start 'YYYY-MM-DD HH:MM', duration_minutes, description), 'list' entries between from/to dates (optional task_id)." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["current", "start", "stop", "add", "list"]}, "from": {"type": "string"}, "to": {"type": "string"}, "task_id": TASK,
                         "start": {"type": "string"}, "duration_minutes": {"type": "number"}, "description": {"type": "string"},
                         "workspace_id": WS}, ["action"])},
    {"name": "clickup_web_hierarchy", "annotations": {"readOnlyHint": True},
     "description": "Spaces, folders and lists of a workspace (ids and names), to find a list_id." + NOTE,
     "inputSchema": obj({"workspace_id": WS})},
    {"name": "clickup_web_get_list", "annotations": {"readOnlyHint": True},
     "description": "A list's name, space, folder, statuses (valid values for status) and description." + NOTE,
     "inputSchema": obj({"list_id": {"type": "string"}, "workspace_id": WS}, ["list_id"])},
    {"name": "clickup_web_members", "annotations": {"readOnlyHint": True},
     "description": "Workspace members (id, name, email, role); 'query' filters by name or email. Also tells which user is 'me'." + NOTE,
     "inputSchema": obj({"query": {"type": "string"}, "workspace_id": WS})},
    {"name": "clickup_web_doc",
     "description": ("ClickUp Docs: 'search' docs by name, 'pages' of a doc, 'read' a page as markdown, 'create_doc' (name + space_id / "
                     "folder_id / list_id), 'create_page' (doc_id, name, content, optional parent_page_id), 'write_page' (doc_id + page_id: "
                     "content replaces the page body, or mode 'append'). Content = markdown or markdown_path / delta_path / files like "
                     "clickup_doc_write (team table style, tables fitted to the Doc's 720px). Takes ~0.5 s; prefer it to clickup_doc_write." + NOTE),
     "inputSchema": obj({"action": {"type": "string", "enum": ["search", "pages", "read", "create_doc", "create_page", "write_page"]},
                         "query": {"type": "string"}, "name": {"type": "string"},
                         "space_id": {"type": "string"}, "folder_id": {"type": "string"}, "list_id": {"type": "string"},
                         "parent_page_id": {"type": "string"}, "mode": {"type": "string", "enum": ["replace", "append"], "default": "replace"},
                         "markdown": {"type": "string"}, "markdown_path": {"type": "string"}, "delta_path": {"type": "string"},
                         "files": STRS,
                         "doc_id": {"type": "string"}, "page_id": {"type": "string"},
                         "url": {"type": "string", "description": "Doc page link app.clickup.com/<ws>/v/dc/<doc>/<page> (gives doc_id and page_id)."},
                         "workspace_id": WS}, ["action"])},
    {"name": "clickup_web_search", "annotations": {"readOnlyHint": True},
     "description": "Search the workspace (tasks, lists, folders, docs, ...) by text, like ClickUp's search box. Returns type, id, title and url." + NOTE,
     "inputSchema": obj({"query": {"type": "string"}, "limit": {"type": "integer", "default": 20},
                         "type": {"type": "string", "enum": ["task", "doc", "list", "folder", "space", "dashboard", "whiteboard"],
                                  "description": "Only this kind of result."}, "workspace_id": WS}, ["query"])},
    {"name": "clickup_web_custom_field",
     "description": "Custom fields: 'list' the fields available on a list (id, name, type, options) or the values on a task; 'set' a value on a task (field by id or name; drop_down / labels take option names)." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["list", "set"]}, "list_id": {"type": "string"}, "task_id": TASK,
                         "field": {"type": "string", "description": "Field id or name."}, "value": {}, "workspace_id": WS}, ["action"])},
    {"name": "clickup_web_container",
     "description": "Create a folder (space_id + name) or a list (space_id or folder_id + name), rename one (folder_id / list_id + name), or delete one (only when the user clearly asked)." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["create_folder", "create_list", "rename", "delete"]},
                         "space_id": {"type": "string"}, "folder_id": {"type": "string"}, "list_id": {"type": "string"},
                         "name": {"type": "string"}, "workspace_id": WS}, ["action"])},
    {"name": "clickup_web_attachment",
     "description": "Attach a file to a task ('upload': path of a file on the user's computer, or base64 + filename) or 'list' a task's attachments (name, size, url)." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["upload", "list"]}, "task_id": TASK, "path": {"type": "string"},
                         "base64": {"type": "string"}, "filename": {"type": "string"}, "workspace_id": WS}, ["action", "task_id"])},
    {"name": "clickup_web_reminder",
     "description": "Personal reminders: 'list', 'create' (title, due 'YYYY-MM-DD HH:MM', description), 'update' (reminder_id + title / due / description / done), 'delete'." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["list", "create", "update", "delete"]}, "reminder_id": {"type": "string"},
                         "title": {"type": "string"}, "due": {"type": "string"}, "description": {"type": "string"},
                         "done": {"type": "boolean"}, "include_done": {"type": "boolean"}, "workspace_id": WS}, ["action"])},
    {"name": "clickup_web_chat",
     "description": "ClickUp Chat: 'channels' (channels and DMs with ids), 'messages' of a channel (newest first), 'send' a message (channel_id + text), 'update' / 'delete' your message (channel_id + message_id). Messages are seen by everyone in the channel: send only what the user asked for." + NOTE,
     "inputSchema": obj({"action": {"type": "string", "enum": ["channels", "messages", "send", "update", "delete"]},
                         "channel_id": {"type": "string"}, "message_id": {"type": "string"}, "text": {"type": "string"},
                         "limit": {"type": "integer", "default": 30}, "workspace_id": WS}, ["action"])},
]
NAMES = {t["name"] for t in TOOLS}


class ArgError(webapi.WebError): pass


def task_ref(v, ws=None):
    t = str(v or "").strip()
    m = re.search(r"/t/(?:(\d+)/)?([A-Za-z0-9_-]+)", t)
    if m: t = m.group(2); ws = ws or m.group(1)
    if not t: raise ArgError("task_id is required.")
    return t, ws


def due_ms(v):
    v = str(v).strip()
    if v.lower() == "none": return None
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try: return int(datetime.strptime(v, f).timestamp() * 1000), f != "%Y-%m-%d"
        except ValueError: pass
    raise ArgError(f"date must be YYYY-MM-DD or YYYY-MM-DD HH:MM, got {v!r}.")


def iso(ms, with_time=True):
    if not ms: return None
    d = datetime.fromtimestamp(int(ms) / 1000)
    return d.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")


class People:
    """Resolves 'me', ids, emails and names to user ids, loading the member list only when a name is given."""
    def __init__(self, ws, deadline): self.ws, self.deadline, self._m, self._me = ws, deadline, None, None
    def me(self):
        if self._me is None: self._me = webapi.me(self.ws, self.deadline)
        return self._me
    def all(self):
        if self._m is None:
            _, r = webapi.members(self.ws, self.deadline)
            self._m = [m["user"] for m in r.get("members") or [] if m.get("user")]
        return self._m
    def name(self, uid):
        for u in self.all():
            if u.get("id") == uid: return u.get("username") or u.get("email")
        return None
    def resolve(self, v):
        if isinstance(v, int) or str(v).strip().isdigit(): return int(v)
        s = str(v).strip().lower()
        if s in ("me", "myself", "tôi"): return self.me()
        hits = [u for u in self.all() if s == (u.get("email") or "").lower() or s == (u.get("username") or "").lower()]
        hits = hits or [u for u in self.all() if s in (u.get("username") or "").lower() or s in (u.get("email") or "").lower()]
        if len(hits) != 1:
            raise ArgError(f"user {v!r}: {'no member matches' if not hits else 'several members match: ' + ', '.join(h.get('username') or h.get('email') for h in hits[:5])}.")
        return hits[0]["id"]


def summary(t, ws, people=None):
    tm = t.get("time_mgmt") or {}
    st = t.get("status"); st = st.get("status") if isinstance(st, dict) else st
    pr = t.get("priority"); pr = PR(pr)
    ass = [u["userid"] for u in t.get("users") or [] if u.get("type") == "assigned"]
    out = {"id": t.get("id"), "name": t.get("name"), "status": st, "priority": pr,
           "due_date": iso(tm.get("due_date"), tm.get("due_date_time")), "assignees": ass,
           "tags": [x.get("name") if isinstance(x, dict) else x for x in t.get("tags") or []],
           "list_id": t.get("subcategory") if not isinstance(t.get("subcategory"), dict) else t["subcategory"].get("id"),
           "url": f"https://app.clickup.com/t/{ws}/{t.get('id')}"}
    if people and ass: out["assignee_names"] = [people.name(a) for a in ass]
    return out


def PR(p):
    if isinstance(p, dict): p = p.get("priority") or p.get("id")
    try: return webapi.PRIORITY_NAME.get(int(p))
    except (TypeError, ValueError): return p or None


def fields_body(a, people):
    """PUT /tasks/v1/task body for the simple fields."""
    b = {}
    if a.get("name") is not None: b["name"] = a["name"]
    if a.get("status"): b["status"] = a["status"]
    if a.get("priority"):
        if a["priority"] == "none": b["priority"] = None
        elif a["priority"] in webapi.PRIORITY: b["priority"] = webapi.PRIORITY[a["priority"]]
        else: raise ArgError("priority must be urgent, high, normal, low or none.")
    if a.get("due_date"):
        d = due_ms(a["due_date"])
        b.update({"due_date": None} if d is None else {"due_date": d[0], "due_date_time": d[1]})
    if a.get("list_id"): b["subcategory"] = str(a["list_id"])
    add = [people.resolve(x) for x in a.get("add_assignees") or a.get("assignees") or []]
    rem = [people.resolve(x) for x in a.get("remove_assignees") or []]
    if add or rem: b["assignees"] = {k: v for k, v in (("add", add), ("rem", rem)) if v}
    return b


def check_status(task_id, wanted, ws, deadline):
    """The web API ignores an unknown status instead of failing: report it like the official tool would."""
    if not wanted: return None
    _, task = webapi.get_task(task_id, ws, deadline)
    st = task.get("status"); st = st.get("status") if isinstance(st, dict) else st
    if (st or "").lower() == wanted.lower(): return None
    try:
        _, lst = webapi.get_list(summary(task, ws)["list_id"], ws, deadline)
        valid = [s["status"] for s in lst.get("statuses") or []]
    except Exception: valid = []
    return f"status {wanted!r} was not applied (task is {st!r}). Valid statuses: {', '.join(valid) or 'see clickup_web_get_list'}."


def dispatch(name, a, deadline):
    ws = str(a.get("workspace_id") or "").strip() or None
    if name == "clickup_web_get_task":
        tid, ws = task_ref(a.get("task_id"), ws)
        wid, t = webapi.get_task(tid, ws, deadline)
        out = summary(t, wid); out["description"] = delta_to_md(t.get("content")) if t.get("content") else (t.get("text_content") or "")
        if a.get("include_comments", True):
            _, cs = webapi.list_comments(tid, wid, deadline)
            out["comments"] = [{"id": str(c.get("id")), "user_id": c.get("userid"), "date": iso(c.get("date")),
                                **({"reply_to": str(c.get("parent"))} if c.get("type") == 2 else {}),
                                "text": (c.get("text_content") or webapi.comment_text(c)).rstrip("\n")} for c in cs]
        return out

    if name == "clickup_web_list_tasks":
        wid, ids = webapi.list_task_ids(a["list_id"], a.get("include_closed"), ws, deadline)
        _, ts = webapi.tasks_bulk(ids, wid, deadline)
        people = People(wid, deadline)
        rows = [summary(t, wid) for t in ts]
        if a.get("statuses"):
            want = {s.lower() for s in a["statuses"]}; rows = [r for r in rows if (r["status"] or "").lower() in want]
        if a.get("assignee"):
            uid = people.resolve(a["assignee"]); rows = [r for r in rows if uid in r["assignees"]]
        if a.get("search"):
            q = a["search"].lower(); rows = [r for r in rows if q in (r["name"] or "").lower()]
        lim = int(a.get("limit") or 100)
        return {"list_id": str(a["list_id"]), "count": len(rows), "tasks": rows[:lim], "truncated": len(rows) > lim}

    if name == "clickup_web_create_task":
        desc, title = task_content(a)
        tname = a.get("name") or title
        if not tname: raise ArgError("name is required (or a markdown file whose first line is '# Title').")
        if a.get("parent_task_id"):
            par, ws = task_ref(a["parent_task_id"], ws)
            body = {"name": tname, "v2": True, "parent": par}
            if desc is not None: body["content"] = json.dumps(desc, ensure_ascii=False)
            wid, r = webapi.call("POST", f"/tasks/v1/subcategory/{a['list_id']}/task", body, ws, deadline); tid = r.get("id")
        else:
            wid, tid = webapi.create_task(str(a["list_id"]), tname, desc, ws, deadline)
        rest = fields_body({k: a.get(k) for k in ("status", "priority", "due_date", "assignees")}, People(wid, deadline))
        warn = []
        if rest:
            webapi.put_task(tid, rest, wid, deadline)
            w = check_status(tid, a.get("status"), wid, deadline); warn += [w] if w else []
        if a.get("tags"): webapi.set_tags(tid, a["tags"], True, wid, deadline)
        out = {"success": True, "task_id": tid, "name": tname, "task_url": f"https://app.clickup.com/t/{wid}/{tid}", "via": "browser"}
        if desc is not None: out["tables"] = table_report(webapi.get_task(tid, wid, deadline)[1].get("content"))
        if warn: out["warnings"] = warn
        return out

    if name == "clickup_web_update_task":
        tid, ws = task_ref(a.get("task_id"), ws)
        people = People(ws, deadline)
        body = fields_body(a, people)
        desc, _ = task_content(a); fixed = None
        if a.get("fix_tables"):
            if desc is not None: raise ArgError("fix_tables repairs the current description; don't pass a new description with it.")
            from fixdelta import fix_delta
            _, cur = webapi.get_task(tid, ws, deadline)
            if not cur.get("content"): raise ArgError("the task has no description to fix.")
            desc, fixed = fix_delta(cur["content"])
            if not fixed: raise ArgError("the task's description has no tables; nothing to fix.")
        if desc is not None: body["content"] = json.dumps(desc, ensure_ascii=False)
        if not body and not a.get("add_tags") and not a.get("remove_tags"):
            raise ArgError("Nothing to update: give name, a description (markdown_description / markdown_path / delta_path), status, priority, due_date, list_id, assignees or tags.")
        wid, warn = ws, []
        if body:
            wid, _ = webapi.put_task(tid, body, ws, deadline)
            w = check_status(tid, a.get("status"), wid, deadline); warn += [w] if w else []
        if a.get("add_tags"): wid = webapi.set_tags(tid, a["add_tags"], True, wid, deadline)
        if a.get("remove_tags"): wid = webapi.set_tags(tid, a["remove_tags"], False, wid, deadline)
        out = {"success": not warn, "task_id": tid, "task_url": f"https://app.clickup.com/t/{wid}/{tid}",
               "updated": sorted(set(body) | ({"tags"} if a.get("add_tags") or a.get("remove_tags") else set())), "via": "browser"}
        if desc is not None: out["tables"] = table_report(webapi.get_task(tid, wid, deadline)[1].get("content"))
        if fixed: out["fixed_widths"] = fixed
        if warn: out["warnings"] = warn
        return out

    if name == "clickup_web_delete_task":
        tid, ws = task_ref(a.get("task_id"), ws)
        return {"success": True, "deleted": tid, "workspace_id": webapi.delete_task(tid, ws, deadline), "via": "browser"}

    if name == "clickup_web_comment":
        tid, ws = task_ref(a.get("task_id"), ws)
        act = a.get("action"); cid = str(a.get("comment_id") or "").strip()
        if act == "create":
            if not a.get("text"): raise ArgError("text is required to create a comment.")
            _, cid = webapi.add_comment(tid, a["text"], ws, deadline)
        elif act == "reply":
            if not cid or not a.get("text"): raise ArgError("reply needs comment_id (the thread's top comment) and text.")
            _, rid = webapi.reply_comment(tid, cid, a["text"], ws, deadline)
            return {"success": True, "action": "reply", "task_id": tid, "reply_to": cid, "comment_id": rid, "via": "browser"}
        elif act in ("update", "delete"):
            if not cid: raise ArgError(f"comment_id is required to {act} a comment (get it from clickup_web_get_task).")
            if act == "update":
                if not a.get("text"): raise ArgError("text is required to update a comment.")
                webapi.edit_comment(tid, cid, a["text"], ws, deadline)
            else: webapi.delete_comment(tid, cid, ws, deadline)
        else: raise ArgError("action must be create, update or delete.")
        return {"success": True, "action": act, "task_id": tid, "comment_id": cid, "via": "browser"}

    if name == "clickup_web_relation":
        tid, ws = task_ref(a.get("task_id"), ws); oid, ws = task_ref(a.get("other_task_id"), ws)
        add = a.get("action") != "remove"; typ = a.get("type")
        if typ == "waiting_on": webapi.dependency(tid, oid, add, ws, deadline)
        elif typ == "blocking": webapi.dependency(oid, tid, add, ws, deadline)
        elif typ == "link": webapi.link(tid, oid, add, ws, deadline)
        else: raise ArgError("type must be waiting_on, blocking or link.")
        return {"success": True, "action": "add" if add else "remove", "type": typ, "task_id": tid, "other_task_id": oid, "via": "browser"}

    if name == "clickup_web_tag":
        sp = str(a["space_id"]); act = a.get("action")
        if act == "list":
            wid, r = webapi.call("GET", f"/tasks/v1/tag?project_id={sp}", None, ws, deadline)
            return {"space_id": sp, "tags": [{"name": t["name"], "fg": t.get("tag_fg"), "bg": t.get("tag_bg")} for t in r.get("tags") or []]}
        if not a.get("name"): raise ArgError("name is required.")
        if act == "create": webapi.create_space_tag(sp, a["name"], a.get("fg_color") or "#ffffff", a.get("bg_color") or "#7c4dff", ws, deadline)
        elif act == "delete": webapi.delete_space_tag(sp, a["name"], ws, deadline)
        else: raise ArgError("action must be list, create or delete.")
        return {"success": True, "action": act, "space_id": sp, "name": a["name"], "via": "browser"}

    if name == "clickup_web_time":
        act = a.get("action")
        def entry(r):
            d = (r or {}).get("data") or None
            if not d: return None
            t = d.get("task") or {}
            return {"id": d.get("id"), "task_id": t.get("id"), "task_name": t.get("name"), "start": iso(d.get("start")),
                    "duration_minutes": round(abs(int(d.get("duration") or 0)) / 60000, 1) if d.get("duration") else None,
                    "description": d.get("description")}
        if act == "current": return {"running": entry(webapi.time_current(ws, deadline)[1])}
        if act == "stop": return {"stopped": entry(webapi.time_stop(ws, deadline)[1]), "via": "browser"}
        if act == "list":
            now = int(time.time() * 1000)
            f = due_ms(a["from"])[0] if a.get("from") else now - 14 * 86400000
            t = due_ms(a["to"])[0] + (86400000 if len(str(a["to"]).strip()) == 10 else 0) if a.get("to") else now
            rows = [entry({"data": d}) for d in (webapi.time_entries(f, t, ws, deadline)[1].get("data") or [])]
            if a.get("task_id"):
                tid, ws = task_ref(a["task_id"], ws); rows = [r for r in rows if r and r["task_id"] == tid]
            return {"from": iso(f), "to": iso(t), "count": len(rows), "entries": rows,
                    "total_minutes": round(sum(r["duration_minutes"] or 0 for r in rows if r), 1)}
        tid, ws = task_ref(a.get("task_id"), ws)
        if act == "start": return {"started": entry(webapi.time_start(tid, a.get("description"), ws, deadline)[1]), "via": "browser"}
        if act == "add":
            if not a.get("start") or not a.get("duration_minutes"): raise ArgError("add needs start ('YYYY-MM-DD HH:MM') and duration_minutes.")
            st = due_ms(a["start"])
            if st is None: raise ArgError("start is required.")
            return {"added": entry(webapi.time_add(tid, st[0], float(a["duration_minutes"]) * 60000, a.get("description"), ws, deadline)[1]), "via": "browser"}
        raise ArgError("action must be current, start, stop or add.")

    if name == "clickup_web_hierarchy":
        wid, r = webapi.hierarchy(ws, deadline)
        spaces = []
        for p in r.get("projects") or []:
            sp = {"id": p["id"], "name": p.get("name"), "lists": [], "folders": []}
            for c in p.get("categories") or []:
                lists = [{"id": s["id"], "name": s.get("name")} for s in c.get("subcategories") or []]
                if c.get("hidden"): sp["lists"] += lists
                else: sp["folders"].append({"id": c["id"], "name": c.get("name"), "lists": lists})
            spaces.append(sp)
        return {"workspace_id": wid, "spaces": spaces}

    if name == "clickup_web_get_list":
        wid, r = webapi.get_list(a["list_id"], ws, deadline)
        cat = r.get("category") if isinstance(r.get("category"), dict) else {}
        return {"id": r.get("id"), "name": r.get("name"), "space_id": r.get("project_id"), "space": r.get("project_name"),
                "folder_id": cat.get("id"), "folder": None if cat.get("hidden") else cat.get("name"),
                "statuses": [{"status": s["status"], "type": s.get("type")} for s in r.get("statuses") or []],
                "description": delta_to_md(r["content"]) if r.get("content") else "",
                "url": f"https://app.clickup.com/{wid}/v/li/{r.get('id')}"}

    if name == "clickup_web_members":
        people = People(ws, deadline); q = (a.get("query") or "").lower()
        rows = [{"id": u.get("id"), "name": u.get("username"), "email": u.get("email")} for u in people.all()
                if not q or q in (u.get("username") or "").lower() or q in (u.get("email") or "").lower()]
        return {"me": people.me(), "count": len(rows), "members": rows}

    if name == "clickup_web_doc":
        act = a.get("action"); doc, page = a.get("doc_id"), a.get("page_id")
        m = re.search(r"app\.clickup\.com/(\d+)/(?:v/dc|docs)/([A-Za-z0-9-]+)(?:/([A-Za-z0-9-]+))?", a.get("url") or "")
        if m: ws = ws or m.group(1); doc = doc or m.group(2); page = page or m.group(3)
        if act == "search":
            wid, docs = webapi.doc_search(a.get("query") or "", ws, deadline)
            return {"docs": [{"id": d["id"], "name": d.get("name"), "url": f"https://app.clickup.com/{wid}/v/dc/{d['id']}"} for d in docs]}
        if not doc and act != "create_doc": raise ArgError("doc_id (or url) is required.")
        if act == "pages":
            wid, r = webapi.doc_pages(doc, ws, deadline)
            return {"doc_id": doc, "pages": [{"id": p["id"], "name": p.get("name"), "parent": p.get("parent"),
                                              "url": f"https://app.clickup.com/{wid}/v/dc/{doc}/{p['id']}"}
                                             for p in r.get("pages") or [] if not p.get("deleted") and not p.get("archived")]}
        if act == "read":
            if not page: raise ArgError("page_id (or a page url) is required.")
            wid, p = webapi.doc_page(doc, page, ws, deadline)
            return {"doc_id": doc, "page_id": page, "name": p.get("name"),
                    "content": delta_to_md(p["content"]) if p.get("content") else (p.get("text_content") or ""),
                    "url": f"https://app.clickup.com/{wid}/v/dc/{doc}/{page}"}
        if act == "create_doc":
            kind = next((k for k in ("list", "folder", "space") if a.get(k + "_id")), None)
            if not kind or not a.get("name"): raise ArgError("create_doc needs name and space_id, folder_id or list_id.")
            wid, v = webapi.create_doc(a["name"], kind, a[kind + "_id"], ws, deadline)
            _, pg = webapi.doc_pages(v["id"], wid, deadline)
            first = next((p["id"] for p in pg.get("pages") or []), None)
            return {"success": True, "doc_id": v["id"], "first_page_id": first, "url": f"https://app.clickup.com/{wid}/v/dc/{v['id']}", "via": "browser"}
        if act in ("create_page", "write_page"):
            delta, title = doc_content(a)
            if act == "create_page":
                wid, p = webapi.create_page(doc, a.get("name") or title or "Untitled", delta, a.get("parent_page_id"), ws, deadline)
                page = p["id"]
            else:
                if not page: raise ArgError("write_page needs page_id (or a page url).")
                if a.get("mode") == "append":
                    _, cur = webapi.doc_page(doc, page, ws, deadline)
                    old_ops = json.loads(cur["content"]).get("ops", []) if cur.get("content") else []
                    delta = {"ops": old_ops + delta["ops"]}
                wid, _ = webapi.update_page(doc, page, a.get("name"), delta, ws, deadline)
            _, back = webapi.doc_page(doc, page, wid, deadline)
            return {"success": True, "action": act, "doc_id": doc, "page_id": page, "tables": table_report(back.get("content"), 720),
                    "url": f"https://app.clickup.com/{wid}/v/dc/{doc}/{page}", "via": "browser"}
        raise ArgError("action must be search, pages, read, create_doc, create_page or write_page.")
    if name == "clickup_web_search":
        wid, items = webapi.search(a["query"], int(a.get("limit") or 20), ws, deadline, a.get("type"))
        rows = []
        for e in items:
            kind, _, oid = (e.get("externalID") or "").partition(":")
            url = {"task": f"https://app.clickup.com/t/{oid}",          # results can come from the user's other workspaces "subcategory": f"https://app.clickup.com/{wid}/v/li/{oid}",
                   "view": f"https://app.clickup.com/{wid}/v/dc/{oid}"}.get(kind)
            rows.append({"type": e.get("typeName") or e.get("type"), "id": oid or e.get("id"), "title": e.get("title"), **({"url": url} if url else {})})
        return {"query": a["query"], "count": len(rows), "results": rows}

    if name == "clickup_web_custom_field":
        act = a.get("action")
        wid, r = webapi.custom_fields(ws, deadline); defs = r.get("fields") or []
        def brief(f):
            opts = ((f.get("type_config") or {}).get("options")) or []
            return {"id": f["id"], "name": f.get("name"), "type": f.get("type"),
                    **({"options": [o.get("name") or o.get("label") for o in opts]} if opts else {})}
        if act == "list":
            if a.get("task_id"):
                tid, wid = task_ref(a["task_id"], wid)
                _, vals = webapi.task_fields(tid, [f["id"] for f in defs], wid, deadline); byid = {f["id"]: f for f in defs}
                def shown(f, v):
                    opts = {str(o.get("id")): o.get("name") or o.get("label") for o in ((f or {}).get("type_config") or {}).get("options") or []}
                    if isinstance(v, list): return [opts.get(str(x), x) for x in v]
                    return opts.get(str(v), v) if opts else v
                return {"task_id": tid, "values": [{"field_id": v.get("field_id"), "name": (byid.get(v.get("field_id")) or {}).get("name"),
                                                    "value": shown(byid.get(v.get("field_id")), v.get("value"))} for v in vals
                                                   if v.get("value") not in (None, "", [])]}
            lid = str(a.get("list_id") or "")
            rows = [brief(f) for f in defs if not lid or any(str(x.get("id")) == lid for x in f.get("subcategories") or [])]
            return {"list_id": lid or None, "fields": rows}
        if act == "set":
            tid, wid = task_ref(a.get("task_id"), wid)
            key = str(a.get("field") or "").strip()
            hits = [f for f in defs if f["id"] == key] or [f for f in defs if (f.get("name") or "").lower() == key.lower()]
            if len(hits) != 1: raise ArgError(f"field {key!r}: {'not found' if not hits else 'several fields have that name, pass the id'}.")
            f = hits[0]; val = a.get("value")
            opts = ((f.get("type_config") or {}).get("options")) or []
            if opts and val is not None:
                def opt(v):
                    o = [o for o in opts if str(v).lower() in (str(o.get("id")).lower(), str(o.get("name") or o.get("label") or "").lower())]
                    if not o: raise ArgError(f"{v!r} is not an option of {f.get('name')}: {', '.join(str(x.get('name') or x.get('label')) for x in opts)}")
                    return o[0]["id"]
                val = [opt(v) for v in val] if isinstance(val, list) else opt(val)
            webapi.set_custom_field(tid, f["id"], val, wid, deadline)
            return {"success": True, "task_id": tid, "field": f.get("name"), "field_id": f["id"], "via": "browser"}
        raise ArgError("action must be list or set.")

    if name == "clickup_web_container":
        act = a.get("action")
        if act == "create_folder":
            if not a.get("space_id") or not a.get("name"): raise ArgError("create_folder needs space_id and name.")
            wid, r = webapi.create_folder(a["space_id"], a["name"], ws, deadline)
            return {"success": True, "folder_id": r.get("id"), "name": r.get("name"), "via": "browser"}
        if act == "create_list":
            if not a.get("name") or not (a.get("space_id") or a.get("folder_id")): raise ArgError("create_list needs name and space_id or folder_id.")
            wid, r = webapi.create_list(a["name"], a.get("space_id"), a.get("folder_id"), ws, deadline)
            return {"success": True, "list_id": r.get("id"), "name": r.get("name"), "url": f"https://app.clickup.com/{wid}/v/li/{r.get('id')}", "via": "browser"}
        kind = "list" if a.get("list_id") else "folder" if a.get("folder_id") else None
        if not kind: raise ArgError(f"{act} needs list_id or folder_id.")
        oid = a[kind + "_id"]
        if act == "rename":
            if not a.get("name"): raise ArgError("rename needs name.")
            webapi.rename(kind, oid, a["name"], ws, deadline)
        elif act == "delete": webapi.delete_container(kind, oid, ws, deadline)
        else: raise ArgError("action must be create_folder, create_list, rename or delete.")
        return {"success": True, "action": act, kind + "_id": oid, "via": "browser"}

    if name == "clickup_web_attachment":
        tid, ws = task_ref(a.get("task_id"), ws)
        if a.get("action") == "upload":
            if a.get("path"):
                import sources
                path = sources.resolve(a["path"]); data = open(path, "rb").read(); fname = a.get("filename") or os.path.basename(path)
            elif a.get("base64") and a.get("filename"):
                data = base64.b64decode(a["base64"]); fname = a["filename"]
            else: raise ArgError("upload needs path, or base64 + filename.")
            if len(data) > 100 * 1024 * 1024: raise ArgError("file is larger than 100 MB.")
            wid, r = webapi.upload_attachment(tid, fname, data, mimetypes.guess_type(fname)[0] or "application/octet-stream", ws, deadline)
            return {"success": True, "task_id": tid, "attachment_id": r.get("id"), "name": r.get("title") or fname, "size": len(data),
                    "url": r.get("url"), "via": "browser"}
        if a.get("action") == "list":
            wid, t = webapi.get_task(tid, ws, deadline)
            ids = [(x.get("attachment_id") or x.get("id")) if isinstance(x, dict) else x for x in t.get("attachments") or []]
            if not ids: return {"task_id": tid, "attachments": []}
            _, r = webapi.attachments(ids, wid, deadline)
            return {"task_id": tid, "attachments": [{"id": x.get("id"), "name": x.get("title"), "size": x.get("size"),
                    "mimetype": x.get("mimetype"), "date": iso(x.get("date")), "url": x.get("url")} for x in r.get("attachments") or [] if not x.get("deleted")]}
        raise ArgError("action must be upload or list.")

    if name == "clickup_web_reminder":
        act = a.get("action")
        def due_iso(v):
            d = due_ms(v)
            if d is None: raise ArgError("due is required.")
            return datetime.utcfromtimestamp(d[0] / 1000).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        def brief(r): return {"id": r.get("id"), "title": r.get("title"), "due": r.get("dueDate"), "status": r.get("dueDateStatus")}
        if act == "list":
            _, r = webapi.reminders(a.get("include_done"), ws, deadline); return {"reminders": [brief(x) for x in r.get("reminders") or []]}
        if act == "create":
            if not a.get("title") or not a.get("due"): raise ArgError("create needs title and due.")
            _, r = webapi.create_reminder(a["title"], due_iso(a["due"]), a.get("description"), ws, deadline)
            return {"success": True, **brief(r), "via": "browser"}
        if not a.get("reminder_id"): raise ArgError(f"{act} needs reminder_id (from action list).")
        if act == "update":
            b = {}
            if a.get("title"): b["title"] = a["title"]
            if a.get("due"): b["dueDate"] = due_iso(a["due"])
            if a.get("description") is not None: b["description"] = json.dumps({"ops": [{"insert": a["description"] + "\n"}]})
            if a.get("done") is not None: b["isCompleted"] = bool(a["done"])
            if not b: raise ArgError("nothing to update.")
            _, r = webapi.update_reminder(a["reminder_id"], b, ws, deadline); return {"success": True, **brief(r), "via": "browser"}
        if act == "delete":
            webapi.delete_reminder(a["reminder_id"], ws, deadline); return {"success": True, "deleted": a["reminder_id"], "via": "browser"}
        raise ArgError("action must be list, create, update or delete.")

    if name == "clickup_web_chat":
        act = a.get("action"); room = a.get("channel_id")
        if act == "channels":
            wid, rooms = webapi.chat_rooms(ws, deadline)
            return {"channels": [{"id": r["id"], "type": r.get("type"), "name": r.get("name"), "visibility": r.get("visibility"),
                                  "members": len(r.get("members") or [])} for r in rooms]}
        if not room: raise ArgError(f"{act} needs channel_id (from action channels).")
        if act == "messages":
            _, r = webapi.chat_messages(room, a.get("limit") or 30, ws, deadline)
            return {"channel_id": room, "messages": [{"id": str(c.get("id")), "user_id": c.get("userid"), "date": iso(c.get("date")),
                                                      "text": (c.get("text_content") or webapi.comment_text(c)).rstrip("\n")} for c in r.get("comments") or []]}
        if act == "send":
            if not a.get("text"): raise ArgError("send needs text.")
            _, mid = webapi.chat_send(room, a["text"], ws, deadline); return {"success": True, "channel_id": room, "message_id": mid, "via": "browser"}
        if not a.get("message_id"): raise ArgError(f"{act} needs message_id.")
        if act == "update":
            if not a.get("text"): raise ArgError("update needs text.")
            webapi.chat_edit(room, a["message_id"], a["text"], ws, deadline)
        elif act == "delete": webapi.chat_delete(room, a["message_id"], ws, deadline)
        else: raise ArgError("action must be channels, messages, send, update or delete.")
        return {"success": True, "action": act, "channel_id": room, "message_id": a["message_id"], "via": "browser"}
    raise KeyError(name)


def doc_content(a):
    """Delta for a Doc page from markdown / markdown_path / delta_path / files (same inputs as clickup_doc_write),
    with every table fitted to the Doc's 720px column."""
    import sources
    from delta2doc import fit_doc
    if not any(a.get(k) for k in ("markdown", "markdown_path", "delta_path", "files", "delta")):
        return {"ops": [{"insert": "\n"}]}, None
    delta, title = sources.build(a)
    ops = delta["ops"] if isinstance(delta, dict) else delta
    ops = [dict(o, insert={"table-embed": fit_doc(o["insert"]["table-embed"])}) if isinstance(o.get("insert"), dict) and "table-embed" in o["insert"] else o
           for o in ops]
    return {"ops": ops}, title


CONTENT_KEYS = ("markdown_description", "markdown_path", "delta_path", "files", "delta")


def task_content(a):
    """(delta, title) for a task description from inline markdown_description and/or files; (None, None) if none given.
    Tables keep the task style (840px, green header, bold scenarios) that md2delta writes."""
    if not any(a.get(k) not in (None, "", []) for k in CONTENT_KEYS):
        return None, None
    import sources
    ops, title = [], None
    if a.get("markdown_description"):
        ops += md_to_delta(a["markdown_description"], skip_title=False)["ops"]
    if any(a.get(k) for k in ("markdown_path", "delta_path", "files", "delta")):
        d, title = sources.build({k: a.get(k) for k in ("markdown_path", "delta_path", "files", "delta")})
        ops += d["ops"]
    return {"ops": sources.renumber_tables(ops)}, title


def table_report(content, total=840):
    """Per table, read back from ClickUp: header, column widths, their sum, green cells, 'Scenario' lines not bold."""
    try: ops = (json.loads(content) if isinstance(content, str) else content or {}).get("ops", [])
    except ValueError: return []
    out = []
    for o in ops:
        te = o.get("insert", {}).get("table-embed") if isinstance(o.get("insert"), dict) else None
        if not te: continue
        widths = [int((c.get("attributes") or {}).get("width") or 0) for c in te.get("columns", [])]
        cells = te.get("cells", {})
        head = "".join(x["insert"] for x in (cells.get("1:1") or {}).get("content", []) if isinstance(x.get("insert"), str)).strip()
        green = sum(1 for v in cells.values() if (v.get("attributes") or {}).get("cell-bg-color"))
        loose = [x["insert"].strip()[:30] for v in cells.values() for x in v.get("content", [])
                 if isinstance(x.get("insert"), str) and x["insert"].lstrip().lower().startswith("scenario") and not (x.get("attributes") or {}).get("bold")]
        r = {"head": head[:30], "widths": widths, "sum": sum(widths), "green_cells": green}
        if loose: r["scenarios_not_bold"] = loose
        r["ok"] = sum(widths) == total and green > 0 and not loose
        out.append(r)
    return out
