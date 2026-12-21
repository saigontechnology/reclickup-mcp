"""ClickUp's own web-app API, driven with the session in reclickup's headless Edge. It does not count against the
official MCP's daily limit (Free plan: 100 calls / 24 h, then RATE_LIMIT_EXCEEDED), so the clickup_web_* tools keep
working when that limit is hit.

The web app does not send the cu_jwt cookie as its bearer ("JWT_015 Token missing workspace_id"): it uses a
per-workspace JWT (claims user, workspace_id, session_token; lives 48 h) on a regional host
(https://frontdoor-prod-<region>.clickup.com). Both are read from the Authorization header of a request the app
itself sends after it loads in the headless Edge, then cached in ~/.reclickup/webtoken.json (mode 600).
These endpoints are not a public API: ClickUp can change them. Verified 2026-12-21.
"""
import base64, json, os, time, urllib.error, urllib.parse, urllib.request, uuid

import browser
import websocket                       # websocket-client

CACHE = os.path.join(browser.STATE_DIR, "webtoken.json")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/154.0.0.0 Safari/537.36 Edg/154.0.0.0")
GRAB_TIMEOUT = 25


class WebError(RuntimeError): pass


def claims(tok):
    try: return json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=="))
    except Exception: return {}


def _load():
    try: return json.load(open(CACHE))
    except Exception: return {}


def _save(d):
    os.makedirs(browser.STATE_DIR, exist_ok=True)
    fd = os.open(CACHE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f: json.dump(d, f)


def forget(ws):
    d = _load(); d.pop(str(ws), None); _save(d)


def default_workspace():
    """The only workspace with a cached token, else None."""
    d = {k: v for k, v in _load().items() if v.get("exp", 0) > time.time() + 300}
    return next(iter(d)) if len(d) == 1 else None


def _grab(ws, deadline):
    """Open ClickUp in a new headless tab and read the bearer the app sends for workspace `ws` (or any, if ws is None)."""
    with browser.job(timeout=max(0.0, min(15.0, deadline - time.time() - GRAB_TIMEOUT))):
        browser.ensure()
        cdp = browser.CDP
        target = json.load(urllib.request.urlopen(urllib.request.Request(
            cdp + "/json/new?" + urllib.parse.quote("about:blank", safe=""), method="PUT"), timeout=5))
        sock = websocket.create_connection(target["webSocketDebuggerUrl"], suppress_origin=True, timeout=2)
        try:
            sock.send(json.dumps({"id": 1, "method": "Network.enable"}))
            url = f"https://app.clickup.com/{ws}/home" if ws else "https://app.clickup.com/"
            sock.send(json.dumps({"id": 2, "method": "Page.navigate", "params": {"url": url}}))
            end = min(deadline - 3, time.time() + GRAB_TIMEOUT)
            while time.time() < end:
                try: m = json.loads(sock.recv())
                except websocket.WebSocketTimeoutException: continue
                if m.get("method") == "Page.frameNavigated" or m.get("method") == "Network.requestWillBeSent":
                    u = (m["params"].get("frame") or m["params"].get("request") or {}).get("url", "")
                    if "/login" in u and "app.clickup.com" in u:
                        raise WebError("NOT_LOGGED_IN: the ClickUp session in reclickup's browser expired - run clickup_relogin.")
                if m.get("method") != "Network.requestWillBeSent": continue
                r = m["params"]["request"]
                a = next((v for k, v in r["headers"].items() if k.lower() == "authorization"), "")
                if not a.lower().startswith("bearer "): continue
                tok = a.split(None, 1)[1].strip(); c = claims(tok)
                wid = str(c.get("workspace_id") or "")
                if not wid or (ws and wid != str(ws)): continue
                host = urllib.parse.urlsplit(r["url"]); host = f"{host.scheme}://{host.netloc}"
                if "clickup.com" not in host: continue
                return wid, {"token": tok, "exp": c.get("exp", time.time() + 3600), "host": host}
        finally:
            try: sock.close()
            except Exception: pass
            try: urllib.request.urlopen(cdp + "/json/close/" + target["id"], timeout=5).read()
            except Exception: pass
    raise WebError(f"TIMEOUT: ClickUp did not load in reclickup's browser in time (workspace {ws or '?'}). "
                   "Nothing was changed; call the tool again. If it keeps failing, run clickup_relogin.")


def session(ws, deadline, fresh=False):
    """(workspace_id, host, token) for `ws`; grabs a new token when none is cached or it expires within 10 min."""
    ws = str(ws) if ws else default_workspace()
    d = _load()
    e = d.get(ws) if ws else None
    if fresh or not e or e.get("exp", 0) < time.time() + 600:
        wid, e = _grab(ws, deadline)
        d = _load(); d[wid] = e; _save(d); ws = wid
    return ws, e["host"], e["token"]


def call(method, path, body=None, ws=None, deadline=None, extra=None):
    """One request to the web API. `path` may contain {ws}. Retries once with a fresh token on 401/403/JWT errors."""
    deadline = deadline or time.time() + 50
    for attempt in (0, 1):
        wid, host, tok = session(ws, deadline, fresh=attempt == 1)
        h = {"Authorization": "Bearer " + tok, "X-Workspace-ID": wid, "X-CSRF": "1", "Accept": "application/json",
             "Content-Type": "application/json", "Origin": "https://app.clickup.com",
             "Referer": "https://app.clickup.com/", "User-Agent": UA}
        h.update(extra or {})
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(host + path.format(ws=wid), data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=max(5, min(30, deadline - time.time()))) as r:
                status, text = r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            status, text = e.code, e.read().decode("utf-8", "replace")
        except Exception as e:
            raise WebError(f"Error: could not reach ClickUp ({e}).")
        try: out = json.loads(text) if text else {}
        except ValueError: out = {"raw": text[:500]}
        if attempt == 0 and (status in (401, 403) and "JWT" in text or status == 401):
            forget(wid); continue
        if status >= 400:
            msg = out.get("err") or out.get("message") or out.get("raw") or text[:300] if isinstance(out, dict) else text[:300]
            ecode = out.get("ECODE", "") if isinstance(out, dict) else ""
            raise WebError(f"ClickUp web API {method} {path.split('?')[0].format(ws=wid)} -> HTTP {status} {ecode} {msg}".strip())
        return wid, out
    raise WebError("Error: ClickUp rejected the session twice; run clickup_relogin.")


# ------------------------------------------------------------------------------------------- operations
def _text_ops(text):
    """Plain comment text -> comment ops (one line per \n)."""
    return [{"text": text, "attributes": {}}, {"text": "\n", "attributes": {}}]


def comment_text(c):
    parts = c.get("comment") or []
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)).rstrip("\n")


