"""Approve a PR when the latest review verdict is PASS on the head commit. Fail closed.

Use: python3 approve.py | --devops | --selftest
Env: PR_NUMBER, GITHUB_REPOSITORY, GH_TOKEN (read only), APPROVE_TOKEN (the App that approves).
Without an option, the reviewer App approves on the verdict alone.
With --devops, the devops App approves only when the PR is ready to merge and not escalated (#99).
It reads the PR, its reviews, files, check runs, threads and ticket. No comment text reaches it.
GitHub code owner review protects the guarded files. The Escalated line lists security findings only.
An error stops the script with no approval.
A verdict counts only from the agent account. The format is the one that gh_post.py writes.
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys

from pr_checks import check_touches  # the CI "Touches" check, in the same folder

VERDICT_AUTHOR = "pwongchaiya-agent"
VERDICT_MARKER = re.compile(r"<!-- sdlc v1 agent:devops kind:verdict ref:#([0-9]+) head:([0-9a-f]{40}) -->")
HEADER_LINES = ("", "**[reviewer via devops]**", "```")
TICKET_BRANCH = re.compile(r"agent/([0-9]+)-.+")
TOUCHES_SECTION = re.compile(r"^### Facts: Touches[ \t]*$(.*?)(?=^#{1,6}[ \t]|\Z)", re.MULTILINE | re.DOTALL)
THREADS_QUERY = """query($owner:String!,$name:String!,$number:Int!,$endCursor:String){
  repository(owner:$owner,name:$name){pullRequest(number:$number){
    reviewThreads(first:100,after:$endCursor){nodes{isResolved} pageInfo{hasNextPage endCursor}}}}}"""


def is_verdict_review(review):
    login = (review.get("user") or {}).get("login")
    first_line = (review.get("body") or "").split("\n", 1)[0]
    return login == VERDICT_AUTHOR and "kind:verdict" in first_line


def find_refusal(reviews, head_sha, pr_number):
    """Return why the PR gets no approval, or None to approve. Reviews are oldest first."""
    verdict_reviews = [review for review in reviews if is_verdict_review(review)]
    if not verdict_reviews:
        return "no verdict review by " + VERDICT_AUTHOR
    latest_review = verdict_reviews[-1]
    body_lines = [line.strip() for line in latest_review["body"].splitlines()]
    marker = VERDICT_MARKER.fullmatch(body_lines[0])
    if not marker or marker.group(1) != str(pr_number):
        return "the latest verdict has a bad marker"
    # commit_id is the head when the review was posted. The marker names the commit that was read.
    if latest_review.get("commit_id") != head_sha or marker.group(2) != head_sha:
        return "the latest verdict is not on the head commit"
    # Only the combined verdict at the top counts. The scope reports below have their own lines.
    combined_verdict = next((line for line in body_lines[1:] if line not in HEADER_LINES), None)
    if combined_verdict != "Verdict: PASS":
        return "the latest verdict is not PASS"
    return None


def read_combined_block(review_body):
    """Return the lines of the top block. The scope reports below it do not count."""
    body_lines = [line.strip() for line in review_body.splitlines()][1:]
    while body_lines and body_lines[0] in HEADER_LINES:
        body_lines.pop(0)
    block_lines = []
    for line in body_lines:
        if line in ("", "```", "---") or line.startswith("Scope:"):
            break
        block_lines.append(line)
    return block_lines


def find_escalation_refusal(reviews):
    for review in filter(is_verdict_review, reviews):
        escalated_lines = [line for line in read_combined_block(review["body"]) if line.startswith("Escalated:")]
        if escalated_lines != ["Escalated: None"]:
            return "a verdict review does not say 'Escalated: None'"
    return None


def read_touches_list(ticket_body):
    """Return the ticket list as the PR section that the CI check reads, or None if it is empty."""
    visible_body = re.sub(r"<!--.*?-->", "", (ticket_body or "").replace("\r\n", "\n"), flags=re.DOTALL)
    section = TOUCHES_SECTION.search(visible_body)
    section_lines = [line.strip() for line in section.group(1).splitlines()] if section else []
    # The ticket form asks for one path per line, so a bullet is optional here.
    entries = [line[2:] if line.startswith(("- ", "* ")) else line for line in section_lines]
    listed_entries = ["- " + entry.strip() for entry in entries if entry.strip().strip("`")]
    return "\n".join(["## Touches", *listed_entries]) if listed_entries else None


def find_touches_refusal(call_api, pull_request):
    repository = pull_request["base"]["repo"]["full_name"]
    ticket_branch = TICKET_BRANCH.fullmatch(pull_request["head"]["ref"])
    if not ticket_branch:
        return "the head branch names no ticket"
    ticket = call_api([f"repos/{repository}/issues/{ticket_branch.group(1)}"], "GH_TOKEN")
    trusted_logins = (VERDICT_AUTHOR, repository.split("/")[0].lower())
    if "pull_request" in ticket or ((ticket.get("user") or {}).get("login") or "").lower() not in trusted_logins:
        return "the linked ticket is not an issue by the agent account or the owner"
    touches_list = read_touches_list(ticket["body"])
    if not touches_list:
        return "the linked ticket has no Touches list"
    file_pages = call_api(["--paginate", "--slurp", f"repos/{repository}/pulls/{pull_request['number']}/files"], "GH_TOKEN")
    changed_files = [changed_file for page in file_pages for changed_file in page]
    if len(changed_files) != pull_request["changed_files"]:
        return "not every changed file was read"
    # A rename has two paths, and both must be listed.
    changed_paths = [changed_file[key] for changed_file in changed_files
                     for key in ("filename", "previous_filename") if key in changed_file]
    # ascii keeps a file name from writing its own line into the workflow log.
    touches_error = check_touches(touches_list, changed_paths)
    return "the Touches check failed: " + ascii(touches_error) if touches_error else None


def find_branch_refusal(call_api, pull_request):
    repository = pull_request["base"]["repo"]["full_name"]
    if pull_request["base"]["ref"] != "main":
        return "the base branch is not main"
    comparison = call_api([f"repos/{repository}/compare/main...{pull_request['head']['sha']}"], "GH_TOKEN")
    return None if comparison["behind_by"] == 0 else "the branch is behind main"


def find_ci_refusal(call_api, pull_request):
    repository = pull_request["base"]["repo"]["full_name"]
    checks_path = f"repos/{repository}/commits/{pull_request['head']['sha']}/check-runs"
    check_pages = call_api(["--paginate", "--slurp", checks_path], "GH_TOKEN")
    check_runs = [check_run for page in check_pages for check_run in page["check_runs"]]
    if not check_runs:
        return "the head commit has no check run"
    if len(check_runs) != check_pages[0]["total_count"]:
        return "not every check run was read"
    if any(check_run["status"] != "completed" or check_run["conclusion"] != "success" for check_run in check_runs):
        return "a check run did not pass"
    return None


def find_thread_refusal(call_api, pull_request):
    owner, name = pull_request["base"]["repo"]["full_name"].split("/")
    thread_pages = call_api(["graphql", "--paginate", "--slurp", "-f", "query=" + THREADS_QUERY, "-f", "owner=" + owner,
                             "-f", "name=" + name, "-F", f"number={pull_request['number']}"], "GH_TOKEN")
    connections = [page["data"]["repository"]["pullRequest"]["reviewThreads"] for page in thread_pages]
    if not connections or connections[-1]["pageInfo"]["hasNextPage"]:
        return "not every review thread was read"
    if any(thread["isResolved"] is not True for connection in connections for thread in connection["nodes"]):
        return "a review thread is not resolved"
    return None


def find_devops_refusal(call_api, pull_request, reviews):
    """Ticket #99 conditions 6, 5, 3, 2 and 4, in that order. Condition 1 is find_refusal."""
    return (find_escalation_refusal(reviews)
            or find_touches_refusal(call_api, pull_request)
            or find_branch_refusal(call_api, pull_request)
            or find_ci_refusal(call_api, pull_request)
            or find_thread_refusal(call_api, pull_request))


