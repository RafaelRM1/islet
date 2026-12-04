"""Turn a tool call into text a person can safely approve.

Two rules: nothing from the tool input is left out, and nothing in it can hide.
"""
import json
import unicodedata

from . import paths

IMAGES = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp"}  # covers worth showing
SHELL_TOOLS = ("bash", "shell", "powershell")
MAX_CHARS = 200_000  # beyond this, approval is only offered in the terminal


def visible(text):
    """Return (text, count) with invisible or reordering characters spelled out."""
    out, hidden = [], 0
    for ch in text:
        if ch in "\n\t" or " " <= ch <= "~":
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Co", "Cn", "Cs", "Zl", "Zp", "Zs") or ch in "ᅟᅠㅤﾠ⠀":
            out.append(f"⟨U+{ord(ch):04X}⟩")
            hidden += 1
        else:
            out.append(ch)
    return "".join(out), hidden


# tool input key -> label, in the order people need them
LABELS = {
    "command": "Command",
    "file_path": "File",
    "filePath": "File",
    "notebook_path": "File",
    "path": "Path",
    "url": "URL",
    "query": "Search",
    "old_string": "Remove",
    "oldString": "Remove",
    "new_string": "Add",
    "newString": "Add",
    "content": "Contents",
    "diff": "Change",
    "resources": "Applies to",
}
VERBS = {
    "bash": "Run a command",
    "shell": "Run a command",
    "powershell": "Run a command",
    "write": "Write a file",
    "edit": "Edit a file",
    "multiedit": "Edit a file",
    "notebookedit": "Edit a notebook",
    "apply_patch": "Apply a patch",
    "patch": "Apply a patch",
    "read": "Read a file",
    "webfetch": "Open a web page",
    "websearch": "Search the web",
    "external_directory": "Work outside the project folder",
}


def title(tool):
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        if len(parts) >= 3:
            return visible(f"Use {'__'.join(parts[2:])} from {parts[1]}")[0]
    return VERBS.get(tool.lower(), visible(f"Use {tool}")[0])


def describe(tool, data):
    """Return {title, note, sections, hidden, tooLarge} for an approval card."""
    if not isinstance(data, dict):
        data = {"input": data}
    note = data.get("description")
    # Only a shell tool's description is commentary; elsewhere it may be real input.
    if tool.lower() not in (*SHELL_TOOLS, "apply_patch") or not isinstance(note, str):
        note = None
    keys = [k for k in LABELS if k in data]
    keys += [k for k in data if k not in LABELS and not (k == "description" and note is not None)]
    sections, hidden, total = [], 0, 0
    for key in keys:
        value = data[key]
        if value is None:
            continue
        text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)
        text, n = visible(text)
        label = LABELS.get(key) or visible(key.replace("_", " "))[0]
        if key == "command" and tool.lower() in ("apply_patch", "patch"):
            label = "Patch"
        sections.append({"label": label, "text": text})
        hidden += n
        total += len(text)
    too_large = total > MAX_CHARS
    if too_large:
        for s in sections:
            s["text"] = s["text"][:4000]
    return {
        "title": title(tool),
        "note": visible(note)[0][:500] if note else None,
        "sections": sections,
        "hidden": hidden,
        "tooLarge": too_large,
        # OpenCode may report only the matched pattern; never present that as the command.
        "partial": tool.lower() in SHELL_TOOLS and not data.get("command"),
    }


def activity(tool, data):
    """One short line for the session row. Never used for approvals."""
    data = data if isinstance(data, dict) else {}
    for key in ("command", "file_path", "filePath", "notebook_path", "url", "query", "pattern", "path", "description", "prompt"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            detail = value.strip().splitlines()[0]
            if key.endswith(("path", "Path")):
                detail = (detail.replace("\\", "/") if paths.WINDOWS else detail).rsplit("/", 1)[-1]
            break
    else:
        detail = ""
    low = tool.lower()
    verb = {"bash": "Running", "shell": "Running", "powershell": "Running", "write": "Writing", "edit": "Editing", "multiedit": "Editing",
            "apply_patch": "Applying a patch", "patch": "Applying a patch", "read": "Reading", "grep": "Searching", "glob": "Finding",
            "webfetch": "Opening", "websearch": "Searching the web for", "agent": "Subagent:", "task": "Subagent:"}.get(low)
    if low in ("apply_patch", "patch"):
        detail = ""
    if not verb:
        verb, detail = title(tool), ""
    return visible(f"{verb} {detail}".strip())[0][:160]
