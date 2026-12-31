"""PreToolUse hook on Bash and PowerShell. Only the devops agent may run merge_pr.py (#62).

Claude Code sends agent_type for subagent calls. The main session sends none, so it is blocked too.
The guard works only once .claude/settings.json registers it for Bash and PowerShell.
Every command that names merge_pr is blocked, except: one read-only command or git add, with no shell operator,
the exact --selftest form, and the exact agent_git.py or gh_post.py heredoc (its text is data).
Best effort (guardrail): a variable, a glob, an escaped name (for example $'...' quoting) or a renamed
copy of the script gets past this hook.
Self-check: python .claude/hooks/merge_guard.py --selftest
"""
import json
import re
import subprocess
import sys

NAME = re.compile(r"merge_pr(?!\w)", re.IGNORECASE)
PREFIX = r"""(?:cd (?:"[^"$`\\\n]*"|'[^'\n]*') && )?(?:rtk )?"""
SELFTEST = re.compile(PREFIX + r"python \.claude/scripts/merge_pr\.py --selftest(?: 2>&1)?")
DATA_HEREDOC = re.compile(PREFIX + r"""python \.claude/scripts/(?:agent_git|gh_post)\.py [\w -]+ <<'EOF'\n([^\r]*)\nEOF""")
# git subcommands are listed, so alias, -c, bisect run, submodule foreach and rebase -x stay blocked.
READ_OR_STAGE = re.compile(r"""(?:rtk )?(?:cat|ls|grep|rg|head|tail|wc|diff|"""
                           r"""git(?: -C (?:"[^"]*"|'[^']*'|[^\s"']+)| --no-pager)*"""
                           r""" (?:add|blame|diff|grep|log|ls-files|show|status))(?!\S)""")
OPERATOR = re.compile(r"[;&|<>\n\r`$(){}]")
# Options that make rg, git grep or git diff start a program. git accepts a short form of a long option.
RUNS_PROGRAM = re.compile(r"(?<!\S)(?:--pre(?![a-z])|--hostname-bin|--op|--ext(?!ended)|--textc|--exec|-[A-Za-z0-9]*O)")


def is_read_or_stage_command(command: str, unquoted_command: str) -> bool:
    return bool(READ_OR_STAGE.match(command)) and not OPERATOR.search(command) and not RUNS_PROGRAM.search(unquoted_command)


def is_merge_command_restricted(command: str) -> bool:
    command = command.strip()
    data_post = DATA_HEREDOC.fullmatch(command)
    if data_post and "EOF" not in data_post.group(1).split("\n"):  # an early EOF would run the rest
        return False
    if SELFTEST.fullmatch(command):
        return False
    text = re.sub(r"""[\\`]\r?\n|['"`]""", "", command)  # the shell drops these, so merge_p''r is still merge_pr
    # bash also drops a backslash, and Windows paths need it, so test the text both ways
    bare_text = text.replace("\\", "")
    is_named = bool(NAME.search(text) or NAME.search(bare_text))
    return is_named and not is_read_or_stage_command(command, bare_text)


def is_merge_blocked(command: str, agent_type: str) -> bool:
    return agent_type != "devops" and is_merge_command_restricted(command)


