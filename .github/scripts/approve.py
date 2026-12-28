"""Approve a PR when the latest review verdict is PASS on the head commit. Fail closed.

Use: python3 approve.py | --selftest
Env: PR_NUMBER, GITHUB_REPOSITORY, GH_TOKEN (read only), APPROVE_TOKEN (reviewer App).
It reads PR reviews only. No comment text reaches this script.
A verdict counts only from the agent account. The format is the one that gh_post.py writes.
"""
import json
import os
import re
import subprocess
import sys

VERDICT_AUTHOR = "pwongchaiya-agent"
VERDICT_MARKER = re.compile(r"<!-- sdlc v1 agent:devops kind:verdict ref:#([0-9]+) head:([0-9a-f]{7,40}) -->")
HEADER_LINES = ("", "**[reviewer via devops]**", "```")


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
    if latest_review.get("commit_id") != head_sha or not head_sha.startswith(marker.group(2)):
        return "the latest verdict is not on the head commit"
    # Only the combined verdict at the top counts. The scope reports below have their own lines.
    combined_verdict = next((line for line in body_lines[1:] if line not in HEADER_LINES), None)
    if combined_verdict != "Verdict: PASS":
        return "the latest verdict is not PASS"
    return None


def call_github(arguments, token_name, request_body=None):
    finished_process = subprocess.run(
        ["gh", "api", *arguments], env=dict(os.environ, GH_TOKEN=os.environ[token_name]),
        input=request_body, check=True, stdout=subprocess.PIPE, encoding="utf-8", timeout=60)
    return json.loads(finished_process.stdout)


def approve_pull_request(pr_number, repository):
    pull_path = f"repos/{repository}/pulls/{pr_number}"
    pull_request = call_github([pull_path], "GH_TOKEN")
    head_sha = pull_request["head"]["sha"]
    review_pages = call_github(["--paginate", "--slurp", pull_path + "/reviews"], "GH_TOKEN")
    reviews = [review for page in review_pages for review in page]
    refusal = "the PR is not open" if pull_request["state"] != "open" else find_refusal(reviews, head_sha, pr_number)
    if refusal:
        print("No approval: " + refusal)
        return
    approval = {"commit_id": head_sha, "event": "APPROVE",
                "body": f"The review verdict is PASS on {head_sha}."}
    call_github([pull_path + "/reviews", "--input", "-"], "APPROVE_TOKEN", json.dumps(approval))
    print("Approved " + head_sha)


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
    assert is_approved(make_review(marker_head=head_sha[:7]))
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
    print("approve selftest: ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        approve_pull_request(int(os.environ["PR_NUMBER"]), os.environ["GITHUB_REPOSITORY"])
