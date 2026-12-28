"""PreToolUse hook on Bash and PowerShell. Only the devops agent may run merge_pr.py (#62).

Claude Code sends agent_type for subagent calls. The main session sends none, so it is blocked too.
The text of an agent_git.py or gh_post.py heredoc is data, so it may name the run.
Best effort (guardrail): a variable, a glob or a renamed copy of the script gets past this hook.
Self-check: python .claude/hooks/merge_guard.py --selftest
"""
import json
import re
import subprocess
import sys

RUN = re.compile(
    r"(?<![\w.])py(?:thon[\d.]*)?w?(?:\.exe)?(?![\w.])[^\n]*merge_pr(?!\w)"  # an interpreter
    r"|\b(?:import|from)\s+merge_pr(?!\w)"
    # the script as the program: bare, or a path that starts as a path does
    r"|(?:^|[;&|(])[ \t]*(?:(?:\.{1,2}|~|[A-Za-z]:|\.claude)?[/\\][^\n;&|]*|\.claude[/\\][^\n;&|]*)?"
    r"(?<![\w.])merge_pr\.py(?![^\s;&|<>)])",
    re.IGNORECASE | re.MULTILINE)
SELFTEST = re.compile(r"merge_pr\.py --selftest(?![^\s;&|)])")
DATA_HEREDOC = re.compile(r"""(?:cd (?:"[^"$`\\\n]*"|'[^'\n]*') && )?(?:rtk )?"""
                          r"""python \.claude/scripts/(?:agent_git|gh_post)\.py [\w -]+ <<'EOF'\n([^\r]*)\nEOF""")


def runs_merge(command: str) -> bool:
    data_post = DATA_HEREDOC.fullmatch(command.strip())
    if data_post and "EOF" not in data_post.group(1).split("\n"):  # an early EOF would run the rest
        return False
    text = re.sub(r"""[\\`]\r?\n|['"`]""", "", command)  # the shell drops these, so merge_p''r is still merge_pr
    return bool(RUN.search(SELFTEST.sub("", text)))


def blocked(command: str, agent_type: str) -> bool:
    return agent_type != "devops" and runs_merge(command)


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
                    f"{post}{{}}\nEOF\n{run}", f"{post}{{}}\nEOF\n{run}\nEOF"):
        for agent_type in ("", "lead-dev", "bug-fixer", "pm", "worker"):
            assert blocked(command, agent_type), f"should block {agent_type!r}: {command!r}"
        assert not blocked(command, "devops"), f"devops may run: {command!r}"
    for command in (f"python {script} --selftest", f'cd "C:/x" && python {script} --selftest 2>&1',
                    "python .claude/hooks/merge_guard.py --selftest", f"git add {script}", f"cat {script} | head",
                    f"git diff --stat; ls {script}", f"grep -n sha {script}",
                    f'{post}{{"body": "Run {run}"}}\nEOF',
                    f"python .claude/scripts/agent_git.py commit <<'EOF'\n"
                    f'{{"message": "Add {script}: python merge_pr.py", "files": ["{script}"]}}\nEOF'):
        assert not blocked(command, ""), f"should allow: {command!r}"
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
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        is_blocked = blocked(data["tool_input"]["command"], data.get("agent_type", ""))
    except Exception:  # fail closed: a crash exits 1, and exit 1 lets the command run
        print("merge_guard: bad input. Blocking.", file=sys.stderr)
        sys.exit(2)
    if is_blocked:
        print("Blocked: only the devops agent may run merge_pr.py.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
