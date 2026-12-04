"""Certificate pre-flight for secure LAN mode (docs/lan-mode.md (secure LAN mode)).

    python -m app.tls check      # read-only; exit 0 = usable, 5 = not usable

The kiosk (python -m app) runs the same check before it starts in secure LAN mode, so
HTTPS can never be switched on with a missing, mismatched, expired or wrong-hostname
certificate. Python's TLS would refuse unreadable files on its own, but it WOULD serve an
expired certificate or one for another name, and every iPad would then show an error.

This module never creates certificates or keys, never prints key material, and never
weakens validation: it only reads the files IT supplied and reports what it finds
(subject, names, issuer, dates, SHA-256 fingerprint: all public information).

Needs the optional ``cryptography`` package (pip install -e ".[https]"). Without it the
check fails closed.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from app.config import Settings, get_settings

EXIT_TLS_INVALID = 5
EXPIRY_WARNING = timedelta(days=30)
MAX_PEM_BYTES = 1_000_000  # a certificate chain or key is a few KB


@dataclass
class TlsReport:
    problems: list[str] = field(default_factory=list)  # any problem = HTTPS must not start
    warnings: list[str] = field(default_factory=list)
    summary: dict[str, str] = field(default_factory=dict)  # public facts only

    @property
    def ok(self) -> bool:
        return not self.problems


def hostname_matches(hostname: str, pattern: str) -> bool:
    """RFC 6125 matching: exact, or a wildcard covering exactly ONE left-most label."""
    hostname, pattern = hostname.lower().rstrip("."), pattern.lower().rstrip(".")
    if not pattern.startswith("*."):
        return hostname == pattern
    host_labels, suffix = hostname.split("."), pattern[2:]
    return len(host_labels) >= 3 and ".".join(host_labels[1:]) == suffix and "*" not in suffix


def _read(path: Path, what: str, report: TlsReport) -> bytes | None:
    try:
        if not path.is_file():
            report.problems.append(f"{what} not found: {path}")
            return None
        if path.stat().st_size > MAX_PEM_BYTES:
            report.problems.append(f"{what} is too large to be a PEM file: {path}")
            return None
        return path.read_bytes()
    except OSError as exc:
        report.problems.append(f"{what} cannot be read ({type(exc).__name__}): {path}")
        return None


def check_tls_files(settings: Settings, *, now: datetime | None = None) -> TlsReport:
    """Validate KIOSK_TLS_CERT_FILE / KIOSK_TLS_KEY_FILE against KIOSK_HTTPS_HOSTNAME."""
    report = TlsReport()
    if not settings.https_enabled:
        report.problems.append("KIOSK_HTTPS_ENABLED is not true: secure LAN mode is off")
        return report
    hostname = settings.https_hostname
    cert_path, key_path = settings.tls_cert_file, settings.tls_key_file
    assert hostname and cert_path and key_path  # noqa: S101 - guaranteed by Settings

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError:
        report.problems.append(
            "The certificate check needs the 'cryptography' package: in backend\\ run "
            '.venv\\Scripts\\python -m pip install -e ".[https]"'
        )
        return report

    cert_pem = _read(cert_path, "Certificate file", report)
    key_pem = _read(key_path, "Private key file", report)
    if cert_pem is None or key_pem is None:
        return report

    try:
        chain = x509.load_pem_x509_certificates(cert_pem)
    except ValueError:
        report.problems.append(
            "Certificate file is not a PEM certificate (expected '-----BEGIN CERTIFICATE-----'). "
            "If IT supplied a .pfx, ask for PEM files instead."
        )
        return report
    leaf = chain[0]

    try:
        key = serialization.load_pem_private_key(key_pem, password=None)
    except TypeError:
        report.problems.append(
            "Private key is password-protected; the unattended server cannot use it. Ask "
            "IT for the key in unencrypted PEM form, stored where only the service account "
            "can read it."
        )
        key = None
    except ValueError:
        report.problems.append("Private key file is not a PEM private key")
        key = None
    if b"PRIVATE KEY" in cert_pem:
        report.problems.append(
            "The certificate file also contains a PRIVATE KEY. Keep the key only in "
            "KIOSK_TLS_KEY_FILE."
        )

    spki = serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    if key is not None and key.public_key().public_bytes(*spki) != leaf.public_key().public_bytes(
        *spki
    ):
        report.problems.append("The private key does not belong to the certificate")

    when = now or datetime.now(UTC)
    if when < leaf.not_valid_before_utc:
        report.problems.append(
            f"Certificate is not valid until {leaf.not_valid_before_utc:%Y-%m-%d}"
        )
    if when >= leaf.not_valid_after_utc:
        report.problems.append(f"Certificate EXPIRED on {leaf.not_valid_after_utc:%Y-%m-%d}")
    elif leaf.not_valid_after_utc - when < EXPIRY_WARNING:
        report.warnings.append(
            f"Certificate expires on {leaf.not_valid_after_utc:%Y-%m-%d}: ask IT to renew it now"
        )

    try:
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = san.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        names = []
    if not any(hostname_matches(hostname, name) for name in names):
        # Browsers ignore the Common Name; only Subject Alternative Names count.
        report.problems.append(
            f"Certificate is not valid for {hostname} (its DNS names: {', '.join(names) or 'none'})"
        )

    try:
        eku = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        if ExtendedKeyUsageOID.SERVER_AUTH not in eku:
            report.problems.append("Certificate is not issued for server authentication")
    except x509.ExtensionNotFound:
        pass

    try:
        if leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            report.problems.append(
                "The first certificate in the file is a CA, not a server certificate"
            )
    except x509.ExtensionNotFound:
        pass

    if leaf.issuer == leaf.subject:
        report.warnings.append(
            "Certificate is self-signed: iPads will reject it unless IT deploys it as trusted "
            "(e.g. through device management). Certificate errors must never be clicked past."
        )
    elif len(chain) == 1:
        report.warnings.append(
            "Certificate file has no intermediate certificates. If iPads report an untrusted "
            "certificate, ask IT for the full chain (server certificate first)."
        )

    def common_name(name: x509.Name) -> str:
        attrs = name.get_attributes_for_oid(NameOID.COMMON_NAME)
        return str(attrs[0].value) if attrs else name.rfc4514_string()

    report.summary = {
        "hostname": hostname,
        "subject": common_name(leaf.subject),
        "dns_names": ", ".join(names),
        "issuer": common_name(leaf.issuer),
        "not_after": f"{leaf.not_valid_after_utc:%Y-%m-%d %H:%M} UTC",
        "sha256": leaf.fingerprint(hashes.SHA256()).hex(":").upper(),
        "chain_length": str(len(chain)),
    }
    return report


def print_report(report: TlsReport) -> None:
    for name, value in report.summary.items():
        print(f"  {name:<13} {value}")
    for warning in report.warnings:
        print(f"WARN  {warning}")
    for problem in report.problems:
        print(f"FAIL  {problem}")
    print(
        "Certificate configuration: " + ("OK" if report.ok else "NOT USABLE (HTTPS will not start)")
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tls", description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=["check"])
    parser.parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError as exc:
        for err in exc.errors(include_input=False, include_url=False):
            print(f"FAIL  backend/.env: {err['msg']}")
        return EXIT_TLS_INVALID
    report = check_tls_files(settings)
    print_report(report)
    return 0 if report.ok else EXIT_TLS_INVALID


if __name__ == "__main__":
    sys.exit(main())