def call_github(arguments, token_name, request_body=None):
    finished_process = subprocess.run(
        ["gh", "api", *arguments], env=dict(os.environ, GH_TOKEN=os.environ[token_name]),
        input=request_body, check=True, stdout=subprocess.PIPE, encoding="utf-8", timeout=60)
    return json.loads(finished_process.stdout)


def approve_pull_request(pr_number, is_devops, call_api=call_github):
    pull_path = f"repos/{os.environ['GITHUB_REPOSITORY']}/pulls/{pr_number}"
    pull_request = call_api([pull_path], "GH_TOKEN")
    head_sha = pull_request["head"]["sha"]
    review_pages = call_api(["--paginate", "--slurp", pull_path + "/reviews"], "GH_TOKEN")
    reviews = [review for page in review_pages for review in page]
    refusal = "the PR is not open" if pull_request["state"] != "open" else find_refusal(reviews, head_sha, pr_number)
    if is_devops and not refusal:
        refusal = find_devops_refusal(call_api, pull_request, reviews)
        # The files and the ticket are read after the head. A push in between voids them.
        if not refusal and call_api([pull_path], "GH_TOKEN")["head"]["sha"] != head_sha:
            refusal = "the head commit changed during the checks"
    app_name = "devops" if is_devops else "reviewer"
    if refusal:
        print(f"No {app_name} approval: {refusal}")
        return
    body = f"The review verdict is PASS on {head_sha}."
    if is_devops:
        body += " CI, branch, threads, Touches and escalation checks passed."
    approval = {"commit_id": head_sha, "event": "APPROVE", "body": body}
    call_api([pull_path + "/reviews", "--input", "-"], "APPROVE_TOKEN", json.dumps(approval))
    print(f"The {app_name} App approved {head_sha}")