def get_task(task_id, ws=None, deadline=None):
    wid, r = call("POST", "/task-v3/experience/{ws}/tasks/bulk", {"ids": [task_id], "fields": ["core"]}, ws, deadline)
    t = (r.get("tasks") or [{}])[0]
    if t.get("status") != "found":
        raise WebError(f"Task {task_id} not found in workspace {wid} (or no access).")
    return wid, t["data"]["task"]


def delta_text(content):
    """Task content (JSON string of a Quill delta) -> plain text."""
    try: ops = json.loads(content).get("ops", []) if isinstance(content, str) else (content or {}).get("ops", [])
    except ValueError: return content or ""
    return "".join(o["insert"] if isinstance(o.get("insert"), str) else "[table]\n" if "table-embed" in str(o.get("insert")) else ""
                   for o in ops)


def create_task(list_id, name, delta=None, ws=None, deadline=None):
    body = {"name": name, "v2": True}
    if delta is not None: body["content"] = json.dumps(delta, ensure_ascii=False)
    wid, r = call("POST", f"/tasks/v1/subcategory/{list_id}/task", body, ws, deadline)
    tid = r.get("id") or (r.get("task") or {}).get("id")
    if not tid: raise WebError(f"ClickUp did not return a task id: {json.dumps(r)[:300]}")
    return wid, tid


def update_task(task_id, name=None, delta=None, ws=None, deadline=None):
    body = {}
    if name is not None: body["name"] = name
    if delta is not None: body["content"] = json.dumps(delta, ensure_ascii=False)
    if not body: raise WebError("Nothing to update: give name and/or markdown_description.")
    wid, r = call("PUT", f"/tasks/v1/task/{task_id}", body, ws, deadline)
    return wid, r.get("task") or r


def delete_task(task_id, ws=None, deadline=None):
    return call("DELETE", f"/tasks/v1/task/{task_id}", None, ws, deadline)[0]


