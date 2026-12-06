"""
    .. module:: githuberrors
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Typed errors raised by the GitHub REST client for rate-limited responses.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""


__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


import warnings

from typing import Any, Dict, Mapping, Optional

from ccai.errors.exceptions import HttpForbiddenError, HttpResponse4xxError, HttpTooManyRequestsError


RETRY_AFTER_HEADER = "Retry-After"

RATE_LIMIT_HEADER_PREFIX = "x-ratelimit-"

RATE_LIMIT_LIMIT_HEADER = "X-RateLimit-Limit"
RATE_LIMIT_REMAINING_HEADER = "X-RateLimit-Remaining"
RATE_LIMIT_RESET_HEADER = "X-RateLimit-Reset"
RATE_LIMIT_RESOURCE_HEADER = "X-RateLimit-Resource"
RATE_LIMIT_USED_HEADER = "X-RateLimit-Used"


def _pick_rate_limit_headers(headers: Optional[Mapping[str, str]]) -> Dict[str, str]:
    """
        Picks the rate-limit headers (``Retry-After`` and every ``X-RateLimit-*``) out of the
        headers of a response.

        :param headers: The response headers, or ``None``.

        :returns: The rate-limit headers found, keyed by the lower-case header name.
    """
    rtnval: Dict[str, str] = {}

    if headers is not None:
        for header_name, header_value in headers.items():
            lower_name = header_name.lower()
            if lower_name == RETRY_AFTER_HEADER.lower() or lower_name.startswith(RATE_LIMIT_HEADER_PREFIX):
                rtnval[lower_name] = header_value

    return rtnval


def collect_rate_limit_headers(headers: Optional[Mapping[str, str]]) -> Dict[str, str]:
    """
        Picks the rate-limit headers (``Retry-After`` and every ``X-RateLimit-*``) out of the
        headers of a response.

        .. deprecated:: 1.4.0
            Every error the client raises for an unexpected status now carries the response headers
            on ``error.headers`` (looked up without regard to case, for example
            ``error.headers["X-RateLimit-Reset"]``); read them there.

        :param headers: The response headers, or ``None``.

        :returns: The rate-limit headers found, keyed by the lower-case header name.
    """
    warnmsg = (
        "collect_rate_limit_headers is deprecated; read the response headers from error.headers "
        "(for example error.headers['X-RateLimit-Reset'])."
    )
    warnings.warn(warnmsg, DeprecationWarning, stacklevel=2)

    rtnval = _pick_rate_limit_headers(headers)
    return rtnval


class GithubRateLimitError(HttpResponse4xxError):
    """
        Raised when GitHub answers a call with a rate-limit response (a primary or a secondary rate
        limit).  The error carries what GitHub said about when the call may be sent again; the client
        does not wait or re-send on its own, that decision belongs to the caller.

        The concrete error is :class:`GithubRateLimitForbiddenError` for a 403 answer and
        :class:`GithubRateLimitTooManyRequestsError` for a 429 answer, so it is still an instance of
        the :class:`HttpForbiddenError` / :class:`HttpTooManyRequestsError` raised for that status.

        Like every HTTP error raised through ``ccai.errors.raising.raise_for_http_status``, it
        carries the response on ``status_code``, ``headers`` and ``body``, so
        ``ccai.errors.raising.retry_after_seconds(error)`` works on it and GitHub's rate-limit
        headers can be read from ``error.headers`` (for example ``error.headers["X-RateLimit-Reset"]``;
        the client passes the response's case-insensitive headers).  The headers and the body stay
        out of the error message.

        :ivar status_code: The response status code (403 or 429), or ``None``.
        :ivar headers: The response headers, or ``None``.
        :ivar body: The response body text, or ``None``.
        :ivar rate_limit_limit: Requests allowed in the current window (``X-RateLimit-Limit``), or ``None``.
        :ivar rate_limit_remaining: Requests left in the current window (``X-RateLimit-Remaining``), or ``None``.
        :ivar rate_limit_reset: UTC epoch seconds at which the window resets (``X-RateLimit-Reset``), or ``None``.
        :ivar rate_limit_used: Requests made in the current window (``X-RateLimit-Used``), or ``None``.
        :ivar rate_limit_resource: The rate-limit resource the call counted against
                                   (``X-RateLimit-Resource``), or ``None``.

        Deprecated since 1.4.0: :attr:`retry_after` (use ``retry_after_seconds(error)``, which also
        reads an HTTP-date) and :attr:`rate_limit_headers` (use ``error.headers``).
    """

    def __init__(self, message: str, *, headers: Optional[Mapping[str, str]] = None,
                 status_code: Optional[int] = None, body: Optional[Any] = None):
        """
            Initializes the error from the message and the rate-limited response.

            :param message: The formatted HTTP error message.  It must not hold the response body or
                            headers.
            :param headers: The headers of the response, kept as ``headers``.
            :param status_code: The status code of the response, kept as ``status_code``.
            :param body: The body of the response, kept as ``body``.
        """
        super().__init__(message)

        self.status_code = status_code
        self.headers = headers
        self.body = body

        self._rate_limit_headers: Dict[str, str] = _pick_rate_limit_headers(headers)

        self.rate_limit_limit: Optional[int] = self._header_as_int(RATE_LIMIT_LIMIT_HEADER)
        self.rate_limit_remaining: Optional[int] = self._header_as_int(RATE_LIMIT_REMAINING_HEADER)
        self.rate_limit_reset: Optional[int] = self._header_as_int(RATE_LIMIT_RESET_HEADER)
        self.rate_limit_used: Optional[int] = self._header_as_int(RATE_LIMIT_USED_HEADER)
        self.rate_limit_resource: Optional[str] = self._rate_limit_headers.get(RATE_LIMIT_RESOURCE_HEADER.lower())
        return

    @property
    def rate_limit_headers(self) -> Dict[str, str]:
        """
            The ``Retry-After`` and ``X-RateLimit-*`` response headers exactly as GitHub sent them,
            keyed by the lower-case header name.

            .. deprecated:: 1.4.0
                Read the response headers from :attr:`headers` instead.
        """
        warnmsg = "GithubRateLimitError.rate_limit_headers is deprecated; read error.headers instead."
        warnings.warn(warnmsg, DeprecationWarning, stacklevel=2)
        return self._rate_limit_headers

    @property
    def retry_after(self) -> Optional[int]:
        """
            Seconds to wait before sending again (``Retry-After`` as a whole number), or ``None``.

            .. deprecated:: 1.4.0
                Use ``ccai.errors.raising.retry_after_seconds(error)``, which also reads a
                ``Retry-After`` given as an HTTP-date.
        """
        warnmsg = (
            "GithubRateLimitError.retry_after is deprecated; use "
            "ccai.errors.raising.retry_after_seconds(error) instead."
        )
        warnings.warn(warnmsg, DeprecationWarning, stacklevel=2)

        rtnval = self._header_as_int(RETRY_AFTER_HEADER)
        return rtnval

    def _header_as_int(self, header_name: str) -> Optional[int]:
        """
            Reads a rate-limit header as a whole number.

            :param header_name: The name of the header.

            :returns: The value, or ``None`` when the header is absent or is not a whole number (the
                      text GitHub sent stays available in :attr:`headers`).
        """
        rtnval: Optional[int] = None

        header_value = self._rate_limit_headers.get(header_name.lower())
        if header_value is not None:
            stripped_value = str(header_value).strip()
            if stripped_value.isdecimal():
                rtnval = int(stripped_value)

        return rtnval


class GithubRateLimitForbiddenError(GithubRateLimitError, HttpForbiddenError):
    """
        Raised when GitHub answers a call with a 403 rate-limit response.
    """


class GithubRateLimitTooManyRequestsError(GithubRateLimitError, HttpTooManyRequestsError):
    """
        Raised when GitHub answers a call with a 429 rate-limit response.
    """
