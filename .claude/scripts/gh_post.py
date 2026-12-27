"""Post GitHub issues, comments and board changes as the machine account. Fail closed.

usage: gh_post.py create | edit N | comment N | verdict N | board-add N | status N | fields N
       (JSON object on stdin)
create:  {"title", "body", "labels"?}
edit:    {"title"?, "body"?, "add_labels"?, "remove_labels"?}
comment: {"body", "kind"?}
verdict: {"body", "head"}  a comment review on PR N. It never approves.
board-add: {}  puts issue N on the board.
status:    {"status"}  Backlog, Ready, In progress or In review. Never Done.
fields:    {"size"?, "agent"?, "priority"?}  values that the board has.
           Priority is the owner's decision. This script cannot tell who set it.
Self-check: gh_post.py --selftest
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script folder out
import gh_read  # noqa: E402

TARGET = "github-bot-token"  # same entry as load-bot-token.ps1
BOARD_NUMBER = "8"  # the board of this repo. The owner has other open boards
ADD = {"type:story", "type:task", "type:bug", "blocked"}
REMOVE = {"blocked", "agent:claimed"}  # D-72d
KINDS = {"note", "blocked"}
KEYS = {"create": {"title", "body", "labels"},
        "edit": {"title", "body", "add_labels", "remove_labels"},
        "comment": {"body", "kind"},
        "verdict": {"body", "head"}}
BOARD_KEYS = {"board-add": set(), "status": {"status"}, "fields": {"size", "agent", "priority"}}
BOARD_STATUSES = ("Backlog", "Ready", "In progress", "In review")  # Done stays with GitHub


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


def build_board_change(argv, data):
    """Return (issue number, {board field name: value}). No values means board-add."""
    command, rest = argv[0], argv[1:]
    require(len(rest) == 1 and re.fullmatch(r"[1-9][0-9]*", rest[0]), "give one issue number")
    allowed_keys = BOARD_KEYS[command]
    require(isinstance(data, dict) and set(data) <= allowed_keys, f"keys must be in {sorted(allowed_keys)}")
    require(bool(data) == bool(allowed_keys), f"{command} needs a value")
    require(all(isinstance(value, str) and value.strip() for value in data.values()), "values must be text")
    require(command != "status" or data["status"] in BOARD_STATUSES, f"status must be in {list(BOARD_STATUSES)}")
    return rest[0], {key.capitalize(): value for key, value in data.items()}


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


def load_bot_environment():
    env = dict(os.environ, GH_TOKEN=read_token())
    who = gh(["api", "user", "-q", ".login"], env)
    require(who.returncode == 0 and who.stdout.strip() == gh_read.BOT, "token is not the machine account")
    return env


def post(args, body):
    done = gh(args, load_bot_environment(), body)
    require(done.returncode == 0, "gh refused the write")
    print(done.stdout.strip())


def run_board_command(args):
    done = gh(args, load_bot_environment())
    require(done.returncode == 0, f"gh {args[0]} {args[1]} failed")
    return done.stdout


def apply_board_change(issue_number, board_values, run_command=run_board_command):
    def read_json(*args):
        return json.loads(run_command(list(args)))

    def read_listing(key, *args):
        listing = read_json(*args, "--format", "json", "--limit", "500")
        require(listing["totalCount"] <= len(listing[key]), f"too many {key} to read")
        return listing[key]

    owner_flags = ("--owner", gh_read.OWNER)
    board = read_json("project", "view", BOARD_NUMBER, *owner_flags, "--format", "json")
    require(not board["closed"], f"board {BOARD_NUMBER} is closed")
    issue_url = read_json("issue", "view", issue_number, "--json", "url")["url"]
    require(issue_url.endswith(f"/issues/{issue_number}"), "that number is not an issue")
    if not board_values:
        run_command(["project", "item-add", BOARD_NUMBER, *owner_flags, "--url", issue_url])
        print(f"#{issue_number} is on the board")
        return
    card_ids = [card["id"] for card in read_listing("items", "project", "item-list", BOARD_NUMBER, *owner_flags)
                if card["content"].get("url") == issue_url]
    require(len(card_ids) == 1, "the issue is not on the board. Run board-add first")
    board_fields = {field["name"]: field for field in
                    read_listing("fields", "project", "field-list", BOARD_NUMBER, *owner_flags)}
    field_edits = []  # resolve every value first, so one bad value writes nothing
    for field_name, value in board_values.items():
        require(field_name in board_fields, f"the board has no {field_name} field")
        option_ids = {option["name"]: option["id"] for option in board_fields[field_name].get("options", [])}
        require(value in option_ids, f"{field_name} must be in {list(option_ids)}")
        field_edits.append(["project", "item-edit", "--id", card_ids[0], "--project-id", board["id"],
                            "--field-id", board_fields[field_name]["id"],
                            "--single-select-option-id", option_ids[value]])
    for field_name, edit_args in zip(board_values, field_edits):
        run_command(edit_args)
        print(f"#{issue_number} {field_name} = {board_values[field_name]}")


def selftest_board():
    assert build_board_change(["board-add", "8"], {}) == ("8", {})
    assert build_board_change(["status", "8"], {"status": "In review"}) == ("8", {"Status": "In review"})
    refused = [(["status", "8"], {"status": "Done"}), (["status", "8"], {"status": "done"}),
               (["status", "8"], {}), (["status", "8"], {"size": "S"}), (["fields", "8"], {}),
               (["fields", "8"], {"status": "Done"}), (["fields", "8"], {"milestone": "v1"}),
               (["fields", "8"], {"size": 3}), (["board-add", "8"], {"size": "S"}), (["board-add"], {}),
               (["board-add", "0"], {}), (["status", "-1"], {"status": "Ready"}),
               (["fields", "8 --owner=x"], {"size": "S"})]
    for argv, data in refused:
        try:
            build_board_change(argv, data)
        except ValueError:
            continue
        raise AssertionError(f"should refuse: {argv} {data}")

    def run_fake_board(board_values, issue_path="issues/8", is_board_closed=False):
        written_commands = []
        responses = {
            "view": {"number": 8, "id": "P", "closed": is_board_closed},
            "item-list": {"items": [{"id": "C", "content": {"url": "https://github.com/o/r/issues/8"}}],
                          "totalCount": 1},
            "field-list": {"fields": [{"name": name, "id": f"F-{name}", "options": [{"name": "S", "id": f"O-{name}"}]}
                                      for name in ("Size", "Agent")], "totalCount": 2}}

        def run_fake_command(args):
            if args[:2] == ["issue", "view"]:
                return json.dumps({"url": f"https://github.com/o/r/{issue_path}"})
            if args[1] in ("view", "item-list", "field-list"):
                assert args[2] == "8", "read from the wrong board"
            if args[1] in responses:
                return json.dumps(responses[args[1]])
            written_commands.append(args)
            return ""

        with contextlib.redirect_stdout(io.StringIO()):
            try:
                apply_board_change("8", board_values, run_fake_command)
            except ValueError:
                assert not written_commands, "a refused change must write nothing"
                return None
        return written_commands

    adds = run_fake_board({})
    assert adds[0][1:3] == ["item-add", "8"], "add to the wrong board"
    edits = run_fake_board({"Size": "S", "Agent": "S"})
    assert [edit[-1] for edit in edits] == ["O-Size", "O-Agent"] and edits[0][1] == "item-edit"
    assert all(edit[edit.index("--project-id") + 1] == "P" for edit in edits), "edit of the wrong board"
    assert run_fake_board({"Size": "S", "Agent": "nobody"}) is None, "unknown value"
    assert run_fake_board({"Priority": "S"}) is None, "field that the board does not have"
    assert run_fake_board({}, issue_path="pull/8") is None, "a pull request is not an issue"
    assert run_fake_board({}, is_board_closed=True) is None, "closed board"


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
    selftest_board()
    print("gh_post selftest: ok")


def main():
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if sys.argv[1:] and sys.argv[1] in BOARD_KEYS:
            apply_board_change(*build_board_change(sys.argv[1:], data))
        else:
            post(*build(sys.argv[1:], data))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        print(f"gh_post: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
