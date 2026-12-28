"""PreToolUse hook on Bash. Asks the owner before a command that names a protected path.

Protected: .claude/, .github/, package.json, package-lock.json.
Best effort: a script can hide a path (guardrails, Bash writes to protected paths, item 2).
Chains where every command is a known read are exempt, so reads do not prompt.
Anything the hook cannot read as such a chain asks. So does a hook error.
A lone & always asks.
In a protected working folder, every command that is not a read asks.
Two more forms do not ask (#76). Both may use one <<'EOF' heredoc, whose body is data.
1. agent_git.py, gh_post.py and gh_read.py (list, issue N, pr N), run from a folder whose scripts match the main checkout.
   The hook deletes the .pyc cache of those scripts first, so a planted cache cannot load.
   Only cat with a quoted heredoc may pipe into a script. echo asks, because it can expand a glob.
   A script call is matched word for word, so an unquoted * ? [ on it asks.
   gh_post.py fields must show a JSON body with size and agent only. Priority asks.
2. A write to a Claude memory folder. A quoted or escaped ~ is not the home folder.
Limits: the main checkout is trusted as it is. Its scripts are not compared with git.
The hook does not look for a gh.exe or git.exe in the folder root, which Windows can run instead.
Self-check: python .claude/hooks/bash_protected.py --selftest
"""
import functools
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

# A path counts only at a word start, so "pwongchaiya.github.io" does not match.
PROTECTED = re.compile(
    r"""(?:^|[\s"'=/\\;&|<>(`{,:])(?:\.(?:claude|github)(?:[/\\]|(?=$|[\s"';&|<>)`*?,}]))|package(?:-lock)?\.json)""",
    re.IGNORECASE,
)
# The shell syntax that a read may use. Text that matches nothing here asks:
# file redirects, $, backticks, brackets, braces, comments and open quotes.
TOKEN = re.compile(
    r"""(?P<discard>(?<![^ \t\n;&|])2>(?:/dev/null|&1)(?![^ \t\n;&|]))"""
    r"""|(?P<heredoc>(?<![^ \t])<<'EOF'(?![^ \t;&|]))"""
    r"""|(?<![^ \t])>>?[ \t]*(?P<target>'[^']*'|"[^"\\$`]*"|[\w~./:-]+)(?![^ \t\n;&|])"""
    r"""|(?P<separator>&&|\|\||[;&|\n])"""
    r"""|'[^']*'|"(?:\\[^\r\n]|[^"\\$`])*"|\\[^\r\n]|[ \t]+|[^'"\\$`#<>(){};&| \t\r\n]+"""
)
PLAIN_READERS = {"ls", "cat", "head", "tail", "wc"}
FIND_WRITE_ACTIONS = ("-delete", "-exec", "-ok", "-fprint", "-fls")


# A script run or a memory write. See needs_ask.
SCRIPT_NAME = re.compile(r"(?:agent_git|gh_post|gh_read)\.py", re.IGNORECASE)
SCRIPTS_FOLDER = ".claude/scripts"
CHECKED_SCRIPTS = ("agent_git.py", "gh_post.py", "gh_read.py")
AGENT_GIT_COMMANDS = ("commit", "push", "pr")
NUMBERED_POST_COMMANDS = ("edit", "comment", "board-add", "status", "fields")
CD_PREFIX = re.compile(r"""cd +(?:"([^"$`\\\n]+)"|'([^'\n]+)'|([^\s'"\\$`;&|<>(){}*?\[#]+)) +&& +""")
# Bash expands ~ only when no quote or backslash touches it.
QUOTED_TILDE = re.compile(r"""["'\\]~|~["'\\]""")


@functools.cache
def memory_path_pattern() -> re.Pattern:
    """Built on first use: a Path.home() error at import would let every command run."""
    home = Path.home().as_posix()
    home_forms = ("~", home, re.sub(r"^([A-Za-z]):", lambda drive: "/" + drive[1].lower(), home))
    return re.compile(rf"(?:{'|'.join(map(re.escape, home_forms))})/\.claude/projects/[\w-]+/memory(?:/[\w.-]+)*/?")


