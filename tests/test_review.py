import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).parents[1]
RENAME = ROOT / "tests" / "fixtures" / "rename.plan.json"
THREADS = "/org/p%201/_apis/git/repositories/r/pullRequests/7/threads"
spec = importlib.util.spec_from_file_location("review", ROOT / "scripts" / "review.py")
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


class AzureDevOps(BaseHTTPRequestHandler):
    """Records the calls and answers like the Azure DevOps API."""

    def handle_any(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        path, _, query = self.path.partition("?")
        self.server.calls.append((self.command, path, body))
        assert query == "api-version=7.1"
        assert self.headers["Authorization"] == "Bearer SECRET"
        self.send_response(self.server.status.get(self.command, 200))
        if self.server.status.get(self.command) == 302:
            self.send_header("Location", "/signin?api-version=7.1")
        self.end_headers()
        self.wfile.write(json.dumps({"value": self.server.threads}).encode())

    do_GET = do_POST = do_PATCH = handle_any

    def log_message(self, *args):
        pass


def thread(number, content, **extra):
    return {"id": number, "comments": [{"id": 1, "content": content}]} | extra


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), AzureDevOps)
        self.server.calls, self.server.threads, self.server.status = [], [], {}
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.env = {
            "ANDESOPS_PLAN": str(RENAME), "SYSTEM_ACCESSTOKEN": "SECRET",
            "SYSTEM_COLLECTIONURI": f"http://127.0.0.1:{self.server.server_port}/org/",
            "SYSTEM_TEAMPROJECTID": "p 1", "BUILD_REPOSITORY_ID": "r",
            "BUILD_REPOSITORY_PROVIDER": "TfsGit", "SYSTEM_PULLREQUEST_PULLREQUESTID": "7",
            "AGENT_TEMPDIRECTORY": folder.name, "ANDESOPS_ADDRESSES": "False",
            "ANDESOPS_COMMENT": "True",
        }

    def run_review(self, **env):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = review.main(self.env | env)
        self.assertNotIn("SECRET", out.getvalue())
        return code, out.getvalue()

    def writes(self):
        return [call for call in self.server.calls if call[0] != "GET"]

    def test_opentofu_plans_need_to_be_declared(self):
        plan = json.loads(RENAME.read_text())
        del plan["complete"]
        path = self.folder / "tofu.json"
        path.write_text(json.dumps(plan))
        self.assertEqual(self.run_review(ANDESOPS_PLAN=str(path))[0], 3)
        self.assertEqual(self.run_review(ANDESOPS_PLAN=str(path), ANDESOPS_OPENTOFU="True")[0], 0)
        self.assertEqual(self.run_review(ANDESOPS_OPENTOFU="yes")[0], 3)

    def test_first_review_is_added_and_reported(self):
        code, out = self.run_review()
        self.assertEqual(code, 0)
        [(method, path, body)] = self.writes()
        self.assertEqual((method, path, body["status"]), ("POST", THREADS, "closed"))
        self.assertIn("## AndesOps: HIGH", body["comments"][0]["content"])
        self.assertNotIn("azurerm_virtual_network.lab", body["comments"][0]["content"])
        self.assertIn("variable=ANDESOPS_ATTENTION]high\n", out)
        self.assertIn("variable=ANDESOPS_DECISION]advisory\n", out)
        summary = Path(re.search(r"uploadsummary\](.+)", out)[1])
        self.assertIn("## AndesOps: HIGH", summary.read_text(encoding="utf-8"))

    def test_only_the_same_review_is_updated(self):
        mine = "<!-- andesops-review:prod -->\nold"
        self.server.threads = [
            thread(1, mine), thread(2, mine), thread(3, "<!-- andesops-review: -->\nother"),
            thread(4, mine, isDeleted=True), thread(5, f"quote {mine}"), thread(6, None),
            {"id": 8, "comments": []}]
        self.run_review(ANDESOPS_NAME="prod")
        [(method, path, body)] = self.writes()
        self.assertEqual((method, path), ("PATCH", f"{THREADS}/2/comments/1"))
        self.assertIn("## AndesOps (prod): HIGH", body["content"])

    def test_a_copied_marker_does_not_stop_the_review(self):
        self.server.threads = [thread(n, "<!-- andesops-review: -->") for n in range(9)]
        self.server.status = {"PATCH": 403}
        self.assertEqual(self.run_review()[0], 0)
        self.assertEqual([call[0] for call in self.writes()], ["PATCH"] * 3 + ["POST"])

    def test_the_review_does_not_depend_on_the_comment(self):
        for status in (302, 401, 403, 500):
            with self.subTest(status=status):
                self.server.status, self.server.calls = {"GET": status}, []
                code, out = self.run_review()
                self.assertEqual((code, len(self.server.calls)), (0, 1))
                self.assertIn(f"type=warning]AndesOps: the review could not be written as a "
                              f"comment ({status})", out)
        code, _ = self.run_review(ANDESOPS_FAIL_ON="high")
        self.assertEqual(code, 2)

    def test_only_pull_requests_of_azure_repos_get_a_comment(self):
        for env in ({"SYSTEM_PULLREQUEST_PULLREQUESTID": ""},
                    {"SYSTEM_PULLREQUEST_PULLREQUESTID": "$(System.PullRequest.PullRequestId)"},
                    {"BUILD_REPOSITORY_PROVIDER": "GitHub"}, {"ANDESOPS_COMMENT": "False"}):
            with self.subTest(env=env):
                self.assertEqual(self.run_review(**env)[0], 0)
        self.assertEqual(self.server.calls, [])

    def test_the_policy_blocks_after_the_comment(self):
        code, out = self.run_review(ANDESOPS_FAIL_ON="high")
        self.assertEqual((code, len(self.writes())), (2, 1))
        self.assertIn("type=error]AndesOps: the selected policy blocked", out)
        self.assertEqual(self.run_review(ANDESOPS_FAIL_ON="none")[0], 0)

    def test_an_invalid_plan_is_never_approved(self):
        plan = self.folder / "plan.json"
        plan.write_text("{}")
        code, out = self.run_review(ANDESOPS_PLAN=str(plan))
        self.assertEqual(code, 3)
        self.assertIn("variable=ANDESOPS_DECISION]invalid\n", out)
        self.assertIn("not reviewed", self.writes()[0][2]["comments"][0]["content"])

    def test_invalid_parameters(self):
        for env in ({"ANDESOPS_PLAN": ""}, {"ANDESOPS_FAIL_ON": "low"},
                    {"ANDESOPS_ADDRESSES": "yes"}, {"ANDESOPS_NAME": "a-->b"}):
            with self.subTest(env=env):
                self.assertEqual(self.run_review(**env)[0], 3)
        self.assertEqual(self.server.calls, [])

    def test_a_resource_name_cannot_run_agent_commands(self):
        plan = json.loads(RENAME.read_text())
        attack = "##vso[task.setvariable variable=x]1 ##VSO[a.b] ##[error] ###vso[a.b]"
        for change in plan["resource_changes"]:
            change["address"] = change["address"].replace('"app"', f'"{attack}"')
        path = self.folder / "plan.json"
        path.write_text(json.dumps(plan))
        code, out = self.run_review(ANDESOPS_PLAN=str(path), ANDESOPS_ADDRESSES="True")
        self.assertEqual(code, 0)
        self.assertIn("vso[task.setvariable variable=x]", out)
        for line in out.splitlines():
            if not line.startswith("##vso[task."):
                self.assertNotRegex(line, r"(?i)##(vso)?\[")
        self.assertNotIn("##vso[task.setvariable variable=x]", out)


