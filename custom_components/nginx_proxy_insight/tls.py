"""Private trust for active HTTPS checks, never for NPM administration."""

import re
import ssl
from typing import Literal

import aiohttp

ProbeSSL = ssl.SSLContext | Literal[True]
MAX_CA_PEM_LENGTH = 65536
_CERTIFICATE = re.compile(
    r"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----"
)
TLS_ERRORS = (
    "tls_untrusted_ca",
    "tls_expired",
    "tls_not_yet_valid",
    "tls_hostname_mismatch",
    "tls_certificate_invalid",
    "tls_handshake_failed",
)


def build_probe_ssl_context(pem: str) -> ProbeSSL:
    """Add explicitly supplied CA certificates to the default trust roots."""
    if not isinstance(pem, str) or len(pem) > MAX_CA_PEM_LENGTH:
        raise ValueError("Invalid CA certificate bundle")
    if not pem.strip():
        return True
    try:
        certificates = _CERTIFICATE.findall(pem)
        if not certificates or _CERTIFICATE.sub("", pem).strip():
            raise ValueError
        expected = {ssl.PEM_cert_to_DER_cert(cert) for cert in certificates}
        # A fresh trust store lets us validate every supplied certificate as a CA
        # without mixing it with the system's existing CA certificates.
        validation = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        validation.load_verify_locations(cadata=pem)
        if not expected.issubset(validation.get_ca_certs(binary_form=True)):
            raise ValueError
        context = ssl.create_default_context()
        context.load_verify_locations(cadata=pem)
        return context
    except (ValueError, ssl.SSLError):
        raise ValueError("Invalid CA certificate bundle") from None


def classify_tls_error(exc: BaseException) -> str | None:
    """Use only allowlisted error codes; never retain raw exception text."""
    if isinstance(exc, aiohttp.ClientConnectorCertificateError):
        exc = exc.certificate_error
    elif isinstance(exc, aiohttp.ClientConnectorSSLError):
        exc = exc.os_error
    if isinstance(exc, ssl.SSLCertVerificationError):
        code = getattr(exc, "verify_code", None)
        if code in (2, 18, 19, 20, 21, 27):
            return "tls_untrusted_ca"
        if code == 10:
            return "tls_expired"
        if code == 9:
            return "tls_not_yet_valid"
        if code in (62, 64):
            return "tls_hostname_mismatch"
        return "tls_certificate_invalid"
    if isinstance(exc, (ssl.SSLError, aiohttp.ClientSSLError)):
        return "tls_handshake_failed"
    return None
