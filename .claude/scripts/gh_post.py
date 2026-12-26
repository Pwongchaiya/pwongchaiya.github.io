"""Post GitHub issues and comments as the machine account. Create, edit, comment and verdict only. Fail closed.

usage: gh_post.py create | edit N | comment N | verdict N   (JSON object on stdin)
create:  {"title", "body", "labels"?}
edit:    {"title"?, "body"?, "add_labels"?, "remove_labels"?}
comment: {"body", "kind"?}
verdict: {"body", "head"}  a comment review on PR N. It never approves.
Self-check: gh_post.py --selftest
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script folder out
import gh_read  # noqa: E402

TARGET = "github-bot-token"  # same entry as load-bot-token.ps1
ADD = {"type:story", "type:task", "type:bug", "blocked"}
REMOVE = {"blocked", "agent:claimed"}  # D-72d
KINDS = {"note", "blocked"}
KEYS = {"create": {"title", "body", "labels"},
        "edit": {"title", "body", "add_labels", "remove_labels"},
        "comment": {"body", "kind"},
        "verdict": {"body", "head"}}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def labels(value, allowed):
    require(isinstance(value, list) and all(v in allowed for v in value), f"labels must be in {sorted(allowed)}")
    return value


def build(argv, data):
    """Return (gh arguments, body or None)."""
    require(argv and argv[0] in KEYS, "command must be create, edit, comment or verdict")
    cmd, rest = argv[0], argv[1:]
    require(isinstance(data, dict) and data and set(data) <= KEYS[cmd], f"keys must be in {sorted(KEYS[cmd])}")
    require(all(isinstance(data[k], str) and data[k].strip() for k in ("title", "body") if k in data),
            "title and body must be text")
    body = data.get("body")
    if cmd == "create":
        require(not rest and "title" in data and body, "create needs title and body")
        args = ["issue", "create", "--title=" + data["title"], "--body-file=-"]
        args += ["--label=" + v for v in labels(data.get("labels", []), ADD)]
        return args, body
    require(len(rest) == 1 and rest[0].isdecimal(), "give one issue number")
    number = rest[0]
    if cmd == "verdict":
        head = data.get("head")
        require(body, "verdict needs a body")
        require(isinstance(head, str) and re.fullmatch(r"[0-9a-f]{7,40}", head), "head must be the reviewed commit SHA")
        marked = f"<!-- sdlc v1 agent:devops kind:verdict ref:#{number} head:{head} -->\n**[reviewer via devops]**\n\n{body}"
        return ["pr", "review", number, "--comment", "--body-file=-"], marked
    if cmd == "comment":
        require(body, "comment needs a body")
        kind = data.get("kind", "note")
        require(kind in KINDS, f"kind must be in {sorted(KINDS)}")
        # the read script drops a bot comment with no valid marker (D-36)
        marked = f"<!-- sdlc v1 agent:pm kind:{kind} ref:#{number} -->\n**[pm]**\n\n{body}"
        return ["issue", "comment", number, "--body-file=-"], marked
    args = ["issue", "edit", number]
    if "title" in data:
        args.append("--title=" + data["title"])
    if body:
        args.append("--body-file=-")
    args += ["--add-label=" + v for v in labels(data.get("add_labels", []), ADD)]
    args += ["--remove-label=" + v for v in labels(data.get("remove_labels", []), REMOVE)]
    require(len(args) > 3, "nothing to edit")
    return args, body


def read_token():
    import ctypes
    from ctypes import wintypes

    class Credential(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("BlobSize", wintypes.DWORD), ("Blob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    api = ctypes.WinDLL("advapi32")
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(ctypes.POINTER(Credential))]
    api.CredFree.argtypes = [ctypes.c_void_p]
    found = ctypes.POINTER(Credential)()
    require(api.CredReadW(TARGET, 1, 0, ctypes.byref(found)), "no bot token in Credential Manager")
    try:
        return ctypes.wstring_at(found.contents.Blob, found.contents.BlobSize // 2)
    finally:
        api.CredFree(found)


def gh(args, env, body=None):
    return subprocess.run(["gh", *args], cwd=HERE, env=env, input=body, capture_output=True,
                          encoding="utf-8", timeout=60)


def post(args, body):
    env = dict(os.environ, GH_TOKEN=read_token())
    who = gh(["api", "user", "-q", ".login"], env)
    require(who.returncode == 0 and who.stdout.strip() == gh_read.BOT, "token is not the machine account")
    done = gh(args, env, body)
    require(done.returncode == 0, "gh refused the write")
    print(done.stdout.strip())


def selftest():
    args, body = build(["create"], {"title": "--web", "body": "b", "labels": ["type:bug"]})
    assert args == ["issue", "create", "--title=--web", "--body-file=-", "--label=type:bug"] and body == "b"
    _, body = build(["comment", "8"], {"body": "hi"})
    assert gh_read.valid_marker(body.split("\n")[0]), "comment marker must pass the read script"
    assert build(["edit", "8"], {"remove_labels": ["blocked"]})[0][-1] == "--remove-label=blocked"
    args, body = build(["verdict", "10"], {"body": "PASS", "head": "8fa0d61"})
    assert args == ["pr", "review", "10", "--comment", "--body-file=-"] and gh_read.valid_marker(body.split("\n")[0])
    bad = [(["verdict", "10"], {"body": "PASS"}), (["verdict", "10"], {"body": "x", "head": "abc --approve"}),
           (["close", "8"], {"body": "x"}), (["comment", "8 --repo=a/b"], {"body": "x"}),
           (["comment"], {"body": "x"}), (["create"], {"title": "t"}),
           (["create"], {"title": "t", "body": "b", "labels": ["agent:claimed"]}),
           (["create"], {"title": "t", "body": "b", "repo": "a/b"}), (["edit", "8"], {"add_labels": []}),
           (["comment", "8"], {"body": "x", "kind": "verdict"})]
    for argv, data in bad:
        try:
            build(argv, data)
        except ValueError:
            continue
        raise AssertionError(f"should refuse: {argv} {data}")
    print("gh_post selftest: ok")


def main():
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        post(*build(sys.argv[1:], data))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"gh_post: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