def is_memory_path(path: str) -> bool:
    return bool(memory_path_pattern().fullmatch(path)) and ".." not in path.split("/")


def split_chain(command: str) -> tuple[list[list[str]], int, int, dict[int, int], int | None] | None:
    """Return None if not understood, else: words of each command, heredoc count, memory redirect count,
    {command index: index of the command that pipes into it}, index of the command with the heredoc."""
    segments, position, heredoc_count, redirect_count = [""], 0, 0, 0
    separators, heredoc_segment = [""], None
    while position < len(command):
        token = TOKEN.match(command, position)
        if not token:
            return None
        if token["separator"]:
            if token[0] == "&":  # a background job: a cd before it does not apply after it
                return None
            segments.append("")
            separators.append(token[0])
        elif token["heredoc"]:
            heredoc_count += 1
            heredoc_segment = len(segments) - 1
        elif token["target"]:
            if not is_memory_path("".join(shlex.split(token["target"]))):
                return None
            redirect_count += 1
        elif not token["discard"]:
            segments[-1] += token[0]
        position = token.end()
    chain, pipe_producers, heredoc_index, is_piped = [], {}, None, False
    for segment_index, (segment, separator) in enumerate(zip(segments, separators)):
        is_piped = is_piped or separator == "|"  # a pipe continues over a newline
        words = shlex.split(segment)
        if not words:
            continue
        if segment_index == heredoc_segment:
            heredoc_index = len(chain)
        if is_piped and chain:
            pipe_producers[len(chain)] = len(chain) - 1
        chain.append(words)
        is_piped = False
    return chain, heredoc_count, redirect_count, pipe_producers, heredoc_index


def parse_command(command: str) -> tuple[list[list[str]], int, int, dict[int, int], int | None] | None:
    """As split_chain, but leave out the body of one quoted heredoc. The end line must be last."""
    first_line, _, later_text = command.partition("\n")
    parsed_first_line = split_chain(first_line)
    if parsed_first_line and parsed_first_line[1]:
        later_lines = later_text.removesuffix("\n").split("\n")
        is_closed_at_end = "EOF" in later_lines and later_lines.index("EOF") == len(later_lines) - 1
        return parsed_first_line if parsed_first_line[1] == 1 and is_closed_at_end else None
    parsed_command = split_chain(command)
    return parsed_command if parsed_command and not parsed_command[1] else None


def is_read(words: list[str]) -> bool:
    if words[0] == "rtk":
        words = words[1:]
        if words[:1] == ["read"]:
            return True
    if not words:
        return False
    name, arguments = words[0], words[1:]
    if name in PLAIN_READERS:
        return True
    if name == "cd":
        # A later command has no protected text, so entering a protected folder asks.
        return not any(map(PROTECTED.search, arguments))
    if name in ("grep", "rg"):  # rtk grep hands its options to rg
        return not any(argument.startswith(("--pre", "--hostname-bin")) for argument in arguments)
    if name == "find":
        return not any(argument.startswith(FIND_WRITE_ACTIONS) for argument in arguments)
    if name == "git":
        # git accepts a short form of --output, such as --out=x.
        options = (argument.split("=")[0] for argument in arguments)
        return arguments[:1] in (["status"], ["diff"], ["log"], ["show"]) and not any(
            len(option) > 2 and "--output".startswith(option) for option in options
        )
    if name == "gh":
        return arguments[:2] in (
            ["issue", "view"], ["issue", "list"],
            ["pr", "view"], ["pr", "list"], ["pr", "diff"], ["pr", "checks"],
        )
    return words[:2] == ["python", ".claude/hooks/ste_check.py"]


def is_script_call(words: list[str]) -> bool:
    """True for the exact script commands that need no owner approval."""
    if words == ["python", f"{SCRIPTS_FOLDER}/gh_post.py", "create"]:
        return True
    if len(words) == 3 and words[:2] == ["python", f"{SCRIPTS_FOLDER}/agent_git.py"]:
        return words[2] in AGENT_GIT_COMMANDS  # "push --rebased" has 4 words
    if words[:2] == ["python", f"{SCRIPTS_FOLDER}/gh_read.py"]:  # board and --selftest ask
        is_numbered_read = len(words) == 4 and words[2] in ("issue", "pr")
        return words[2:] == ["list"] or (is_numbered_read and re.fullmatch(r"[0-9]+", words[3]) is not None)
    return (
        len(words) == 4
        and words[:2] == ["python", f"{SCRIPTS_FOLDER}/gh_post.py"]
        and words[2] in NUMBERED_POST_COMMANDS
        and re.fullmatch(r"[0-9]+", words[3]) is not None
    )


