"""Offline checks for the Colab public API allocation flow."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import alloc


class AllocationTests(unittest.TestCase):
    def allocate(self, responses, *, high_mem=True, lang="zh"):
        output = io.StringIO()
        with (
            patch.dict(sys.modules, {"colab_cli.common": Mock()}),
            patch.object(alloc, "call", side_effect=responses) as api,
            patch.object(alloc, "register_session") as register,
            patch.object(alloc, "save_project"),
            patch.object(alloc, "delete_runtime") as delete,
            redirect_stdout(output),
        ):
            status = alloc.create("A100", "a100", high_mem, "test", lang)
        self.api = api
        self.register = register
        self.delete = delete
        self.output = output.getvalue()
        return status

    def test_request_shapes_and_register_actual_hardware(self):
        for high_mem, requested, assigned in (
            (False, "SHAPE_STANDARD", "SHAPE_STANDARD"),
            (True, "SHAPE_HIGHMEM", "SHAPE_HIGHMEM"),
            (True, "SHAPE_HIGHMEM", "SHAPE_STANDARD"),
        ):
            with self.subTest(requested=requested, assigned=assigned):
                runtime = {"runtimeSpec": {"accelerator": "A100", "shape": assigned}}
                self.assertEqual(self.allocate([{"done": True}, runtime], high_mem=high_mem), 0)
                post = self.api.call_args_list[0]
                self.assertEqual(post.args[2:], ("POST", "runtimes"))
                self.assertEqual(
                    post.kwargs["json"]["runtimeSpec"],
                    {"variant": "VARIANT_GPU", "accelerator": "A100", "shape": requested},
                )
                self.register.assert_called_once_with("a100", "A100", assigned == "SHAPE_HIGHMEM", {})
                self.delete.assert_not_called()

    def test_finished_no_runtimes_does_not_wait_again(self):
        error = {
            "code": 9,
            "message": "CreateAssignment: assignWithRetry: after 1 retries: context deadline exceeded",
            "details": [{"reason": "NO_RUNTIMES"}],
        }
        self.assertEqual(self.allocate([{"name": "operations/test"}, {"done": True, "error": error}]), 3)
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.api.call_args.args[2:], ("GET", "operations/test:wait"))
        self.assertIn("A100 High-RAM", self.output)
        self.assertIn("NO_RUNTIMES", self.output)
        self.assertNotIn("TOO_MANY", self.output)
        self.register.assert_not_called()
        self.delete.assert_called_once()
        self.assertEqual(self.delete.call_args.args[-1], self.api.call_args_list[0].kwargs["params"]["runtimeId"])

    def test_non_capacity_errors_preserve_reason(self):
        for reason in ("TOO_MANY_ACTIVE_RUNTIMES", "QUOTA_EXCEEDED"):
            error = {"message": "precondition failed", "details": [{"reason": reason}]}
            self.assertEqual(self.allocate([{"done": True, "error": error}]), 1)
            self.assertIn(reason, self.output)
            self.assertNotIn("NO_RUNTIMES", self.output)
            self.assertEqual("too many active sessions" in self.output, reason == "TOO_MANY_ACTIVE_RUNTIMES")

    def test_http_failures(self):
        self.assertEqual(self.allocate([alloc.ApiError(503, "busy")], high_mem=False, lang="en"), 3)
        self.assertIn("A100 Standard", self.output)
        self.assertIn("HTTP 503", self.output)
        self.assertEqual(self.allocate([alloc.ApiError(403, "denied", "PERMISSION_DENIED")]), 1)
        self.assertIn("HTTP 403 PERMISSION_DENIED", self.output)
        self.assertNotIn("gcloud services enable", self.output)
        self.delete.assert_not_called()
