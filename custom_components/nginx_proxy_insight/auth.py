"""Isolate upstream bearer credentials and NPMplus signed session cookies."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from http.cookies import SimpleCookie

from .models import NPMPLUS, InvalidResponse, object_value, string, timestamp

SESSION_COOKIE = "__Host-Http-token"
_COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+")
# RFC 6265 cookie octets: no whitespace, quotes, semicolon, comma or backslash.


@dataclass(frozen=True, slots=True)
class SessionCredential:
    """A credential local to one API client, never serialized or logged."""

    value: str = field(repr=False)
    expires: datetime
    product: str

    @classmethod
    def from_response(
        cls, payload: object, cookies: SimpleCookie, product: str
    ) -> "SessionCredential":
        data = object_value(payload)
        if product == NPMPLUS:
            cookie = cookies.get(SESSION_COOKIE)
            if (
                cookie is None
                or not cookie["secure"]
                or not cookie["httponly"]
                or cookie["domain"]
                or cookie["path"] != "/"
                or not _COOKIE_VALUE.fullmatch(cookie.value)
            ):
                raise InvalidResponse("Missing or invalid secure API session cookie")
            value = cookie.value
        else:
            value = string(data.get("token"))
        return cls(value, timestamp(data.get("expires")), product)

    def request_headers(self) -> dict[str, str]:
        if self.product == NPMPLUS:
            return {"Cookie": f"{SESSION_COOKIE}={self.value}"}
        return {"Authorization": f"Bearer {self.value}"}


def cleared_session(cookies: SimpleCookie) -> bool:
    """NPMplus explicitly clears the session on rejected JWT authentication."""
    cookie = cookies.get(SESSION_COOKIE)
    return cookie is not None and not cookie.value
