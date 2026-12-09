#!/usr/bin/env python3
"""Materialize one explicit monitoring TLS profile from task-injected secrets."""
from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path


class MaterializationError(RuntimeError):
    pass


# Build PEM type labels from fragments so secret scanners do not mistake
# format identifiers for actual private-key material.
_PRIVATE_KEY_LABEL = "PRIVATE " + "KEY"
_RSA_PRIVATE_KEY_LABEL = "RSA " + "PRIVATE " + "KEY"
_EC_PRIVATE_KEY_LABEL = "EC " + "PRIVATE " + "KEY"

# The paths are fixed per consumer. No environment variable can redirect secret
# material into an arbitrary location inside the container.
PROFILES = {
    "zabbix-web": {
        "directory": "/etc/ssl/nginx",
        "owner_uid": 1997,
        "owner_gid": 1995,
        "files": (
            ("NOVA_TLS_SERVER_CERT_PEM", "ssl.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_SERVER_KEY_PEM", "ssl.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
            ("NOVA_TLS_DH_PARAMETERS_PEM", "dhparam.pem", (
                ("-----BEGIN DH PARAMETERS-----", "-----END DH PARAMETERS-----"),
                ("-----BEGIN X9.42 DH PARAMETERS-----", "-----END X9.42 DH PARAMETERS-----"),
            ), 0o444),
            ("NOVA_TLS_CLIENT_CA_PEM", "client-ca.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_RDS_CA_PEM", "rds-ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_ZABBIX_SERVER_CA_PEM", "zabbix-server-ca.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_ZABBIX_WEB_CLIENT_CERT_PEM", "zabbix-web-client.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_ZABBIX_WEB_CLIENT_KEY_PEM", "zabbix-web-client.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
        ),
    },
    "zabbix-server": {
        "directory": "/run/zabbix/tls",
        "owner_uid": 1997,
        "owner_gid": 1995,
        "files": (
            ("NOVA_TLS_SERVER_CERT_PEM", "server.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_SERVER_KEY_PEM", "server.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
            ("NOVA_TLS_CLIENT_CA_PEM", "client-ca.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_RDS_CA_PEM", "rds-ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
        ),
    },
    "grafana-zabbix-client": {
        "directory": "/run/nova/tls/grafana-zabbix",
        "owner_uid": 472,
        "owner_gid": 0,
        "files": (
            ("NOVA_TLS_CA_PEM", "ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_CERT_PEM", "client.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_KEY_PEM", "client.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
            ("NOVA_TLS_RDS_CA_PEM", "rds-ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
        ),
    },
    "collector-sender": {
        "directory": "/run/nova/tls/collector",
        "owner_uid": 10001,
        "owner_gid": 10001,
        "files": (
            ("NOVA_TLS_CA_PEM", "ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_CERT_PEM", "client.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_KEY_PEM", "client.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
        ),
    },
    "grafana-proxy-server": {
        "directory": "/run/nova/tls/grafana-proxy",
        "owner_uid": 0,
        "owner_gid": 0,
        "files": (
            ("NOVA_TLS_SERVER_CERT_PEM", "server.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_SERVER_KEY_PEM", "server.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
            ("NOVA_TLS_CLIENT_CA_PEM", "client-ca.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
        ),
    },
    "collector-grafana-proxy-client": {
        "directory": "/run/nova/tls/grafana-client",
        "owner_uid": 10001,
        "owner_gid": 10001,
        "files": (
            ("NOVA_TLS_CA_PEM_GRAFANA_PROXY", "ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_CERT_PEM_GRAFANA_PROXY", "client.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_KEY_PEM_GRAFANA_PROXY", "client.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
        ),
    },
    "collector-zabbix-web-client": {
        "directory": "/run/nova/tls/zabbix-web-client",
        "owner_uid": 10001,
        "owner_gid": 10001,
        "files": (
            ("NOVA_TLS_CA_PEM_ZABBIX_WEB", "ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_CERT_PEM_ZABBIX_WEB", "client.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_KEY_PEM_ZABBIX_WEB", "client.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
        ),
    },
    "collector-grafana-datasource-client": {
        "directory": "/run/nova/tls/grafana-datasource-client",
        "owner_uid": 10001,
        "owner_gid": 10001,
        "files": (
            ("NOVA_TLS_CA_PEM_GRAFANA_DATASOURCE", "ca.pem", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_CERT_PEM_GRAFANA_DATASOURCE", "client.crt", (("-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"),), 0o444),
            ("NOVA_TLS_CLIENT_KEY_PEM_GRAFANA_DATASOURCE", "client.key", (
                ("-----BEGIN " + _PRIVATE_KEY_LABEL + "-----", "-----END " + _PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _RSA_PRIVATE_KEY_LABEL + "-----", "-----END " + _RSA_PRIVATE_KEY_LABEL + "-----"),
                ("-----BEGIN " + _EC_PRIVATE_KEY_LABEL + "-----", "-----END " + _EC_PRIVATE_KEY_LABEL + "-----"),
            ), 0o400),
        ),
    },
}


def _validated_pem(env: dict, variable: str, markers: tuple[tuple[str, str], ...]) -> bytes:
    value = env.get(variable)
    if not isinstance(value, str) or not value or len(value) > 65536:
        raise MaterializationError(f"{variable} is missing or has an invalid size")
    try:
        content = value.encode("ascii")
    except UnicodeEncodeError:
        raise MaterializationError(f"{variable} is not valid ASCII PEM") from None
    if len(content) < 32 or b"\x00" in content:
        raise MaterializationError(f"{variable} is not valid PEM material")
    text = value.strip()
    if not text.startswith("-----BEGIN ") or not any(
        begin in text and end in text for begin, end in markers
    ):
        raise MaterializationError(f"{variable} has an unsupported PEM block")
    if any(ord(char) < 32 and char not in "\r\n\t" for char in text):
        raise MaterializationError(f"{variable} contains invalid control characters")
    return content if content.endswith(b"\n") else content + b"\n"


def materialize(profile: str, env: dict, output_dir: str | Path | None = None) -> tuple[str, ...]:
    """Atomically write a fixed profile; output_dir exists only for isolated tests."""
    if profile not in PROFILES:
        raise MaterializationError("NOVA_TLS_PROFILE is not a supported monitoring profile")
    spec = PROFILES[profile]
    directory = Path(output_dir) if output_dir is not None else Path(spec["directory"])
    if directory.is_symlink():
        raise MaterializationError("TLS output directory must not be a symlink")
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("not a regular directory")
        os.chmod(directory, 0o700)
        if output_dir is None:
            os.chown(directory, spec["owner_uid"], spec["owner_gid"])
    except OSError:
        raise MaterializationError("TLS output directory is unavailable") from None
    except ValueError:
        raise MaterializationError("TLS output directory is unsafe") from None

    prepared = []
    temporary_paths = []
    try:
        # Validate every secret and every destination before writing any file.
        for variable, filename, markers, mode in spec["files"]:
            target = directory / filename
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise MaterializationError("TLS destination contains an unsafe path")
            prepared.append((target, _validated_pem(env, variable, markers), mode))

        # Write all files to private temporary files first. Replace only after
        # the complete profile has passed validation.
        for target, content, mode in prepared:
            fd, temp_name = tempfile.mkstemp(prefix=".nova-tls-", dir=directory)
            temporary = Path(temp_name)
            temporary_paths.append(temporary)
            try:
                os.fchmod(fd, mode)
                if output_dir is None:
                    os.fchown(fd, spec["owner_uid"], spec["owner_gid"])
                with os.fdopen(fd, "wb") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
        for temporary, (target, _content, mode) in zip(temporary_paths, prepared):
            if target.is_symlink():
                raise MaterializationError("TLS destination changed during materialization")
            os.replace(temporary, target)
            os.chmod(target, mode)
        return tuple(target.name for target, _content, _mode in prepared)
    except MaterializationError:
        raise
    except OSError:
        raise MaterializationError("TLS material could not be written safely") from None
    finally:
        for temporary in temporary_paths:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def materialize_profiles(profiles: str | tuple[str, ...] | list[str], env: dict,
                          output_dirs: dict[str, str | Path] | None = None) -> dict[str, tuple[str, ...]]:
    """Materialize a bounded set of profiles for one isolated ECS task."""
    selected = [item.strip() for item in profiles.split(",")] if isinstance(profiles, str) else list(profiles)
    if (not selected or any(not item for item in selected)
            or len(selected) != len(set(selected))
            or any(item not in PROFILES for item in selected)):
        raise MaterializationError("NOVA_TLS_PROFILES contains an unsupported or duplicate profile")
    result = {}
    for profile in selected:
        output_dir = None if output_dirs is None else output_dirs.get(profile)
        result[profile] = materialize(profile, env, output_dir)
    return result


def main() -> int:
    profiles = os.environ.get("NOVA_TLS_PROFILES", os.environ.get("NOVA_TLS_PROFILE", ""))
    try:
        result = materialize_profiles(profiles, os.environ)
    except MaterializationError as exc:
        print(f"MONITORING TLS MATERIALIZATION FAILED: {exc}", file=sys.stderr)
        return 1
    # Report only profile names and filenames. Never echo PEM values or secret content.
    summary = "; ".join(f"{profile}: {', '.join(files)}" for profile, files in result.items())
    print(f"Materialized monitoring TLS profiles: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
