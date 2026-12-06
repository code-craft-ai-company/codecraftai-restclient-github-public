"""
    .. module:: githubrestclientbase
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Github REST client base with token and basic auth support.
    
    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""


from __future__ import annotations

import json
import logging

from base64 import b64encode
from http import HTTPStatus
from typing import Dict, Optional, Union

from requests import Response, Session

from ccai.errors.exceptions import ConfigurationError
from ccai.errors.raising import format_http_error_message, raise_for_http_status

from ccai.credentials.basecredential import BaseCredential
from ccai.credentials.basiccredential import BasicCredential
from ccai.credentials.githubappcredential import GithubAppCredential

from ccai.restclient.base.aspectsrest import AspectsRest, DEFAULT_REST_ASPECTS
from ccai.restclient.base.restclientbase import RestClientBase

from ccai.credentials.githubtokencredential import GithubTokenCredential

from ccai.restclient.github.public.githuberrors import (
    GithubRateLimitForbiddenError,
    GithubRateLimitTooManyRequestsError,
    RATE_LIMIT_REMAINING_HEADER,
    RETRY_AFTER_HEADER,
)


class GithubRestClientBase(RestClientBase):
    """
        The :class:`GithubRestClientBase` object provides GitHub specific authentication
        logic for both password based and token based credentials.
    """

    # GitHub answers 403 for rate limiting and for missing permissions as well as for bad credentials, so
    # only a 401 discards the session and re-authenticates; a rate-limited call is not sent twice.
    AUTHENTICATION_FAILURE_STATUSES = (HTTPStatus.UNAUTHORIZED,)

    # The words GitHub puts in the message of a rate-limit answer ("API rate limit exceeded ...",
    # "You have exceeded a secondary rate limit ...").
    RATE_LIMIT_MESSAGE_MARKER = b"rate limit"

    # The most characters of GitHub's top-level ``message`` field that go into an error message.
    # GitHub documents it as a short status string ("Validation Failed", "Not Found"); anything
    # longer is cut so a misbehaving server or proxy cannot put a whole document in the message.
    API_MESSAGE_MAX_LENGTH = 300

    # What a caller can construct the client with, named in the error for a credential it cannot use.
    SUPPORTED_CREDENTIALS_DESCRIPTION = (
        "BasicCredential (username and password), GithubTokenCredential (token), or a credential "
        "exposing a 'token' or 'access_token' attribute"
    )

    def __init__(self, host: str, credential: BaseCredential, port: Optional[int] = None, scheme: Optional[str] = "https", headers: Optional[Dict[str, str]] = None, verify_certificate: Optional[bool] = None, aspects: AspectsRest = DEFAULT_REST_ASPECTS):
        """
            Initialize the GitHub REST client base.

            :param host: Hostname for the REST service.
            :param credential: Credential used for authentication.
            :param port: Optional port for the service.
            :param scheme: URL scheme, default is ``https``.
            :param headers: Optional default headers applied to every request.
            :param verify_certificate: Optional flag to enable or disable TLS verification.
            :param aspects: Default REST aspects.

            :returns: None
        """
        super().__init__(host, credential, port, scheme=scheme, headers=headers, verify_certificate=verify_certificate, aspects=aspects)
        self._headers.setdefault("Accept", "application/vnd.github.v3+json")
        return

    def authenticate(self):
        """
            Authenticate with GitHub using the provided credential.

            :raises: ConfigurationError for a :class:`GithubAppCredential`; GitHub App authentication
                     is not implemented.
            :raises: RuntimeError if the credential type is not supported.
        """
        credential = self._credential
        headers = self._build_auth_headers(credential)

        session = Session()
        session.verify = self._verify_certificate

        if headers:
            session.headers.update(headers)

        self._session = session
        return

    def _build_auth_headers(self, credential: BaseCredential) -> Dict[str, str]:
        """
            Build the Authorization header for the given credential.

            :param credential: The credential used to authenticate.

            :returns: Dictionary containing Authorization header.
            :raises: ConfigurationError for a :class:`GithubAppCredential`; the GitHub App flow (a
                     signed JWT exchanged for an installation token) is not implemented.
            :raises: RuntimeError if the credential type is not supported.
        """
        if isinstance(credential, GithubAppCredential):
            errmsg = (
                f"The GitHub REST client cannot authenticate with the GithubAppCredential '{credential.identifier}': "
                "GitHub App authentication is not implemented. "
                f"Supported credentials: {self.SUPPORTED_CREDENTIALS_DESCRIPTION}."
            )
            raise ConfigurationError(errmsg)

        if isinstance(credential, BasicCredential):
            return self._build_basic_auth_headers(credential.username, credential.password)

        if GithubTokenCredential is not None and isinstance(credential, GithubTokenCredential):
            token_value = getattr(credential, "token", None)
            if token_value:
                return self._build_token_auth_headers(token_value)

        token_value = self._get_token_value(credential)
        if token_value:
            return self._build_token_auth_headers(token_value)

        username = getattr(credential, "username", None)
        password = getattr(credential, "password", None)
        if username is not None and password is not None:
            return self._build_basic_auth_headers(username, password)

        errmsg = f"Unsupported credential type '{type(credential).__name__}' for GitHub authentication."
        raise RuntimeError(errmsg)

    def _build_basic_auth_headers(self, username: str, password: str) -> Dict[str, str]:
        authbytes = f"{username}:{password}".encode("utf-8")
        passwd_encoded = b64encode(authbytes).decode("utf-8")
        return {
            "Content-Type": "application/json",
            "Authorization": f"Basic {passwd_encoded}"
        }

    def _build_token_auth_headers(self, token_value: str) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token_value}"
        }

    def _is_rate_limited(self, resp: Response) -> bool:
        """
            Decides whether a response is one of GitHub's rate-limit answers: a 429, or a 403 that
            carries ``Retry-After``, reports ``X-RateLimit-Remaining: 0`` or says "rate limit" in its
            body.  Any other 403 is a permission failure.

            :param resp: The response received.

            :returns: ``True`` when the response reports a primary or a secondary rate limit.
        """
        rtnval = False

        found_status = resp.status_code
        if found_status == HTTPStatus.TOO_MANY_REQUESTS:
            rtnval = True
        elif found_status == HTTPStatus.FORBIDDEN:
            headers = resp.headers
            remaining = headers.get(RATE_LIMIT_REMAINING_HEADER)
            if headers.get(RETRY_AFTER_HEADER) is not None:
                rtnval = True
            elif remaining is not None and str(remaining).strip() == "0":
                rtnval = True
            else:
                resp_content = resp.content
                if resp_content and self.RATE_LIMIT_MESSAGE_MARKER in resp_content.lower():
                    rtnval = True

        return rtnval

    def _api_error_message(self, resp_body: Optional[str]) -> Optional[str]:
        """
            Reads GitHub's documented top-level ``message`` field from an error response body, a
            short status string defined by the API such as "Validation Failed" or "Not Found".
            Nothing else from the body is returned: the ``errors`` items can echo the values the
            caller submitted.

            :param resp_body: The response body text.

            :returns: The message with its whitespace collapsed to single spaces and cut to
                      :attr:`API_MESSAGE_MAX_LENGTH` characters, or ``None`` when the body is not a
                      JSON object with a non-empty string ``message``.
        """
        rtnval: Optional[str] = None

        decoded = None
        if resp_body:
            try:
                decoded = json.loads(resp_body)
            except ValueError:
                decoded = None

        if isinstance(decoded, dict):
            api_message = decoded.get("message")
            if isinstance(api_message, str):
                api_message = " ".join(api_message.split())
                if len(api_message) > self.API_MESSAGE_MAX_LENGTH:
                    api_message = api_message[:self.API_MESSAGE_MAX_LENGTH] + "..."
                if api_message:
                    rtnval = api_message

        return rtnval

    def _raise_for_unexpected_status(self, resp: Response, call_url: str, context_msg: Union[str, None],
                                     logger: logging.Logger):
        """
            Logs and raises the error for a response whose status is not one of the expected codes.

            The raised error carries the response on ``status_code``, ``headers`` and ``body``, as the
            shared base's errors do, so ``ccai.errors.raising.retry_after_seconds(error)`` and
            ``error.headers["X-RateLimit-Reset"]`` work on it.  A rate-limited response raises a
            :class:`GithubRateLimitError`, still an instance of the :class:`HttpForbiddenError` (403)
            or :class:`HttpTooManyRequestsError` (429) raised for that status, which also exposes the
            parsed ``X-RateLimit-*`` values.  The client itself does not wait or re-send (D31).

            The log line holds only the status, the reason phrase, the URL and the context (D55).
            The error message holds the same, with GitHub's top-level ``message`` field (for example
            "Validation Failed") in place of the reason phrase when the body has one.  The rest of the
            body (the ``errors`` items can echo submitted values) and the headers are only on the
            error's ``body`` and ``headers``.  An unexpected status below 300 is raised by the shared
            base.

            :param resp: The response with the unexpected status.
            :param call_url: The URL of the call.
            :param context_msg: Context message for error reporting.
            :param logger: The logger to report the error on.

            :raises: :class:`GithubRateLimitForbiddenError` or :class:`GithubRateLimitTooManyRequestsError`
                     for a rate-limited response, otherwise the typed HTTP error for the status (or the
                     shared base's error for a status below 300).
        """
        found_status = resp.status_code

        if found_status < 300:
            super()._raise_for_unexpected_status(resp, call_url, context_msg, logger)
            return

        # resp.text reads the body once; requests keeps it, so a stream is never read a second time.
        resp_headers = resp.headers
        resp_body = resp.text

        status_reason = self._status_reason(resp)
        logmsg = format_http_error_message(found_status, status_reason, call_url, context=context_msg)
        logger.error(logmsg)

        error_text = self._api_error_message(resp_body)
        if error_text is None:
            error_text = status_reason

        if self._is_rate_limited(resp):
            errmsg = format_http_error_message(found_status, error_text, call_url, context=context_msg)

            error_type = GithubRateLimitForbiddenError
            if found_status == HTTPStatus.TOO_MANY_REQUESTS:
                error_type = GithubRateLimitTooManyRequestsError

            raise error_type(errmsg, headers=resp_headers, status_code=found_status, body=resp_body)

        raise_for_http_status(found_status, error_text, call_url, context=context_msg,
                              headers=resp_headers, body=resp_body)
        return

    def _get_token_value(self, credential: BaseCredential) -> Optional[str]:
        token_value = getattr(credential, "token", None)
        if token_value:
            return token_value

        token_value = getattr(credential, "access_token", None)
        if token_value:
            return token_value

        return None
