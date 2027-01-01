"""Validated, explicitly allowlisted Nginx Proxy Manager API data."""

from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from hashlib import sha256

NPM = "npm"
NPMPLUS = "npmplus"


class InvalidResponse(Exception):
    """The API returned data that cannot safely be interpreted."""


def object_value(value: object) -> dict:
    """Return a JSON object or reject the response without logging its content."""
    if not isinstance(value, dict):
        raise InvalidResponse("Expected an object")
    return value


def integer(value: object, minimum: int, maximum: int | None = None) -> int:
    """Require an actual integer, not a coerced string or boolean."""
    if (
        type(value) is not int
        or value < minimum
        or (maximum is not None and value > maximum)
    ):
        raise InvalidResponse("Invalid integer field")
    return value


def string(value: object) -> str:
    """Require a string."""
    if not isinstance(value, str) or not value:
        raise InvalidResponse("Invalid string field")
    return value


def optional_string(value: object) -> str | None:
    """Preserve missing data as unknown."""
    return None if value is None else string(value)


def optional_integer(
    value: object, minimum: int, maximum: int | None = None
) -> int | None:
    """Preserve missing numeric data as unknown."""
    return None if value is None else integer(value, minimum, maximum)


def optional_boolean(value: object) -> bool | None:
    """Accept booleans and exact database boolean representations."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    raise InvalidResponse("Invalid boolean field")


def domains(value: object) -> tuple[str, ...] | None:
    """Keep the original domain list without inventing a host name."""
    if value is None:
        return None
    if not isinstance(value, list):
        raise InvalidResponse("Invalid domain list")
    return tuple(string(item) for item in value)


def timestamp(value: object) -> datetime:
    """Parse an API ISO timestamp with an explicit time zone."""
    if not isinstance(value, str):
        raise InvalidResponse("Invalid timestamp")
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise InvalidResponse("Invalid timestamp") from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise InvalidResponse("Timestamp has no time zone")
    return result


def certificate_timestamp(
    value: object, *, source_timezone: tzinfo | None = UTC
) -> datetime | None:
    """Resolve the exact SQL datetime using a known source zone, never a guess.

    NPM writes UTC; NPMplus writes the container's local time. If that zone
    is unknown or a DST transition makes the local time ambiguous/nonexistent,
    preserve the certificate inventory but leave the expiry unknown.
    """
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            pass
        else:
            if (
                parsed.tzinfo is None
                and parsed.isoformat(sep=" ", timespec="seconds") == value
            ):
                if source_timezone is None:
                    return None
                candidates = set()
                for fold in (0, 1):
                    local = parsed.replace(tzinfo=source_timezone, fold=fold)
                    utc = local.astimezone(UTC)
                    if utc.astimezone(source_timezone).replace(tzinfo=None) == parsed:
                        candidates.add(utc)
                return candidates.pop() if len(candidates) == 1 else None
    return timestamp(value)


@dataclass(frozen=True, slots=True)
class Health:
    """Public NPM API health; not a proxy or upstream connectivity check."""

    status: str
    setup: bool | None
    version: str | None
    product: str = NPM
    password_login: bool | None = None

    @property
    def product_name(self) -> str:
        return "NPMplus" if self.product == NPMPLUS else "Nginx Proxy Manager"

    @property
    def supports_coupled_controls(self) -> bool:
        """Only deployment-tested upstream versions may change activation."""
        return self.product == NPM and self.version == "2.17.1"

    @property
    def supports_certificate_renewal(self) -> bool:
        """Only enable renewal for the upstream contracts checked by this project."""
        return (self.product, self.version) in (
            (NPM, "2.17.1"),
            (NPMPLUS, "2026-12-19-r1-2587d0b-2.15.1"),
        )

    @classmethod
    def from_json(cls, value: object) -> "Health":
        data = object_value(value)
        version = None
        product = NPM
        password_login = None
        raw_version = data.get("version")
        if isinstance(raw_version, str):
            # NPMplus exposes a version string and explicit auth capabilities.
            if (
                type(data.get("password")) is not bool
                or type(data.get("oidc")) is not bool
            ):
                raise InvalidResponse("Unrecognized server health response")
            product = NPMPLUS
            version = string(raw_version)
            password_login = data["password"]
        elif raw_version is not None:
            components = object_value(raw_version)
            version = ".".join(
                str(integer(components.get(key), 0))
                for key in ("major", "minor", "revision")
            )
        return cls(
            status=string(data.get("status")),
            setup=optional_boolean(data.get("setup")),
            version=version,
            product=product,
            password_login=password_login,
        )


@dataclass(frozen=True, slots=True)
class ProxyHost:
    """Configured proxy host; nginx_online is reported by NPM only."""

    id: int
    domain_names: tuple[str, ...] | None
    forward_host: str | None
    forward_port: int | None
    forward_scheme: str | None
    enabled: bool | None
    nginx_online: bool | None
    certificate_id: int | None

    @classmethod
    def from_json(cls, value: object, *, product: str = NPM) -> "ProxyHost":
        data = object_value(value)
        meta = data.get("meta")
        if meta is not None:
            meta = object_value(meta)
        scheme = optional_string(data.get("forward_scheme"))
        schemes = ("http", "https", "path", "empty", "grpc", "grpcs")
        if scheme is not None and scheme not in (
            schemes if product == NPMPLUS else schemes[:2]
        ):
            raise InvalidResponse("Invalid forward scheme")
        forward_host = data.get("forward_host")
        if product == NPMPLUS and forward_host == "":
            forward_host = None
        return cls(
            id=integer(data.get("id"), 1),
            domain_names=domains(data.get("domain_names")),
            forward_host=optional_string(forward_host),
            forward_port=optional_integer(data.get("forward_port"), 1, 65535),
            forward_scheme=scheme,
            enabled=optional_boolean(data.get("enabled")),
            nginx_online=optional_boolean(
                meta.get("nginx_online") if meta is not None else None
            ),
            certificate_id=optional_integer(data.get("certificate_id"), 0),
        )


@dataclass(frozen=True, slots=True)
class RedirectionHost:
    """Allowlisted redirection configuration from the NPM API."""

    id: int
    domain_names: tuple[str, ...] | None
    forward_domain_name: str | None
    forward_scheme: str | None
    forward_http_code: int | None
    preserve_path: bool | None
    enabled: bool | None
    nginx_online: bool | None
    certificate_id: int | None

    @classmethod
    def from_json(cls, value: object, *, product: str = NPM) -> "RedirectionHost":
        data = object_value(value)
        meta = data.get("meta")
        if meta is not None:
            meta = object_value(meta)
        scheme = optional_string(data.get("forward_scheme"))
        if product == NPMPLUS and scheme == "$scheme":
            scheme = "auto"
        if scheme is not None and scheme not in ("http", "https", "auto"):
            raise InvalidResponse("Invalid redirection scheme")
        return cls(
            id=integer(data.get("id"), 1),
            domain_names=domains(data.get("domain_names")),
            forward_domain_name=optional_string(data.get("forward_domain_name")),
            forward_scheme=scheme,
            forward_http_code=optional_integer(data.get("forward_http_code"), 300, 308),
            preserve_path=optional_boolean(data.get("preserve_path")),
            enabled=optional_boolean(data.get("enabled")),
            nginx_online=optional_boolean(
                meta.get("nginx_online") if meta is not None else None
            ),
            certificate_id=optional_integer(data.get("certificate_id"), 0),
        )


def _npmplus_stream_port(value: object, *, incoming: bool) -> int | str | None:
    """Parse documented numeric strings, ranges and dynamic target ports."""
    if value is None:
        return None
    if not isinstance(value, str):
        return integer(value, 1, 65535)
    if not incoming and value in ("", "$server_port"):
        return value or None
    parts = value.split("-") if incoming else [value]
    if len(parts) not in (1, 2) or any(
        not part.isascii() or not part.isdecimal() or len(part) > 5 for part in parts
    ):
        raise InvalidResponse("Invalid stream port")
    ports = [integer(int(part), 1, 65535) for part in parts]
    if len(ports) == 1:
        return ports[0]
    if ports[0] > ports[1]:
        raise InvalidResponse("Invalid stream port range")
    return f"{ports[0]}-{ports[1]}"


@dataclass(frozen=True, slots=True)
class Stream:
    """Configured NPM layer-four listener and forwarding destination."""

    id: int
    incoming_port: int | str | None
    forwarding_host: str | None
    forwarding_port: int | str | None
    tcp_forwarding: bool | None
    udp_forwarding: bool | None
    enabled: bool | None
    nginx_online: bool | None
    certificate_id: int | None

    @classmethod
    def from_json(cls, value: object, *, product: str = NPM) -> "Stream":
        data = object_value(value)
        meta = data.get("meta")
        if meta is not None:
            meta = object_value(meta)
        return cls(
            integer(data.get("id"), 1),
            (
                _npmplus_stream_port(data.get("incoming_port"), incoming=True)
                if product == NPMPLUS
                else optional_integer(data.get("incoming_port"), 1, 65535)
            ),
            optional_string(data.get("forwarding_host")),
            (
                _npmplus_stream_port(data.get("forwarding_port"), incoming=False)
                if product == NPMPLUS
                else optional_integer(data.get("forwarding_port"), 1, 65535)
            ),
            optional_boolean(data.get("tcp_forwarding")),
            optional_boolean(data.get("udp_forwarding")),
            optional_boolean(data.get("enabled")),
            optional_boolean(meta.get("nginx_online") if meta is not None else None),
            optional_integer(data.get("certificate_id"), 0),
        )


@dataclass(frozen=True, slots=True)
class StreamControl:
    """Bind explicit activation to the same creation, configuration and revision."""

    host: Stream
    identity: str
    revision: str

    @classmethod
    def from_json(cls, value: object) -> "StreamControl":
        data = object_value(value)
        host = Stream.from_json(data)
        if None in (
            host.incoming_port,
            host.forwarding_host,
            host.forwarding_port,
            host.tcp_forwarding,
            host.udp_forwarding,
            host.enabled,
            host.certificate_id,
        ):
            raise InvalidResponse("Incomplete stream configuration")

        def revision_value(key):
            try:
                value = datetime.fromisoformat(string(data.get(key)))
            except ValueError:
                raise InvalidResponse("Invalid stream revision") from None
            if value.tzinfo is not None:
                value = value.astimezone(UTC)
            return value.isoformat()

        identity = sha256(
            repr(
                (
                    "stream",
                    host.id,
                    revision_value("created_on"),
                    integer(data.get("owner_user_id"), 1),
                    host.incoming_port,
                    host.forwarding_host,
                    host.forwarding_port,
                    host.tcp_forwarding,
                    host.udp_forwarding,
                    host.certificate_id,
                )
            ).encode()
        ).hexdigest()
        return cls(host, identity, revision_value("modified_on"))


@dataclass(frozen=True, slots=True)
class ProxyHostControl:
    """Fresh, strictly identified resource evidence for a maintenance action."""

    host: ProxyHost
    identity: str
    revision: str

    @classmethod
    def from_json(cls, value: object) -> "ProxyHostControl":
        data = object_value(value)
        host = ProxyHost.from_json(data)
        if host.enabled is None:
            raise InvalidResponse("Proxy activation state is unknown")

        def revision_value(key):
            try:
                value = datetime.fromisoformat(string(data.get(key)))
            except ValueError:
                raise InvalidResponse("Invalid proxy revision") from None
            if value.tzinfo is not None:
                value = value.astimezone(UTC)
            return value.isoformat()

        if (
            not host.domain_names
            or host.forward_host is None
            or host.forward_port is None
            or host.forward_scheme is None
            or host.certificate_id is None
        ):
            raise InvalidResponse("Incomplete proxy configuration")
        created = revision_value("created_on")
        modified = revision_value("modified_on")
        # The digest binds restoration to the same creation event and target.
        # Neither the raw API payload nor private configuration is retained.
        identity = sha256(
            repr(
                (
                    host.id,
                    created,
                    host.domain_names,
                    host.forward_host,
                    host.forward_port,
                    host.forward_scheme,
                    host.certificate_id,
                )
            ).encode()
        ).hexdigest()
        return cls(host, identity, modified)


@dataclass(frozen=True, slots=True)
class RedirectionHostControl:
    """Fresh revision and identity evidence; no raw private configuration retained."""

    host: RedirectionHost
    identity: str
    revision: str

    @classmethod
    def from_json(cls, value: object) -> "RedirectionHostControl":
        data = object_value(value)
        host = RedirectionHost.from_json(data)
        if (
            not host.domain_names
            or host.enabled is None
            or host.forward_domain_name is None
            or host.forward_http_code is None
            or host.forward_scheme is None
            or host.preserve_path is None
            or host.certificate_id is None
        ):
            raise InvalidResponse("Incomplete redirection configuration")

        def revision_value(key):
            try:
                value = datetime.fromisoformat(string(data.get(key)))
            except ValueError:
                raise InvalidResponse("Invalid redirection revision") from None
            if value.tzinfo is not None:
                value = value.astimezone(UTC)
            return value.isoformat()

        flags = tuple(
            optional_boolean(data.get(key))
            for key in (
                "ssl_forced",
                "hsts_enabled",
                "hsts_subdomains",
                "http2_support",
                "block_exploits",
            )
        )
        advanced = data.get("advanced_config")
        if None in flags or not isinstance(advanced, str):
            raise InvalidResponse("Incomplete redirection configuration")
        identity = sha256(
            repr(
                (
                    "redirection_host",
                    host.id,
                    revision_value("created_on"),
                    integer(data.get("owner_user_id"), 1),
                    host.domain_names,
                    host.forward_domain_name,
                    host.forward_scheme,
                    host.forward_http_code,
                    host.preserve_path,
                    host.certificate_id,
                    flags,
                    advanced,
                )
            ).encode()
        ).hexdigest()
        return cls(host, identity, revision_value("modified_on"))


@dataclass(frozen=True, slots=True)
class DeadHost:
    """Configured NPM 404 host, not a proxy destination."""

    id: int
    domain_names: tuple[str, ...] | None
    enabled: bool | None
    nginx_online: bool | None
    certificate_id: int | None
    ssl_forced: bool | None

    @classmethod
    def from_json(cls, value: object) -> "DeadHost":
        data = object_value(value)
        meta = data.get("meta")
        if meta is not None:
            meta = object_value(meta)
        return cls(
            integer(data.get("id"), 1),
            domains(data.get("domain_names")),
            optional_boolean(data.get("enabled")),
            optional_boolean(meta.get("nginx_online") if meta is not None else None),
            optional_integer(data.get("certificate_id"), 0),
            optional_boolean(data.get("ssl_forced")),
        )


@dataclass(frozen=True, slots=True)
class DeadHostControl:
    """Fresh identity and revision for explicit NPM 404-host activation."""

    host: DeadHost
    identity: str
    revision: str

    @classmethod
    def from_json(cls, value: object) -> "DeadHostControl":
        data = object_value(value)
        host = DeadHost.from_json(data)
        flags = tuple(
            optional_boolean(data.get(key))
            for key in (
                "ssl_forced",
                "hsts_enabled",
                "hsts_subdomains",
                "http2_support",
            )
        )
        advanced = data.get("advanced_config")
        if (
            not host.domain_names
            or host.enabled is None
            or host.certificate_id is None
            or None in flags
            or not isinstance(advanced, str)
        ):
            raise InvalidResponse("Incomplete 404 host configuration")

        def revision_value(key):
            try:
                value = datetime.fromisoformat(string(data.get(key)))
            except ValueError:
                raise InvalidResponse("Invalid 404 host revision") from None
            if value.tzinfo is not None:
                value = value.astimezone(UTC)
            return value.isoformat()

        identity = sha256(
            repr(
                (
                    "dead_host",
                    host.id,
                    revision_value("created_on"),
                    integer(data.get("owner_user_id"), 1),
                    host.domain_names,
                    host.certificate_id,
                    flags,
                    advanced,
                )
            ).encode()
        ).hexdigest()
        return cls(host, identity, revision_value("modified_on"))


@dataclass(frozen=True, slots=True)
class Certificate:
    """Public certificate metadata only; never raw meta, key or credentials."""

    id: int
    nice_name: str | None
    domain_names: tuple[str, ...] | None
    provider: str | None
    expires_on: datetime | None

    @property
    def renewable(self) -> bool:
        """Require complete, Certbot-managed certificate metadata."""
        return (
            self.provider == "letsencrypt"
            and bool(self.domain_names)
            and self.expires_on is not None
        )

    @property
    def renewal_identity(self) -> tuple:
        """Stable public identity, excluding the observed expiry."""
        return self.id, self.nice_name, self.domain_names, self.provider

    @property
    def renewal_token(self) -> str:
        """Bind explicit confirmation to the exact observed certificate metadata."""
        return sha256(
            repr((self.renewal_identity, self.expires_on)).encode()
        ).hexdigest()

    @classmethod
    def from_json(
        cls,
        value: object,
        *,
        product: str = NPM,
        certificate_timezone: tzinfo | None = None,
    ) -> "Certificate":
        data = object_value(value)
        expiry = data.get("expires_on")
        return cls(
            id=integer(data.get("id"), 1),
            nice_name=optional_string(data.get("nice_name")),
            domain_names=domains(data.get("domain_names")),
            provider=optional_string(data.get("provider")),
            expires_on=(
                certificate_timestamp(
                    expiry,
                    source_timezone=certificate_timezone if product == NPMPLUS else UTC,
                )
                if expiry is not None
                else None
            ),
        )


def parse_inventory[
    Record: (ProxyHost, Certificate, RedirectionHost, Stream, DeadHost)
](
    payload: object,
    model: type[Record],
    *,
    product: str = NPM,
    certificate_timezone: tzinfo | None = None,
) -> tuple[Record, ...]:
    """Accept a valid list atomically; reject duplicate resource identifiers."""
    if not isinstance(payload, list):
        raise InvalidResponse("Expected an inventory list")
    if model is Certificate:
        records = tuple(
            model.from_json(
                item, product=product, certificate_timezone=certificate_timezone
            )
            for item in payload
        )
    elif model in (ProxyHost, RedirectionHost, Stream):
        records = tuple(model.from_json(item, product=product) for item in payload)
    else:
        records = tuple(model.from_json(item) for item in payload)
    ids = {record.id for record in records}
    if len(ids) != len(records):
        raise InvalidResponse("Duplicate inventory identifier")
    return records


def resource_identity(entry_id: str, resource_kind: str, resource_id: int) -> str:
    """Scope immutable NPM IDs to the Home Assistant config entry and resource."""
    if not entry_id or resource_kind not in (
        "proxy_host",
        "certificate",
        "redirection_host",
        "stream",
        "dead_host",
    ):
        raise ValueError("Invalid resource identity")
    return f"{entry_id}:{resource_kind}:{integer(resource_id, 1)}"


@dataclass(frozen=True, slots=True)
class AccountScope:
    """Positive evidence of the account's inventory visibility, never credentials."""

    user_id: int
    all_proxy_hosts: bool
    all_certificates: bool

    @classmethod
    def from_json(cls, value: object) -> "AccountScope":
        data = object_value(value)
        permissions = object_value(data.get("permissions"))
        all_visible = permissions.get("visibility") == "all"
        return cls(
            user_id=integer(data.get("id"), 1),
            all_proxy_hosts=all_visible
            and permissions.get("proxy_hosts") in ("view", "manage"),
            all_certificates=all_visible
            and permissions.get("certificates") in ("view", "manage"),
        )