CPATH = "/comment-service/v3/workspaces/{ws}/comments/task/"


def list_comments(task_id, ws=None, deadline=None):
    wid, r = call("POST", "/comment-service/v3/workspaces/{ws}/comments/search",
                  {"filters": {"parent": {"id": task_id, "type": "task", "include_replies": True}}, "limit": 100}, ws, deadline)
    items = r.get("comments") or r.get("data") or r.get("items") or []
    return wid, items


def add_comment(task_id, text, ws=None, deadline=None):
    cid = str(uuid.uuid4())
    body = {"comment": _text_ops(text), "id": cid, "root_parent_id": task_id, "root_parent_type": 1, "roomId": task_id,
            "parent": task_id, "type": 1, "attachment_ids": [], "key": "1_" + task_id, "reactions": [],
            "comment_date": int(time.time() * 1000)}
    wid, r = call("POST", CPATH + task_id, body, ws, deadline, extra={"Idempotency-Key": cid})
    return wid, str(r.get("id"))


def edit_comment(task_id, comment_id, text, ws=None, deadline=None):
    return call("PUT", CPATH + f"{task_id}/{comment_id}", {"comment": _text_ops(text)}, ws, deadline,
                extra={"Idempotency-Key": str(comment_id)})[0]


def delete_comment(task_id, comment_id, ws=None, deadline=None):
    return call("DELETE", CPATH + f"{task_id}/{comment_id}", None, ws, deadline)[0]


# ----------------------------------------------------------------- more operations (verified 2026-12-21)
PRIORITY = {"urgent": 1, "high": 2, "normal": 3, "low": 4}
PRIORITY_NAME = {1: "urgent", 2: "high", 3: "normal", 4: "low"}


def me(ws=None, deadline=None):
    _, r = call("GET", "/user/v1/sessionSettings/user", None, ws, deadline)
    return int(r["userid"])


def tasks_bulk(ids, ws=None, deadline=None):
    """Task objects for ids (up to ~100 per call), in the order given; missing ones are skipped."""
    out = {}
    for i in range(0, len(ids), 100):
        wid, r = call("POST", "/task-v3/experience/{ws}/tasks/bulk", {"ids": ids[i:i + 100], "fields": ["core"]}, ws, deadline)
        ws = wid
        for t in r.get("tasks") or []:
            if t.get("status") == "found": out[t["object_id"]] = t["data"]["task"]
    return ws, [out[i] for i in ids if i in out]


def list_task_ids(list_id, include_closed=False, ws=None, deadline=None):
    body = {"id": "list", "name": "List", "parent": {"id": str(list_id), "type": 6}, "type": 1, "members": [], "group_members": [],
            "filters": {"show_closed": bool(include_closed), "op": "AND", "fields": [], "search": ""}, "sorting": {"fields": []},
            "grouping": {"field": "none", "dir": 1}, "settings": {"show_subtasks": 1}, "visibility": 1, "me_view": False}
    wid, r = call("POST", "/view/v1/genericView", body, ws, deadline)
    ids = []
    for g in ((r.get("list") or {}).get("groups") or []): ids += g.get("task_ids") or []
    return wid, ids


def put_task(task_id, body, ws=None, deadline=None):
    return call("PUT", f"/tasks/v1/task/{task_id}", body, ws, deadline)


def set_tags(task_id, names, add=True, ws=None, deadline=None):
    return call("POST" if add else "DELETE", "/tasks/v1/tag", {"task_ids": [task_id], "names": list(names)}, ws, deadline)[0]


def create_space_tag(space_id, name, fg="#ffffff", bg="#7c4dff", ws=None, deadline=None):
    return call("POST", f"/tasks/v1/project/{space_id}/tag", {"tag": {"name": name, "tag_fg": fg, "tag_bg": bg}}, ws, deadline)[0]


def delete_space_tag(space_id, name, ws=None, deadline=None):
    return call("DELETE", f"/tasks/v1/project/{space_id}/tag", {"name": name}, ws, deadline)[0]


def dependency(task_id, depends_on, add=True, ws=None, deadline=None):
    """task_id waits on depends_on (depends_on blocks task_id)."""
    if add: return call("POST", "/scheduling/v1/dependency", {"task_id": task_id, "depends_on": depends_on, "type": 1}, ws, deadline)[0]
    q = urllib.parse.urlencode({"task_id": task_id, "depends_on": depends_on})
    return call("DELETE", f"/scheduling/v1/dependency?{q}", None, ws, deadline)[0]


