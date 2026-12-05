"""
    .. module:: githubrestclientbase
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Github REST client base with token and basic auth support.
    
    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""


from __future__ import annotations

import logging

from base64 import b64encode
from http import HTTPStatus
from typing import Dict, Optional, Union

from requests import Response, Session

from ccai.errors.exceptions import ConfigurationError
from ccai.errors.raising import format_http_error_message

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

    def _raise_for_unexpected_status(self, resp: Response, call_url: str, context_msg: Union[str, None],
                                     logger: logging.Logger):
        """
            Logs and raises the error for a response whose status is not one of the expected codes.
            A rate-limited response raises a :class:`GithubRateLimitError` that carries the
            ``Retry-After`` and ``X-RateLimit-*`` values GitHub sent, so the caller can decide when to
            send again; the client itself does not wait or re-send.  The error is still an instance of
            the :class:`HttpForbiddenError` (403) or :class:`HttpTooManyRequestsError` (429) raised for
            that status, with the same message.  Every other response is raised by the shared base.

            :param resp: The response with the unexpected status.
            :param call_url: The URL of the call.
            :param context_msg: Context message for error reporting.
            :param logger: The logger to report the error on.

            :raises: :class:`GithubRateLimitForbiddenError` or :class:`GithubRateLimitTooManyRequestsError`
                     for a rate-limited response, otherwise the error the shared base raises.
        """
        if self._is_rate_limited(resp):
            found_status = resp.status_code

            errmsg = format_http_error_message(found_status, resp.content, call_url, context=context_msg)
            logger.error(errmsg)

            error_type = GithubRateLimitForbiddenError
            if found_status == HTTPStatus.TOO_MANY_REQUESTS:
                error_type = GithubRateLimitTooManyRequestsError

            raise error_type(errmsg, headers=resp.headers)

        super()._raise_for_unexpected_status(resp, call_url, context_msg, logger)
        return

    def _get_token_value(self, credential: BaseCredential) -> Optional[str]:
        token_value = getattr(credential, "token", None)
        if token_value:
            return token_value

        token_value = getattr(credential, "access_token", None)
        if token_value:
            return token_value

        return None
