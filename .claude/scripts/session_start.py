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

SCRIPT_FOLDER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_FOLDER)  # python -I leaves the script folder out
import gh_post  # noqa: E402
import gh_read  # noqa: E402

STALE_CLAIM_AGE = timedelta(hours=24)  # D-14
MAX_LINE_WIDTH = 200


def format_snapshot_line(line_label, line_entries):
    joined_entries = ""
    for entry_index, entry in enumerate(line_entries):
        entries_with_remainder_count = f"{joined_entries}; +{len(line_entries) - entry_index} more"
        single_line_entry = " ".join(entry.split())[:80]
        if joined_entries and len(joined_entries) + len(single_line_entry) > MAX_LINE_WIDTH:
            joined_entries = entries_with_remainder_count
            break
        joined_entries = f"{joined_entries}; {single_line_entry}" if joined_entries else single_line_entry
    return f"{line_label}: {joined_entries or 'none'}"


def find_stale_claimed_issues(open_issues, open_pull_requests, run_gh_command, current_time):
    """A claim is stale after 24 hours with no marked bot comment on the issue or its PR."""
    claimed_issues = [issue for issue in open_issues if "agent:claimed" in issue["labels"]]
    if not claimed_issues:
        return []
    pull_request_details = [
        gh_read.read(["pr", str(pull_request["number"])], run_gh_command)
        for pull_request in open_pull_requests if "title" in pull_request
    ]
    stale_claim_descriptions = []
    for claimed_issue in claimed_issues:
        issue_number = claimed_issue["number"]
        related_threads = [gh_read.read(["issue", str(issue_number)], run_gh_command)]
        related_threads += [
            pull_request for pull_request in pull_request_details
            if re.search(rf"(?m)^Closes #{issue_number}\s*$", pull_request["body"])
        ]
        progress_comment_times = [
            datetime.fromisoformat(comment["at"].replace("Z", "+00:00"))
            for thread in related_threads for comment in thread["comments"] if "marker" in comment
        ]
        if not progress_comment_times:
            stale_claim_descriptions.append(f"#{issue_number} (no progress comment)")
        elif current_time - max(progress_comment_times) > STALE_CLAIM_AGE:
            idle_hours = int((current_time - max(progress_comment_times)).total_seconds() // 3600)
            stale_claim_descriptions.append(f"#{issue_number} ({idle_hours}h)")
    return stale_claim_descriptions


def build_snapshot_lines(run_gh_command, current_time):
    """Return at most 10 lines. Outsider items carry no title and are left out."""
    open_issues = [issue for issue in gh_read.read(["board"], run_gh_command) if "title" in issue]
    open_pull_requests = gh_read.read(["list"], run_gh_command)["prs"]
    snapshot_lines = []
    for board_status in ("In progress", "In review", "Ready"):
        snapshot_lines.append(format_snapshot_line(board_status, [
            f"#{issue['number']} {issue['title']}" for issue in open_issues if issue["status"] == board_status]))
    snapshot_lines.append(format_snapshot_line("No board status", [
        f"#{issue['number']} {issue['title']}" for issue in open_issues if not issue["status"]]))
    snapshot_lines.append(format_snapshot_line("Open PRs", [
        f"#{pull_request['number']} {pull_request['title']}"
        for pull_request in open_pull_requests if "title" in pull_request]))
    snapshot_lines.append(format_snapshot_line("Stale claims", find_stale_claimed_issues(
        open_issues, open_pull_requests, run_gh_command, current_time)))
    return snapshot_lines


def load_token_and_build_snapshot(run_gh_command=gh_read.run_gh, read_bot_token=gh_post.read_token,
                                  current_time=None):
    os.environ["GH_TOKEN"] = read_bot_token()
    gh_read.check(run_gh_command(["api", "user", "-q", ".login"]).strip() == gh_read.BOT)
    return [f"Account: {gh_read.BOT}",
            *build_snapshot_lines(run_gh_command, current_time or datetime.now(timezone.utc))]


def run_self_test():
    test_time = datetime(2026, 1, 3, tzinfo=timezone.utc)
    progress_marker = "<!-- sdlc v1 agent:pm kind:note ref:#2 -->\n"

    def make_issue(issue_number, board_status, label_names=(), author_login=gh_read.OWNER, issue_title="Title"):
        return {"number": issue_number, "author": {"login": author_login}, "title": issue_title, "body": "",
                "state": "OPEN", "labels": [{"name": label_name} for label_name in label_names],
                "comments": [], "reviews": [],
                "projectItems": [{"status": {"name": board_status}}] if board_status else []}

    def make_fake_gh_command(issues, issue_comments=(), pull_requests=(), account_login=gh_read.BOT):
        def run_fake_gh_command(gh_arguments):
            if gh_arguments[0] == "api":
                return account_login + "\n"
            if gh_arguments[1] == "list":
                return json.dumps(issues if gh_arguments[0] == "issue" else list(pull_requests))
            if gh_arguments[0] == "pr":
                return json.dumps(next(pull_request for pull_request in pull_requests
                                       if pull_request["number"] == int(gh_arguments[2])))
            return json.dumps(dict(issues[0], comments=list(issue_comments)))
        return run_fake_gh_command

    def make_progress_comment(created_at):
        return {"author": {"login": gh_read.BOT}, "body": progress_marker + "x", "createdAt": created_at}

    def build_test_snapshot(run_fake_gh_command):
        return load_token_and_build_snapshot(run_fake_gh_command, lambda: "test-token", test_time)

    claimed_issues = [make_issue(2, "In progress", ["agent:claimed"])]
    saved_token = os.environ.get("GH_TOKEN")
    try:
        snapshot_lines = build_test_snapshot(
            make_fake_gh_command(claimed_issues, [make_progress_comment("2026-01-01T00:00:00Z")]))
        assert snapshot_lines[1] == "In progress: #2 Title", snapshot_lines
        assert snapshot_lines[-1] == "Stale claims: #2 (48h)", snapshot_lines
        recent_comment = make_progress_comment("2026-01-02T12:00:00Z")
        assert build_test_snapshot(make_fake_gh_command(claimed_issues, [recent_comment]))[-1] == "Stale claims: none"
        assert (build_test_snapshot(make_fake_gh_command(claimed_issues))[-1]
                == "Stale claims: #2 (no progress comment)")
        linked_pull_request = dict(make_issue(3, None), body="Closes #2", comments=[recent_comment])
        assert (build_test_snapshot(make_fake_gh_command(claimed_issues, pull_requests=[linked_pull_request]))[-1]
                == "Stale claims: none"), "PR comment counts"
        many_issues = [make_issue(issue_number, "Ready", issue_title="x" * 100) for issue_number in range(1, 60)]
        many_issues.append(make_issue(99, "Ready", author_login="someone"))
        snapshot_lines = build_test_snapshot(make_fake_gh_command(many_issues))
        assert len(snapshot_lines) <= 10, snapshot_lines
        assert all(len(snapshot_line) < MAX_LINE_WIDTH + 40 for snapshot_line in snapshot_lines), snapshot_lines
        assert "more" in snapshot_lines[3] and "#99" not in "".join(snapshot_lines), snapshot_lines
        try:
            build_test_snapshot(make_fake_gh_command(claimed_issues, account_login="pwongchaiya"))
        except ValueError:
            pass
        else:
            raise AssertionError("a wrong account must stop the script")
    finally:
        os.environ.pop("GH_TOKEN", None)
        if saved_token is not None:
            os.environ["GH_TOKEN"] = saved_token
    print("session_start selftest: ok")


def main():
    if sys.argv[1:] == ["--selftest"]:
        run_self_test()
        return 0
    try:
        snapshot_lines = load_token_and_build_snapshot()
    except Exception as error:  # fail closed: type only, no content
        print(f"session_start: failed ({type(error).__name__}), no snapshot", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(errors="replace")
    print("\n".join(snapshot_lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