class TemplateTests(unittest.TestCase):
    TEXT = (ROOT / "review.yml").read_text(encoding="utf-8")

    def test_it_is_up_to_date(self):
        subprocess.run([sys.executable, ROOT / "scripts" / "build.py", "--check"], check=True)

    def test_parameters_never_enter_the_script(self):
        script = self.TEXT[self.TEXT.index("  - bash: |"):self.TEXT.index("    displayName: And")]
        self.assertNotIn("${{", script)

    def test_the_step_runs_like_in_the_agent(self):
        script = self.TEXT[self.TEXT.index("  - bash: |\n") + len("  - bash: |\n"):
                           self.TEXT.index("    displayName: And")]
        script = textwrap.dedent(script)
        # The engine was already downloaded by the caller; the rest is the published step.
        engine = Path(os.environ["ANDESOPS_ENGINE"]).parent
        script = script.replace("https://github.com/AndesOps/andesops ", f"'file://{engine}' ")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "json.py").write_text("raise SystemExit('imported from the repo')")
            env = {"PATH": os.environ["PATH"], "AGENT_TEMPDIRECTORY": folder,
                   "ANDESOPS_PYTHON": sys.prefix, "ANDESOPS_PLAN": str(RENAME)}
            for fail_on, expected in (("none", 0), ("high", 2)):
                done = subprocess.run(["bash", "-c", script], cwd=folder, capture_output=True,
                                      text=True, env=env | {"ANDESOPS_FAIL_ON": fail_on})
                self.assertEqual((done.returncode, done.stderr), (expected, ""))
                self.assertIn("2 high · 2 medium · 0 low", done.stdout)


if __name__ == "__main__":
    unittest.main()