def selftest() -> None:
    script = ".claude/scripts/merge_pr.py"
    run = f"python {script} 12"
    post = "python .claude/scripts/gh_post.py create <<'EOF'\n"
    for command in (run, f"rtk {run}", "py -I .claude\\scripts\\merge_pr.py 12", f"cd x && python3 {script} 12",
                    f"python.exe {script} 12", f"& python '{script}' 12", "python -m merge_pr 12",
                    "cd .claude/scripts; python merge_pr.py 12", 'python -c "import merge_pr"',
                    'python -c "from merge_pr import merge_pull_request"', f"./{script} 12", f"{script} 12",
                    ".\\.claude\\scripts\\merge_pr.py 12", '& "C:/a b/.claude/scripts/merge_pr.py" 12',
                    "ls; merge_pr.py 12", "python .claude/scripts/merge_p''r.py 12", f"python `\n{script} 12",
                    f"python \\\n{script} 12", f"python {script} --selftest; {run}", f"{run} --selftest",
                    f"{post}{{}}\nEOF\n{run}", f"{post}{{}}\nEOF\n{run}\nEOF",
                    "python - <<'EOF'\nimport sys, merge_pr\nEOF",
                    f"python - <<'EOF'\nimport subprocess\nsubprocess.run(['python', '{script}', '12'])\nEOF",
                    f'python -c "\nimport subprocess\nsubprocess.run([\'python\', \'{script}\'])\n"',
                    "python -Ic 'import sys\nsys.argv = [0, 12]\nimport runpy\nrunpy.run_module(\"merge_pr\")'",
                    "python .claude/scripts/merge\\_pr.py 12", "py\\thon .claude/scripts/m\\erge_pr.py 12",
                    "scripts/merge_pr.py 12", f"python 2>&1 {script} 12",
                    f"uv run {script} 12", f"cmd /c {script} 12", "cmd /c .claude\\scripts\\merge_pr.py 12",
                    f"& {{ {script} 12 }}", "scripts\\merge_pr.py 12", "MERGE_PR.PY 12", f"poetry run {script} 12",
                    f"cat {script} | head", f"git diff --stat; ls {script}", f"ls ({script} 12)", f"cat $({script} 12)",
                    f"cat `{script} 12`", f"ls & {script} 12", f"ls\n{script} 12", f"cat {script} > x",
                    f"ls {{ {script} }}", f"git -c alias.x=!{script} x", f"git -c core.pager={script} log",
                    f"git config alias.x '!{script}'", f"git rebase --exec '{script} 12' main",
                    f"git rebase -x '{script} 12' main", f"git bisect run {script} 12",
                    f"git submodule foreach {script} 12", f"git difftool -x {script}", f"git grep -O{script} sha",
                    f"git grep -nO{script} sha", f"git grep --open-files-in-pager={script} sha",
                    f"git grep --op={script} sha", f"git diff --ext-diff {script}", f"rg --pre {script} sha .",
                    f"rg '--pre={script}' sha", f"rg --p\\re {script} sha", f"rg --hostname-bin {script} sha",
                    f"env cat {script}", f"X=1 git diff {script}", f"./git diff {script}", f"git-x {script}",
                    f"python {script} --selftest 12", f"python -I {script} --selftest"):
        for agent_type in ("", "lead-dev", "bug-fixer", "pm", "worker"):
            assert is_merge_blocked(command, agent_type), f"should block {agent_type!r}: {command!r}"
        assert not is_merge_blocked(command, "devops"), f"devops may run: {command!r}"
    for command in (f"python {script} --selftest", f"rtk python {script} --selftest",
                    f'cd "C:/x" && python {script} --selftest 2>&1', "python .claude/hooks/merge_guard.py --selftest",
                    f"git add {script}", f"cat {script}", f"rtk git diff main -- {script}", f"git -C C:/x show HEAD:{script}",
                    f"git --no-pager log --oneline --pretty=short {script}", f"ls {script}", f"grep -on sha {script}",
                    f"grep --extended-regexp sha {script}", "rg -n merge_pr .claude", f"head -5 {script}",
                    f"tail -5 {script}", f"wc -l {script}", f"diff {script} x.py", "cat .claude\\scripts\\merge_pr.py",
                    f'{post}{{"body": "Run {run}"}}\nEOF',
                    f"python .claude/scripts/agent_git.py commit <<'EOF'\n"
                    f'{{"message": "Add {script}: python merge_pr.py", "files": ["{script}"]}}\nEOF',
                    f'cd "C:/x" && python .claude/scripts/agent_git.py pr <<\'EOF\'\n{{"title": "t",\n'
                    f'"body": "python -c\nimport merge_pr"}}\nEOF'):
        assert not is_merge_blocked(command, ""), f"should allow: {command!r}"
    # Run as Claude Code does. Exit 1 does not block a command, so a bad input must exit 2.
    bash_input = {"tool_input": {"command": run}}
    for hook_input, expected in ((json.dumps(bash_input), 2), (json.dumps({**bash_input, "agent_type": "devops"}), 0),
                                 ('{"tool_input": {"command": "ls"}}', 0), ('{"tool_input": {"command": null}}', 2),
                                 ("{}", 2), ("[]", 2), ("not json", 2)):
        done = subprocess.run([sys.executable, "-I", __file__], input=hook_input.encode("utf-8"),
                              capture_output=True, timeout=30)
        assert done.returncode == expected, f"{hook_input!r} should exit {expected}, got {done.returncode}"
    print("merge_guard selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        hook_input = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        is_blocked = is_merge_blocked(hook_input["tool_input"]["command"], hook_input.get("agent_type", ""))
    except Exception:  # fail closed: a crash exits 1, and exit 1 lets the command run
        print("merge_guard: bad input. Blocking.", file=sys.stderr)
        sys.exit(2)
    if is_blocked:
        print("Blocked: only the devops agent may run merge_pr.py. "
              "To read the file, use one command with no pipe or redirect.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
