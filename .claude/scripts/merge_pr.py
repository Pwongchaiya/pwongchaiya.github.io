"""Squash merge a clean PR as the machine account. For the devops agent. Fail closed (#62).

usage: merge_pr.py N | --selftest
.claude/hooks/merge_guard.py blocks every other caller. It does so only once .claude/settings.json registers it.
The conditions are those of ticket #62. Anything that cannot be read stops the script with no merge.
The review, check, thread and branch rules come from .github/scripts/approve.py.
The merge call names the checked head, so GitHub refuses it if a push came in between.
The PR title becomes the commit title, so a CI skip marker or an agent credit line in it refuses the merge.
Self-check: python .claude/scripts/merge_pr.py --selftest
"""
import base64
import contextlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", ".github", "scripts")]
import approve  # noqa: E402
from agent_git import CREDIT  # noqa: E402
from gh_post import load_bot_environment  # noqa: E402

REPOSITORY = "Pwongchaiya/pwongchaiya.github.io"
OWNER_LOGIN = "Pwongchaiya"
REVIEWER_APP = "pwongchaiya-agent-reviewer[bot]"
DEVOPS_APP = "pwong-devops-approver[bot]"
DECISIVE_STATES = ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")  # a comment review changes no decision
# "/dir/", "/file" and "*" inside one name. Any other CODEOWNERS form refuses the merge.
OWNED_PATTERN = re.compile(r"/(?:[\w.*-]+/)*[\w.*-]+/?")
# GitHub skips the workflows of a commit with one of these, so main would not be checked or deployed.
CI_SKIP_MARKER = re.compile(r"\[(?:skip ci|ci skip|no ci|skip actions|actions skip)\]|skip-checks:", re.IGNORECASE)
STATE_QUERY = """query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){pullRequest(number:$number){mergeStateStatus headRefOid baseRefName}}}"""


def compile_owned_patterns(codeowners_text):
    """Return one regex per CODEOWNERS line. The owner names do not matter: a listed path is guarded."""
    owned_patterns = []
    for line in codeowners_text.splitlines():
        words = line.split("#")[0].split()
        if not words:
            continue
        pattern = words[0]
        if not OWNED_PATTERN.fullmatch(pattern) or "**" in pattern:
            raise ValueError("CODEOWNERS has a pattern that this script cannot read")
        path_expression = re.escape(pattern.strip("/")).replace(r"\*", "[^/]*")
        path_expression += "/.*" if pattern.endswith("/") else "(?:/.*)?"
        # Windows ignores the case of a path, so a case change must not leave the guarded list.
        owned_patterns.append(re.compile(path_expression, re.DOTALL | re.IGNORECASE))
    if not owned_patterns:
        raise ValueError("CODEOWNERS names no path")
    return owned_patterns


def has_guarded_change(call_api, pull_request):
    owned_file = call_api([f"repos/{REPOSITORY}/contents/.github/CODEOWNERS?ref=main"], "GH_TOKEN")
    owned_patterns = compile_owned_patterns(base64.b64decode(owned_file["content"]).decode("utf-8"))
    file_pages = call_api(["--paginate", "--slurp", f"repos/{REPOSITORY}/pulls/{pull_request['number']}/files"], "GH_TOKEN")
    changed_files = [changed_file for page in file_pages for changed_file in page]
    if len(changed_files) != pull_request["changed_files"]:
        raise ValueError("not every changed file was read")
    changed_paths = [changed_file[key] for changed_file in changed_files
                     for key in ("filename", "previous_filename") if key in changed_file]
    return any(pattern.fullmatch(path) for pattern in owned_patterns for path in changed_paths)


def find_approval_refusal(reviews, head_sha, is_owner_required):
    """Return why the reviews do not allow a merge, or None. Reviews are oldest first."""
    latest_decisions = {}
    for review in reviews:
        login = ((review.get("user") or {}).get("login") or "").lower()
        if review["state"] not in DECISIVE_STATES:
            continue
        if review["state"] == "DISMISSED" and review["commit_id"] == head_sha:
            return "a review of the head is dismissed"
        latest_decisions[login] = (review["state"], review["commit_id"])
    if any(state == "CHANGES_REQUESTED" for state, _ in latest_decisions.values()):
        return "a review requests changes"
    for login in (REVIEWER_APP, OWNER_LOGIN if is_owner_required else DEVOPS_APP):
        if latest_decisions.get(login.lower()) != ("APPROVED", head_sha):
            return f"no approval of the head by {login}"
    return None