def is_trusted_folder(folder: str, roots: list[str] | None) -> bool:
    """True if git lists the folder and its scripts match the main checkout, which git lists first."""
    # Imported here: an import error must reach decide_from_hook_input, which asks.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
    from bash_allowlist import same_dir, worktree_roots

    if roots is None:
        roots = worktree_roots(str(Path(__file__).resolve().parents[2]))
    root = next((root for root in roots if same_dir(folder, root)), None)
    if root is None:
        return False
    checked_folder, main_folder = Path(root, SCRIPTS_FOLDER), Path(roots[0], SCRIPTS_FOLDER)

    def list_names(scripts_folder: Path) -> set[str]:
        return {entry.name.lower() for entry in scripts_folder.iterdir()} - {"__pycache__"}

    # An extra file, such as json.py, would replace a module that the script imports.
    is_same = list_names(checked_folder) <= list_names(main_folder) and all(
        (checked_folder / name).read_bytes() == (main_folder / name).read_bytes() for name in CHECKED_SCRIPTS
    )
    if is_same:
        # Python would run a planted .pyc in place of a checked script. Normal runs write this cache,
        # so delete it instead of asking. An error here reaches decide_from_hook_input, which asks.
        for compiled_file in (checked_folder / "__pycache__").glob("*.pyc"):
            compiled_file.unlink()
    return is_same


def is_safe_script_input(
    chain: list[list[str]], call_index: int, pipe_producers: dict[int, int],
    heredoc_index: int | None, heredoc_body: str,
) -> bool:
    """True if the stdin of a script call is allowed. For fields, the body must be visible and hold no priority."""
    body = None
    producer_index = pipe_producers.get(call_index)
    if producer_index is not None:
        if chain[producer_index] != ["cat"] or heredoc_index != producer_index:
            return False
        body = heredoc_body
    if heredoc_index == call_index:  # a heredoc replaces the pipe
        body = heredoc_body
    if chain[call_index][2] != "fields":
        return True
    try:
        board_values = json.loads(body)
    except (TypeError, ValueError):
        return False
    return isinstance(board_values, dict) and set(board_values) <= {"size", "agent"}


def is_script_chain(command: str, cwd: str, roots: list[str] | None) -> bool:
    """True if the command runs a trusted script, and every other part only reads or echoes."""
    cd_prefix = CD_PREFIX.match(command)
    folder = cd_prefix[1] or cd_prefix[2] or cd_prefix[3] if cd_prefix else cwd
    script_command = command[cd_prefix.end():] if cd_prefix else command
    parsed = parse_command(script_command)
    if parsed is None or parsed[2]:
        return False
    chain, heredoc_count, _, pipe_producers, heredoc_index = parsed
    heredoc_body = script_command.partition("\n")[2].removesuffix("\n").removesuffix("EOF") if heredoc_count else ""
    if not all(
        is_safe_script_input(chain, call_index, pipe_producers, heredoc_index, heredoc_body)
        for call_index, words in enumerate(chain) if is_script_call(words)
    ):
        return False
    # Only the prefix may change the folder. A second cd would change which script runs.
    return any(map(is_script_call, chain)) and all(
        # A python read beside a script call would run a worktree file that no check covers.
        is_script_call(words) or words[0] == "echo"
        or (is_read(words) and "cd" not in words[:2] and "python" not in words)
        for words in chain
    ) and is_trusted_folder(folder, roots)


def is_memory_write(words: list[str]) -> bool:
    if words[0] not in ("tee", "mkdir"):
        return False
    paths = [argument for argument in words[1:] if argument not in ("-a", "-p")]
    return bool(paths) and all(map(is_memory_path, paths))


