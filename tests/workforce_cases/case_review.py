# Adapted for the bundled ezhx.workforce package.
# Copyright (c) 2026 Ryan Ven
# SPDX-License-Identifier: Apache-2.0

import argparse
import json
import unittest
from unittest.mock import ANY, patch

from ezhx.workforce import review


class ReviewTests(unittest.TestCase):
    def setUp(self):
        parser = argparse.ArgumentParser()
        review.register(parser.add_subparsers(dest="command"))
        self.parse = parser.parse_args
        self.actor = "example[bot]"
        self.repo = "org/test"
        self.path = "/repos/org/test/issues/5"
        self.start("review._target").return_value = ({"github_handle": self.actor}, {}, None, self.repo)
        self.token = self.start("issue.create_token")
        self.token.return_value = "temporary"
        self.audit = self.start("issue.audit")
        self.start("issue.api_request").return_value = {"full_name": self.repo}
        self.api = self.start("review.api_request")
        self.output = self.start("builtins.print")

    def start(self, name):
        p = patch(name if name.startswith("builtins") else "ezhx.workforce." + name)
        self.addCleanup(p.stop)
        return p.start()

    def invoke(self, command, *args, agent="ada"):
        return review.run(self.parse([command, agent, "test", *args]))

    def tearDown(self):
        if self.token.called:
            from ezhx.workforce import issue
            issue.api_request.assert_called_with("DELETE", "/installation/token", "temporary")
            self.assertTrue(self.token.call_args.kwargs["verify_identity"])

    def test_preview(self):
        for agent in ("ada", "basil", "clover"):
            self.invoke("issue-comment", "5", "--body", "hello", agent=agent)
        self.token.assert_not_called()
        self.api.assert_not_called()

    def test_invalid(self):
        for num, body in [("0", "ok"), ("5", " "), ("5", "x"*60001)]:
            with self.assertRaises(review.IssueError):
                self.invoke("issue-comment", num, "--body", body, "--execute")
        self.token.assert_not_called()

    def test_post(self):
        self.api.side_effect = [{"number": 5}, {"id": 7, "user": {"login": self.actor},
                                "body": "hello", "issue_url": "https://api.github.com" + self.path}]
        self.invoke("issue-comment", "5", "--body", "hello", "--execute")
        self.api.assert_called_with("POST", self.path + "/comments", "temporary", json={"body": "hello"})
        self.audit.assert_called_with("ada", "issue.comment", self.repo, "success", number=5, comment_id=7)
        self.assertNotIn("hello", str(self.audit.mock_calls))

    def test_reject_pr(self):
        self.api.return_value = {"number": 5, "pull_request": {}}
        with self.assertRaises(review.IssueError):
            self.invoke("issue-comment", "5", "--body", "hello", "--execute")
        self.assertEqual(self.api.call_count, 1)

    def test_read(self):
        self.api.side_effect = [dict(number=5, title="t", state="open", user={"login":"u"},
                                     body="b", labels=[]), []]
        self.invoke("issue-read", "5")
        self.assertEqual(self.api.call_args.args[1], self.path + "/comments")

    def test_search(self):
        self.api.side_effect = [[{"pull_request": {}}]*100,
                                [dict(title="t", body="Find Me", number=5, state="open", html_url="url")]]
        self.invoke("issue-search", "find me")
        self.output.assert_any_call('[5, "open", "t", "url"]')
        self.assertEqual(self.api.call_args.kwargs["params"]["page"], 2)

    def test_labels(self):
        self.api.return_value = []
        self.invoke("label-list")
        self.assertEqual(self.token.call_args.args[3], {"issues":"read", "metadata":"read"})

    def test_diff(self):
        self.api.side_effect = [{"changed_files":1}, [dict(filename="file", status="added", patch="+ok")]]
        self.invoke("pr-diff", "5")
        self.output.assert_any_call("+ok")
        self.assertEqual(self.token.call_args.args[3]["pull_requests"], "read")

    def test_pr_read(self):
        pull = dict(number=5, state="open", draft=False, merged=False, title="t", user={"login": "u"},
                    head={"ref": "agent/x", "sha": "abc"}, base={"ref": "master"}, body="steps")
        self.api.side_effect = [pull, [dict(submitted_at="s", user={"login": "a"}, state="CHANGES_REQUESTED",
                                            body="moves")],
                                [dict(created_at="c", user={"login": "a"}, path="f", line=3, body="here")],
                                [dict(created_at="c", user={"login": "a"}, body="hi")]]
        self.invoke("pr-read", "5")
        self.output.assert_any_call('[5, "open", false, false, "t", "u", "agent/x", "abc", "master", "steps"]')
        self.output.assert_any_call('["review", "s", "a", "CHANGES_REQUESTED", "moves"]')
        self.output.assert_any_call('["review-comment", "c", "a", "f", 3, "here"]')
        self.output.assert_any_call('["comment", "c", "a", "hi"]')
        self.assertEqual(self.token.call_args.args[3], {"pull_requests": "read", "metadata": "read"})
        self.audit.assert_called_with("ada", "pr.read", self.repo, "success", number=5)

    def test_pr_preview(self):
        self.invoke("pr-comment", "5", "--body", "hello", agent="basil")
        self.token.assert_not_called()
        self.api.assert_not_called()

    def test_pr_post(self):
        self.api.side_effect = [{"number": 5, "state": "open"}, {"id": 9, "user": {"login": self.actor},
                                "body": "hello", "issue_url": "https://api.github.com" + self.path}]
        self.invoke("pr-comment", "5", "--body", "hello", "--execute")
        self.api.assert_called_with("POST", self.path + "/comments", "temporary", json={"body": "hello"})
        self.assertEqual(self.token.call_args.args[3], {"pull_requests": "write", "metadata": "read"})
        self.audit.assert_called_with("ada", "pr.comment", self.repo, "success", number=5, comment_id=9)
        self.assertNotIn("hello", str(self.audit.mock_calls))

    def test_pr_post_closed(self):
        self.api.return_value = {"number": 5, "state": "closed"}
        with self.assertRaises(review.IssueError):
            self.invoke("pr-comment", "5", "--body", "hello", "--execute")
        self.assertEqual(self.api.call_count, 1)

    def test_pr_post_unconfirmed(self):
        self.api.side_effect = [{"number": 5, "state": "open"}, {"id": 9, "user": {"login": "someone"},
                                "body": "hello", "issue_url": "https://api.github.com" + self.path}]
        with self.assertRaises(review.IssueError):
            self.invoke("pr-comment", "5", "--body", "hello", "--execute")
        self.audit.assert_called_with("ada", "pr.comment", self.repo, "unconfirmed", number=5,
                                      reason="Unconfirmed comment. Check the pull request before retrying.")

    def test_failure(self):
        self.api.side_effect = RuntimeError("failed")
        with self.assertRaises(review.IssueError):
            self.invoke("label-list")
        self.audit.assert_called_with("ada", "label.list", self.repo, "failed", reason="failed")


