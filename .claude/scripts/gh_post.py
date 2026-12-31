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
import functools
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
BOARD_NUMBER = 8  # the board of this repo. The owner has other open boards
BOARD_REPO = gh_read.OWNER + ".github.io"
ADD = {"type:story", "type:task", "type:bug", "blocked"}
REMOVE = {"blocked", "agent:claimed"}  # D-72d
KINDS = {"note", "blocked"}
KEYS = {"create": {"title", "body", "labels"},
        "edit": {"title", "body", "add_labels", "remove_labels"},
        "comment": {"body", "kind"},
        "verdict": {"body", "head"}}
BOARD_KEYS = {"board-add": set(), "status": {"status"}, "fields": {"size", "agent", "priority"}}
BOARD_STATUSES = ("Backlog", "Ready", "In progress", "In review")  # Done stays with GitHub
# `gh project` needs more token scopes than the bot token has (D-35), so the board uses GraphQL only
BOARD_QUERY = """query($owner:String!,$repo:String!,$issue:Int!,$board:Int!){
  user(login:$owner){projectV2(number:$board){id closed
    fields(first:50){nodes{... on ProjectV2SingleSelectField{id name options{id name}}}}}}
  repository(owner:$owner,name:$repo){issue(number:$issue){id projectItems(first:20){nodes{id project{id}}}}}}"""
ADD_CARD_MUTATION = """mutation($projectId:ID!,$contentId:ID!){
  addProjectV2ItemById(input:{projectId:$projectId,contentId:$contentId}){item{id}}}"""
SET_FIELD_MUTATION = """mutation($projectId:ID!,$itemId:ID!,$fieldId:ID!,$optionId:String!){
  updateProjectV2ItemFieldValue(input:{projectId:$projectId,itemId:$itemId,fieldId:$fieldId,
    value:{singleSelectOptionId:$optionId}}){projectV2Item{id}}}"""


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
        require(isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head),
                "head must be the full SHA of the reviewed commit")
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


def require_gh_success(done, env, what):
    reason = done.stderr.replace(env["GH_TOKEN"], "***")[:300].strip()
    require(done.returncode == 0, f"{what} failed: {reason}")


@functools.cache  # read the token and check the account once per run
def load_bot_environment():
    env = dict(os.environ, GH_TOKEN=read_token())
    who = gh(["api", "user", "-q", ".login"], env)
    require_gh_success(who, env, "the account check")
    require(who.stdout.strip() == gh_read.BOT, "token is not the machine account")
    return env


def post(args, body):
    done = gh(args, load_bot_environment(), body)
    require(done.returncode == 0, "gh refused the write")
    print(done.stdout.strip())


def run_board_command(args, load_environment=load_bot_environment, run_gh=gh):
    env = load_environment()
    done = run_gh(args, env)
    require_gh_success(done, env, "gh " + " ".join(args[:2]))
    return done.stdout


def call_graphql(run_command, query, **variables):
    args = ["api", "graphql", "-f", "query=" + query]
    for name, value in variables.items():  # -F types a number. -f keeps text as it is
        args += ["-F" if isinstance(value, int) else "-f", f"{name}={value}"]
    response = json.loads(run_command(args))
    require("errors" not in response, f"GitHub refused: {str(response.get('errors'))[:300]}")
    return response["data"]