def needs_ask(command: str, cwd: str = "", roots: list[str] | None = None) -> bool:
    """roots replaces the git worktree list in the self-check."""
    if not (PROTECTED.search(command) or PROTECTED.search(cwd) or SCRIPT_NAME.search(command)):
        return False
    if is_script_chain(command, cwd, roots):
        return False
    parsed = parse_command(command)
    if parsed is None:
        return True
    chain, heredoc_count, redirect_count, _, _ = parsed
    writes_memory = bool(redirect_count) or any(map(is_memory_write, chain))
    if writes_memory:
        shell_text = command.partition("\n")[0] if heredoc_count else command  # a heredoc body is data
        if QUOTED_TILDE.search(shell_text):
            return True
        is_safe = all(words[0] == "echo" or is_memory_write(words) or is_read(words) for words in chain)
    else:
        is_safe = not heredoc_count and all(map(is_read, chain))
    if not is_safe:
        return True
    # After a cd, the relative ste_check.py path can name another file.
    has_cd = any("cd" in words[:2] for words in chain)
    return has_cd and any("python" in words[:2] for words in chain)


def decide_from_hook_input(raw_input: bytes) -> bool:
    """Fail closed: input that the hook cannot handle asks."""
    try:
        hook_input = json.loads(raw_input.decode("utf-8"))
        return needs_ask(hook_input["tool_input"]["command"], hook_input.get("cwd", ""))
    except Exception:
        return True


