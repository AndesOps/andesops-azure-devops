"""Run the AndesOps engine in Azure Pipelines and publish the review.

The analysis stays offline. Only this script uses the network, and only to write the review
as a comment in the pull request through the Azure DevOps API.
"""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, os.environ["ANDESOPS_ENGINE"])

from andesops.cli import main as andesops  # noqa: E402
from andesops.output.markdown import render  # noqa: E402

MAX_COMMENT = 60_000  # Longer reviews are cut instead of rejected.
MAX_TRIES = 3
API = "api-version=7.1"


class InputError(Exception):
    """An invalid parameter."""


class RequestError(Exception):
    """Azure DevOps rejected a request; the argument is the HTTP status."""


def flag(name, value):
    if value.lower() not in ("true", "false"):
        raise InputError(f"{name} must be true or false.")
    return value.lower() == "true"


def arguments(env):
    """Build the command from the parameters; values never become separate options."""
    plan = env.get("ANDESOPS_PLAN", "")
    if not plan:
        raise InputError("plan is required.")
    args = ["scan", "--risk", f"--plan={plan}"]
    if policy := env.get("ANDESOPS_POLICY", ""):
        args.append(f"--policy={policy}")
    fail_on = env.get("ANDESOPS_FAIL_ON", "none")
    if fail_on not in ("none", "high", "medium"):
        raise InputError("failOn must be none, high or medium.")
    if fail_on != "none":
        args.append(f"--fail-on={fail_on}")
    if flag("includeAddresses", env.get("ANDESOPS_ADDRESSES", "false")):
        args.append("--include-addresses")
    if flag("opentofu", env.get("ANDESOPS_OPENTOFU", "false")):
        args.append("--opentofu")
    return args


def review(args, name):
    """Return the exit code, the report or None, and the review as Markdown."""
    out, error = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(error):
        code = andesops(args)
    title = f"AndesOps ({name})" if name else "AndesOps"
    if not out.getvalue():
        return code, None, f"## {title}: not reviewed\n\n{error.getvalue().strip()}\n"
    report = json.loads(out.getvalue())
    for limit in (50, 20, 5, 0):
        text = render(report, title=title, max_items=limit)
        if len(text) <= MAX_COMMENT:
            break
    return code, report, text


def harmless(text):
    """The agent runs commands that it finds anywhere in the log, even in a resource name."""
    return re.sub(r"##(?=(vso)?\[)", "# ", text, flags=re.IGNORECASE)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect, such as to the sign-in page, must not receive the token."""

    def redirect_request(self, *args):
        return None


def request(url, token, method="GET", body=None):
    call = urllib.request.Request(
        url, None if body is None else json.dumps(body).encode(), method=method, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/json",
            "Content-Type": "application/json", "User-Agent": "andesops-azure-devops"})
    try:
        with urllib.request.build_opener(NoRedirect).open(call, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # The body can repeat the request, so only the status is kept.
        with error:
            raise RequestError(error.code) from None


def pull_request(env):
    """The API address of the comments, or None outside a pull request of Azure Repos."""
    number = env.get("SYSTEM_PULLREQUEST_PULLREQUESTID", "")
    if env.get("BUILD_REPOSITORY_PROVIDER") != "TfsGit" or not number.isdecimal():
        return None
    project, repository = (urllib.parse.quote(env[key], safe="") for key in (
        "SYSTEM_TEAMPROJECTID", "BUILD_REPOSITORY_ID"))
    return (f"{env['SYSTEM_COLLECTIONURI'].rstrip('/')}/{project}/_apis/git/repositories/"
            f"{repository}/pullRequests/{number}/threads")


def publish(env, threads, name, text):
    """Update the previous review, or add the first one."""
    marker = f"<!-- andesops-review:{name} -->"
    token, body = env["SYSTEM_ACCESSTOKEN"], f"{marker}\n{text}"
    previous = [
        (thread["id"], thread["comments"][0]["id"])
        for thread in request(f"{threads}?{API}", token)["value"]
        if not thread.get("isDeleted") and thread.get("comments")
        and not thread["comments"][0].get("isDeleted")
        and (thread["comments"][0].get("content") or "").startswith(marker)]
    for thread, comment in previous[:-MAX_TRIES - 1:-1]:
        try:
            request(f"{threads}/{thread}/comments/{comment}?{API}", token, "PATCH",
                    {"content": body})
            return
        except RequestError as error:
            # Someone else can copy the marker, and only the author can edit a comment.
            if error.args[0] not in (401, 403):
                raise
    # A closed thread does not block a branch policy that asks to resolve every comment.
    request(f"{threads}?{API}", token, "POST", {"status": "closed", "comments": [
        {"parentCommentId": 0, "commentType": "text", "content": body}]})


def main(env):
    try:
        name = env.get("ANDESOPS_NAME", "")
        if not re.fullmatch(r"[A-Za-z0-9 ._/]{0,60}", name):
            raise InputError("name can have up to 60 letters, digits, spaces and . _ /")
        comment = flag("comment", env.get("ANDESOPS_COMMENT", "true"))
        args = arguments(env)
    except InputError as error:
        print(f"##vso[task.logissue type=error]AndesOps: {error}")
        return 3
    code, report, text = review(args, name)
    risk = report["risk_assessment"] if report else {}
    print(harmless(text))
    with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=env.get("AGENT_TEMPDIRECTORY"), prefix="andesops-review-",
            suffix=".md", delete=False) as summary:
        summary.write(text)
    print(f"##vso[task.uploadsummary]{summary.name}")
    print("##vso[task.setvariable variable=ANDESOPS_ATTENTION]"
          f"{risk.get('overall_attention', '')}")
    print("##vso[task.setvariable variable=ANDESOPS_DECISION]"
          f"{report['decision'] if report else 'invalid'}")
    try:
        threads = pull_request(env) if comment else None
        if threads is not None:
            publish(env, threads, name, text)
    except (RequestError, KeyError, OSError, TypeError, ValueError) as error:
        # The review must not depend on the comment.
        status = error if isinstance(error, RequestError) else type(error).__name__
        print("##vso[task.logissue type=warning]AndesOps: the review could not be written as a "
              f"comment ({status}). The build service needs the permission Contribute to pull "
              "requests in this repository.")
    if code:
        print("##vso[task.logissue type=error]AndesOps: " + (
            "the selected policy blocked this plan." if code == 2
            else "the plan or the policy could not be fully analyzed."))
    return code


if __name__ == "__main__":
    raise SystemExit(main(os.environ))
