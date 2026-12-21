"""ClickUp Quill delta (task description, Doc page) -> markdown, for the clickup_web_* read tools.
Covers what md2delta writes plus what the editor commonly produces: headings, bold/italic/strike/code/links, bullet /
ordered / checklist items (with indent), blockquote, code block, dividers, images and table-embed tables."""
import json


def _inline(text, a):
    if not text or not a: return text
    if a.get("code"): text = f"`{text}`"
    lead = len(text) - len(text.lstrip()); trail = len(text) - len(text.rstrip())
    core = text.strip()
    if core:
        if a.get("bold"): core = f"**{core}**"
        if a.get("italic"): core = f"*{core}*"
        if a.get("strike"): core = f"~~{core}~~"
        text = text[:lead] + core + (text[len(text) - trail:] if trail else "")
    if a.get("link"): text = f"[{text}]({a['link']})"
    return text


def _cell_text(content):
    lines, cur = [], ""
    for o in content or []:
        ins = o.get("insert")
        if not isinstance(ins, str): continue
        parts = ins.split("\n")
        for i, p in enumerate(parts):
            cur += _inline(p, o.get("attributes"))
            if i < len(parts) - 1: lines.append(cur); cur = ""
    if cur: lines.append(cur)
    return "<br>".join(l for l in lines).replace("|", "\\|").strip()


def _table(t):
    rows = [r["insert"]["id"] for r in t.get("rows", [])]
    cols = [c["insert"]["id"] for c in t.get("columns", [])]
    cells = t.get("cells", {})
    grid = [[_cell_text((cells.get(f"{ri}:{ci}") or {}).get("content")) for ci in range(1, len(cols) + 1)]
            for ri in range(1, len(rows) + 1)]
    if not grid: return ""
    out = ["| " + " | ".join(grid[0]) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in grid[1:]]
    return "\n".join(out)


def delta_to_md(delta):
    if isinstance(delta, str):
        try: delta = json.loads(delta)
        except ValueError: return delta
    ops = delta.get("ops", []) if isinstance(delta, dict) else (delta or [])
    blocks, cur, counters = [], "", {}
    def end_line(a):
        nonlocal cur
        a = a or {}; ind = "  " * int(a.get("indent") or 0); line = cur; cur = ""
        lst = a.get("list")
        if isinstance(lst, dict): lst = lst.get("list")         # the editor stores {"list": {"list": "bullet"}}
        if a.get("header"): blocks.append("#" * int(a["header"]) + " " + line); counters.clear(); return
        if lst:
            n = counters.get(ind, 0) + 1 if lst == "ordered" else 0
            counters[ind] = n
            mark = {"bullet": "-", "checked": "- [x]", "unchecked": "- [ ]"}.get(lst, f"{n}.")
            blocks.append(("LI", ind + mark + " " + line)); return
        counters.clear()
        if a.get("blockquote"): blocks.append("> " + line); return
        if a.get("code-block"): blocks.append(("CODE", line)); return
        blocks.append(line)
    for o in ops:
        ins, a = o.get("insert"), o.get("attributes") or {}
        if isinstance(ins, dict):
            if cur: end_line({})
            if "table-embed" in ins: blocks.append(_table(ins["table-embed"]))
            elif "image" in ins: blocks.append(f"![]({ins['image']})")
            elif "divider" in ins: blocks.append("---")
            continue
        if not isinstance(ins, str): continue
        parts = ins.split("\n")
        for i, p in enumerate(parts):
            if p: cur += _inline(p, a)
            if i < len(parts) - 1: end_line(a)
    if cur: end_line({})
    # join: list items and code lines stay tight, everything else gets a blank line between blocks
    out, prev = [], None
    for b in blocks:
        kind = b[0] if isinstance(b, tuple) else None; text = b[1] if isinstance(b, tuple) else b
        if kind == "CODE":
            if prev == "CODE": out[-1] = out[-1][:-4] + text + "\n```"
            else: out.append("```\n" + text + "\n```")
        elif kind == "LI" and prev == "LI": out[-1] += "\n" + text
        else:
            if text == "" and prev not in (None, "LI", "CODE") and out and out[-1] == "": continue
            out.append(text)
        prev = kind
    return "\n\n".join(x for x in out if x != "").strip()