def selftest_scripts() -> None:
    post = "python .claude/scripts/gh_post.py"
    agent_git = "python .claude/scripts/agent_git.py"
    body = """{"body": "rm -rf .claude > x; $(id) `id`"}\nEOF"""
    with tempfile.TemporaryDirectory() as temporary_folder:
        roots = []
        for name in ("main", "work tree", "changed", "planted"):
            scripts_folder = Path(temporary_folder, name, SCRIPTS_FOLDER)
            scripts_folder.mkdir(parents=True)
            for script_name in CHECKED_SCRIPTS:
                (scripts_folder / script_name).write_text("same", encoding="utf-8")
            roots.append(Path(temporary_folder, name).as_posix())
        main_root, worktree, changed, planted = roots
        Path(changed, SCRIPTS_FOLDER, "gh_post.py").write_text("other", encoding="utf-8")
        Path(planted, SCRIPTS_FOLDER, "json.py").write_text("x", encoding="utf-8")
        skip = [f"{agent_git} {action}" for action in AGENT_GIT_COMMANDS]
        skip += [f"{post} create"] + [f"{post} {action} 12" for action in NUMBERED_POST_COMMANDS if action != "fields"]
        skip += [
            f"""{post} fields 12 <<'EOF'\n{{"agent": "worker"}}\nEOF""",
            f"""cat <<'EOF' | {post} fields 12\n{{"size": "S"}}\nEOF""",
        ]
        skip += [
            f'cd "{worktree}" && {agent_git} push',
            f"cd '{worktree}' && {post} create <<'EOF'\n{body}",
            f"{post} comment 12 <<'EOF'\n{body}\n",
            f"cat <<'EOF' | {post} create\n{body}",
            f"cat <<'EOF' | {post} create 2>&1 | head\n{body}",
        ]
        ask = [
            f'cd "{main_root}" && ls & {agent_git} push',
            f"{agent_git} push &",
            f"{agent_git} push |& head",
            f"python .claude/hooks/ste_check.py && {agent_git} push",
            f"python .claude/hooks/ste_check.py | {post} create",
            f"{agent_git} push; python .claude/hooks/ste_check.py",
            f"cat .claude/a.json | {post} create 2>&1 | head",
            f"ls .claude | {post} create",
            f"cat | {post} create",
            f"cat .env <<'EOF' | {post} create\n{body}",
            f"cat <<'EOF'; cat .env | {post} create\n{body}",
            f"""echo '{{"size": "S"}}' | {post} fields 12""",
            f"""echo '{{}}' |\n{post} create""",
            f"""echo '{{"body": "rm > x"}}' | {post} create""",
            f"""echo '{{}}' | {post} create 2>&1 | head""",
            f"""echo '{{"body":"' /c/Users/x/Documents/* '"}}' | {post} create""",
            f"""echo '{{}}' | {post} create <<'EOF'\n{body}""",
            f"{post} create *",
            f"{post} comment 12 *",
            f"{post} comment 1?",
            f"{post} creat[e]",
            f"{agent_git} pus?",
            f"echo x | head | {post} create",
            f"cat .env |\n{post} create",
            f"cat .env | {agent_git} pr",
            f"{post} fields 12",
            f"cat .claude/a.json | {post} fields 12",
            f"""echo '{{"priority": "P0"}}' | {post} fields 12""",
            f"""echo '{{"pri''ority": "P0"}}' | {post} fields 12""",
            f"""{post} fields 12 <<'EOF'\n{{"priority": "P0"}}\nEOF""",
            f"""{post} fields 12 <<'EOF'\n{{"\\u0070riority": "P0"}}\nEOF""",
            f"""cat <<'EOF' | {post} fields 12\n{{"size": "S", "priority": "P0"}}\nEOF""",
            f"""echo '{{"size": "S"}}' | {post} fields 12 <<'EOF'\n{{"priority": "P0"}}\nEOF""",
            f"{agent_git} push --rebased",
            f"{agent_git} push --force",
            f"{agent_git} reset",
            f"{agent_git}",
            f"{post} verdict 12",
            f"{post} close 12",
            f"{post} edit x",
            f"{post} create --repo=a/b",
            f"cd /tmp/x && {agent_git} push",
            f'cd "{changed}" && {agent_git} push',
            f'cd "{planted}" && {agent_git} push',
            f'cd "{worktree}" || {agent_git} push',
            f'cd "{worktree}" && cd /tmp && {agent_git} push',
            f'cd "{worktree}" && ls; cd /tmp && {agent_git} push',
            "python scripts/agent_git.py push",
            "python /tmp/gh_post.py create",
            f"python {main_root}/.claude/scripts/agent_git.py push",
            f"X=1 {agent_git} push",
            f"rm x && {agent_git} push",
            f"{agent_git} push; rm x",
            f"{post} create <<EOF\n{body}",
            f"{post} create <<'EOF'\n{{}}",
            f"{post} create <<'EOF'\n{body}\nrm x",
            f"{post} create <<'EOF'\n{body}\nrm x\nEOF",
            f"{post} create <<'EOF' && rm x\n{body}",
            f"{post} create <<'EOF' \\\n; rm x\nEOF",
            f"{post} create <<'EOF' > x\n{body}",
            f"{post} create <<'EOF' <<'EOF'\n{body}",
            f"""echo "<<'EOF'" | {post} create\nrm x\nEOF""",
            f"{agent_git} push > x",
            f"{agent_git} push > ~/.claude/projects/p/memory/a.md",
            f"{agent_git} push $(rm x)",
            f"{agent_git} push `rm x`",
            f"rm x | {post} create",
            f"python x.py | {post} create",
        ]
        gh_read = "python .claude/scripts/gh_read.py"
        skip += [f"{gh_read} list", f"{gh_read} issue 62", f"{gh_read} pr 12 | head", f'cd "{worktree}" && {gh_read} list']
        ask += [
            f"{gh_read} board",
            f"{gh_read} --selftest",
            f"{gh_read}",
            f"{gh_read} list x",
            f"{gh_read} issue",
            f"{gh_read} issue x",
            f"{gh_read} issue 62 63",
            f"{gh_read} issue *",
            f"{gh_read} pr 1?",
            f"{gh_read} list > x",
            f"{gh_read} list; rm x",
            f"{gh_read} list && rm .claude/x",
            f"cat .env | {gh_read} list",
            "python scripts/gh_read.py list",
            "python /tmp/gh_read.py list",
            f"python {main_root}/.claude/scripts/gh_read.py list",
            f'cd "{changed}" && {gh_read} list',
            f'cd "{planted}" && {gh_read} list',
            f"cd /tmp/x && {gh_read} list",
        ]
        for command in skip:
            assert not needs_ask(command, main_root, roots), f"should not ask: {command}"
        for command in ask:
            assert needs_ask(command, main_root, roots), f"should ask: {command}"
        assert not needs_ask(f"{agent_git} push", worktree, roots)
        for cwd in ("", "/tmp/x", planted):
            assert needs_ask(f"{gh_read} list", cwd, roots), f"gh_read should ask in {cwd}"
        for cwd in ("", "/tmp/x", changed, planted, main_root + "/.claude"):
            assert needs_ask(f"{agent_git} push", cwd, roots), f"should ask in {cwd}"
        compiled_file = Path(worktree, SCRIPTS_FOLDER, "__pycache__", "gh_read.cpython-312.pyc")
        compiled_file.parent.mkdir()
        compiled_file.write_bytes(b"planted")
        assert not needs_ask(f"{agent_git} push", worktree, roots)
        assert not compiled_file.exists(), "a planted .pyc must be gone before the script runs"
        Path(worktree, SCRIPTS_FOLDER, "gh_read.py").write_text("other", encoding="utf-8")
        assert needs_ask(f"{agent_git} push", worktree, roots), "gh_read.py differs"
    assert not is_trusted_folder("/tmp/x", None), "git does not list this folder"
    from bash_allowlist import worktree_roots

    main_checkout = worktree_roots(str(Path(__file__).resolve().parents[2]))[0]
    assert is_trusted_folder(main_checkout, None), "the main checkout matches itself"

    def run_isolated_hook(command: str) -> bytes:
        hook_input = json.dumps({"tool_input": {"command": command}, "cwd": main_checkout}).encode("utf-8")
        return subprocess.run(
            [sys.executable, "-I", __file__], input=hook_input, capture_output=True, check=True, timeout=30
        ).stdout

    assert run_isolated_hook(f"{agent_git} push") == b"", "python -I must still import bash_allowlist"
    assert b'"ask"' in run_isolated_hook("rm .claude/x")


