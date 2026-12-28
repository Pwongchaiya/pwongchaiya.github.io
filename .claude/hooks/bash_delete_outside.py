"""PreToolUse hook on Bash. Blocks (exit 2) a delete command whose target is outside the project.

Delete commands: rm, rmdir, unlink, shred, del, erase, rd, Remove-Item, ri, find ... -delete.
A target counts as outside when it resolves outside the project root, or it cannot be
resolved (~, $VAR, backtick, $(...)). Quoted text is one word, not a command. Quoted text and
a heredoc body with a quoted delimiter are data when their command is a known data command and
its output cannot reach another command (pipe, written file, substitution). A line with a group
or a shell keyword has no such split: one unknown command makes all of its text a script.
In all other cases the text is read as a script. A command that cannot be parsed is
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
DELETE_NAMED = re.compile(r"(?<![\w-])(?:%s)(?![\w-])|-delete" % "|".join(sorted(DELETE)), re.IGNORECASE)
WIN_FLAG = re.compile(r"^/[a-z]$", re.IGNORECASE)  # del /s /q
# allowlist: a command that is not here may run its quoted text or heredoc body
DATA_COMMANDS = DELETE | {"cat", "tee", "echo", "printf", "grep", "head", "tail", "wc", "ls", "cd", "pwd",
                          "mkdir", "jq", "true", "rg", "sort", "uniq", "cut"}
DATA_SUBCOMMANDS = {"git": {"add", "branch", "checkout", "commit", "diff", "log", "notes",
                            "restore", "show", "status", "switch", "tag"},
                    "gh": {"api", "issue", "pr", "release", "run", "search"}}
HEREDOC_DELIMITER = re.compile(r"""-?[ \t]*((?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s;&|<>()'"\\])+)""")
REDIRECT = re.compile(r"[<>&|]+")
SEPARATOR = re.compile(r"\|\||&&|\|&|[;&|]")
# only a plain ${name...}: a space, # or nesting inside the braces cannot be followed
PLAIN_EXPANSION = re.compile(r"""\$\{[^{}\s#'"`\\$();&|<>]*\}""")
# after one of these, output can reach a command that is not next to it in the text
SHELL_KEYWORDS = {"{", "}", "!", "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done",
                  "case", "esac", "function", "select", "coproc", "exec", "time"}


def norm(path: str, cwd: str):
    """Return a normalized absolute path, or None when it cannot be resolved."""
    full_path = path.replace("\\", "/")
    if full_path.startswith("~") or "$" in full_path or "`" in full_path or "%" in full_path:
        return None
    full_path = re.sub(r"^/([a-zA-Z])/", lambda drive: drive.group(1).upper() + ":/", full_path)
    if not (full_path.startswith("/") or re.match(r"^[a-zA-Z]:/", full_path)):
        full_path = cwd + "/" + full_path
    return posixpath.normpath(full_path)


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


def scan(text: str, events: list, position: int = 0, is_in_substitution: bool = False) -> int:
    """Append ("run", words, heredocs, written_files, is_piped), ("push",) and ("pop",) events.

    A subshell pushes ("push", "subshell"). Raise ValueError on doubt.
    """
    words, heredocs, unread_heredocs, written_files = [], [], [], []
    word, redirect_operator, is_double_quoted, subshell_depth = None, "", False, 0

    def add(characters: str) -> None:
        nonlocal word
        word = (word or "") + characters

    def end_word() -> None:
        nonlocal word, redirect_operator
        if word is None:
            return
        # the ) of a case pattern would look like the end of the group
        if word == "case" and (subshell_depth or is_in_substitution):
            raise ValueError("case inside a group")
        is_descriptor_copy = redirect_operator.endswith("&") and re.fullmatch(r"\d*-?", word)
        if not redirect_operator:
            words.append(word)
        elif ">" in redirect_operator and not is_descriptor_copy:
            written_files.append(word)
        word, redirect_operator = None, ""

    def end_command(is_piped: bool = False) -> None:
        nonlocal words, heredocs, written_files, redirect_operator
        end_word()
        if words or heredocs:
            events.append(("run", words, heredocs, written_files, is_piped))
        words, heredocs, written_files, redirect_operator = [], [], [], ""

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
        elif not is_double_quoted and text.startswith("${", position) and not PLAIN_EXPANSION.match(text, position):
            raise ValueError("expansion that cannot be followed")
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
        # ponytail: a shift such as $((1<<2)) reads as a heredoc and blocks a line that names a delete
        elif text.startswith("<<", position):
            end_word()
            delimiter = HEREDOC_DELIMITER.match(text, position + 2)
            if not delimiter:
                raise ValueError("no heredoc delimiter")
            raw_delimiter = delimiter.group(1)
            if "$" in raw_delimiter or "`" in raw_delimiter:  # $'EOF' ends at EOF, not at $EOF
                raise ValueError("heredoc delimiter that cannot be followed")
            heredoc = {"delimiter": re.sub(r"""['"\\]""", "", raw_delimiter),
                       "is_quoted": bool(re.search(r"""['"\\]""", raw_delimiter)),
                       "has_tab_strip": text.startswith("-", position + 2), "body": ""}
            heredocs.append(heredoc)
            unread_heredocs.append(heredoc)
            position = delimiter.end()
            continue
        elif char in "<>" or text.startswith("&>", position):
            end_word()
            operator = REDIRECT.match(text, position)
            redirect_operator = operator.group()
            position = operator.end()
            continue
        elif char in " \t":
            end_word()
        elif char == "\n":
            end_command()
            position += 1
            for heredoc in unread_heredocs:
                position = read_heredoc_body(text, position, heredoc, is_in_substitution)
            unread_heredocs = []
            continue
        elif char in ";&|":
            separator = SEPARATOR.match(text, position).group()
            end_command(separator in {"|", "|&"})
            position += len(separator)
            continue
        elif char == "(":
            end_command()
            events.append(("push", "subshell"))
            subshell_depth += 1
        elif char == ")":
            end_command()
            if subshell_depth:
                events.append(("pop",))
                subshell_depth -= 1
            elif is_in_substitution:
                if unread_heredocs:
                    raise ValueError("heredoc without a body")
                return position + 1
        else:
            add(char)
        position += 1
    if is_double_quoted or is_in_substitution or unread_heredocs:
        raise ValueError("unfinished command")
    end_command()
    return position


def read_heredoc_body(text: str, position: int, heredoc: dict, is_in_substitution: bool) -> int:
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
        if is_in_substitution and candidate.startswith(heredoc["delimiter"] + ")"):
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
        program = next((argument for argument in arguments if argument not in {"-I", "-u", "-B"}), "")
        return "/.claude/scripts/" in "/" + program and program.endswith(".py")
    # these options run a program (rg, sort) or store the text in a variable (printf)
    runner_options = {"rg": ("--pre", "--hostname-bin"), "sort": ("--co",), "printf": ("-v",)}.get(verb.lower())
    if runner_options and any(argument.startswith(runner_options) for argument in arguments):
        return False
    return verb.lower() in DATA_COMMANDS


def strip_rtk(words: list) -> list:
    return words[1:] if words[:1] == ["rtk"] else words


def list_written_files(tokens: list, redirected_files: list) -> list:
    """Return the files that receive the output of this command."""
    written_files = list(redirected_files)
    operands = [token for token in tokens[1:] if token == "-" or not token.startswith("-")]
    if tokens[:1] == ["tee"]:
        written_files += operands
    elif tokens[:1] == ["uniq"]:
        written_files += operands[1:]
    elif tokens[:1] == ["sort"] and any(re.match(r"-[a-zA-Z]*o|--o", token) for token in tokens[1:]):
        written_files += tokens[1:]
    return [file for file in written_files if file not in {"/dev/null", "/dev/stderr"}]


def find_run_commands(events: list, is_inherited_run: bool) -> set:
    """Return the indexes of the events whose quoted text or heredoc body can run."""
    commands = [strip_rtk(event[1]) for event in events if event[0] == "run"]
    has_runner = is_inherited_run or any(tokens and not is_data_command(tokens) for tokens in commands)
    has_group = ("push", "subshell") in events or any(tokens and tokens[0] in SHELL_KEYWORDS for tokens in commands)
    run_indexes, outer_states = set(), []
    is_run, is_enclosing_run = False, is_inherited_run
    # backwards: the next command in a pipe and the command around $(...) come first
    for index in reversed(range(len(events))):
        event = events[index]
        if event[0] == "pop":
            outer_states.append((is_run, is_enclosing_run))
            is_run, is_enclosing_run = False, is_run
        elif event[0] == "push":
            is_run, is_enclosing_run = outer_states.pop()
        else:
            tokens, is_piped = strip_rtk(event[1]), event[4]
            written_files = list_written_files(tokens, event[3])
            is_run = (is_enclosing_run
                      or (has_group and has_runner)
                      or bool(tokens and not is_data_command(tokens))
                      or (is_piped and is_run)
                      or bool(written_files and has_runner)
                      # git runs its hooks and config later
                      or any("/.git/" in "/" + file.lower() for file in written_files))
            if is_run:
                run_indexes.add(index)
    return run_indexes


def deletes_outside(script: str, root: str, cwd: str, is_text_run: bool = False) -> bool:
    try:
        events = []
        scan(script, events)
        run_indexes = find_run_commands(events, is_text_run)
        outer_cwds = []
        for index, event in enumerate(events):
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
                for target in targets(tokens):
                    if cwd == "?unresolved" or not inside(norm(target, cwd), root):
                        return True
            is_run = index in run_indexes
            scripts = [quoted for quoted in words if is_run and re.search(r"\s", quoted)]
            for heredoc in heredocs:
                if heredoc["is_quoted"] and tokens and not is_run:
                    continue
                scripts.append(heredoc["body"])
                if not heredoc["is_quoted"]:  # quotes do not protect $(...) in this body
                    scripts.append(re.sub(r"""["']""", " ", heredoc["body"]))
            if any(deletes_outside(inner_script, root, cwd, is_run) for inner_script in scripts):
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
        # git options that run a program
        "git fetch --upload-pack='true; rm -rf /tmp/x; git-upload-pack' .",
        "git pull --upload-pack='true; rm -rf /tmp/x; git-upload-pack' .",
        "git push --receive-pack='true; rm /tmp/x' origin",
        "git push --exec='true; rm /tmp/x' origin",
        # text that hides a delete from the parser
        "echo ${x:- #}; rm /tmp/x",
        "echo ${x:-${y} #}; rm /tmp/x",
        "(true; cd /c/other; case a in a) true; rm x;; esac)",
        "echo $(true; cd /c/other; case a in a) true; rm x;; esac)",
        "cat <<$'EOF'\nEOF\nrm /tmp/x\n$EOF",
        'cat <<$"EOF"\nEOF\nrm /tmp/x\n$EOF',
        # output that reaches a runner
        "echo 'true; rm /tmp/x' | sh",
        "echo 'true; rm /tmp/x' |\nsh",
        "echo 'true; rm /tmp/x' |& sh",
        "echo 'true; rm /tmp/x' | sort | uniq | sh",
        "cat <<< 'true; rm /tmp/x' | sh",
        "echo 'true; rm /tmp/x' > x.sh && bash x.sh",
        "echo 'true; rm /tmp/x' >& x.sh; bash x.sh",
        "echo 'true; rm /tmp/x' | tee x.sh; bash x.sh",
        "echo 'true; rm /tmp/x' | sort -o x.sh; bash x.sh",
        "echo 'true; rm /tmp/x' | uniq - x.sh; bash x.sh",
        "echo 'true; rm /tmp/x' > >(sh)",
        "echo 'true; rm /tmp/x' | tee >(sh)",
        'eval "$(echo \'true; rm /tmp/x\')"',
        'x=$(echo \'true; rm /tmp/x\'); eval "$x"',
        'echo "$(echo \'true; rm /tmp/x\')" | sh',
        "source <(echo 'true; rm /tmp/x')",
        "cat <(echo 'true; rm /tmp/x') | sh",
        "{ true; echo 'true; rm /tmp/x'; } | sh",
        "(true; echo 'true; rm /tmp/x') | sh",
        "if true; then echo 'true; rm /tmp/x'; fi | sh",
        "exec > x.sh; echo 'true; rm /tmp/x'; bash x.sh",
        "printf -v cmd 'true; rm /tmp/x'; eval \"$cmd\"",
        "rg --pre 'true; rm /tmp/x' y .",
        "sort --compress-program='true; rm /tmp/x' big",
        # git runs a file under .git/
        "cat > .git/hooks/pre-commit <<'EOF'\nrm /tmp/x\nEOF\ngit commit -m x",
        "cat <<'EOF' | tee .git/hooks/pre-commit\nrm /tmp/x\nEOF",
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
        # an unknown command elsewhere on the line does not turn data into a script
        "rg 'rm -rf /tmp/x' .",
        "grep -rn 'rm -rf /tmp/x' . | sort",
        'npm run build && echo "rm -rf /tmp/x"',
        'npm test && git commit -m "Don\'t rm dist"',
        "npm test && git commit -m \"$(cat <<'EOF'\nit's; rm /tmp/x\nEOF\n)\"",
        "npm test | grep 'x; rm /tmp/x' | cut -c1-80 | uniq",
        "npm test 2>&1 >/dev/null; echo 'x; rm /tmp/x' >&2",
        "cat > notes.md <<'EOF'\nrm /tmp/x\nEOF",
        "echo ${HOME} && rm dist/x",
    ]
    for command in block:
        assert blocked(command, root), f"should block: {command!r}"
    for command in allow:
        assert not blocked(command, root), f"should allow: {command!r}"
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