def link(task_id, other, add=True, ws=None, deadline=None):
    if add: return call("POST", "/tasks/v1/linkTask", {"task_id": task_id, "links_to": other, "overwrite_backlinks": False}, ws, deadline)[0]
    q = urllib.parse.urlencode({"task_id": task_id, "links_to": other})
    return call("DELETE", f"/tasks/v1/linkTask?{q}", None, ws, deadline)[0]


def time_current(ws=None, deadline=None):
    return call("GET", "/scheduling/v1/team/{ws}/time_entries/current", None, ws, deadline)


def time_start(task_id, description=None, ws=None, deadline=None):
    b = {"tid": task_id}
    if description: b["description"] = description
    return call("POST", "/scheduling/v1/team/{ws}/time_entries/start", b, ws, deadline)


def time_stop(ws=None, deadline=None):
    return call("POST", "/scheduling/v1/team/{ws}/time_entries/stop", {}, ws, deadline)


def time_add(task_id, start_ms, duration_ms, description=None, ws=None, deadline=None):
    b = {"tid": task_id, "start": int(start_ms), "duration": int(duration_ms)}
    if description: b["description"] = description
    return call("POST", "/scheduling/v1/team/{ws}/time_entries", b, ws, deadline)


def hierarchy(ws=None, deadline=None):
    return call("GET", "/hierarchy/v3/experience/sidebar/workspaces/{ws}/tree", None, ws, deadline)


def get_list(list_id, ws=None, deadline=None):
    return call("GET", f"/hierarchy/v1/subcategory/{list_id}", None, ws, deadline)


def members(ws=None, deadline=None):
    return call("GET", "/user/v1/team/{ws}/member", None, ws, deadline)


def doc_search(text="", ws=None, deadline=None):
    wid, r = call("POST", "/docs/v1/team/{ws}/docs/search", {"search": text} if text else {}, ws, deadline)
    ids = r.get("ids") or []
    if not ids: return wid, []
    _, b = call("POST", "/docs/v1/team/{ws}/docs/bulk", {"ids": ids[:100]}, wid, deadline)
    return wid, [d["data"] for d in b.get("docs") or [] if d.get("status") == "found"]


def doc_pages(doc_id, ws=None, deadline=None):
    return call("GET", f"/docs/v1/view/{doc_id}/page", None, ws, deadline)


def doc_page(doc_id, page_id, ws=None, deadline=None):
    return call("GET", f"/docs/v1/view/{doc_id}/page/{page_id}", None, ws, deadline)


# ----------------------------------------------------------------- batch 3 (verified 2026-12-21)
def search(q, limit=20, ws=None, deadline=None, asset_type=None):
    """Workspace search (tasks, lists, docs, ...). The app runs it as a GraphQL subscription on its search gateway,
    authorised with a short-lived token from /v2/sd/team/{ws}/access-token."""
    wid, r = call("GET", "/v2/sd/team/{ws}/access-token", None, ws, deadline)
    host = r["origin"].replace("https://", "wss://")
    # the app sends the keywords inside q as a query string ("/?keywords=..."); a bare word only returns recents
    params = {"keywords": q}
    if asset_type: params["assetType"] = asset_type
    query = ("subscription S($q: String!, $limit: Int) { result: search(q: $q, limit: $limit, source: LOCAL, algo: \"saiph\", "
             "origin: \"command_bar\") { items { ent { ... on Asset { id externalID title type typeName } __typename } } sourceKeys } }")
    q = "/?" + urllib.parse.urlencode(params)
    sock = websocket.create_connection(host + "/graphql/gateway?c=gws-web-1", subprotocols=["graphql-transport-ws"],
                                       header=["Origin: https://app.clickup.com", "User-Agent: " + UA],
                                       timeout=max(3, min(15, (deadline or time.time() + 20) - time.time())))
    try:
        sock.send(json.dumps({"type": "connection_init", "payload": {"Authorization": "Bearer " + r["accessToken"],
                  "clickup-client-version": "4.35.3", "clickup-surface": "client", "clickup-locale": "en-US"}}))
        if json.loads(sock.recv()).get("type") != "connection_ack": raise WebError("search: the search gateway refused the session.")
        sid = str(uuid.uuid4())
        sock.send(json.dumps({"id": sid, "type": "subscribe", "payload": {"query": query, "variables": {"q": q, "limit": int(limit)}}}))
        best, seen, end = [], set(), time.time() + 4
        while time.time() < end:
            sock.settimeout(max(0.2, end - time.time()))
            try: m = json.loads(sock.recv())
            except websocket.WebSocketTimeoutException: break
            if m.get("type") == "next":       # one message per searcher (exact, prefix, title substring...): merge them
                for it in ((m.get("payload") or {}).get("data") or {}).get("result", {}).get("items") or []:
                    key = (it.get("ent") or {}).get("externalID") or json.dumps(it)
                    if key not in seen: seen.add(key); best.append(it)
                if len(best) >= int(limit): break
            elif m.get("type") == "error": raise WebError(f"search failed: {json.dumps(m.get('payload'))[:300]}")
            elif m.get("type") == "complete": break
        return wid, [i["ent"] for i in best if i.get("ent")]
    finally:
        try: sock.close()
        except Exception: pass