def apply_board_change(issue_number, board_values, run_command=run_board_command):
    found = call_graphql(run_command, BOARD_QUERY, owner=gh_read.OWNER, repo=BOARD_REPO,
                         issue=int(issue_number), board=BOARD_NUMBER)
    board, issue = found["user"]["projectV2"], found["repository"]["issue"]
    require(board and not board["closed"], f"board {BOARD_NUMBER} is closed or not found")
    require(issue, "that number is not an issue")
    if not board_values:
        call_graphql(run_command, ADD_CARD_MUTATION, projectId=board["id"], contentId=issue["id"])
        print(f"#{issue_number} is on the board")
        return
    card_ids = [card["id"] for card in issue["projectItems"]["nodes"] if card["project"]["id"] == board["id"]]
    require(len(card_ids) == 1, "the issue is not on the board. Run board-add first")
    board_fields = {field["name"]: field for field in board["fields"]["nodes"] if field}  # {} is another type
    field_edits = []  # resolve every value first, so one bad value writes nothing
    for field_name, value in board_values.items():
        require(field_name in board_fields, f"the board has no {field_name} field")
        option_ids = {option["name"]: option["id"] for option in board_fields[field_name]["options"]}
        require(value in option_ids, f"{field_name} must be in {list(option_ids)}")
        field_edits.append({"projectId": board["id"], "itemId": card_ids[0],
                            "fieldId": board_fields[field_name]["id"], "optionId": option_ids[value]})
    for field_name, edit_variables in zip(board_values, field_edits):
        call_graphql(run_command, SET_FIELD_MUTATION, **edit_variables)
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

    def run_fake_board(board_values, has_issue=True, is_board_closed=False, card_board_id="P", errors=None):
        written_variables = []
        fields = [{"id": f"F-{name}", "name": name, "options": [{"name": "S", "id": f"O-{name}"}]}
                  for name in ("Size", "Agent")]
        cards = [{"id": "OTHER", "project": {"id": "Q"}}, {"id": "C", "project": {"id": card_board_id}}]
        found = {"user": {"projectV2": {"id": "P", "closed": is_board_closed, "fields": {"nodes": [{}, *fields]}}},
                 "repository": {"issue": {"id": "I", "projectItems": {"nodes": cards}} if has_issue else None}}

        def run_fake_command(args):
            assert args[:3] == ["api", "graphql", "-f"], "not a GraphQL call"
            query = args[3].removeprefix("query=")
            variables = dict(pair.split("=", 1) for pair in args[5::2])
            if query == BOARD_QUERY:
                assert variables["board"] == "8" and args[args.index("board=8") - 1] == "-F", "wrong board"
                return json.dumps({"data": found, **({"errors": errors} if errors else {})})
            written_variables.append(variables)
            return json.dumps({"data": {}})

        with contextlib.redirect_stdout(io.StringIO()):
            try:
                apply_board_change("8", board_values, run_fake_command)
            except ValueError:
                assert not written_variables, "a refused change must write nothing"
                return None
        return written_variables

    assert run_fake_board({}) == [{"projectId": "P", "contentId": "I"}], "add to the wrong board"
    edits = run_fake_board({"Size": "S", "Agent": "S"})
    assert [edit["optionId"] for edit in edits] == ["O-Size", "O-Agent"]
    assert all(edit["projectId"] == "P" and edit["itemId"] == "C" for edit in edits), "edit of the wrong card"
    assert run_fake_board({"Size": "S"}, card_board_id="Q") is None, "card on a different board"
    assert run_fake_board({"Size": "S"}, errors=[{"message": "no"}]) is None, "errors response"
    assert run_fake_board({"Size": "S", "Agent": "nobody"}) is None, "unknown value"
    assert run_fake_board({"Priority": "S"}) is None, "field that the board does not have"
    assert run_fake_board({}, has_issue=False) is None, "a pull request is not an issue"
    assert run_fake_board({}, is_board_closed=True) is None, "closed board"

    def run_failing_gh(args, env):
        return subprocess.CompletedProcess(args, 1, "", "unknown owner type secret-token " + "x" * 400)

    try:
        run_board_command(["api", "graphql"], lambda: {"GH_TOKEN": "secret-token"}, run_failing_gh)
    except ValueError as error:
        message = str(error)
        assert "unknown owner type ***" in message and "secret-token" not in message and len(message) < 340
    else:
        raise AssertionError("a gh failure must refuse")


def selftest():
    args, body = build(["create"], {"title": "--web", "body": "b", "labels": ["type:bug"]})
    assert args == ["issue", "create", "--title=--web", "--body-file=-", "--label=type:bug"] and body == "b"
    _, body = build(["comment", "8"], {"body": "hi"})
    assert gh_read.valid_marker(body.split("\n")[0]), "comment marker must pass the read script"
    assert build(["edit", "8"], {"remove_labels": ["blocked"]})[0][-1] == "--remove-label=blocked"
    head_sha = "8fa0d61" + "0" * 33
    args, body = build(["verdict", "10"], {"body": "PASS", "head": head_sha})
    assert args == ["pr", "review", "10", "--comment", "--body-file=-"] and gh_read.valid_marker(body.split("\n")[0])
    bad = [(["verdict", "10"], {"body": "PASS"}), (["verdict", "10"], {"body": "x", "head": "abc --approve"}),
           *((["verdict", "10"], {"body": "x", "head": head}) for head in
             ("8fa0d61", head_sha[:39], head_sha + "0", head_sha.upper(), head_sha + "\n")),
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
