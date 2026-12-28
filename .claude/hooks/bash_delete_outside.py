"""PreToolUse hook on Bash. Blocks (exit 2) a delete command whose target is outside the project.

Delete commands: rm, rmdir, unlink, shred, del, erase, rd, Remove-Item, ri, find ... -delete.
A target counts as outside when it resolves outside the project root, or it cannot be
resolved (~, $VAR, backtick, $(...)). Quoted text is one word, not a command. Quoted text and
a heredoc body with a quoted delimiter are data only when every command in the line is a known
data command. In all other cases they are read as scripts. A command that cannot be parsed is
blocked when it names a delete. Best effort, not a full guarantee (guardrails): a script can
hide a path, and a delete after a prefix (then, do, {, sudo, VAR=x) is not seen.
Self-check: python .claude/hooks/bash_delete_outside.py --selftest
"""
import json
import os
import posixpath
import re
import sys

DELETE = {"rm", "rmdir", "unlink", "shred", "del", "erase", "rd", "remove-item", "ri"}
DELETE_NAMED = re.compile(r"(?<![\w-])(?:rm|rmdir|unlink|shred|del|erase|rd|remove-item|ri)(?![\w-])|-delete",
                          re.IGNORECASE)
WIN_FLAG = re.compile(r"^/[a-z]$", re.IGNORECASE)  # del /s /q
# allowlist: a command that is not here may run its quoted text or heredoc body
DATA_COMMANDS = DELETE | {"cat", "tee", "echo", "printf", "grep", "head", "tail", "wc", "ls", "cd", "pwd",
                          "mkdir", "jq", "true"}
DATA_SUBCOMMANDS = {"git": {"add", "branch", "checkout", "commit", "diff", "fetch", "log", "notes", "pull", "push",
                            "restore", "show", "status", "switch", "tag"},
                    "gh": {"api", "issue", "pr", "release", "run", "search"}}
HEREDOC_DELIMITER = re.compile(r"""-?[ \t]*((?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s;&|<>()'"\\])+)""")
REDIRECT = re.compile(r"[<>&|]+")


def norm(path: str, cwd: str):
    """Return a normalized absolute path, or None when it cannot be resolved."""
    p = path.replace("\\", "/")
    if p.startswith("~") or "$" in p or "`" in p or "%" in p:
        return None
    p = re.sub(r"^/([a-zA-Z])/", lambda m: m.group(1).upper() + ":/", p)
    if not (p.startswith("/") or re.match(r"^[a-zA-Z]:/", p)):
        p = cwd + "/" + p
    return posixpath.normpath(p)


def inside(path, root: str) -> bool:
    return path is not None and (path.lower() == root.lower() or path.lower().startswith(root.lower() + "/"))


def targets(tokens: list):
    verb = tokens[0].lower()
    if verb == "find" and "-delete" in tokens:
        out = []
        for t in tokens[1:]:
            if t.startswith(("-", "(", "!")):
                break
            out.append(t)
        return out or ["."]
    if verb not in DELETE:
        return []
    skip_win = verb in {"del", "erase", "rd"}
    return [t for t in tokens[1:] if not t.startswith("-") and not (skip_win and WIN_FLAG.match(t))]


