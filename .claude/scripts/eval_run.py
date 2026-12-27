"""Run eval cases through the claude CLI. Could not run is exit 2, never an eval failure.

A case is evals/<name>/case.json: prompt, check, timeout, and optional remove and agent.
A trial runs as that agent (default bug-fixer), with project settings only and no root CLAUDE.md.
The root CLAUDE.md tells a session to brief and wait, so a -p run would build nothing.
remove lists files that the trial copy loses, so the answer is not already there.
The copy has no evals/ folder. "{case}" in check is the real case folder.
Before the check, claude's reply is saved to reply.txt in the trial copy.
"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
USAGE = "usage: eval_run.py [--baseline | --selftest]"
TRIALS, NEEDED, MIN_CASES, BASELINE_RUNS = 3, 2, 10, 6
IGNORED = (".git", "evals", "node_modules", ".env*", "settings.local.json")
CLAUDE_ARGS = ["-p", "--permission-mode", "acceptEdits", "--no-session-persistence", "--setting-sources", "project"]
AGENT = "bug-fixer"
DROP_ENV = ("GH_TOKEN", "GITHUB_TOKEN")


class CouldNotRun(Exception):
    """The eval did not run. Exit 2. Never a failure of the eval."""


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def child_env():
    return {key: value for key, value in os.environ.items() if key not in DROP_ENV}


def copy_repo(src, dest):
    # A temporary copy is not a sandbox. claude can still reach files outside it,
    # so only run cases you trust.
    return shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*IGNORED))


def run_cmd(args, cwd, timeout, text_in="", shell=False):
    try:
        return subprocess.run(args, cwd=cwd, env=child_env(), shell=shell, timeout=timeout,
                              input=text_in, capture_output=True, encoding="utf-8",
                              errors="replace")
    except subprocess.TimeoutExpired:
        raise CouldNotRun("timeout after %s s" % timeout)


def run_trial(case, base=ROOT):
    """One trial in a fresh copy of base. True when the check exits 0."""
    claude = shutil.which("claude")
    if claude is None:
        raise CouldNotRun("claude not found on PATH")
    try:
        # On Windows a child of claude can still hold the folder. A failed cleanup must not lose the result.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            work = copy_repo(base, os.path.join(tmp, "repo"))
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(work, "CLAUDE.md"))
            for rel in case.get("remove", []):
                os.remove(os.path.join(work, rel))  # a missing file means a stale case
            made = run_cmd([claude, *CLAUDE_ARGS, "--agent", case.get("agent", AGENT)], work, case["timeout"], text_in=case["prompt"])
            if made.returncode != 0:
                raise CouldNotRun("claude exited %d" % made.returncode)
            put(os.path.join(work, "reply.txt"), made.stdout)  # for agents that cannot write files
            command = case["check"].replace("{case}", case.get("dir", ""))
            check = run_cmd(command, work, case["timeout"], shell=True)
            return check.returncode == 0
    except OSError as err:
        raise CouldNotRun("OSError: %s" % err)


def inside(rel):
    """True for a relative path that stays in the trial copy."""
    return (isinstance(rel, str) and bool(rel) and not os.path.isabs(rel) and ":" not in rel
            and not rel.startswith(("/", "\\")) and ".." not in rel.replace("\\", "/").split("/"))


def load_case(path):
    try:
        with open(path, encoding="utf-8") as f:
            case = json.load(f)
    except (OSError, ValueError):
        raise CouldNotRun("invalid case.json: " + path)
    ok = (isinstance(case, dict) and isinstance(case.get("prompt"), str) and case["prompt"].strip()
          and isinstance(case.get("check"), str) and case["check"].strip()
          and is_number(case.get("timeout")) and case["timeout"] > 0
          and re.fullmatch(r"[a-z][a-z-]*", str(case.get("agent", AGENT)))
          and isinstance(case.get("remove", []), list)
          and all(inside(rel) for rel in case.get("remove", [])))
    if not ok:
        raise CouldNotRun("invalid case.json: " + path)
    case["dir"] = os.path.dirname(os.path.abspath(path))
    return case


def load_cases(evals_dir):
    names = []
    if os.path.isdir(evals_dir):
        names = sorted(n for n in os.listdir(evals_dir) if os.path.isdir(os.path.join(evals_dir, n)))
    if not names:
        raise CouldNotRun("no cases in " + evals_dir)
    return [(n, load_case(os.path.join(evals_dir, n, "case.json"))) for n in names]


def load_threshold(path):
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
    except FileNotFoundError:
        raise CouldNotRun("missing threshold file: " + path)
    except (OSError, ValueError):
        raise CouldNotRun("invalid threshold file: " + path)
    limit = value.get("threshold") if isinstance(value, dict) else None
    if not is_number(limit) or not 0 <= limit <= 1:
        raise CouldNotRun("invalid threshold file: " + path)
    return float(limit)


def run_case(case, trial):
    """Run TRIALS trials. Return how many passed."""
    return sum(1 for _ in range(TRIALS) if trial(case))


def run_suite(cases, trial, show=True):
    """Return the pass rate: passed cases divided by cases."""
    passed = 0
    for name, case in cases:
        passes = run_case(case, trial)
        ok = passes >= NEEDED
        passed += 1 if ok else 0
        if show:
            print("%s %s %d/%d" % ("PASS" if ok else "FAIL", name, passes, TRIALS))
    return passed / len(cases)


def normal(base, trial):
    evals = os.path.join(base, "evals")
    cases = load_cases(evals)
    limit = load_threshold(os.path.join(evals, "threshold.json"))
    rate = run_suite(cases, trial)
    line = "pass rate %.3f over %d cases, threshold %.3f" % (rate, len(cases), limit)
    if len(cases) < MIN_CASES:
        print(line + ": INCONCLUSIVE, need %d cases" % MIN_CASES)
        return 0
    failed = rate < limit
    print(line + (": FAIL" if failed else ": PASS"))
    return 1 if failed else 0


def baseline(base, trial, git):
    branch, porcelain = git(base)
    if branch != "main" or porcelain.strip():
        raise CouldNotRun("baseline needs branch main and a clean git status")
    cases = load_cases(os.path.join(base, "evals"))
    rates = []
    for run in range(1, BASELINE_RUNS + 1):
        rates.append(run_suite(cases, trial, show=False))
        print("baseline run %d: pass rate %.3f" % (run, rates[-1]))
    lowest = min(rates)
    with open(os.path.join(base, "evals", "threshold.json"), "w", encoding="utf-8") as f:
        json.dump({"threshold": lowest}, f, indent=2)
    print("threshold %.3f written to evals/threshold.json" % lowest)
    return 0


def git_state(base):
    """Return (branch, porcelain status) for the repo at base."""
    try:
        branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=base,
                                capture_output=True, encoding="utf-8")
        status = subprocess.run(["git", "status", "--porcelain"], cwd=base,
                                capture_output=True, encoding="utf-8")
    except OSError as err:
        raise CouldNotRun("git: %s" % err)
    if branch.returncode != 0 or status.returncode != 0:
        raise CouldNotRun("git failed in " + base)
    return branch.stdout.strip(), status.stdout


def main(argv, trial=run_trial, git=git_state, base=ROOT):
    try:
        if argv == ["--selftest"]:
            return selftest()
        if argv not in ([], ["--baseline"]):
            print(USAGE, file=sys.stderr)
            return 2
        return baseline(base, trial, git) if argv else normal(base, trial)
    except CouldNotRun as err:
        print("could not run: %s" % err, file=sys.stderr)
        return 2
    except Exception as err:  # unexpected errors are still could-not-run, never exit 1
        print("could not run: unexpected %s: %s" % (type(err).__name__, err), file=sys.stderr)
        return 2


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def snapshot(folder):
    found = {}
    for dirpath, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(dirpath, name)
            with open(path, encoding="utf-8") as f:
                found[os.path.relpath(path, folder).replace(os.sep, "/")] = f.read()
    return found


def expect(ok, label):
    if not ok:
        raise AssertionError("selftest failed: " + label)


def selftest():
    case = {"prompt": "p", "check": "exit 0", "timeout": 5}

    def always(value):
        return lambda item: value

    def scripted(values):
        queue = list(values)
        return lambda item: queue.pop(0)

    def no_model(item):
        raise AssertionError("selftest must not run a trial")

    def clean_git(base):
        return "main", ""

    def run_quiet(argv, base, trial=no_model, git=clean_git):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv, trial=trial, git=git, base=base)
        return code, out.getvalue(), err.getvalue()

    with tempfile.TemporaryDirectory() as tmp:
        def base_with(name, count, threshold=None, bad=False):
            base = os.path.join(tmp, name)
            for i in range(count):
                text = "{}" if bad and i == 0 else json.dumps(case)
                put(os.path.join(base, "evals", "c%02d" % i, "case.json"), text)
            if threshold is not None:
                put(os.path.join(base, "evals", "threshold.json"), json.dumps({"threshold": threshold}))
            return base

        expect(run_case(case, scripted([True, True, False])) >= NEEDED, "2 of 3 passes")
        expect(run_case(case, scripted([True, False, False])) < NEEDED, "1 of 3 fails")

        base = base_with("pass", 10, 0.5)
        code, out, _ = run_quiet([], base, trial=scripted([True, True, False] * 10))
        expect(code == 0 and out.splitlines()[-1].endswith("PASS"), "exit 0 at threshold")
        base = base_with("fail", 10, 0.5)
        code, out, _ = run_quiet([], base, trial=scripted([True, False, False] * 10))
        expect(code == 1 and out.splitlines()[-1].endswith("FAIL"), "exit 1 below threshold")
        base = base_with("small", 3, 0.9)
        code, out, _ = run_quiet([], base, trial=always(False))
        expect(code == 0 and "INCONCLUSIVE" in out and "0.000" in out, "small set inconclusive")

        code, _, err = run_quiet([], os.path.join(tmp, "none"))
        expect(code == 2 and "no cases" in err, "exit 2 no cases")
        code, _, err = run_quiet([], base_with("nothr", 10))
        expect(code == 2 and "threshold" in err, "exit 2 missing threshold")
        code, _, err = run_quiet([], base_with("bad", 10, 0.5, bad=True), trial=always(True))
        expect(code == 2 and "case.json" in err, "exit 2 invalid case")

        def unavailable(item):
            raise CouldNotRun("claude not found on PATH")

        code, _, err = run_quiet([], base_with("gone", 10, 0.5), trial=unavailable)
        expect(code == 2 and "claude" in err, "exit 2 could not run")

        def broken(item):
            raise RuntimeError("boom")

        code, _, _ = run_quiet([], base_with("crash", 10, 0.5), trial=broken)
        expect(code == 2, "exit 2 unexpected error")
        code, _, _ = run_quiet(["bogus"], base_with("usage", 10, 0.5))
        expect(code == 2, "exit 2 usage")

        calls = []

        def first_run_fails(item):
            calls.append(item)
            return len(calls) > 30

        base = base_with("base", 10)
        code, _, _ = run_quiet(["--baseline"], base, trial=first_run_fails)
        with open(os.path.join(base, "evals", "threshold.json"), encoding="utf-8") as f:
            expect(code == 0 and json.load(f) == {"threshold": 0.0}, "baseline keeps lowest rate")

        refusals = (("dirty", lambda base: ("main", " M x\n")), ("branch", lambda base: ("feature", "")))
        for name, git in refusals:
            base = base_with(name, 10)
            code, _, _ = run_quiet(["--baseline"], base, trial=always(True), git=git)
            written = os.path.exists(os.path.join(base, "evals", "threshold.json"))
            expect(code == 2 and not written, "baseline refuses " + name)

        expect(inside(".claude/scripts/x.py"), "relative path allowed")
        for rel in ("../x", "a/../../x", "/etc/x", "C:x", "", 3):
            expect(not inside(rel), "path outside refused: %r" % (rel,))

        src = os.path.join(tmp, "src")
        for rel in ("keep.txt", "sub/keep2.txt", ".git/HEAD", "evals/c/check.py", "node_modules/pkg/i.js",
                    ".env", ".env.local", "sub/.env", "settings.local.json"):
            put(os.path.join(src, rel), "x")
        before = snapshot(src)
        dest = copy_repo(src, os.path.join(tmp, "copy"))
        expect(snapshot(dest) == {"keep.txt": "x", "sub/keep2.txt": "x"}, "copy skips ignored names")
        expect(snapshot(src) == before, "copy leaves source unchanged")

        def fake_cmd(args, cwd, timeout, text_in="", shell=False):
            if not shell:  # the claude call
                return subprocess.CompletedProcess(args, 0, "the reply", "")
            with open(os.path.join(cwd, "reply.txt"), encoding="utf-8") as f:  # the check call
                return subprocess.CompletedProcess(args, 0 if f.read() == "the reply" else 1, "", "")

        real_which, real_cmd = shutil.which, run_cmd
        shutil.which, globals()["run_cmd"] = lambda name: name, fake_cmd
        try:
            expect(run_trial(case, base=src), "check reads the reply in reply.txt")
        finally:
            shutil.which, globals()["run_cmd"] = real_which, real_cmd
        expect(snapshot(src) == before, "reply stays in the trial copy")
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