def selftest_devops(make_review):
    """Run the real devops path against a fake GitHub. One change per case."""
    head_sha, repository = "a" * 40, "Pwongchaiya/site"

    def make_verdict(escalated_line="Escalated: None", verdict="PASS"):
        review = make_review(verdict)
        lines = review["body"].split("\r\n")
        lines.insert(lines.index(f"Verdict: {verdict}") + 1, escalated_line)
        return {**review, "body": "\r\n".join(lines)}

    def is_devops_approved(**changes):
        github = {
            "head_ref": "agent/9-x", "base_ref": "main", "later_head": head_sha, "reviews": [make_verdict()],
            "ticket_login": VERDICT_AUTHOR, "ticket": "### Facts: Touches\r\n\r\n- `a.py`\r\n- docs/\r\n\r\n### Facts: Size\r\n- b.py",
            "files": [[{"filename": "a.py"}], [{"filename": "docs/x.md", "previous_filename": "docs/y.md"}]],
            "file_count": 2, "behind_by": 0, "check_count": 2,
            "checks": [("completed", "success"), ("completed", "success")], "threads": [[True], [True]],
            "has_more_threads": False, **changes}
        approvals, pull_reads = [], []

        def call_fake_api(arguments, token_name, request_body=None):
            path = arguments[-1]
            if request_body:
                assert token_name == "APPROVE_TOKEN"
                approvals.append(json.loads(request_body))
                return {}
            assert token_name == "GH_TOKEN"
            if arguments[0] == "graphql":
                return [{"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "nodes": [{"isResolved": is_resolved} for is_resolved in page],
                    "pageInfo": {"hasNextPage": github["has_more_threads"]}}}}}} for page in github["threads"]]
            if path.endswith("/reviews"):
                return [github["reviews"]]
            if path.endswith("/files"):
                return github["files"]
            if path.endswith("/check-runs"):
                return [{"total_count": github["check_count"],
                         "check_runs": [{"status": status, "conclusion": conclusion}]}
                        for status, conclusion in github["checks"]]
            if "/compare/main..." in path:
                return {"behind_by": github["behind_by"]}
            if path.endswith("/issues/9"):
                return {"user": {"login": github["ticket_login"]}, "body": github["ticket"]}
            assert path.endswith("/pulls/7"), path
            pull_reads.append(path)
            return {"number": 7, "state": "open", "changed_files": github["file_count"],
                    "head": {"sha": head_sha if len(pull_reads) == 1 else github["later_head"], "ref": github["head_ref"]},
                    "base": {"ref": github["base_ref"], "repo": {"full_name": repository}}}

        os.environ["GITHUB_REPOSITORY"] = repository
        with contextlib.redirect_stdout(io.StringIO()):
            approve_pull_request(7, True, call_fake_api)
        return [approval["commit_id"] for approval in approvals] == [head_sha]

    assert is_devops_approved()
    assert is_devops_approved(ticket_login="Pwongchaiya")
    for touches_lines in ("- a.py\n- docs", "a.py\n`docs`", "* ./a.py\n\n- `./docs/`", "```\na.py\ndocs\n```"):
        assert is_devops_approved(ticket="### Facts: Touches\n\n" + touches_lines), touches_lines
    refused_changes = {
        "1 verdict": [{"reviews": []}, {"reviews": [make_verdict(verdict="FAILED")]}],
        "2 CI": [{"checks": [], "check_count": 0}, {"check_count": 3},
                 {"checks": [("completed", "success"), ("completed", "failure")]},
                 {"checks": [("completed", "success"), ("completed", "skipped")]},
                 {"checks": [("completed", "success"), ("in_progress", None)]}],
        "3 branch": [{"behind_by": 1}, {"base_ref": "other"}],
        "4 threads": [{"threads": [[True], [False]]}, {"threads": []}, {"has_more_threads": True}],
        "5 Touches": [{"files": [[{"filename": "b.py"}]], "file_count": 1},
                      {"files": [[{"filename": "a.py", "previous_filename": "old.py"}]], "file_count": 1},
                      {"files": [[{"filename": "docs-old/x"}]], "file_count": 1},
                      {"files": [[{"filename": "docs-old/x"}]], "file_count": 1,
                       "ticket": "### Facts: Touches\ndocs"},
                      {"ticket": "### Facts: Touches\n\n_No response_"},
                      {"ticket": "### Facts: Touches\n\n### Facts: Size\na.py"},
                      {"file_count": 3}, {"head_ref": "owner/x"}, {"ticket_login": "someone"},
                      {"ticket": "no list"}, {"ticket": None},
                      {"ticket": "### Facts: Touches\n<!--\n- a.py\n- docs/\n-->"}],
        "6 escalation": [{"reviews": [make_review()]},
                         {"reviews": [make_verdict("Escalated: security P1 in a.py")]},
                         {"reviews": [make_verdict("Escalated: security P1", "FAILED"), make_verdict()]},
                         {"reviews": [{**make_review(), "body": make_review()["body"] + "\r\nEscalated: None"}]}],
        "head moved": [{"later_head": "b" * 40}],
    }
    for condition, cases in refused_changes.items():
        for changes in cases:
            assert not is_devops_approved(**changes), f"condition {condition} must refuse: {changes}"