def scan(text: str, events: list, position: int = 0, in_substitution: bool = False) -> int:
    """Append ("run", words, heredocs), ("push",) and ("pop",) events. Raise ValueError on doubt."""
    words, heredocs, unread_heredocs = [], [], []
    word, is_redirect_target, is_double_quoted, subshell_depth = None, False, False, 0

    def add(characters: str) -> None:
        nonlocal word
        word = (word or "") + characters

    def end_word() -> None:
        nonlocal word, is_redirect_target
        if word is not None:
            if not is_redirect_target:
                words.append(word)
            word, is_redirect_target = None, False

    def end_command() -> None:
        nonlocal words, heredocs, is_redirect_target
        end_word()
        if words or heredocs:
            events.append(("run", words, heredocs))
        words, heredocs, is_redirect_target = [], [], False

    while position < len(text):
        char = text[position]
        following = text[position + 1:position + 2]
        if char == "\\":
            if following == "\n":
                position += 2
                continue
            escapable = '"\\$`' if is_double_quoted else " \t;&|<>()'\"`$\\#"
            if following and following in escapable:
                add(following)
                position += 2
                continue
            add("/")  # a Windows path
        elif text.startswith("$(", position) or (not is_double_quoted and text.startswith(("<(", ">("), position)):
            add("$")  # unknown value
            events.append(("push",))
            position = scan(text, events, position + 2, True)
            events.append(("pop",))
            continue
        elif char == "`":
            closing = text.find("`", position + 1)
            if closing < 0:
                raise ValueError("open backtick")
            add("$")
            events.append(("push",))
            scan(text[position + 1:closing], events)
            events.append(("pop",))
            position = closing
        elif char == '"':
            add("")
            is_double_quoted = not is_double_quoted
        elif is_double_quoted:
            add(char)
        elif char == "'":
            closing = text.find("'", position + 1)
            if closing < 0:
                raise ValueError("open quote")
            add(text[position + 1:closing])
            position = closing
        elif text.startswith("$'", position):
            ansi_quoted = re.compile(r"\$'(?:\\.|[^'\\])*'", re.DOTALL).match(text, position)
            if not ansi_quoted:
                raise ValueError("open quote")
            add(ansi_quoted.group())  # keeps the $, so a target stays unresolved
            position = ansi_quoted.end()
            continue
        elif char == "#" and word is None:
            newline = text.find("\n", position)
            position = len(text) if newline < 0 else newline
            continue
        elif text.startswith("<<<", position):
            end_word()
            position += 3
            continue
        elif text.startswith("<<", position):
            end_word()
            delimiter = HEREDOC_DELIMITER.match(text, position + 2)
            if not delimiter:
                raise ValueError("no heredoc delimiter")
            raw_delimiter = delimiter.group(1)
            heredoc = {"delimiter": re.sub(r"""['"\\]""", "", raw_delimiter),
                       "is_quoted": bool(re.search(r"""['"\\]""", raw_delimiter)),
                       "has_tab_strip": text.startswith("-", position + 2), "body": ""}
            heredocs.append(heredoc)
            unread_heredocs.append(heredoc)
            position = delimiter.end()
            continue
        elif char in "<>" or text.startswith("&>", position):
            end_word()
            is_redirect_target = True
            position = REDIRECT.match(text, position).end()
            continue
        elif char in " \t":
            end_word()
        elif char == "\n":
            end_command()
            position += 1
            for heredoc in unread_heredocs:
                position = read_heredoc_body(text, position, heredoc, in_substitution)
            unread_heredocs = []
            continue
        elif char in ";&|":
            end_command()
        elif char == "(":
            end_command()
            events.append(("push",))
            subshell_depth += 1
        elif char == ")":
            end_command()
            if subshell_depth:
                events.append(("pop",))
                subshell_depth -= 1
            elif in_substitution:
                if unread_heredocs:
                    raise ValueError("heredoc without a body")
                return position + 1
        else:
            add(char)
        position += 1
    if is_double_quoted or in_substitution or unread_heredocs:
        raise ValueError("unfinished command")
    end_command()
    return position


def read_heredoc_body(text: str, position: int, heredoc: dict, in_substitution: bool) -> int:
    body_lines = []
    while position < len(text):
        newline = text.find("\n", position)
        line_end = len(text) if newline < 0 else newline
        line = text[position:line_end]
        position = line_end + 1
        candidate = line.lstrip("\t") if heredoc["has_tab_strip"] else line
        if candidate == heredoc["delimiter"]:
            heredoc["body"] = "\n".join(body_lines)
            return position
        if in_substitution and candidate.startswith(heredoc["delimiter"] + ")"):
            raise ValueError("bash may end the heredoc here")
        body_lines.append(line)
    raise ValueError("open heredoc")


def is_data_command(tokens: list) -> bool:
    """True when the command cannot run its quoted arguments or its stdin as shell code."""
    verb, arguments = tokens[0], tokens[1:]
    if verb in DATA_SUBCOMMANDS:
        while verb == "git" and arguments[:1] == ["-C"]:
            arguments = arguments[2:]
        return arguments[:1] != [] and arguments[0] in DATA_SUBCOMMANDS[verb]
    if re.fullmatch(r"python[\d.]*|py", verb):
        program = next((a for a in arguments if a not in {"-I", "-u", "-B"}), "")
        return "/.claude/scripts/" in "/" + program and program.endswith(".py")
    return verb.lower() in DATA_COMMANDS


def strip_rtk(words: list) -> list:
    return words[1:] if words[:1] == ["rtk"] else words


def deletes_outside(script: str, root: str, cwd: str, is_text_run: bool = False) -> bool:
    try:
        events = []
        scan(script, events)
        commands = [strip_rtk(e[1]) for e in events if e[0] == "run"]
        is_text_run = is_text_run or any(c and not is_data_command(c) for c in commands)
        outer_cwds = []
        for event in events:
            if event[0] == "push":
                outer_cwds.append(cwd)
                continue
            if event[0] == "pop":
                cwd = outer_cwds.pop()
                continue
            words, heredocs = event[1], event[2]
            tokens = strip_rtk(words)
            if tokens[:1] == ["cd"] and len(tokens) > 1:
                cwd = norm(tokens[1], cwd) or "?unresolved"  # ponytail: only tracks a plain cd
            elif tokens:
                for t in targets(tokens):
                    if cwd == "?unresolved" or not inside(norm(t, cwd), root):
                        return True
            scripts = [w for w in words if is_text_run and re.search(r"\s", w)]
            for heredoc in heredocs:
                if heredoc["is_quoted"] and tokens and not is_text_run:
                    continue
                scripts.append(heredoc["body"])
                if not heredoc["is_quoted"]:  # quotes do not protect $(...) in this body
                    scripts.append(re.sub(r"""["']""", " ", heredoc["body"]))
            if any(deletes_outside(s, root, cwd, is_text_run) for s in scripts):
                return True
        return False
    except (ValueError, RecursionError):
        return bool(DELETE_NAMED.search(script))  # in doubt, block


