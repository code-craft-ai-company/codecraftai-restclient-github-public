==================================================
Code Craft AI RestClient GitHub (Public)
==================================================

The ``codecraftai-restclient-github-public`` package is the GitHub public-API REST client for the ccai suite. It is built on top of ``codecraftai-restclient-base`` and provides a typed, schema-driven client with coverage for the public surface of the GitHub REST API — including actions, apps, billing, code scanning, codespaces, copilot, dependabot, issues, and the rest of the well-known endpoint families.

Highlights
==========

- ``GithubRestClientBase`` as the top-level client for GitHub's public API.
- Generated schema catalogue under ``public/schemas/`` modelling each GitHub resource with ``SchemaObject``/``SchemaField`` bindings.
- Endpoint groupings under ``public/groups/`` covering actions, apps, billing, code scanning, codespaces, copilot, dependabot, issues, and more.
- ``GithubRestClientGenerator`` under ``public/generation/`` to regenerate schema and group modules from the GitHub OpenAPI spec.
- Token (``GithubTokenCredential``) and basic (``BasicCredential``) authentication via ``codecraftai-credentials``. GitHub App authentication is not implemented: a ``GithubAppCredential`` raises ``ConfigurationError`` naming the supported credential types.
- Every HTTP error the client raises carries the response on ``status_code``, ``headers`` and ``body``, so ``ccai.errors.raising.retry_after_seconds(error)`` and ``error.headers["X-RateLimit-Reset"]`` work on it. A rate-limited answer (403 or 429) raises ``GithubRateLimitError`` (still an ``HttpForbiddenError`` / ``HttpTooManyRequestsError``), which also exposes the parsed ``rate_limit_limit``, ``rate_limit_remaining``, ``rate_limit_reset``, ``rate_limit_used`` and ``rate_limit_resource`` (``retry_after`` and ``rate_limit_headers`` are deprecated); the client does not back off or re-send on its own.
- Error messages hold the status, GitHub's top-level ``message`` (for example "Validation Failed"; the reason phrase when there is none), the URL and the context. The rest of the body (the ``errors`` items can echo submitted values) and the headers are only on ``error.body`` / ``error.headers``; the error log line holds the status, reason phrase, URL and context only.

Repository Structure
====================

- ``development/`` - Runtime environment scripts.
- ``repository-setup/`` - Repository homing and setup scripts.
- ``source/packages/`` - Package source code.
- ``source/testroots/testbase/`` - TestBase test roots.
- ``userguide/`` - Standards, conventions, and documentation.

Environment Setup
=================

When working in a Codex container:

.. code-block:: bash

   ./development/setup-agent-container

For local development:

.. code-block:: bash

   ./repository-setup/rehome-repository
   ./development/setup-environment

Running Tests
=============

Activate the virtual environment:

.. code-block:: bash

   source .venv/bin/activate

Run TestBase tests (when test roots are populated):

.. code-block:: bash

   testbase testing run --root source/testroots/testbase --includes=ccai --output=./.output

Standards and Conventions
=========================

- Naming conventions: ``userguide/10-02-naming-conventions.rst``
- Code organization: ``userguide/10-01-code-organization.rst``
- Coding standards: ``userguide/10-00-coding-standards.rst``

Additional Resources
====================

- User guide entry point: ``userguide/userguide.rst``