def reply_comment(task_id, parent_comment_id, text, ws=None, deadline=None):
    cid = str(uuid.uuid4())
    body = {"comment": _text_ops(text), "id": cid, "root_parent_id": task_id, "root_parent_type": 1, "parent": str(parent_comment_id),
            "type": 2, "roomId": task_id, "attachment_ids": [], "reactions": [], "comment_date": int(time.time() * 1000)}
    wid, r = call("POST", f"/comment-service/v3/workspaces/{{ws}}/comments/comment/{parent_comment_id}", body, ws, deadline,
                  extra={"Idempotency-Key": cid})
    return wid, str(r.get("id"))


def custom_fields(ws=None, deadline=None):
    return call("GET", "/customFields/v1/team/{ws}/fields", None, ws, deadline)


def set_custom_field(task_id, field_id, value, ws=None, deadline=None):
    return call("POST", f"/customFields/v1/task/{task_id}/field/{field_id}", {"value": value}, ws, deadline)


def task_fields(task_id, field_ids, ws=None, deadline=None):
    """Custom field values on a task; ClickUp only returns the fields named in customFieldIds."""
    wid, r = call("POST", "/task-v3/experience/{ws}/tasks/bulk", {"ids": [task_id], "fields": ["custom_fields"],
                  "customFieldIds": list(field_ids)}, ws, deadline)
    t = (r.get("tasks") or [{}])[0]
    return wid, ((t.get("data") or {}).get("task") or {}).get("fields") or []


def create_folder(space_id, name, ws=None, deadline=None):
    return call("POST", f"/hierarchy/v1/project/{space_id}/category", {"name": name}, ws, deadline)


def create_list(name, space_id=None, folder_id=None, ws=None, deadline=None):
    path = f"/hierarchy/v1/category/{folder_id}/subcategory" if folder_id else f"/hierarchy/v1/project/{space_id}/subcategory"
    return call("POST", path, {"name": name}, ws, deadline)


def rename(kind, oid, name, ws=None, deadline=None):
    return call("PUT", f"/hierarchy/v1/{'category' if kind == 'folder' else 'subcategory'}/{oid}", {"name": name}, ws, deadline)


def delete_container(kind, oid, ws=None, deadline=None):
    return call("DELETE", f"/hierarchy/v1/{'category' if kind == 'folder' else 'subcategory'}/{oid}", None, ws, deadline)


PARENT_TYPE = {"space": 4, "folder": 5, "list": 6}


def create_doc(name, parent_kind, parent_id, ws=None, deadline=None):
    wid, r = call("POST", "/docs/v1/view", {"name": name, "type": 9, "parent": {"id": str(parent_id), "type": PARENT_TYPE[parent_kind]}}, ws, deadline)
    return wid, (r.get("view") or r)


def create_page(doc_id, name, delta, parent_page_id=None, ws=None, deadline=None):
    b = {"name": name, "content": json.dumps(delta, ensure_ascii=False)}
    if parent_page_id: b["parent"] = parent_page_id
    return call("POST", f"/docs/v1/view/{doc_id}/page", b, ws, deadline)