def selftest():
    head_sha, old_sha = "a" * 40, "b" * 40

    def make_review(verdict="PASS", login=VERDICT_AUTHOR, commit_id=head_sha, marker_head=head_sha, number=7):
        body = (f"<!-- sdlc v1 agent:devops kind:verdict ref:#{number} head:{marker_head} -->\r\n"
                f"**[reviewer via devops]**\r\n\r\n```\r\nVerdict: {verdict}\r\n```\r\nVerdict: PASS\r\n")
        return {"user": {"login": login}, "body": body, "commit_id": commit_id}

    def is_approved(*reviews):
        return find_refusal(list(reviews), head_sha, 7) is None

    thread_reply = {"user": {"login": VERDICT_AUTHOR}, "body": "", "commit_id": head_sha}
    assert is_approved(make_review())
    assert not is_approved(make_review(marker_head=head_sha[:7]))
    assert is_approved(make_review("FAILED"), make_review())
    assert is_approved(make_review(), thread_reply, make_review("FAILED", login="someone"))
    assert not is_approved()
    assert not is_approved(thread_reply)
    assert not is_approved(make_review(login="pwongchaiya"))
    assert not is_approved(make_review(login="someone"))
    assert not is_approved({**make_review(), "user": None})
    assert not is_approved(make_review(), make_review("FAILED"))
    assert not is_approved(make_review("PASS or FAILED"))
    assert not is_approved(make_review(commit_id=old_sha))
    assert not is_approved(make_review(marker_head=old_sha))
    assert not is_approved(make_review(), make_review(commit_id=old_sha, marker_head=old_sha))
    assert not is_approved(make_review(number=8))
    assert not is_approved(make_review(marker_head="none"))
    selftest_devops(make_review)
    print("approve selftest: ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    elif sys.argv[1:] in ([], ["--devops"]):
        approve_pull_request(int(os.environ["PR_NUMBER"]), sys.argv[1:] == ["--devops"])
    else:
        sys.exit("usage: approve.py | --devops | --selftest")