def _issue_page(nodes, more):
    return {"data": {"repository": {"items": {"nodes": nodes, "pageInfo": {"hasNextPage": more, "endCursor": "next"}}}}}


def _issue_node(number, state="OPEN", milestone=None):
    return {"number": number, "title": "t", "state": state, "createdAt": "c", "closedAt": None,
            "milestone": milestone, "labels": {"nodes": [{"name": "type:bug"}]}}


class RoadmapTests(unittest.TestCase):
    def setUp(self):
        parser = argparse.ArgumentParser()
        review.register(parser.add_subparsers(dest="command"))
        self.args = parser.parse_args(["roadmap-read", "ada", "orchard"])
        self.start("review._target").return_value = ({"github_handle": "example[bot]"}, {}, None, "org/orchard")
        self.token = self.start("issue.create_token")
        self.token.return_value = "temporary"
        self.audit = self.start("issue.audit")
        self.start("issue.api_request").return_value = {"full_name": "org/orchard"}
        self.api = self.start("review.api_request")
        self.output = self.start("builtins.print")

    def start(self, name):
        p = patch(name if name.startswith("builtins") else "ezhx.workforce." + name)
        self.addCleanup(p.stop)
        return p.start()

    def tearDown(self):
        from ezhx.workforce import issue
        issue.api_request.assert_called_with("DELETE", "/installation/token", "temporary")

    def replies(self, *runs, total_count=1):
        pull = {"number": 9, "title": "p", "isDraft": False, "mergeable": "MERGEABLE", "reviewDecision": None,
                "body": "Private words. Fixes #1, #2 and #3. Part of #4. Merge after #7 and #8. See #99.",
                "headRefOid": "abc", "reviews": {"totalCount": 0},
                "closingIssuesReferences": {"nodes": [{"number": 1}]}}
        check_runs = {"check_runs": [{"status": status, "conclusion": result} for status, result in runs]}
        rest = {"data": {"repository": {"open": {"totalCount": total_count, "nodes": [pull]}}}}

        def merged(number, at, updated):
            return {"number": number, "title": "Done (#5)", "body": "Closes #1.", "mergedAt": at, "updatedAt": updated}
        new, old = "2999-01-02T00:00:00Z", "2000-01-01T00:00:00Z"
        self.api.side_effect = [_issue_page([_issue_node(2)], True),
                                _issue_page([_issue_node(1, "CLOSED", {"number": 2, "title": "m"})], False),
                                rest, check_runs, _issue_page([merged(6, new, new), merged(4, old, old)], True)]

    def result(self):
        self.output.reset_mock()
        review.run(self.args)
        lines = [c.args[0] for c in self.output.mock_calls if c.args and str(c.args[0]).startswith("{")]
        self.assertEqual(len(lines), 1)
        return json.loads(lines[0])

    def test_reads_everything_without_descriptions(self):
        self.replies(("completed", "success"))
        result = self.result()
        self.assertEqual([(i["n"], i["open"], i["milestone"]) for i in result["issues"]],
                         [(2, True, None), (1, False, "m")])
        pull = result["pulls"][0]
        self.assertEqual((pull["closes"], pull["fixes"], pull["part"], pull["after"]), ([1], [1, 2, 3], [4], [7, 8]))
        self.assertEqual(pull["checks"], "success")
        self.assertEqual([(p["n"], p["issues"]) for p in result["merged"]], [(6, [1, 5])])
        self.assertNotIn("Private words", json.dumps(result))
        self.audit.assert_called_with("ada", "roadmap.read", "org/orchard", "success")

    def test_read_only(self):
        self.replies(("completed", "success"))
        self.result()
        self.assertEqual(self.token.call_args.args[3],
                         {"metadata": "read", "issues": "read", "pull_requests": "read", "checks": "read"})
        for request in self.api.call_args_list:
            if request.args[0] == "GET":
                self.assertEqual(request.args[1], "/repos/org/orchard/commits/abc/check-runs")
                continue
            self.assertEqual(request.args[:2], ("POST", "/graphql"))
            self.assertTrue(request.kwargs["json"]["query"].startswith("query("))

    def test_required_check(self):
        for runs, expected in (((), "missing"), ((("in_progress", None),), "pending"), ((("completed", "failure"),), "failure"),
                               ((("completed", "skipped"),), "failure"),
                               ((("completed", "success"), ("completed", "failure")), "failure"),
                               ((("completed", "success"),), "success")):
            self.replies(*runs)
            self.assertEqual(self.result()["pulls"][0]["checks"], expected)

    def test_too_many_open_pulls(self):
        self.replies(("completed", "success"), total_count=51)
        with self.assertRaisesRegex(review.IssueError, "Too many open pull requests to read at once."):
            review.run(self.args)
        self.audit.assert_called_with("ada", "roadmap.read", "org/orchard", "failed", reason=ANY)

    def test_error_hides_detail(self):
        self.api.side_effect = [{"errors": [{"message": "secret detail", "type": "FORBIDDEN", "path": ["repository", "items", 0]}], "data": None}]
        with self.assertRaises(review.IssueError) as caught:
            review.run(self.args)
        self.assertNotIn("secret detail", str(caught.exception))
        self.assertIn("FORBIDDEN at repository.items", str(caught.exception))
        self.audit.assert_called_with("ada", "roadmap.read", "org/orchard", "failed", reason=ANY)
