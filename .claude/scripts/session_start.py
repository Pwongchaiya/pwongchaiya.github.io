"""Print the start snapshot of the SDLC workflow. Read-only. Fail closed.

Loads the machine token into this process only, checks the account (D-34, D-91),
then reads through gh_read.py (D-19). The token never leaves the process.

usage: python .claude/scripts/session_start.py [--selftest]
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves the script folder out
import gh_post  # noqa: E402
import gh_read  # noqa: E402

STALE = timedelta(hours=24)  # D-14
WIDTH = 200


def line(label, entries):
    text = ""
    for n, entry in enumerate(entries):
        more = f"{text}; +{len(entries) - n} more"
        entry = " ".join(entry.split())[:80]
        if text and len(text) + len(entry) > WIDTH:
            text = more
            break
        text = f"{text}; {entry}" if text else entry
    return f"{label}: {text or 'none'}"


def stale_claims(issues, prs, runner, now):
    """A claim is stale after 24 hours with no marked bot comment on the issue or its PR."""
    claimed = [i for i in issues if "agent:claimed" in i["labels"]]
    if not claimed:
        return []
    pulls = [gh_read.read(["pr", str(p["number"])], runner) for p in prs if "title" in p]
    found = []
    for issue in claimed:
        number = issue["number"]
        threads = [gh_read.read(["issue", str(number)], runner)]
        threads += [p for p in pulls if re.search(rf"(?m)^Closes #{number}\s*$", p["body"])]
        times = [datetime.fromisoformat(c["at"].replace("Z", "+00:00"))
                 for t in threads for c in t["comments"] if "marker" in c]
        if not times:
            found.append(f"#{number} (no progress comment)")
        elif now - max(times) > STALE:
            found.append(f"#{number} ({int((now - max(times)).total_seconds() // 3600)}h)")
    return found


def snapshot(runner, now):
    """Return at most 10 lines. Outsider items carry no title and are left out."""
    issues = [i for i in gh_read.read(["board"], runner) if "title" in i]
    prs = gh_read.read(["list"], runner)["prs"]
    lines = []
    for status in ("In progress", "In review", "Ready"):
        lines.append(line(status, [f"#{i['number']} {i['title']}" for i in issues if i["status"] == status]))
    lines.append(line("No board status", [f"#{i['number']} {i['title']}" for i in issues if not i["status"]]))
    lines.append(line("Open PRs", [f"#{p['number']} {p['title']}" for p in prs if "title" in p]))
    lines.append(line("Stale claims", stale_claims(issues, prs, runner, now)))
    return lines


def start(runner=gh_read.run_gh, token=gh_post.read_token, now=None):
    os.environ["GH_TOKEN"] = token()
    gh_read.check(runner(["api", "user", "-q", ".login"]).strip() == gh_read.BOT)
    return [f"Account: {gh_read.BOT}", *snapshot(runner, now or datetime.now(timezone.utc))]


def selftest():
    now = datetime(2026, 1, 3, tzinfo=timezone.utc)
    mark = "<!-- sdlc v1 agent:pm kind:note ref:#2 -->\n"

    def card(number, status, labels=(), login=gh_read.OWNER, title="Title"):
        return {"number": number, "author": {"login": login}, "title": title, "body": "", "state": "OPEN",
                "labels": [{"name": n} for n in labels], "comments": [], "reviews": [],
                "projectItems": [{"status": {"name": status}}] if status else []}

    def fake(cards, comments=(), pulls=(), login=gh_read.BOT):
        def runner(args):
            if args[0] == "api":
                return login + "\n"
            if args[1] == "list":
                return json.dumps(cards if args[0] == "issue" else list(pulls))
            if args[0] == "pr":
                return json.dumps(next(p for p in pulls if p["number"] == int(args[2])))
            return json.dumps(dict(cards[0], comments=list(comments)))
        return runner

    def note(at):
        return {"author": {"login": gh_read.BOT}, "body": mark + "x", "createdAt": at}

    claimed = [card(2, "In progress", ["agent:claimed"])]
    saved = os.environ.get("GH_TOKEN")
    try:
        out = start(fake(claimed, [note("2026-01-01T00:00:00Z")]), lambda: "t", now)
        assert out[1] == "In progress: #2 Title" and out[-1] == "Stale claims: #2 (48h)", out
        assert start(fake(claimed, [note("2026-01-02T12:00:00Z")]), lambda: "t", now)[-1] == "Stale claims: none"
        assert start(fake(claimed), lambda: "t", now)[-1] == "Stale claims: #2 (no progress comment)"
        pull = dict(card(3, None), body="Closes #2", comments=[note("2026-01-02T12:00:00Z")])
        assert start(fake(claimed, pulls=[pull]), lambda: "t", now)[-1] == "Stale claims: none", "PR comment counts"
        many = [card(n, "Ready", title="x" * 100) for n in range(1, 60)] + [card(99, "Ready", login="someone")]
        out = start(fake(many), lambda: "t", now)
        assert len(out) <= 10 and all(len(text) < WIDTH + 40 for text in out), out
        assert "more" in out[3] and "#99" not in "".join(out), out
        try:
            start(fake(claimed, login="pwongchaiya"), lambda: "t", now)
        except ValueError:
            pass
        else:
            raise AssertionError("a wrong account must stop the script")
    finally:
        os.environ.pop("GH_TOKEN", None)
        if saved is not None:
            os.environ["GH_TOKEN"] = saved
    print("session_start selftest: ok")


def main():
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    try:
        lines = start()
    except Exception as error:  # fail closed: type only, no content
        print(f"session_start: failed ({type(error).__name__}), no snapshot", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(errors="replace")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