def blocked(command: str, root: str) -> bool:
    root = norm(root, "") or root
    return deletes_outside(command, root, root)


def selftest() -> None:
    root = "C:/proj/site"
    block = [
        "rm -rf /tmp/x",
        "rm ../x",
        "rm -rf ~",
        "rm -rf $HOME/x",
        "rm -rf /",
        "rm -rf /*",
        "del /s /q C:\\Windows\\x",
        "Remove-Item -Recurse C:/Users/other",
        "cd /c/other && rm x",
        "ls && rm /c/Users/someone/x",
        "rmdir ..",
        "find /c/other -name x -delete",
        "rtk rm -rf /tmp/x",
        "rm 'C:/proj/site/../other/x'",
        # real deletes around quotes and heredocs
        "echo 'a' && rm /tmp/x",
        "rm /tmp/x; echo 'done'",
        "rm 'a;b' /tmp/x",
        'rm "C:\\Windows\\x"',
        "cat <<'EOF'\nit's\nEOF\nrm /tmp/x",
        "rm /tmp/x <<'EOF'\ny\nEOF",
        'echo "$(rm /tmp/x)"',
        "rm a &>log /tmp/x",
        "(cd dist) && rm ../x",
        "echo 'open; rm /tmp/x",
        "x=$(cat <<'EOF'\na\nEOF)\nrm /tmp/x",
        # text or a body that a shell runs
        "bash <<'EOF'\nrm /tmp/x\nEOF",
        "cat <<'EOF' | sh\nrm /tmp/x\nEOF",
        "cat > x.sh <<'EOF'\nrm /tmp/x\nEOF\nbash x.sh",
        "eval \"$(cat <<'EOF'\nrm /tmp/x\nEOF\n)\"",
        "python - <<'EOF'\nrm /tmp/x\nEOF",
        'bash -c "cd dist; rm /tmp/x"',
        "cat <<EOF\n$(rm /tmp/x)\nEOF",
        "cat <<EOF\nit's $(rm /tmp/x) isn't\nEOF",
        # runners that no list names
        "cat <<'EOF' | perl\nsystem 'a';\nrm /tmp/x\nEOF",
        "cat <<'EOF' | $SHELL\nrm /tmp/x\nEOF",
        "python build.py <<'EOF'\nrm /tmp/x\nEOF",
        "watch 'true; rm /tmp/x'",
        "git rebase --exec 'true; rm /tmp/x' main",
        "git -c alias.z='!true; rm /tmp/x' z",
    ]
    allow = [
        "rm dist/x",
        "rm -rf node_modules",
        "rm .claude/hooks/_probe.txt",
        "git status",
        "ls /tmp",
        "rm '/c/proj/site/dist/x y'",
        "cd /c/proj/site && rm -rf dist",
        "del /s /q dist\\x",
        "find . -name '*.log' -delete",
        "rm C:/proj/site/dist/x",
        "rm dist/x 2>/dev/null",
        # quoted text and data bodies
        'echo "rm -rf /tmp/x"',
        "git commit -m 'stop; rm /tmp/x'",
        'gh pr comment 1 --body "a && rm -rf / | b"',
        "ls # don't rm /tmp/x",
        "cat > notes.md <<'EOF'\ndon't\nrm -rf /tmp/x\nEOF",
        "git commit -F - <<'EOF'\nrm /tmp/x\nEOF",
        "git commit -m \"$(cat <<'EOF'\nit's; rm /tmp/x )\nEOF\n)\"",
        "python .claude/scripts/gh_post.py create <<'EOF'\n{\"body\": \"x; rm /tmp/x\"}\nEOF",
        "rtk git -C 'a b' commit -m 'stop; rm /tmp/x' 2>&1 | tail -5",
        "grep -n 'x; rm /tmp/x' notes.md",
        "python C:/proj/site/.claude/scripts/agent_git.py commit <<'EOF'\nrm /tmp/x\nEOF",
    ]
    for c in block:
        assert blocked(c, root), f"should block: {c!r}"
    for c in allow:
        assert not blocked(c, root), f"should allow: {c!r}"
    print("bash_delete_outside selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return  # ponytail: bad input -> no opinion
    command = (data.get("tool_input") or {}).get("command", "")
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    if blocked(command, root):
        print("Blocked: a delete command targets a path outside the project folder.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
