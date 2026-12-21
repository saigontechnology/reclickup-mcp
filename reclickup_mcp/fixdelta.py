"""Repair a task description delta in place: column widths (total 840, team presets), green bold header row (or key
column of the "User Story Name" table), bold "Scenario N" lines. Text, links, ids, other colours and non-table content
are kept. Same logic as the clickup-user-story skill's scripts/fix_delta.py, for clickup_web_update_task fix_tables."""
import json, re
from md2delta import PRESETS, HEADER_BG, fallback

SCEN = re.compile(r'^\s*Scenario\s+\d+', re.I)


def _lines(ops):
    out, cur = [], []
    for o in ops:
        ins, a = o["insert"], o.get("attributes")
        if not isinstance(ins, str): cur.append((ins, a)); continue
        parts = ins.split("\n")
        for i, p in enumerate(parts):
            if p: cur.append((p, a))
            if i < len(parts) - 1: out.append((cur, a if ins == "\n" else None)); cur = []
    if cur: out.append((cur, None))
    return out


def _rebuild(ops, force_bold=False):
    res = []
    for segs, nl in _lines(ops):
        text = "".join(s for s, _ in segs if isinstance(s, str))
        b = force_bold or bool(SCEN.match(text))
        for s, a in segs:
            a = dict(a or {})
            if b and isinstance(s, str): a["bold"] = True
            res.append({"insert": s, **({"attributes": a} if a else {})})
        res.append({"insert": "\n", **({"attributes": nl} if nl else {})})
    return res


def _cell_text(c): return "".join(o["insert"] for o in c["content"] if isinstance(o["insert"], str)).strip()


def fix_delta(delta):
    """-> (fixed delta, [{"head", "old", "new"}] per table). Accepts a dict, an ops list or the raw JSON string."""
    d = json.loads(delta) if isinstance(delta, str) else json.loads(json.dumps(delta))
    if isinstance(d, list): d = {"ops": d}
    report = []
    for o in d.get("ops", []):
        ins = o.get("insert")
        if not (isinstance(ins, dict) and "table-embed" in ins): continue
        te = ins["table-embed"]; n = len(te["columns"])
        header = [_cell_text(te["cells"].get(f"1:{c}", {"content": []})) for c in range(1, n + 1)]
        kv = header[0] == "User Story Name"
        key = ("User Story Name",) if kv else tuple(header)
        widths = PRESETS.get(key) or fallback(header)
        if len(widths) != n: widths = fallback(header)
        old = [int((c.get("attributes") or {}).get("width") or 0) for c in te["columns"]]
        for col, w in zip(te["columns"], widths): col.setdefault("attributes", {})["width"] = str(w)
        for k, cell in te["cells"].items():
            r, c = map(int, k.split(":"))
            is_head = (r == 1 and not kv) or (kv and c == 1)
            cell["content"] = _rebuild(cell["content"], force_bold=is_head)
            if is_head: cell.setdefault("attributes", {})["cell-bg-color"] = HEADER_BG
        report.append({"head": " | ".join(header[:3])[:40], "old": old, "new": list(widths)})
    return d, report