def find_merge_refusal(call_api, pull_request, pr_number):
    """Return why the PR is not merged, or None to merge."""
    if pull_request["state"] != "open":
        return "the PR is not open"
    if pull_request["draft"] is not False:
        return "the PR is a draft"
    if pull_request["base"]["repo"]["full_name"] != REPOSITORY:
        return "the PR is not for this repository"
    if CI_SKIP_MARKER.search(pull_request["title"]):
        return "the PR title holds a CI skip marker"
    if CREDIT.search(pull_request["title"]):
        return "the PR title holds an agent credit line"
    head_sha = pull_request["head"]["sha"]
    refusal = (approve.find_branch_refusal(call_api, pull_request)
               or approve.find_ci_refusal(call_api, pull_request)
               or approve.find_thread_refusal(call_api, pull_request))
    if refusal:
        return refusal
    is_guarded = has_guarded_change(call_api, pull_request)
    # The last REST read, so a late FAILED verdict or dismissal counts.
    review_pages = call_api(["--paginate", "--slurp", f"repos/{REPOSITORY}/pulls/{pr_number}/reviews"], "GH_TOKEN")
    reviews = [review for page in review_pages for review in page]
    # An escalated or guarded PR needs the owner in place of the devops App, which never approves an escalated one.
    is_owner_required = is_guarded or approve.find_escalation_refusal(reviews) is not None
    refusal = (approve.find_refusal(reviews, head_sha, pr_number)
               or find_approval_refusal(reviews, head_sha, is_owner_required))
    if refusal:
        return refusal
    # Read last, so it is the newest view of the PR.
    latest_pull_request = call_api(
        ["graphql", "-f", "query=" + STATE_QUERY, "-f", "owner=" + REPOSITORY.split("/")[0],
         "-f", "name=" + REPOSITORY.split("/")[1], "-F", f"number={pr_number}"],
        "GH_TOKEN")["data"]["repository"]["pullRequest"]
    if latest_pull_request["headRefOid"] != head_sha or latest_pull_request["baseRefName"] != "main":
        return "the PR changed during the checks"
    if latest_pull_request["mergeStateStatus"] != "CLEAN":
        return "mergeStateStatus is not CLEAN"
    return None


def merge_pull_request(pr_number, call_api=approve.call_github):
    """Merge and return True, or print why not and return False."""
    pull_path = f"repos/{REPOSITORY}/pulls/{pr_number}"
    pull_request = call_api([pull_path], "GH_TOKEN")
    refusal = find_merge_refusal(call_api, pull_request, pr_number)
    if refusal:
        print(f"No merge of #{pr_number}: {refusal}")
        return False
    head_sha = pull_request["head"]["sha"]
    merge_request = {"sha": head_sha, "merge_method": "squash",
                     "commit_title": pull_request["title"], "commit_message": ""}
    print(f"Commit title for #{pr_number}: {ascii(pull_request['title'])}")  # ascii: any console can print it
    merge_result = call_api(["-X", "PUT", pull_path + "/merge", "--input", "-"], "GH_TOKEN", json.dumps(merge_request))
    if merge_result.get("merged") is not True:
        print(f"No merge of #{pr_number}: GitHub did not confirm it. Check the PR.")
        return False
    print(f"Merged #{pr_number} at {head_sha}")
    return True


