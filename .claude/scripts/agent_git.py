"""Commit, push and open a PR as the machine account. For the lead-dev agent, on agent/* branches only.

The owner approved this push path on 2026-12-25. The "git push" deny rules stay for typed commands.
.claude/hooks/agent_git_guard.py blocks every other caller.

usage: agent_git.py commit | push [--rebased] | pr
commit: {"message", "files": [...]} on stdin
pr:     {"title", "body"} on stdin
push --rebased uses --force-with-lease. There is no plain force.
env: BOT_GIT_EMAIL, the commit email of the machine account. .claude/settings.json sets it.
Self-check: agent_git.py --selftest
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script folder out
from gh_post import gh, read_token, require  # noqa: E402
from gh_read import BOT  # noqa: E402

REMOTE = "https://github.com/pwongchaiya/"
BRANCH = re.compile(r"agent/(\d+)-[a-z0-9][a-z0-9-]*")
CREDIT = re.compile(r"co-authored-by|generated with|\U0001F916", re.IGNORECASE)
# git reads these from the environment, so the token is never in a command line
HELPER = '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'


def issue_of(branch):
    found = BRANCH.fullmatch(branch)
    require(found, "the branch must be agent/<issue>-<slug>")
    return found.group(1)


def clean_text(value, name):
    require(isinstance(value, str) and value.strip(), f"{name} must be text")
    require(not CREDIT.search(value), f"{name} holds an agent credit line")
    return value


def push_args(branch, extra):
    issue_of(branch)
    require(extra in ([], ["--rebased"]), "the only push option is --rebased")
    force = ["--force-with-lease"] if extra else []
    return ["push", *force, "-u", "origin", f"refs/heads/{branch}:refs/heads/{branch}"]


def check_pr(branch, data):
    number = issue_of(branch)
    require(isinstance(data, dict) and set(data) == {"title", "body"}, "pr needs title and body")
    title, body = clean_text(data["title"], "title"), clean_text(data["body"], "body")
    require(re.search(rf"(?m)^Closes #{number}\s*$", body), f"the body needs the line 'Closes #{number}'")
    return title, body


def git(args, env=None):
    done = subprocess.run(["git", *args], env=env, capture_output=True, encoding="utf-8", timeout=120)
    require(done.returncode == 0, f"git {args[0]} failed: {done.stderr.strip()[:500]}")
    return done.stdout.strip()


def bot_env(**more):
    email = os.environ.get("BOT_GIT_EMAIL", "")
    require(email.endswith("@users.noreply.github.com"), "set BOT_GIT_EMAIL to the bot noreply address")
    return dict(os.environ, GIT_AUTHOR_NAME=BOT, GIT_COMMITTER_NAME=BOT,
                GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_EMAIL=email, **more)


def token_env():
    env = bot_env(GH_TOKEN=read_token(), GIT_TERMINAL_PROMPT="0", GIT_CONFIG_COUNT="2",
                  GIT_CONFIG_KEY_0="credential.helper", GIT_CONFIG_VALUE_0="",  # drop the owner's helper
                  GIT_CONFIG_KEY_1="credential.helper", GIT_CONFIG_VALUE_1=HELPER)
    who = gh(["api", "user", "-q", ".login"], env)
    require(who.returncode == 0 and who.stdout.strip() == BOT, "token is not the machine account")
    return env


def read_json():
    return json.loads(sys.stdin.buffer.read().decode("utf-8"))


def run(argv):
    require(argv and argv[0] in ("commit", "push", "pr"), "command must be commit, push or pr")
    cmd, extra = argv[0], argv[1:]
    branch = git(["rev-parse", "--abbrev-ref", "HEAD"])
    issue_of(branch)
    if cmd == "commit":
        data = read_json()
        require(not extra and isinstance(data, dict) and set(data) == {"message", "files"}, "commit needs message and files")
        files = data["files"]
        require(isinstance(files, list) and files and all(isinstance(f, str) and f for f in files), "files must be a list")
        message = clean_text(data["message"], "message")
        env = bot_env()
        git(["add", "--", *files])
        git(["commit", "-m", message], env)
        print(git(["log", "-1", "--format=%h %an %s"]))
    elif cmd == "push":
        args = push_args(branch, extra)
        url = git(["remote", "get-url", "--push", "origin"])
        require(url.lower().startswith(REMOTE), "origin is not the pilot account on github.com")
        git(args, token_env())
        print(f"pushed {branch}")
    else:
        require(not extra, "pr takes no option")
        title, body = check_pr(branch, read_json())
        env = token_env()
        found = gh(["pr", "list", "--head", branch, "--json", "number"], env)
        require(found.returncode == 0 and json.loads(found.stdout) == [], "an open PR exists, or gh failed")
        done = gh(["pr", "create", "--base", "main", "--head", branch, "--title=" + title, "--body-file=-"], env, body)
        require(done.returncode == 0, "gh refused the pull request")
        print(done.stdout.strip())


def selftest():
    assert push_args("agent/15-x", []) == ["push", "-u", "origin", "refs/heads/agent/15-x:refs/heads/agent/15-x"]
    assert "--force-with-lease" in push_args("agent/15-x", ["--rebased"])
    assert check_pr("agent/15-x", {"title": "t", "body": "a\nCloses #15\nAgent: lead-dev"})
    os.environ.pop("BOT_GIT_EMAIL", None)
    bad = [lambda: push_args("main", []), lambda: push_args("agent/x", []),
           lambda: push_args("agent/15-x:main", []), lambda: push_args("agent/15-x", ["--force"]),
           lambda: check_pr("agent/15-x", {"title": "t", "body": "Closes #1"}),
           lambda: check_pr("agent/15-x", {"title": "t", "body": "Closes #15\nCo-Authored-By: a"}),
           lambda: clean_text("Generated with X", "message"), bot_env]
    for n, case in enumerate(bad):
        try:
            case()
        except ValueError:
            continue
        raise AssertionError(f"should refuse case {n}")
    print("agent_git selftest: ok")


def main():
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return
    try:
        run(sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"agent_git: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