def update_page(doc_id, page_id, name=None, delta=None, ws=None, deadline=None):
    b = {}
    if name is not None: b["name"] = name
    if delta is not None: b["content"] = json.dumps(delta, ensure_ascii=False)
    return call("PUT", f"/docs/v1/view/{doc_id}/page/{page_id}", b, ws, deadline)


def upload_attachment(task_id, filename, data, mime="application/octet-stream", ws=None, deadline=None):
    deadline = deadline or time.time() + 50
    wid, host, tok = session(ws, deadline)
    b = "----reclickup" + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="attachment"; filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n').encode() \
           + data + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(host + f"/v1/task/{task_id}/attachment", data=body, method="POST", headers={
        "Authorization": "Bearer " + tok, "X-Workspace-ID": wid, "X-CSRF": "1", "Content-Type": "multipart/form-data; boundary=" + b,
        "Origin": "https://app.clickup.com", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=max(10, min(45, deadline - time.time()))) as r: return wid, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise WebError(f"upload failed: HTTP {e.code} {e.read()[:300].decode('utf-8', 'replace')}")


def attachments(ids, ws=None, deadline=None):
    q = "&".join("attachment_ids%5B%5D=" + urllib.parse.quote(i) for i in ids)
    return call("GET", f"/v1/attachments?includeNonPermanent=true&{q}", None, ws, deadline)


RPATH = "/data/v3/workspaces/{ws}/reminders"


def reminders(include_done=False, ws=None, deadline=None):
    return call("GET", RPATH + ("" if include_done else "?is_completed=false"), None, ws, deadline)


def create_reminder(title, due_iso, description=None, ws=None, deadline=None):
    return call("POST", RPATH, {"title": title, "dueDate": due_iso, "minutesBeforeDueDateToNotify": 0, "attachmentIds": [],
                                "description": json.dumps({"ops": [{"insert": description + "\n"}]} if description else {"ops": []})}, ws, deadline)


def update_reminder(rid, body, ws=None, deadline=None):
    return call("PUT", f"{RPATH}/{rid}", body, ws, deadline)


def delete_reminder(rid, ws=None, deadline=None):
    return call("DELETE", f"{RPATH}/{rid}", None, ws, deadline)


def time_entries(start_ms, end_ms, ws=None, deadline=None):
    return call("GET", f"/scheduling/v1/team/{{ws}}/time_entries?start_date={int(start_ms)}&end_date={int(end_ms)}", None, ws, deadline)


def chat_rooms(ws=None, deadline=None):
    wid, r = call("GET", "/chat/v1/workspaces/{ws}/chat/rooms/delta/0", None, ws, deadline)
    ids = [x["data"]["id"] for x in r.get("rooms") or [] if x.get("status") == "found"]
    if not ids: return wid, []
    _, b = call("POST", "/chat/v1/workspaces/{ws}/chat/rooms/bulk?fields=members", {"ids": ids}, wid, deadline)
    return wid, [x["data"] for x in b.get("rooms") or [] if x.get("status") == "found"]


def chat_messages(room_id, limit=30, ws=None, deadline=None):
    return call("POST", "/comment-service/v3/workspaces/{ws}/comments/search",
                {"filters": {"parent": {"id": room_id, "type": "view"}}, "limit": int(limit), "order_direction": "desc"}, ws, deadline)


def chat_send(room_id, text, ws=None, deadline=None):
    cid = str(uuid.uuid4())
    body = {"comment": _text_ops(text), "id": cid, "root_parent_id": room_id, "root_parent_type": 15, "parent": room_id,
            "roomId": room_id, "type": 1, "attachment_ids": [], "reactions": [], "comment_date": int(time.time() * 1000)}
    wid, r = call("POST", f"/comment-service/v3/workspaces/{{ws}}/comments/view/{room_id}", body, ws, deadline, extra={"Idempotency-Key": cid})
    return wid, str(r.get("id"))


def chat_edit(room_id, mid, text, ws=None, deadline=None):
    return call("PUT", f"/comment-service/v3/workspaces/{{ws}}/comments/view/{room_id}/{mid}", {"comment": _text_ops(text)}, ws, deadline,
                extra={"Idempotency-Key": str(mid)})[0]


def chat_delete(room_id, mid, ws=None, deadline=None):
    return call("DELETE", f"/comment-service/v3/workspaces/{{ws}}/comments/view/{room_id}/{mid}", None, ws, deadline)[0]
