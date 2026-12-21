---
name: "clickup-user-story"
description: "Turn a BA user-story spec into a clean draft and publish it to ClickUp in the team table style (840px tables with set column widths, green header rows, bold scenario titles) - as a TASK, or on a ClickUp DOC page; edits existing Doc pages; also fixes EXISTING tickets whose tables are half width. Use when the user says \"make-ticket\", \"make a ticket\", \"tạo ticket\", \"draft ticket\", \"user story\", \"fix table\", \"sửa table ticket\", \"table trong doc\", \"đưa story vào doc\", gives a ClickUp Doc link (/v/dc/ or /docs/), or asks to push a user story (M-xxx-x / W-xxx) to ClickUp."
---

# clickup-user-story

- **Mode A (default, Steps 0–3):** spec (e.g. `M-012-1_ Configure organisation plan.md`) → cleaned **draft ticket .md** → **ClickUp task** with full-width tables, green header rows, bold scenario titles (Quill delta, NOT markdown).
- **Mode B:** fix an existing task whose tables are half width.
- **Mode C:** the target is a ClickUp **Doc page**: write the story into it with `clickup_doc_write`. **Mode C2:** edit a Doc page that already has content.

`SKILL_DIR` below = the folder this SKILL.md is in (the skill's base directory). Its `scripts/` hold the converters; run them, don't retype them.

Reply in the user's language. Ticket content itself stays in English.

## Tools: reclickup-mcp

ClickUp tools come from the **`reclickup-mcp`** MCP server (local, on the user's machine; https://github.com/saigontechnology/reclickup-mcp). It proxies the official ClickUp MCP (`mcp.clickup.com`), so every official tool keeps its name (`clickup_get_task`, `clickup_execute_operator`, `clickup_get_document_pages`, …; listed as `mcp__reclickup-mcp__<name>`), plus its own:
- `clickup_doc_write`: writes formatted markdown into a Doc page through reclickup's own headless Edge (nothing on screen).
- `clickup_relogin`: refreshes that browser's ClickUp session.
- `clickup_web_open`: opens any ClickUp link in reclickup's headless Edge (already signed in) and returns the page text + a screenshot. This IS your browser for ClickUp: when the user says "open it in the browser" / "xem trên browser", use it; never say you have no browser for ClickUp. Also use it to see how a ticket or Doc really looks.
- Browser route, the DEFAULT (not counted against the official MCP's daily limit, ~0.1–0.7 s a call, 19 tools): `clickup_web_get_task`, `clickup_web_list_tasks`, `clickup_web_create_task` (also subtasks), `clickup_web_update_task` (name, description, status, priority, due date, move list, assignees, tags), `clickup_web_delete_task`, `clickup_web_comment` (incl. thread replies), `clickup_web_relation`, `clickup_web_tag`, `clickup_web_time`, `clickup_web_custom_field`, `clickup_web_attachment`, `clickup_web_search`, `clickup_web_hierarchy`, `clickup_web_get_list`, `clickup_web_container` (folders/lists), `clickup_web_members`, `clickup_web_doc` (search, read, create doc/page, write_page with the same file inputs as `clickup_doc_write`), `clickup_web_reminder`, `clickup_web_chat`. `markdown_description` / Doc content is written as delta, so tables keep the team style.

**Daily limit:** when an official tool returns `RATE_LIMIT_EXCEEDED` / "Daily MCP limit reached", nothing was changed. Do not retry it and do not stop: redo that step with the matching `clickup_web_*` tool and tell the user in one line that the web route was used.

**Never tell the user you have no tool to create, update or read a task or Doc, and never ask them to paste content by hand.** If only `clickup_doc_write` / `clickup_relogin` are listed, the official tools have not connected yet: tell the user to quit and reopen Claude Desktop (tray icon → Quit) and approve the ClickUp page if one opens. If `reclickup-mcp` is missing entirely, tell them to add it (README of the repo) and restart Claude Desktop.

**Errors that mean "retry", not "broken"** (every reclickup call answers within ~50 s):

| Error | Meaning | Do |
| --- | --- | --- |
| `NOT_READY` | Official ClickUp MCP still connecting; nothing was sent | If the text says it waits for the sign-in: tell the user to pick the workspace and click **Connect Workspace** on the ClickUp page in the browser. Call the same tool again (up to 3 times, a few seconds apart). |
| `STALE_CONNECTION` | The connection had stopped answering; reclickup restarted it | Call again right away. For a write, first check with a read whether it already happened. |
| `RATE_LIMIT_EXCEEDED` / "Daily MCP limit reached" (official tools) | The official MCP's daily call limit is used up; nothing was changed | Switch to the `clickup_web_*` tool for that step (see above); don't retry the official one. |
| `BUSY` | Another Doc write / sign-in is using reclickup's browser; nothing was changed | Do not run writes in parallel. Call again once the other one finished. |
| `NOT_LOGGED_IN` (`clickup_web_*`, `clickup_doc_write`) | reclickup's browser has no ClickUp session | Call `clickup_relogin`, then retry once. Tell the user first: macOS may show a Keychain prompt "Microsoft Edge Safe Storage" → **Allow**; on Windows an Edge window opens at the ClickUp login → sign in once. |
| `LOGIN_PENDING` (`clickup_relogin`, Windows) | The sign-in window is open, not signed in yet | Ask the user to sign in there and say when done, then call `clickup_relogin` again. |
| `TIMEOUT` (`clickup_doc_write`, `clickup_web_open`) | The page did not load in time; nothing was pasted | Check the link, call again once. |
| `FILE_NOT_FOUND` (`markdown_path` / `delta_path` / `files`) | The server could not find a `*_path` / `files` entry on the user's computer | Pass the path inside a folder shared with the session (or its host path); otherwise pass `markdown=`. |
| client says the device "did not respond within 60s" | The call may or may not have run | Reads (`clickup_get_*`, `clickup_list_*`, `clickup_search`): run once more. Writes: ask the user before retrying. |

## Step 0 — Defaults (don't ask unless missing)

| Item | Default |
| --- | --- |
| Workspace | Read it from a link the user gave (`app.clickup.com/<workspace_id>/…`) or from `clickup_web_hierarchy`; ask only if there are several. Always pass `workspace_id`. |
| List | The list the user names or links (`…/li/<list_id>`); if none, ask once. |
| Assignee | none |
| Task name | `M-XXX-X: <Story title>` (from the file's `# ` title) |
| Status in the ticket table | `Draft` |
| Table style | 840px per table; header row (or the key column of the `User Story Name` table) bold + green; "Scenario N: …" lines bold |

Don't ask questions the user has already answered. If the source holds several stories (e.g. an HTML export with many `<h1>` and yellow "rev" rows), ask once which story to draft, or whether to make one change-summary ticket.

## Step 1 — Read the spec & draft the ticket

Keep **exactly this section order and table format**:

1. Header table (2 cols): `User Story Name | User Story | Status | Created By | Figma Design | Diagrams (If any)`; first column is the key. Figma link as `[Phase name](url)`.
2. `# **Main Flow/User Journey**` → `| Step | Description |`
3. `# **Acceptance Criteria**` → `| No. | Acceptance Criteria |`, each cell
   `**Scenario N: Title**<br>• Given ...<br>• When ...<br>• Then ...<br>     And ...<br>     And ...`
   (the converter also bolds any cell line starting with `Scenario <n>`).
4. `# **Screen Description**` → per screen/popup a bold line `**Screen: ...**` / `**Popup: ...**`, then `| No. | Field name | Field Type | Required? | Description |` (description bullets `• ` separated by `<br>`; numbering continues across screens).
5. `# **Messages**` (if the spec has message codes) → `| Code | Type | Message | Shown when |`. ACs refer to messages by code only ("shows M286").
6. `# **Dependencies**` → `| Depends On | Reason |`
7. `# **Open Questions**` (if any) → `| No. | Question | Related |`

Escape `<n>` style placeholders as `&lt;n&gt;`. A literal `|` inside a cell is written `\|`.

**Quality pass (always, and report what changed):** contradictions between ACs (resolve toward the stricter rule, update `Required?`, e.g. `Conditional`, add an Open Question if it affects other scenarios); duplicated sentences, typos, missing Given/When/Then, unbolded scenario titles; `Required?`/validation in Screen Description vs the ACs; uncovered edge cases (both values changed at once, unlimited → number, placeholders, toast type/placement) → Open Questions.

Save `M-XXX-X_<Title_With_Underscores>_DRAFT.md` in the outputs folder, present it, summarize fixes + open questions. If the user only asked for a draft, stop and offer to create it in ClickUp.

## Step 2 — Create the task (Mode A)

ClickUp stores task descriptions as Quill delta; plain markdown gives half-width (238px) columns and no header colour. The
browser route writes the team style directly: 840px tables with preset widths, green bold header row (or key column of the
`User Story Name` table), bold `Scenario N` lines.

1. **Create from the saved draft — never re-type it into the call:** `clickup_web_create_task(workspace_id=<ws>, list_id=<list>,
   markdown_path=<path of the _DRAFT.md>)`. The task name defaults to the file's first `# ` line (`M-XXX-X: Title`); pass `name`
   to override. Optional in the same call: `status`, `priority` (urgent/high/normal/low), `due_date`, `assignees` (ids, emails,
   names or "me"), `tags` (must exist in the space; create with `clickup_web_tag`), `parent_task_id` (subtask). Cowork sandbox
   paths are mapped automatically. ~0.5 s, not counted against the daily limit.
2. **Verify** from the result's `tables` (read back from ClickUp): every table `sum 840`, `green_cells` > 0, `ok: true`. Report
   any table that is not ok. A `warnings` entry about the status means it was not applied: pick one of the valid statuses it lists.
3. Optional visual check: `clickup_web_open(url=<task_url>, full_page=true)` returns a screenshot.

To replace an existing ticket's content use Mode B or `clickup_web_update_task(markdown_path=…)`. Delete only throwaway test tasks
you created. Fallback only if the browser tools are missing or keep failing: `SKILL_DIR/reference/official-route.md`
(`scripts/md2delta.py` → `scripts/check_delta.py` → `clickup_execute_operator`).


## Mode B — Fix an EXISTING task with broken tables

For a task whose tables are half width (all columns `238`), lack the green header, or have unbolded scenario titles. (A Doc link →
Mode C / C2.)

1. **Fix in place, one call:** `clickup_web_update_task(task_id=<id or link>, fix_tables=true)`. The server reads the task's own
   delta, sets the preset widths (840), green bold header and bold `Scenario <n>` lines, and writes it back. Text, links, other
   colours and everything outside the tables are kept; comments, history, attachments, subtasks and the link do not change.
   (Same logic as `scripts/fix_delta.py`, which you can still run locally on a saved delta and pass with `delta_path`.)
2. **Report** `fixed_widths` (old → new per table) and the read-back `tables` (all `ok: true`).


## Mode C — Write the story into a ClickUp Doc page

The Docs API takes markdown only (equal-width tables, no colours; raw HTML shows as text). `clickup_doc_write` instead pastes the formatted content into the page in reclickup's headless Edge: tables fitted to the Doc's **720px** text column (edges aligned with the headings), green header cells, bold, links, headings `#`–`###`, lists, checklists.

1. Draft exactly as in Step 1 and save the `_DRAFT.md`.
2. **Target page:** the Doc page URL the user gave (`app.clickup.com/<ws>/v/dc/<docId>/<pageId>`; an empty "Untitled" page is fine). Otherwise create it in one call with `clickup_web_doc(action="create_page", doc_id=<doc>, name="M-XXX-X: Title", markdown_path=<draft>)` (that also writes the story).
3. **Write from the saved file — never re-type the draft into the call:** prefer `clickup_web_doc(action="write_page", url=<page url>, markdown_path=<path of the _DRAFT.md>)` (~0.5 s, tables fitted to 720px); if it fails, `clickup_doc_write(page_url=…, markdown_path=<path of the _DRAFT.md>, mode="replace")`. The server reads the file on the user's computer; Cowork sandbox paths (`/sessions/<name>/mnt/<folder>/…`, including `outputs/`) are mapped automatically. Extra parts go in the SAME call: `delta_path` (a Quill delta or a JSON list of row objects such as Business Rules `[{"Rule ID":…,"Rule Name":…,"Specification":…}]`) and `files=[…]` (more `.md` / `.json`, appended in order). A `Rule ID | Rule Name | Specification` table gets preset widths whether it is in the markdown or the JSON, so one story = one call. Use `markdown=<text>` only when there is no file (`FILE_NOT_FOUND` → pass the host path, or fall back to inline). The first `# Title` line names an untitled page and is not written into the body. `"append"` adds at the end of the page. `clickup_web_doc` returns `tables` read back from ClickUp: every table should be `sum 720`, `green_cells` > 0, `ok: true`. (`clickup_doc_write` takes ~20 s and reports widths / green cells / `aligned`.)
   **Several stories:** write them ONE AT A TIME (they share one browser; a parallel call waits, then returns `BUSY`). Pages can be created with `clickup_web_doc(action="create_page", doc_id=…, name=…, markdown_path=…)`, docs with `action="create_doc"`.
4. Never fall back to the official `clickup_update_document_page` with the tables without asking: that gives half-width, uncolored tables.
5. **Only if `clickup_doc_write` is missing from the tool list** (reclickup-mcp not installed), read `SKILL_DIR/reference/doc-fallback.md` and follow it (copy page / browser paste).

## Mode C2 — Edit a Doc page that already has content

For "add a scenario under Acceptance Criteria", "fix row 3", etc. You CAN read the page.

1. **Read:** `clickup_web_doc(action="read", url=<page link app.clickup.com/<ws>/v/dc/<docId>/<pageId>>)` → markdown in `content`,
   title in `name`. It round-trips exactly (tables, bold, `<br>`, the 5-space `And` indents), so no restore step is needed.
2. **Edit** only what was asked (a new scenario gets the next `No.`; message codes stay unique). Save as `_DRAFT.md` and show the
   changed part.
3. **Write back** the WHOLE page: `clickup_web_doc(action="write_page", url=<page link>, markdown_path=<_DRAFT.md>)` (`append`
   cannot insert under a section). Report the per-table result.

Fallback (browser route unavailable): read with the official `clickup_get_document_pages(…, content_format="text/md")`, put
`# <name>` as the first line, write `<br>And …` as `<br>     And …`, and write back with `clickup_doc_write`.


## Step 3 — Report (concise)

- Link: `[M-XXX-X: Title](https://app.clickup.com/t/<id>)` for a task, or the Doc page URL (inline link, never bare).
- The list it went to; assignee none.
- Fixes made to the spec + Open Questions for the BA.
- Tip: a table with a horizontal scrollbar on a narrow screen → the table's **fit container** icon in ClickUp.

## Gotchas

- Always pass `workspace_id`.
- `help.clickup.com` / `feedback.clickup.com` are blocked for fetch; don't retry.
- Don't create throwaway Docs or pages for testing; reuse one.
- To see the ClickUp UI, call `clickup_web_open` (it returns a screenshot) instead of asking the user for one.