def selftest():
    """Run the real merge path against a fake GitHub. One change per case."""
    head_sha, old_sha = "a" * 40, "b" * 40

    def make_verdict(escalated="None", verdict="PASS", commit_id=head_sha):
        body = (f"<!-- sdlc v1 agent:devops kind:verdict ref:#7 head:{commit_id} -->\r\n**[reviewer via devops]**\r\n"
                f"\r\n```\r\nVerdict: {verdict}\r\nEscalated: {escalated}\r\n```\r\n")
        return {"user": {"login": approve.VERDICT_AUTHOR}, "state": "COMMENTED", "body": body, "commit_id": commit_id}

    def make_review(login, state="APPROVED", commit_id=head_sha):
        return {"user": {"login": login}, "state": state, "body": "", "commit_id": commit_id}

    verdict, reviewer, devops, owner = (make_verdict(), make_review(REVIEWER_APP), make_review(DEVOPS_APP),
                                        make_review(OWNER_LOGIN))
    codeowners = "# guard\n/.claude/ @o\n/package.json @o\n/tsconfig*.json @o\n"

    def is_merged(**changes):
        github = {"state": "open", "draft": False, "base_ref": "main", "repository": REPOSITORY, "behind_by": 0,
                  "checks": [("completed", "success"), ("completed", "success")], "check_count": 2,
                  "threads": [[True], [True]], "has_more_threads": False,
                  "review_pages": [[verdict, reviewer], [devops]],
                  "files": [[{"filename": "src/a.ts"}], [{"filename": "docs/package.json"}]], "file_count": 2,
                  "codeowners": codeowners, "merge_state": "CLEAN", "later_head": head_sha, "later_base": "main",
                  "merged": True, "failing_path": None, "title": "A title", **changes}
        merge_requests, read_paths = [], []

        def call_fake_api(arguments, token_name, request_body=None):
            path = arguments[-1]
            read_paths.append(path)
            if request_body:
                assert arguments == ["-X", "PUT", f"repos/{REPOSITORY}/pulls/7/merge", "--input", "-"], arguments
                merge_requests.append(json.loads(request_body))
                return {"merged": github["merged"]}
            if arguments[0] == "graphql":
                query = next(value for value in arguments if value.startswith("query=")).removeprefix("query=")
                if query == STATE_QUERY:
                    # A verdict posted during the other reads is seen only if the reviews come last.
                    assert read_paths[-2].endswith("/reviews"), f"reviews are not the last read: {read_paths}"
                    return {"data": {"repository": {"pullRequest": {
                        "mergeStateStatus": github["merge_state"], "headRefOid": github["later_head"],
                        "baseRefName": github["later_base"]}}}}
                assert query == approve.THREADS_QUERY and "--paginate" in arguments
                return [{"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "nodes": [{"isResolved": is_resolved} for is_resolved in page],
                    "pageInfo": {"hasNextPage": github["has_more_threads"]}}}}}} for page in github["threads"]]
            if github["failing_path"] and github["failing_path"] in path:
                raise OSError("cannot read")
            if path.endswith(("/reviews", "/files", "/check-runs")):
                assert arguments[:2] == ["--paginate", "--slurp"], f"not paginated: {path}"
            if path.endswith("/reviews"):
                return github["review_pages"]
            if path.endswith("/files"):
                return github["files"]
            if path.endswith("/check-runs"):
                return [{"total_count": github["check_count"],
                         "check_runs": [{"status": status, "conclusion": conclusion}]}
                        for status, conclusion in github["checks"]]
            if "/compare/main..." in path:
                return {"behind_by": github["behind_by"]}
            if path.endswith("/contents/.github/CODEOWNERS?ref=main"):
                return {"content": base64.encodebytes(github["codeowners"].encode()).decode()}
            assert path == f"repos/{REPOSITORY}/pulls/7", path
            return {"number": 7, "title": github["title"], "state": github["state"], "draft": github["draft"],
                    "changed_files": github["file_count"], "head": {"sha": head_sha},
                    "base": {"ref": github["base_ref"], "repo": {"full_name": github["repository"]}}}

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                is_done = merge_pull_request(7, call_fake_api)
            except (OSError, ValueError, KeyError) as error:  # main() refuses on these
                assert not merge_requests, f"an error after the merge call: {error}"
                return False
        if merge_requests and github["merged"]:
            assert merge_requests == [{"sha": head_sha, "merge_method": "squash",
                                       "commit_title": github["title"], "commit_message": ""}], merge_requests
            assert f"Commit title for #7: {ascii(github['title'])}" in output.getvalue()
        assert is_done or not merge_requests or not github["merged"], output.getvalue()
        return is_done

    def with_reviews(*reviews):
        return {"review_pages": [list(reviews)]}

    def with_path(changed_file):
        return {"files": [[changed_file]], "file_count": 1}

    escalated = make_verdict("security P1 in a.py")
    guarded = with_path({"filename": ".claude/hooks/x.py"})
    assert is_merged()
    assert is_merged(**with_reviews(verdict, reviewer, devops, make_review("x", "COMMENTED")))
    assert is_merged(**with_reviews(verdict, make_review("x", "CHANGES_REQUESTED"), make_review("x"), reviewer, devops))
    assert is_merged(**with_reviews(make_review(DEVOPS_APP, "DISMISSED", old_sha), verdict, reviewer, devops))
    assert is_merged(**with_reviews(escalated, make_verdict(), reviewer, owner))
    assert is_merged(**guarded, **with_reviews(verdict, reviewer, owner))
    assert is_merged(**guarded, **with_reviews(verdict, make_review(REVIEWER_APP.upper()),
                                               make_review(OWNER_LOGIN.lower())))
    assert is_merged(title="Skip the CI cache \u2192 faster")
    refused_changes = {
        "title": [{"title": f"A title {marker}"} for marker in
                  ("[skip ci]", "[CI Skip]", "[no ci]", "[skip actions]", "[actions skip]", "skip-checks: true",
                   "Co-Authored-By: a", "Generated with X", "\U0001F916")],
        "1 state": [{"state": "closed"}, {"draft": True}, {"draft": None}, {"base_ref": "other"}, {"behind_by": 1},
                    {"repository": "someone/else"}],
        "2 CI": [{"checks": [], "check_count": 0}, {"check_count": 3},
                 {"checks": [("completed", "success"), ("completed", "failure")]},
                 {"checks": [("completed", "success"), ("in_progress", None)]}],
        "3 threads": [{"threads": [[True], [False]]}, {"threads": []}, {"has_more_threads": True}],
        "4 verdict": [with_reviews(reviewer, devops),
                      with_reviews(make_verdict(verdict="FAILED"), reviewer, devops),
                      with_reviews(verdict, make_verdict(verdict="FAILED"), reviewer, devops),
                      with_reviews(make_verdict(commit_id=old_sha), reviewer, devops)],
        "5 approvals": [with_reviews(verdict, devops), with_reviews(verdict, reviewer),
                        with_reviews(verdict, reviewer, make_review(DEVOPS_APP, commit_id=old_sha)),
                        with_reviews(verdict, make_review(REVIEWER_APP, commit_id=old_sha), devops),
                        with_reviews(verdict, reviewer, owner),
                        guarded,
                        {**guarded, **with_reviews(verdict, owner, devops)},
                        {**guarded, **with_reviews(verdict, reviewer, make_review(OWNER_LOGIN, commit_id=old_sha))},
                        {**guarded, **with_reviews(verdict, reviewer, owner,
                                                   make_review(OWNER_LOGIN, "DISMISSED"))},
                        with_path({"filename": "package.json"}), with_path({"filename": "tsconfig.app.json"}),
                        with_path({"filename": "src/a.ts", "previous_filename": ".claude/a.py"}),
                        with_path({"filename": "Package.json"}), with_path({"filename": ".Claude/hooks/x.py"})],
        "6 escalation": [with_reviews(escalated, reviewer, devops), with_reviews(escalated, verdict, reviewer, devops)],
        "7 dismissed": [{**guarded, **with_reviews(verdict, reviewer, make_review(OWNER_LOGIN, "DISMISSED"), owner)},
                        with_reviews(verdict, reviewer, devops, make_review("x", "DISMISSED")),
                        with_reviews(verdict, reviewer, devops, make_review(DEVOPS_APP, "DISMISSED")),
                        with_reviews(verdict, make_review(REVIEWER_APP, "DISMISSED"), reviewer, devops)],
        "7 changes": [with_reviews(verdict, reviewer, devops, make_review("x", "CHANGES_REQUESTED", old_sha))],
        "7 merge state": [{"merge_state": state} for state in ("BLOCKED", "BEHIND", "UNSTABLE", "UNKNOWN", None)],
        "moved": [{"later_head": old_sha}, {"later_base": "other"}],
        "unreadable": [{"failing_path": path} for path in
                       ("/reviews", "/files", "/check-runs", "/compare/", "/CODEOWNERS", "/pulls/7")]
                      + [{"file_count": 3}, {"codeowners": ""}, {"codeowners": "*.py @o"},
                         {"codeowners": "/a/**/b @o"}],
        "merge answer": [{"merged": False}],
    }
    for condition, cases in refused_changes.items():
        for changes in cases:
            assert not is_merged(**changes), f"condition {condition} must refuse: {changes}"
    print("merge_pr selftest: ok")


def main():
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return
    if len(sys.argv) != 2 or not re.fullmatch(r"[1-9][0-9]*", sys.argv[1]):
        sys.exit("usage: merge_pr.py N | --selftest")
    try:
        os.environ["GH_TOKEN"] = load_bot_environment()["GH_TOKEN"]  # approve.call_github reads it from here
        is_merged = merge_pull_request(int(sys.argv[1]))
    except Exception as error:  # fail closed. After a failed merge call, the PR page shows the truth
        # The token is in the environment, never in the arguments that an error message can quote.
        print(f"merge_pr: stopped. {type(error).__name__}: {str(error)[:300]}. Check the PR.", file=sys.stderr)
        sys.exit(1)
    sys.exit(0 if is_merged else 1)


if __name__ == "__main__":
    main()
