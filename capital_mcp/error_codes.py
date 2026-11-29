"""Every error code a client can receive: the SDK's codes plus the server's own.

One place collects them so the frozen snapshot test and the wiki generator
cannot drift apart.
"""

from __future__ import annotations

# Codes this server produces itself that are not SDK ``ErrorCode`` values.
# ``INVALID_REQUEST`` is also raised locally but is already an SDK code.
SERVER_ERROR_CODES: tuple[str, ...] = ("INVALID_DURATION",)


def sdk_error_codes() -> list[str]:
    """The SDK's ``ErrorCode`` values, in declaration order."""
    from capital_cli.core.errors import ErrorCode

    return [v for k, v in vars(ErrorCode).items() if k.isupper() and isinstance(v, str)]


def all_error_codes() -> list[str]:
    """SDK codes followed by the server-only codes, without duplicates."""
    codes = sdk_error_codes()
    codes += [c for c in SERVER_ERROR_CODES if c not in codes]
    return codes
