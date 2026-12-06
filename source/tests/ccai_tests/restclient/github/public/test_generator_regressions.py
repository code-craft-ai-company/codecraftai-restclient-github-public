"""
    .. module:: test_generator_regressions
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Regression tests for the defects fixed by regenerating the
        client with codecraftai-restclient-base 1.3.0 (MYT-095, 096, 230, 439,
        440, 441, 442, 605, 783, 786, 870, 871, 884) and for the GitHub client
        base's re-authentication statuses (rate-limit 403); MYT-787 (JSON keys
        that are not their Python name, regenerated with restclient-base 1.4.0).

    Every test drives the client through the shared :class:`FakeSession`; no
    network is touched.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

import gc
import importlib
import inspect
import pkgutil
import unittest

from typing import Any, Dict, List, Tuple

from ccai.interfaces.schemaobject import SchemaObject

from ccai.errors.exceptions import HttpForbiddenError, SemanticError

from ccai.restclient.base.pagedlist import PagedList

import ccai.restclient.github.public.schemas as github_schemas

from ccai.restclient.github.public.githubpublicrestclient import GithubPublicRestClient
from ccai.restclient.github.public.schemas.actions import SelectedActions
from ccai.restclient.github.public.schemas.issues import Issue
from ccai.restclient.github.public.schemas.repos import BranchWithProtection

from ccai_tests.testshared.github.clientfactory import make_public_client, make_token_credential
from ccai_tests.testshared.restclient.fakesession import FakeSession


def _issue(number: int) -> Dict[str, Any]:
    rtnval = {
        "id": number,
        "number": number,
        "title": "x",
        "state": "open",
        "user": {"login": "octocat", "id": 1},
    }
    return rtnval


class ResponseParsingRegressionTests(unittest.TestCase):
    """
        MYT-095, MYT-096, MYT-440, MYT-441, MYT-871: how the generated methods
        read the response.
    """

    def test_myt095_text_response_is_returned_as_text(self) -> None:
        client, session = make_public_client([(200, "Keep it logically awesome.", {"Content-Type": "text/plain"})])

        found = client.meta.get_zen()

        self.assertEqual(found, "Keep it logically awesome.")
        return

    def test_myt095_binary_response_is_returned_as_bytes(self) -> None:
        zip_bytes = b"PK\x03\x04\x14\x00\x00\x00binary"
        client, session = make_public_client([(200, zip_bytes, {"Content-Type": "application/zip"})])

        found = client.repos.download_zipball_archive("o", "r", "main")

        self.assertEqual(found, zip_bytes)
        return

    def test_myt096_mapping_response_is_returned_as_a_dict(self) -> None:
        client, session = make_public_client([(200, {"Python": 1234}, {})])

        found = client.repos.list_languages("o", "r")

        self.assertEqual(found, {"Python": 1234})
        return

    def test_myt440_created_resource_is_returned_as_its_model(self) -> None:
        client, session = make_public_client([(201, _issue(7), {})])

        created = client.issues.create("o", "r", {"title": "x"})

        self.assertIsInstance(created, Issue)
        self.assertEqual(created.number, 7)
        return

    def test_myt441_list_operation_answering_204_returns_an_empty_list(self) -> None:
        client, session = make_public_client([(204, None, {})])

        found = client.repos.list_contributors("o", "r")

        self.assertIsInstance(found, PagedList)
        self.assertEqual(len(found), 0)
        return

    def test_myt441_statistics_still_being_computed_return_none(self) -> None:
        # GitHub answers 202 while repository statistics are computed; that is
        # not the same answer as 'no contributors'.
        client, session = make_public_client([(202, {}, {})])

        found = client.repos.list_contributors_stats("o", "r")

        self.assertIsNone(found)
        return

    def test_myt871_empty_200_body_returns_none(self) -> None:
        client, session = make_public_client([(200, None, {})])

        found = client.orgs.delete_attestations_by_id("o", 1)

        self.assertIsNone(found)
        return


class RequestRegressionTests(unittest.TestCase):
    """
        MYT-230, MYT-439, MYT-442, MYT-605, MYT-884, MYT-783: what the
        generated methods and the client constructor put on the wire.
    """

    def test_myt230_multi_segment_path_keeps_its_separators_and_encodes_specials(self) -> None:
        client, session = make_public_client([(200, {"type": "file", "name": "intro.md", "path": "docs/C#/intro.md"}, {})])

        client.repos.get_content("o", "r", "docs/C#/intro.md")

        self.assertEqual(session.last_call.path, "/repos/o/r/contents/docs/C%23/intro.md")
        return

    def test_myt230_dot_segments_in_a_multi_segment_path_are_rejected(self) -> None:
        client, session = make_public_client([(200, {}, {})])

        with self.assertRaises(ValueError):
            client.repos.get_content("o", "r", "docs/../../../../orgs/acme")

        self.assertEqual(len(session.calls), 0)
        return

    def test_myt230_single_segment_value_stays_inside_its_parameter(self) -> None:
        client, session = make_public_client([(204, None, {})])

        client.issues.delete_label("o", "r", "../../../../orgs/acme/members/victim")

        self.assertEqual(session.last_call.path, "/repos/o/r/labels/..%2F..%2F..%2F..%2Forgs%2Facme%2Fmembers%2Fvictim")
        return

    def test_myt439_schemaobject_body_is_serialised(self) -> None:
        client, session = make_public_client([(204, None, {})])

        client.actions.set_allowed_actions_repository("o", "r", SelectedActions(github_owned_allowed=True))

        self.assertEqual(session.last_call.body, {"github_owned_allowed": True})
        return

    def test_myt442_release_asset_bytes_are_uploaded_to_the_uploads_host(self) -> None:
        client, session = make_public_client([(201, {"id": 1, "name": "a.zip"}, {})])

        client.repos.upload_release_asset("o", "r", 1, "a.zip", data=b"\x00\x01asset")

        call = session.last_call
        self.assertTrue(call.url.startswith("https://uploads.github.com/repos/o/r/releases/1/assets"), call.url)
        self.assertEqual(call.body, b"\x00\x01asset")
        self.assertEqual(call.headers.get("Content-Type"), "application/octet-stream")
        return

    def test_myt605_spec_defaults_are_not_sent(self) -> None:
        client, session = make_public_client([(200, [], {})])

        client.repos.list_for_authenticated_user()

        self.assertEqual(session.last_call.query, {"per_page": "30", "page": "1"})
        return

    def test_myt884_bool_query_values_are_lowercase(self) -> None:
        client, session = make_public_client([(200, [], {})])

        client.activity.list_notifications_for_authenticated_user(all=True)

        self.assertEqual(session.last_call.query.get("all"), "true", session.last_call.url)
        return

    def test_myt783_constructor_accepts_headers_and_verify_certificate(self) -> None:
        client = GithubPublicRestClient("ghe.example.test", make_token_credential(),
                                        headers={"X-GitHub-Api-Version": "2022-11-28"},
                                        verify_certificate=False)

        self.assertFalse(client._verify_certificate)
        self.assertEqual(client._headers.get("X-GitHub-Api-Version"), "2022-11-28")
        return


class PagingAndRuntimeRegressionTests(unittest.TestCase):
    """
        MYT-870 (Link-header pagination) and MYT-786 (a group outliving its client).
    """

    def test_myt870_link_header_list_returns_a_paged_list(self) -> None:
        link = '<https://api.github.test/repositories/1/git/matching-refs/tags/v?page=2>; rel="next"'
        refs = [{"ref": "refs/tags/v1", "node_id": "n", "url": "u", "object": {"type": "commit", "sha": "a", "url": "u"}}]
        client, session = make_public_client([(200, refs, {"Link": link})])

        found = client.git.list_matching_refs("o", "r", "tags/v")

        self.assertIsInstance(found, PagedList)
        self.assertEqual(len(found), 1)
        return

    def test_myt786_group_outliving_its_client_raises_semantic_error(self) -> None:
        client, session = make_public_client([(200, {"resources": {}, "rate": {}}, {})])
        group = client.rate_limit
        del client
        gc.collect()

        with self.assertRaises(SemanticError):
            group.get()
        return


class WireNameRegressionTests(unittest.TestCase):
    """
        MYT-787: a property whose JSON key is not its Python name ('_links',
        'usageItems', 'scimType', 'from') carries the key as Field(wire_name=),
        so from_dict reads it and to_dict writes it back.
    """

    # The 21 renamed properties of the checked-in spec, by JSON key.
    EXPECTED_WIRE_NAME_COUNTS = {"_links": 17, "usageItems": 2, "scimType": 1, "from": 1}

    def _renamed_properties(self) -> List[Tuple[type, str, str]]:
        found: List[Tuple[type, str, str]] = []

        for module_info in pkgutil.iter_modules(github_schemas.__path__):
            module = importlib.import_module(github_schemas.__name__ + "." + module_info.name)
            for _, schema_class in inspect.getmembers(module, inspect.isclass):
                if not issubclass(schema_class, SchemaObject) or schema_class.__module__ != module.__name__:
                    continue
                # The class's own fields only, so an inherited field is counted once.
                for field_name, field in schema_class.__dict__.items():
                    wire_name = getattr(field, "wire_name", None)
                    if wire_name is not None:
                        found.append((schema_class, field_name, wire_name))

        return found

    def test_myt787_links_wire_name_maps_to_field(self) -> None:
        # Verifier repro (verification/.../test_github_public_defects.py).
        payload = {"name": "main", "commit": {"sha": "a"}, "_links": {"html": "h", "self": "s"},
                   "protected": False, "protection": {}, "protection_url": "u"}

        branch = BranchWithProtection.from_dict(payload)

        self.assertEqual(branch.links, {"html": "h", "self": "s"})
        self.assertIn("_links", branch.to_dict())
        self.assertNotIn("links", branch.to_dict())
        return

    def test_myt787_exactly_the_21_renamed_properties_carry_a_wire_name(self) -> None:
        counts: Dict[str, int] = {}
        for _, _, wire_name in self._renamed_properties():
            counts[wire_name] = counts.get(wire_name, 0) + 1

        self.assertEqual(counts, self.EXPECTED_WIRE_NAME_COUNTS)
        return

    def test_myt787_every_renamed_property_round_trips(self) -> None:
        for schema_class, field_name, wire_name in self._renamed_properties():
            with self.subTest(schema=schema_class.__name__, field=field_name, wire_name=wire_name):
                # Every field of the schema, keyed as on the wire, each with its own value.
                payload: Dict[str, Any] = {}
                for nxt_name, nxt_field in schema_class._fields.items():
                    nxt_key = nxt_field.wire_name if nxt_field.wire_name is not None else nxt_name
                    payload[nxt_key] = "value-of-" + nxt_key

                found = schema_class.from_dict(payload)

                self.assertEqual(getattr(found, field_name), "value-of-" + wire_name)
                # Same keys (the JSON key, not the Python name) and same values.
                self.assertEqual(found.to_dict(), payload)
        return


class ReauthenticationStatusTests(unittest.TestCase):
    """
        GitHub answers 403 for rate limits, so only a 401 discards the session
        and re-authenticates (AUTHENTICATION_FAILURE_STATUSES = (401,)).
    """

    def _install_fake_authenticate(self, client: GithubPublicRestClient, sessions: List[FakeSession]) -> List[FakeSession]:
        installed: List[FakeSession] = []

        def fake_authenticate() -> None:
            session = sessions.pop(0)
            installed.append(session)
            client._session = session
            return

        client.authenticate = fake_authenticate
        return installed

    def test_rate_limit_403_is_raised_without_reauthenticating(self) -> None:
        headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"}
        client, session = make_public_client([(403, {"message": "API rate limit exceeded"}, headers)])
        installed = self._install_fake_authenticate(client, [FakeSession([(200, {"id": 1}, {})])])

        with self.assertRaises(HttpForbiddenError):
            client.repos.get("octocat", "Hello-World")

        self.assertEqual(len(session.calls), 1)
        self.assertEqual(installed, [])
        return

    def test_401_reauthenticates_once_and_resends(self) -> None:
        client, session = make_public_client([(401, {"message": "Bad credentials"}, {})])
        fresh = FakeSession([(200, {"id": 1, "name": "Hello-World"}, {})])
        installed = self._install_fake_authenticate(client, [fresh])

        found = client.repos.get("octocat", "Hello-World")

        self.assertEqual(installed, [fresh])
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(len(fresh.calls), 1)
        self.assertEqual(found.name, "Hello-World")
        return


if __name__ == "__main__":
    unittest.main()