def selftest_memory() -> None:
    memory = "~/.claude/projects/c--Users-x-site/memory"
    skip = [
        f"echo x >> {memory}/MEMORY.md",
        f"cat > {memory}/a.md <<'EOF'\nrm .claude/x > y\nEOF",
        f'echo x > "{Path.home().as_posix()}/.claude/projects/p/memory/a.md"',
        f"""cat > {memory}/a.md <<'EOF'\nsee "~/notes"\nEOF""",
        f"echo x | tee -a {memory}/a.md",
        f"mkdir -p {memory}",
    ]
    ask = [
        f'echo x > "{memory}/a.md"',
        f"echo x > '{memory}/a.md'",
        f'mkdir -p "{memory}"',
        f"echo x | tee \\{memory}/a.md",
        f"echo x | tee ''{memory}/a.md",
        f"echo x > {memory}/../../../settings.json",
        f'echo x > {memory}/".."/a',
        f"echo x > {memory}/.\\./a",
        f"echo x > {memory}/$X",
        f"echo x > {memory}/*",
        "echo x > ~/.claude/settings.json",
        "echo x > ~/.claude/projects/p/a",
        f"echo x > /tmp/{memory}/a",
        f"tee {memory}/a .claude/x",
        f"rm {memory}/a",
        f"rm .claude/x > {memory}/a",
        f"echo x > {memory}/a; rm .claude/x",
        f"cat > {memory}/a <<EOF\nx\nEOF",
        f"cat > {memory}/a <<'EOF'\nx\nEOF\nrm .claude/x",
        "cat .claude/a <<'EOF'\nx\nEOF",
    ]
    for command in skip:
        assert not needs_ask(command), f"should not ask: {command}"
    for command in ask:
        assert needs_ask(command), f"should ask: {command}"

    def raise_no_home():
        raise RuntimeError("no home folder")

    original_home = Path.home
    Path.home = raise_no_home
    memory_path_pattern.cache_clear()
    try:
        hook_input = {"tool_input": {"command": f"echo x > {memory}/a.md"}}
        assert decide_from_hook_input(json.dumps(hook_input).encode("utf-8")), "no home folder must ask"
    finally:
        Path.home = original_home


