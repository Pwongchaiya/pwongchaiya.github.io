"""Read GitHub issues and PRs for agents. Trust owner and bot text only. Fail closed."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
OWNER, BOT = "pwongchaiya", "pwongchaiya-agent"
USAGE = "usage: gh_read.py issue N | pr N | list | board | --selftest"
FAILED = "gh_read: failed, no content printed"
FIELDS = "number,state,labels,author,title,body,comments"
LIST_ARGS = ["--state", "open", "--limit", "200", "--json", "number,author,title,labels"]
MARKER = re.compile(r"<!-- sdlc v1 ([^ ]+(?: [^ ]+)*) -->")
MARKER_KEYS = ("agent", "session", "kind", "ref", "head", "ts")
MARKER_REQUIRED = ("agent", "kind", "ref")
MARKER_VALUE = re.compile(r"[A-Za-z0-9#._:+-]{1,64}")
REF = re.compile(r"#[0-9]+")
UNCLOSED = re.compile(r"^[ \t>*+\-\d.)]*<!--.*", re.MULTILINE | re.DOTALL)


def check(ok):
    if not ok:
        raise ValueError("unexpected gh data")


def text(value):
    check(isinstance(value, str))
    return value


def invisible(ch):
    cp, cat = ord(ch), unicodedata.category(ch)
    if cat == "Cf" or (cat == "Cc" and ch not in "\n\t"):
        return True
    return (0xFE00 <= cp <= 0xFE0F or 0xE0000 <= cp <= 0xE0FFF or 0x180B <= cp <= 0x180D
            or cp in (0x034F, 0x115F, 0x1160, 0x2028, 0x2029, 0x2065, 0x2800, 0x17B4, 0x17B5,
                      0x180F, 0x3164, 0xFFA0))


def normal_lines(value):
    """Turn CRLF, then lone CR, into LF. Run before invisible characters are removed."""
    return text(value).replace("\r\n", "\n").replace("\r", "\n")


def strip_invisible(value):
    return "".join(ch for ch in text(value) if not invisible(ch))


def clean(value):
    value, last = strip_invisible(normal_lines(value)), None
    while value != last:
        last = value
        value = re.sub(r"<!--.*?-->", "", value, flags=re.DOTALL)
    return UNCLOSED.sub("", value)


def valid_marker(line):
    """True only for '<!-- sdlc v1' plus unique allowed key:value tokens plus ' -->'."""
    found = MARKER.fullmatch(line)
    if not found:
        return False
    seen = {}
    for token in found.group(1).split(" "):
        key, sep, value = token.partition(":")
        if not sep or key not in MARKER_KEYS or key in seen or not MARKER_VALUE.fullmatch(value):
            return False
        seen[key] = value
    return all(key in seen for key in MARKER_REQUIRED) and REF.fullmatch(seen["ref"]) is not None


def split_marker(raw):
    """Read the first raw line as the marker, before any cleaning. Return (marker or None, rest)."""
    parts = normal_lines(raw).split("\n", 1)
    rest = parts[1] if len(parts) > 1 else ""
    if valid_marker(parts[0]):
        return strip_invisible(parts[0]), rest
    return None, rest


def login_of(obj):
    author = obj["author"]
    if author is None:
        return None
    check(isinstance(author, dict))
    return text(author["login"])


def trusted(login):
    return login is not None and login.lower() in (OWNER, BOT)


def shape_note(note, review):
    """Return the shaped comment or review, or None to drop it."""
    login = login_of(note)
    body = text(note["body"])
    author = None if login is None else clean(login)
    if not trusted(login):
        return {"author": author}
    extra = {"state": clean(note["state"])} if review else {}
    if "createdAt" in note:
        extra["at"] = clean(note["createdAt"])
    if login.lower() == OWNER:
        return {"author": author, "body": clean(body), **extra}
    marker, rest = split_marker(body)
    if marker is None:
        return None
    return {"author": author, "marker": marker, "body": clean(rest), **extra}


def shape_item(item, mode):
    """mode is 'list', 'board', 'issue' or 'pr'."""
    check(isinstance(item, dict) and type(item["number"]) is int)
    login = login_of(item)
    author = None if login is None else clean(login)
    if not trusted(login):
        return {"number": item["number"], "author": author}
    out = {"number": item["number"], "author": author, "title": clean(item["title"]),
           "labels": [clean(label["name"]) for label in item["labels"]]}
    if mode == "board":
        names = [(p.get("status") or {}).get("name") for p in item["projectItems"]]
        out["status"] = next((clean(n) for n in names if n), None)
    elif mode != "list":
        out.update(state=clean(item["state"]), body=clean(item["body"]),
                   comments=[shape_note(n, False) for n in item["comments"]])
        out["comments"] = [n for n in out["comments"] if n is not None]
    if mode == "pr":
        reviews = [shape_note(r, True) for r in item["reviews"]]
        out["reviews"] = [r for r in reviews if r is not None]
    return out


def run_gh(args):
    proc = subprocess.run(["gh", *args], capture_output=True, encoding="utf-8", cwd=HERE, check=False)
    check(proc.returncode == 0)
    return proc.stdout


def read(argv, runner=run_gh):
    if argv == ["board"]:  # separate from list: it needs the project scope
        data = json.loads(runner(["issue", "list", *LIST_ARGS[:-1], LIST_ARGS[-1] + ",projectItems"]))
        check(isinstance(data, list) and len(data) < 200)
        return [shape_item(item, "board") for item in data]
    if argv == ["list"]:
        result = {}
        for kind, key in (("issue", "issues"), ("pr", "prs")):
            data = json.loads(runner([kind, "list", *LIST_ARGS]))
            check(isinstance(data, list) and len(data) < 200)
            result[key] = [shape_item(item, "list") for item in data]
        return result
    kind, number = argv[0], str(int(argv[1]))
    fields = FIELDS + (",reviews" if kind == "pr" else "")
    return shape_item(json.loads(runner([kind, "view", number, "--json", fields])), kind)


def main(argv, runner=run_gh):
    if argv == ["--selftest"]:
        return selftest()
    ok = argv in (["list"], ["board"]) or (len(argv) == 2 and argv[0] in ("issue", "pr")
                              and re.fullmatch(r"[0-9]+", argv[1]) and int(argv[1]) > 0)
    if not ok:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        out = json.dumps(read(argv, runner), ensure_ascii=True, indent=2)
    except Exception:  # fail closed: fixed message, no detail, no content
        print(FAILED, file=sys.stderr)
        return 1
    print(out)
    return 0


def expect(ok, label):
    if not ok:
        raise AssertionError("selftest failed: " + label)


def run_main(argv, runner):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv, runner)
    return code, out.getvalue(), err.getvalue()


def selftest():
    def gh_says(data):
        return lambda args: json.dumps(data)

    def item(login, **changes):
        base = {"number": 2, "state": "OPEN", "labels": [{"name": "type:task"}], "title": "Title",
                "body": "Body", "author": None if login is None else {"login": login},
                "comments": [], "reviews": []}
        return {**base, **changes}

    def note(login, body, **extra):
        return {"author": None if login is None else {"login": login}, "body": body, **extra}

    def view(data, kind="issue"):
        return read([kind, "2"], gh_says(data))

    def down(args):
        raise OSError("gh missing")

    mark = "<!-- sdlc v1 agent:worker kind:status ref:#2 -->"
    expect(view(item("someone")) == {"number": 2, "author": "someone"}, "outsider item")
    expect(view(item(None)) == {"number": 2, "author": None}, "null author")
    expect(view(item("pwongchaiya", comments=[note("someone", "secret")]))["comments"]
           == [{"author": "someone"}], "outsider comment")
    expect(view(item("pwongchaiya", comments=[note(BOT, "no marker")]))["comments"] == [],
           "unmarked bot comment")
    expect(view(item("pwongchaiya", comments=[note(BOT, mark + "\nDone<!-- hidden -->")]))["comments"]
           == [{"author": BOT, "marker": mark, "body": "Done"}], "marked bot comment")
    full = ("<!-- sdlc v1 agent:worker session:s1 kind:status ref:#2 head:abc123 "
            "ts:2026-12-25T21:00:00+08:00 -->")
    expect(view(item("pwongchaiya", comments=[note(BOT, full + "\nDone")]))["comments"]
           == [{"author": BOT, "marker": full, "body": "Done"}], "full marker kept")
    for bad in ("<!-- sdlc v1 agent:worker kind:status ref:#2 extra prose -->",
                "<!-- sdlc v1 subagent:x mankind:y xref:#2z -->"):
        expect(view(item("pwongchaiya", comments=[note(BOT, bad + "\nDone")]))["comments"] == [],
               "invalid marker dropped")
    expect(clean("Done\r<!-- hidden") == "Done\n", "lone CR before comment")
    expect(clean("A\u2800B") == "AB", "braille blank is invisible")
    got = view(item("Pwongchaiya", title="Ti\u200btle", comments=[note("Pwongchaiya", "Hi")]))
    expect(got["author"] == "Pwongchaiya" and got["title"] == "Title"
           and got["comments"] == [{"author": "Pwongchaiya", "body": "Hi"}], "owner capital P, zero-width")
    expect(view(item("pwongchaiya", body="A<!-- x -->B"))["body"] == "AB", "hidden comment")
    expect(view(item("pwongchaiya", body="Keep\n<!-- open"))["body"] == "Keep\n", "unclosed at line start")
    expect(view(item("pwongchaiya", body="use `<!--` here"))["body"] == "use `<!--` here", "inline opener kept")
    expect(view(item("pwongchaiya", body="<!-\u200b- x -->ok"))["body"] == "ok", "zero-width in opener")
    expect(view(item("pwongchaiya", reviews=[note(BOT, "no marker", state="COMMENTED")]), "pr")["reviews"] == [],
           "unmarked bot review")
    expect(view(item("pwongchaiya", reviews=[note("someone", "secret", state="COMMENTED")]), "pr")["reviews"]
           == [{"author": "someone"}], "outsider review")
    expect(read(["list"], gh_says([item("someone")])) == {
        "issues": [{"number": 2, "author": "someone"}], "prs": [{"number": 2, "author": "someone"}]}, "list shape")
    cards = [item("pwongchaiya", projectItems=[{"status": {"name": "Ready"}}]),
             item("someone", projectItems=[{"status": {"name": "Ready"}}])]
    got = read(["board"], gh_says(cards))
    expect(got[0]["status"] == "Ready" and got[1] == {"number": 2, "author": "someone"}, "board shape")
    expect(view(item("pwongchaiya", comments=[note("pwongchaiya", "Hi", createdAt="2026-01-01T00:00:00Z")]))
           ["comments"][0]["at"] == "2026-01-01T00:00:00Z", "comment time")
    code, out, _ = run_main(["issue", "2"], gh_says(item("someone")))
    expect(code == 0 and json.loads(out) == {"number": 2, "author": "someone"}, "main success")
    for argv, runner in ((["issue", "2"], down), (["issue", "2"], lambda args: "not json"),
                         (["issue", "2"], gh_says({"number": 2})),
                         (["list"], gh_says([item("someone")] * 200))):
        code, out, err = run_main(argv, runner)
        expect(code == 1 and out == "" and err.strip() == FAILED, "fail closed " + " ".join(argv))
    real_run, raised = subprocess.run, False
    subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
    try:
        run_gh(["issue", "view", "2"])
    except ValueError:
        raised = True
    finally:
        subprocess.run = real_run
    expect(raised, "run_gh raises on non-zero exit")
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
