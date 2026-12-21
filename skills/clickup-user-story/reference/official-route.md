# Official-route fallback (tasks)

Use this ONLY when the browser route (`clickup_web_create_task` / `clickup_web_update_task`) is unavailable: reclickup-mcp is too old to list it, or it still fails after `clickup_relogin`. These steps use the official ClickUp MCP, which counts against its daily call limit.

## Create a task (official tools)

Markdown descriptions give every table column 238px (half width) and no header colour, and `update_task` cannot set a delta. ClickUp stores descriptions as Quill delta, and `task.create_many` accepts one: columns `attributes.width` = `"<px>"` (total 840; 880 overflows), cells `attributes["cell-bg-color"]` = `"green"` (palette: red, orange, yellow, blue, purple, pink, gray), text `attributes.bold`, `link`, H1 = `{"insert":"\n","attributes":{"header":1}}`.

1. **Convert:** `mkdir -p /tmp/conv && python3 -I "SKILL_DIR/scripts/md2delta.py" "<draft.md>" > /tmp/conv/delta.json`
2. **Check:** `python3 -I "SKILL_DIR/scripts/check_delta.py" /tmp/conv/delta.json`: every table must say `sum 840`, have green cells, and `scenarios not bold: []`.
3. **Create:** `clickup_execute_operator(workspace_id="<workspace_id>", model="task", operator="create_many", parameters={"list_id": <list_id>}, body={"tasks":[{"name":"M-XXX-X: Title","description": <the delta object from delta.json>}]}, query="tasks[*].{id: id, name: name}")`. `description` is the JSON object, not a string. Optional: `assignee_ids` (ints), `priority` 1-4, `tags` [{name}], `status_label`.
4. **Verify:** `clickup_execute_operator(model="task", operator="get_many", body={"ids":[id]}, query="tasks[0].data.content")` → widths, `cell-bg-color` on header cells, bold scenarios, complete content. (`clickup_get_task`'s markdown hides colours and bold in cells; trust the delta.)

To replace an existing ticket use Mode B. Always archive, never delete (only delete throwaway test tasks you created). To learn a style the user made by hand, read that task's delta (`task.get_many` → `tasks[0].data.content`) and copy the attribute names/values.
## Fix an existing task (official tools: new task + archive)

For a task whose tables are half width (all columns `238`), lack the green header, or have unbolded scenario titles. The source is the ticket's own delta, so manual edits are kept. (A Doc link → Mode C / C2.)

**Tell the user first (one line):** the API cannot rewrite a description as delta, so the fix creates a **new** task and archives the old one; comments, history, attachments, subtasks, relationships and time entries stay on the old task, and the link changes. For tickets with a lot of discussion, offer the manual alternative: select a cell → table toolbar → **fit container**.

1. **Read:** `clickup_execute_operator(model="task", operator="get_many", body={"ids":[old_id]}, query="tasks[0].data.{name: name, content: content, priority: priority, status: status.status, tags: tags[*].name, users: users, list: subcategory}")`. Assignees = `users` entries with `type: "assignee"`.
2. Save `content` (a JSON string) to `/tmp/fix/old.json` with a quoted heredoc (`<<'EOF'`).
3. **Fix:** `python3 -I "SKILL_DIR/scripts/fix_delta.py" /tmp/fix/old.json > /tmp/fix/new.json` (prints old → new widths per table on stderr; only tables change: widths, green bold header, bold `Scenario <n>` lines).
4. **Create** the replacement with `task.create_many` in the same list: same `name`, `priority`, `status_label`, `assignee_ids`, `tags`, `description` = the object in `new.json`.
5. **Verify** as in Step 2 (compare the cell count with the old task).
6. **Comment** on the old task with the new link (`clickup_create_comment`), then **archive** it (`task.archive`). Never delete it.
7. **Report:** new link, widths fixed per table, what did NOT move.