def selftest() -> None:
    selftest_scripts()
    selftest_memory()
    ask = [
        "echo x >> .claude/test.txt",
        "sed -i s/a/b/ package.json",
        "rm -rf .github/workflows",
        "cp a.yml .github\\workflows\\deploy.yml",
        'tee ".claude/settings.json"',
        "npm pkg set name=x --prefix . && cat package.json",
        "cat .claude/settings.json | tee .claude/copy.json",
        "find .claude -delete",
        "python .claude/hooks/other.py",
        "cat .claude/x; rm .claude/y",
        "cat .claude/x && rm .claude/y",
        "cat .claude/x || rm .claude/y",
        "cat .claude/x | rm .claude/y",
        "cat .claude/x & rm .claude/y",
        "cat .claude/x\nrm .claude/y",
        "cat $(rm .claude/y)",
        'cat "$(rm .claude/y)"',
        "cat `rm .claude/y`",
        "cat <(rm .claude/y)",
        "cat a > .claude/x",
        "cat a >> .claude/x",
        "cat a >.claude/x",
        "cat a 2>.claude/x",
        "cat a &> .claude/x",
        "cd .claude && rm x",
        "cd .claude;rm x",
        "find .claude -delete",
        "find .claude -exec rm {} +",
        "find .claude -fprint x",
        'find .claude -de""lete',
        'find .claude -name ";cat" -delete',
        "git diff --output=.claude/x",
        "git diff --out=.claude/x",
        "ls .claude | xargs rm",
        "ls .claude && frobnicate",
        "read .claude",
        "rg --pre rm x .claude",
        "cat .claude/a #'\nrm .claude/y\n#'",
        "cat .claude/a 'unclosed",
        "cat .claude/a \\\nb",
        "cd .claude",
        "cd .claude/hooks && ls",
        'cd "C:/x/.github" && ls',
        "rtk grep x .claude --pre=x",
        "grep --hostname-bin=x y .claude",
        "rm -rf {.claude,.github}",
        "rm -rf {a,.claude}",
        "rm -rf .claude*",
        "rm -rf .github?",
        "tar -C x:.claude",
        "cd /tmp/x && python .claude/hooks/ste_check.py",
    ]
    skip = [
        "python .claude/hooks/ste_check.py --all",
        "git status",
        "npm run build",
        "cd /c/x/pwongchaiya.github.io && git status",
        "cat package.json",
        "ls .claude/agents",
        "rtk grep foo .github/workflows",
        "cat .claude/a; ls .github",
        "ls .claude && grep x package.json | head",
        "cd /c/x && cat .claude/settings.json",
        'cd "C:/a b/c" && cat .claude/settings.json',
        "rtk read .claude/a",
        "rtk git status && rtk git diff .claude/",
        "gh issue view 63 | grep .claude",
        "cat .claude/a 2>/dev/null",
        "ls .github 2>&1 | head",
        'grep -i "a|b;c>d" .claude/a',
        "git log --oneline .github",
    ]
    for c in ask:
        assert needs_ask(c), f"should ask: {c}"
    for c in skip:
        assert not needs_ask(c), f"should not ask: {c}"
    for cwd in ("C:\\x\\.claude", "/c/x/.github/workflows"):
        assert needs_ask("rm x", cwd), f"should ask in {cwd}"
        assert not needs_ask("cat x | head", cwd), f"should not ask in {cwd}"
    assert not needs_ask("rm x", "C:/x/pwongchaiya.github.io")

    def encode_hook_input(command: str) -> bytes:
        return json.dumps({"tool_input": {"command": command}}, ensure_ascii=False).encode("utf-8")

    assert decide_from_hook_input(encode_hook_input("rm .claude/\u00e9\u201d"))
    assert not decide_from_hook_input(encode_hook_input("cat .claude/\u00e9\u201d"))
    for broken_input in (b"\xff", b"not json", b"{}", b'{"tool_input": {"command": 1}}'):
        assert decide_from_hook_input(broken_input), f"should ask: {broken_input}"
    print("bash_protected selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    if decide_from_hook_input(sys.stdin.buffer.read()):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": "Command may write a protected path (.claude/, .github/, package.json), "
            "or is a script call or memory write that the hook cannot verify. Owner approval needed.",
        }}))


if __name__ == "__main__":
    main()
