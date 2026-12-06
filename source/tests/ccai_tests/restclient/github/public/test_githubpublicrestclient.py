"""
    Tests for :class:`GithubPublicRestClient` and its
    :class:`GithubRestClientBase` parent: authentication headers, group
    binding, the error mapping a generated call surfaces, and a property
    check that path parameters land in the generated template.
"""

import json
import unittest
import warnings

from base64 import b64encode

from ccai.credentials.basiccredential import BasicCredential
from ccai.credentials.githubappcredential import GithubAppCredential

from ccai.errors.exceptions import (
    ConfigurationError,
    HttpForbiddenError,
    HttpNotFoundError,
    HttpTooManyRequestsError,
    HttpUnprocessableContentError,
)
from ccai.errors.raising import retry_after_seconds

from ccai.restclient.github.public.githuberrors import (
    GithubRateLimitError,
    GithubRateLimitForbiddenError,
    GithubRateLimitTooManyRequestsError,
    collect_rate_limit_headers,
)
from ccai.restclient.github.public.githubpublicrestclient import GithubPublicRestClient
from ccai.restclient.github.public.groups.repos import ReposApiGroup

from ccai_tests.testshared.github.clientfactory import (
    TEST_HOST,
    TEST_HOST_URL,
    TEST_TOKEN,
    make_public_client,
    make_token_credential,
)
from ccai_tests.testshared.restclient.fakesession import assert_call


class _NoAuthCredential:
    """
        A credential carrying none of the attributes the GitHub client can
        authenticate with.
    """
    identifier = "nothing"


class GithubPublicRestClientAuthTests(unittest.TestCase):

    def test_token_credential_authenticates_with_bearer_header(self) -> None:
        client = GithubPublicRestClient(host=TEST_HOST, credential=make_token_credential())

        client.authenticate()

        self.assertIsNotNone(client._session)
        self.assertEqual(client._session.headers["Authorization"], "Bearer " + TEST_TOKEN)
        self.assertEqual(client._session.headers["Content-Type"], "application/json")
        return

    def test_basic_credential_authenticates_with_basic_header(self) -> None:
        credential = BasicCredential(identifier="basic", categories=["basic"], username="octocat", password="secret")
        client = GithubPublicRestClient(host=TEST_HOST, credential=credential)

        client.authenticate()

        expected = "Basic " + b64encode(b"octocat:secret").decode("utf-8")
        self.assertEqual(client._session.headers["Authorization"], expected)
        return

    def test_unsupported_credential_raises_runtime_error(self) -> None:
        client = GithubPublicRestClient(host=TEST_HOST, credential=_NoAuthCredential())

        with self.assertRaises(RuntimeError) as context:
            client.authenticate()

        self.assertIn("_NoAuthCredential", str(context.exception))
        return

    def test_myt785_github_app_credential_raises_configuration_error(self) -> None:
        # GitHub App authentication is not implemented: the credential is refused
        # with an error naming what the client can authenticate with.
        credential = GithubAppCredential(identifier="github-app-test", categories=["github-app"], keys=["not-a-real-key"])
        client = GithubPublicRestClient(host=TEST_HOST, credential=credential)

        with self.assertRaises(ConfigurationError) as context:
            client.authenticate()

        message = str(context.exception)
        self.assertIn("GithubAppCredential", message)
        self.assertIn("BasicCredential", message)
        self.assertIn("GithubTokenCredential", message)
        self.assertIsNone(client._session)
        return

    def test_myt785_github_app_credential_error_propagates_from_a_generated_call(self) -> None:
        # The first call authenticates; the ConfigurationError must reach the
        # caller before any request is made.
        credential = GithubAppCredential(identifier="github-app-test", categories=["github-app"], keys=["not-a-real-key"])
        client = GithubPublicRestClient(host=TEST_HOST, credential=credential)

        with self.assertRaises(ConfigurationError):
            client.repos.get("octocat", "Hello-World")

        self.assertIsNone(client._session)
        return

    def test_default_accept_header_targets_github_v3(self) -> None:
        client = GithubPublicRestClient(host=TEST_HOST, credential=make_token_credential())
        self.assertEqual(client.headers["Accept"], "application/vnd.github.v3+json")
        self.assertEqual(client.host, TEST_HOST)
        return


class GithubPublicRestClientGroupTests(unittest.TestCase):

    def test_group_properties_are_bound_to_the_client(self) -> None:
        client, session = make_public_client([])

        repos = client.repos

        self.assertIsInstance(repos, ReposApiGroup)
        self.assertIs(client.repos, repos)
        self.assertIs(repos.client, client)
        return

    def test_generated_call_targets_the_client_host(self) -> None:
        client, session = make_public_client([(200, {"id": 1}, {})])

        client.repos.get("octocat", "Hello-World")

        self.assertEqual(session.last_call.url, TEST_HOST_URL + "/repos/octocat/Hello-World")
        return


class GithubPublicRestClientErrorMappingTests(unittest.TestCase):

    def test_404_raises_not_found_with_response_body(self) -> None:
        body = {"message": "Not Found", "documentation_url": "https://docs.github.com/rest/repos/repos#get-a-repository"}
        client, session = make_public_client([(404, body, {})])

        with self.assertRaises(HttpNotFoundError) as context:
            client.repos.get("octocat", "missing")

        message = str(context.exception)
        self.assertIn("code=404", message)
        self.assertIn("Not Found", message)
        self.assertIn(TEST_HOST_URL + "/repos/octocat/missing", message)
        return

    def test_422_raises_unprocessable_content_with_validation_errors(self) -> None:
        body = {
            "message": "Validation Failed",
            "errors": [
                {"resource": "Repository", "code": "custom", "field": "name", "message": "name already exists on this account"}
            ],
            "documentation_url": "https://docs.github.com/rest/repos/repos#create-an-organization-repository",
        }
        client, session = make_public_client([(422, body, {})])

        with self.assertRaises(HttpUnprocessableContentError) as context:
            client.repos.create_in_org("octo-org", {"name": "dup"})

        message = str(context.exception)
        self.assertIn("code=422", message)
        self.assertIn("Validation Failed", message)
        # The errors[] items can echo submitted values: they stay on error.body, not in the message (D55, D57).
        self.assertNotIn("name already exists on this account", message)
        self.assertIn("name already exists on this account", str(context.exception.body))
        return

    def test_403_rate_limit_raises_forbidden_with_response_body(self) -> None:
        body = {
            "message": "API rate limit exceeded for 203.0.113.7. (But here's the good news: Authenticated requests get a higher rate limit.)",
            "documentation_url": "https://docs.github.com/rest/overview/resources-in-the-rest-api#rate-limiting",
        }
        headers = {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"}
        client, session = make_public_client([(403, body, headers)])

        with self.assertRaises(HttpForbiddenError) as context:
            client.repos.get("octocat", "Hello-World")

        message = str(context.exception)
        self.assertIn("code=403", message)
        self.assertIn("API rate limit exceeded", message)
        return

    def test_myt784_rate_limited_403_exposes_retry_after_and_rate_limit_values(self) -> None:
        body = {"message": "API rate limit exceeded for user ID 1."}
        headers = {
            "Retry-After": "60",
            "X-RateLimit-Limit": "5000",
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": "1700000000",
            "X-RateLimit-Used": "5000",
            "X-RateLimit-Resource": "core",
        }
        client, session = make_public_client([(403, body, headers)])

        with self.assertRaises(HttpForbiddenError) as context:
            client.repos.get("octocat", "Hello-World")

        error = context.exception
        self.assertIsInstance(error, GithubRateLimitError)
        self.assertIsInstance(error, GithubRateLimitForbiddenError)
        self.assertEqual(error.retry_after, 60)
        self.assertEqual(error.rate_limit_limit, 5000)
        self.assertEqual(error.rate_limit_remaining, 0)
        self.assertEqual(error.rate_limit_reset, 1700000000)
        self.assertEqual(error.rate_limit_used, 5000)
        self.assertEqual(error.rate_limit_resource, "core")
        self.assertEqual(error.rate_limit_headers["retry-after"], "60")
        self.assertEqual(error.rate_limit_headers["x-ratelimit-reset"], "1700000000")
        self.assertIn("code=403", str(error))
        self.assertIn("API rate limit exceeded", str(error))

        # No automatic back-off: the call was sent exactly once.
        self.assertEqual(len(session.calls), 1)
        return

    def test_myt784_secondary_rate_limit_429_exposes_retry_after(self) -> None:
        body = {"message": "You have exceeded a secondary rate limit. Please wait a few minutes before you try again."}
        client, session = make_public_client([(429, body, {"Retry-After": "30"})])

        with self.assertRaises(HttpTooManyRequestsError) as context:
            client.repos.get("octocat", "Hello-World")

        error = context.exception
        self.assertIsInstance(error, GithubRateLimitError)
        self.assertIsInstance(error, GithubRateLimitTooManyRequestsError)
        self.assertEqual(error.retry_after, 30)
        self.assertIsNone(error.rate_limit_remaining)
        self.assertIsNone(error.rate_limit_reset)
        self.assertEqual(error.rate_limit_headers, {"retry-after": "30"})
        self.assertEqual(len(session.calls), 1)
        return

    def test_myt784_rate_limit_403_without_headers_is_recognised_by_its_message(self) -> None:
        body = {"message": "You have exceeded a secondary rate limit."}
        client, session = make_public_client([(403, body, {})])

        with self.assertRaises(GithubRateLimitForbiddenError) as context:
            client.repos.get("octocat", "Hello-World")

        error = context.exception
        self.assertIsNone(error.retry_after)
        self.assertEqual(error.rate_limit_headers, {})
        return

    def test_myt784_permission_403_is_not_a_rate_limit_error(self) -> None:
        body = {"message": "Resource not accessible by integration"}
        headers = {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": "4999", "X-RateLimit-Reset": "1700000000"}
        client, session = make_public_client([(403, body, headers)])

        with self.assertRaises(HttpForbiddenError) as context:
            client.repos.get("octocat", "Hello-World")

        self.assertNotIsInstance(context.exception, GithubRateLimitError)
        return


class GithubPublicRestClientErrorAttributeTests(unittest.TestCase):
    """
        MYT-784 on the foundations 1.4.0 error attributes: every error the
        client raises for an unexpected status carries status_code, headers and
        body, so retry_after_seconds(error) and GitHub's X-RateLimit-* headers
        work on it.  D55: neither the log line nor the error message carries the
        body (beyond GitHub's top-level ``message``) or the headers.
    """

    LOGGER_NAME = "ccai.restclient.base.restclientbase"

    RATE_LIMIT_HEADERS = {
        "Retry-After": "60",
        "X-RateLimit-Limit": "5000",
        "X-RateLimit-Remaining": "0",
        "X-RateLimit-Reset": "1700000000",
        "X-RateLimit-Used": "5000",
        "X-RateLimit-Resource": "core",
    }

    VALIDATION_BODY = {
        "message": "Validation Failed",
        "errors": [
            {"resource": "Repository", "code": "custom", "field": "name", "message": "submitted-secret-value already exists"}
        ],
        "documentation_url": "https://docs.github.com/rest/repos/repos#create-an-organization-repository",
    }

    def test_myt784_rate_limit_error_carries_status_headers_and_body(self) -> None:
        body = {"message": "API rate limit exceeded for user ID 1.", "documentation_url": "https://docs.github.com/rate"}
        client, session = make_public_client([(403, body, self.RATE_LIMIT_HEADERS)])

        with self.assertRaises(HttpForbiddenError) as context:
            client.repos.get("octocat", "Hello-World")

        error = context.exception
        self.assertIsInstance(error, GithubRateLimitForbiddenError)
        self.assertEqual(error.status_code, 403)
        self.assertEqual(error.headers["X-RateLimit-Reset"], "1700000000")
        self.assertEqual(error.headers["x-ratelimit-reset"], "1700000000")
        self.assertEqual(json.loads(error.body), body)
        self.assertEqual(retry_after_seconds(error), 60.0)
        self.assertEqual(error.rate_limit_reset, 1700000000)
        self.assertEqual(len(session.calls), 1)
        return

    def test_myt784_secondary_rate_limit_429_works_with_retry_after_seconds(self) -> None:
        client, session = make_public_client([(429, {"message": "You have exceeded a secondary rate limit."}, {"Retry-After": "30"})])

        with self.assertRaises(HttpTooManyRequestsError) as context:
            client.repos.get("octocat", "Hello-World")

        error = context.exception
        self.assertIsInstance(error, GithubRateLimitTooManyRequestsError)
        self.assertEqual(error.status_code, 429)
        self.assertEqual(retry_after_seconds(error), 30.0)
        return

    def test_myt784_other_errors_carry_status_headers_and_body(self) -> None:
        client, session = make_public_client([(422, self.VALIDATION_BODY, {"X-GitHub-Request-Id": "ABCD:1234"})])

        with self.assertRaises(HttpUnprocessableContentError) as context:
            client.repos.create_in_org("octo-org", {"name": "dup"})

        error = context.exception
        self.assertNotIsInstance(error, GithubRateLimitError)
        self.assertEqual(error.status_code, 422)
        self.assertEqual(error.headers["X-GitHub-Request-Id"], "ABCD:1234")
        self.assertEqual(json.loads(error.body), self.VALIDATION_BODY)
        self.assertIsNone(retry_after_seconds(error))
        return

    def test_myt784_deprecated_names_still_work_and_warn(self) -> None:
        client, session = make_public_client([(403, {"message": "API rate limit exceeded"}, self.RATE_LIMIT_HEADERS)])

        with self.assertRaises(GithubRateLimitError) as context:
            client.repos.get("octocat", "Hello-World")

        error = context.exception

        with self.assertWarns(DeprecationWarning):
            self.assertEqual(error.retry_after, 60)
        with self.assertWarns(DeprecationWarning):
            self.assertEqual(error.rate_limit_headers["x-ratelimit-reset"], "1700000000")
        with self.assertWarns(DeprecationWarning):
            picked = collect_rate_limit_headers({"Retry-After": "5", "ETag": "x", "X-RateLimit-Used": "1"})
        self.assertEqual(picked, {"retry-after": "5", "x-ratelimit-used": "1"})

        # Constructing the error directly still works with the 1.3.0 signature.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            direct = GithubRateLimitTooManyRequestsError("HTTP Error: code=429", headers={"Retry-After": "7"})
            self.assertEqual(direct.retry_after, 7)
        self.assertIsInstance(direct, HttpTooManyRequestsError)
        self.assertEqual(retry_after_seconds(direct), 7.0)
        self.assertIsNone(direct.status_code)
        self.assertIsNone(direct.body)
        return

    def test_d55_validation_error_message_has_the_api_message_but_not_the_errors_items(self) -> None:
        client, session = make_public_client([(422, self.VALIDATION_BODY, {"X-GitHub-Request-Id": "ABCD:1234"})])

        with self.assertLogs(self.LOGGER_NAME, level="ERROR") as logs:
            with self.assertRaises(HttpUnprocessableContentError) as context:
                client.repos.create_in_org("octo-org", {"name": "submitted-secret-value"})

        message = str(context.exception)
        self.assertIn("code=422", message)
        self.assertIn("Validation Failed", message)
        self.assertIn(TEST_HOST_URL + "/orgs/octo-org/repos", message)
        self.assertNotIn("submitted-secret-value", message)
        self.assertNotIn("documentation_url", message)
        self.assertNotIn("ABCD:1234", message)
        self.assertNotIn("submitted-secret-value", repr(context.exception))

        log_text = "\n".join(logs.output)
        self.assertIn("code=422", log_text)
        self.assertNotIn("Validation Failed", log_text)
        self.assertNotIn("submitted-secret-value", log_text)
        self.assertNotIn("ABCD:1234", log_text)
        return

    def test_d55_rate_limit_log_line_carries_no_body_or_headers(self) -> None:
        body = {"message": "API rate limit exceeded for 203.0.113.7.", "documentation_url": "https://docs.github.com/rate"}
        client, session = make_public_client([(403, body, self.RATE_LIMIT_HEADERS)])

        with self.assertLogs(self.LOGGER_NAME, level="ERROR") as logs:
            with self.assertRaises(GithubRateLimitForbiddenError) as context:
                client.repos.get("octocat", "Hello-World")

        message = str(context.exception)
        self.assertIn("API rate limit exceeded", message)
        self.assertNotIn("documentation_url", message)
        self.assertNotIn("1700000000", message)

        log_text = "\n".join(logs.output)
        self.assertIn("code=403", log_text)
        self.assertNotIn("rate limit exceeded", log_text)
        self.assertNotIn("203.0.113.7", log_text)
        self.assertNotIn("1700000000", log_text)
        return

    def test_d55_body_without_a_message_field_gives_the_reason_phrase(self) -> None:
        for payload in ("<html>proxy error: secret-page</html>", ["secret-item"], {"message": ["secret-item"]}, {"message": "   "}):
            with self.subTest(payload=payload):
                client, session = make_public_client([(502, payload, {})])

                with self.assertRaises(Exception) as context:
                    client.repos.get("octocat", "Hello-World")

                message = str(context.exception)
                self.assertIn("code=502", message)
                self.assertIn("Bad Gateway", message)
                self.assertNotIn("secret", message)
                self.assertIsNotNone(context.exception.body)
        return

    def test_d55_long_api_message_is_cut_and_kept_on_one_line(self) -> None:
        long_message = "Not\nFound " + ("x" * 1000)
        client, session = make_public_client([(404, {"message": long_message}, {})])

        with self.assertRaises(HttpNotFoundError) as context:
            client.repos.get("octocat", "missing")

        first_line = str(context.exception).splitlines()[0]
        self.assertIn("message=Not Found xxx", first_line)
        self.assertLess(len(first_line), 400)
        self.assertEqual(json.loads(context.exception.body)["message"], long_message)
        return


class GithubPublicRestClientPathParameterTests(unittest.TestCase):

    # Representative owner and repository names over the characters GitHub
    # allows: case, digits, hyphens, underscores, dots, single characters and
    # the maximum lengths (39 for an owner, 100 for a repository).
    NAME_CASES = [
        ("octocat", "Hello-World"),
        ("a", "b"),
        ("octo-org", "my_repo.v2"),
        ("Octo1234", "1234"),
        ("under_score", "trailing-dash-"),
        ("dotted.owner", ".github"),
        ("x" * 39, "y" * 100),
        ("MiXeD-CaSe_9", "UPPER.lower-mixed_09"),
    ]

    def test_repos_get_places_each_owner_and_repo_name_in_the_template(self) -> None:
        """
            For each representative owner and repository name,
            ``repos.get(owner, repo)`` hits ``GET /repos/{owner}/{repo}`` with
            exactly those values and parses the response.
        """
        for owner, repo in self.NAME_CASES:
            with self.subTest(owner=owner, repo=repo):
                client, session = make_public_client([(200, {"id": 1, "name": repo}, {})])

                found = client.repos.get(owner, repo)

                extracted = assert_call(
                    session.last_call,
                    method="GET",
                    template="/repos/{owner}/{repo}",
                    path_params={"owner": owner, "repo": repo},
                )
                self.assertEqual(extracted, {"owner": owner, "repo": repo})
                self.assertEqual(found.name, repo)
        return


if __name__ == "__main__":
    unittest.main()
