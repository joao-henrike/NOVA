"""Local mTLS handshake acceptance tests using ephemeral OpenSSL material only."""
from __future__ import annotations

import importlib.util
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
BOOTSTRAP_SPEC = importlib.util.spec_from_file_location(
    "nova_monitoring_bootstrap", ROOT / "monitoring/bootstrap.py"
)
bootstrap = importlib.util.module_from_spec(BOOTSTRAP_SPEC)
BOOTSTRAP_SPEC.loader.exec_module(bootstrap)

SERVER_NAME = "zabbix-web.monitoring.nova.internal"


class MonitoringMtlsHandshakeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        openssl = shutil.which("openssl")
        if not openssl:
            raise unittest.SkipTest("openssl is required for ephemeral mTLS handshake tests")
        cls.openssl = openssl
        cls.temp = tempfile.TemporaryDirectory(prefix="nova-mtls-test-")
        cls.root = Path(cls.temp.name)
        cls.ca_cert, cls.ca_key = cls._create_ca("nova-test-root")
        cls.rogue_ca_cert, cls.rogue_ca_key = cls._create_ca("nova-untrusted-root")
        cls.server_cert, cls.server_key = cls._issue_identity(
            "zabbix-web", cls.ca_cert, cls.ca_key, server=True
        )
        cls.client_cert, cls.client_key = cls._issue_identity(
            "nova-collector", cls.ca_cert, cls.ca_key, server=False
        )
        cls.rogue_client_cert, cls.rogue_client_key = cls._issue_identity(
            "untrusted-collector", cls.rogue_ca_cert, cls.rogue_ca_key, server=False
        )
        cls.other_client_key = cls.root / "other-client.key"
        cls._run(
            "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
            "-out", str(cls.other_client_key),
        )

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "temp"):
            cls.temp.cleanup()

    @classmethod
    def _run(cls, *args):
        return subprocess.run(
            [cls.openssl, *map(str, args)],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )

    @classmethod
    def _create_ca(cls, name: str) -> tuple[Path, Path]:
        key = cls.root / f"{name}.key"
        cert = cls.root / f"{name}.pem"
        cls._run(
            "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", key, "-out", cert, "-sha256", "-days", "2",
            "-subj", f"/CN={name}",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        )
        return cert, key

    @classmethod
    def _issue_identity(cls, name: str, ca_cert: Path, ca_key: Path, *, server: bool):
        key = cls.root / f"{name}.key"
        csr = cls.root / f"{name}.csr"
        cert = cls.root / f"{name}.pem"
        ext = cls.root / f"{name}.ext"
        cls._run(
            "req", "-new", "-newkey", "rsa:2048", "-nodes",
            "-keyout", key, "-out", csr, "-subj", f"/CN={name}",
        )
        extensions = [
            "basicConstraints=critical,CA:FALSE",
            "keyUsage=critical,digitalSignature,keyEncipherment",
            "extendedKeyUsage=serverAuth" if server else "extendedKeyUsage=clientAuth",
        ]
        if server:
            extensions.append(f"subjectAltName=DNS:{SERVER_NAME}")
        ext.write_text("\n".join(extensions) + "\n", encoding="ascii")
        cls._run(
            "x509", "-req", "-in", csr, "-CA", ca_cert, "-CAkey", ca_key,
            "-CAcreateserial", "-out", cert, "-days", "2", "-sha256", "-extfile", ext,
        )
        return cert, key

    @classmethod
    def _server_context(cls) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=cls.server_cert, keyfile=cls.server_key)
        context.load_verify_locations(cafile=cls.ca_cert)
        context.verify_mode = ssl.CERT_REQUIRED
        return context

    @classmethod
    def _client_context(cls, *, trust_ca=None) -> ssl.SSLContext:
        context = ssl.create_default_context(
            ssl.Purpose.SERVER_AUTH,
            cafile=str(trust_ca or cls.ca_cert),
        )
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context

    @classmethod
    def _handshake(cls, *, cert=None, key=None, trust_ca=None, server_name=SERVER_NAME):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(4)
        server_ok = []
        server_errors = []
        server_context = cls._server_context()

        def serve_once():
            connection = None
            try:
                connection, _address = listener.accept()
                connection.settimeout(4)
                with server_context.wrap_socket(connection, server_side=True) as peer:
                    if peer.recv(1) != b"x":
                        raise AssertionError("unexpected test payload")
                    peer.sendall(b"y")
                    server_ok.append(True)
            except (OSError, ssl.SSLError) as exc:
                server_errors.append(exc)
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except OSError:
                        pass

        worker = threading.Thread(target=serve_once, daemon=True)
        worker.start()
        client_ok = False
        client_error = None
        try:
            if cert is not None and key is not None:
                context = bootstrap.register_https_client(
                    SERVER_NAME, trust_ca or cls.ca_cert, cert, key
                )
            else:
                context = cls._client_context(trust_ca=trust_ca)
            with socket.create_connection(listener.getsockname(), timeout=4) as raw:
                raw.settimeout(4)
                with context.wrap_socket(raw, server_hostname=server_name) as client:
                    client.sendall(b"x")
                    client_ok = client.recv(1) == b"y"
        except (OSError, ssl.SSLError, bootstrap.MonitoringError) as exc:
            client_error = exc
        finally:
            worker.join(timeout=5)
            listener.close()
        if worker.is_alive():
            raise AssertionError("local TLS server did not terminate")
        return client_ok, bool(server_ok), client_error, server_errors

    def assert_handshake_rejected(self, **kwargs):
        client_ok, server_ok, client_error, server_errors = self._handshake(**kwargs)
        self.assertFalse(client_ok)
        self.assertFalse(server_ok)
        self.assertTrue(client_error is not None or server_errors)

    def test_valid_server_and_client_certificates_complete_tls12_or_newer_mtls(self):
        client_ok, server_ok, client_error, server_errors = self._handshake(
            cert=self.client_cert, key=self.client_key
        )
        registered = bootstrap.HTTPS_CONTEXTS[SERVER_NAME]
        self.assertTrue(registered.check_hostname)
        self.assertEqual(registered.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertTrue(client_ok, repr(client_error))
        self.assertTrue(server_ok, repr(server_errors))
        self.assertIsNone(client_error)
        self.assertEqual(server_errors, [])

    def test_server_rejects_missing_client_certificate(self):
        self.assert_handshake_rejected()

    def test_server_rejects_client_certificate_from_untrusted_ca(self):
        self.assert_handshake_rejected(cert=self.rogue_client_cert, key=self.rogue_client_key)

    def test_client_rejects_untrusted_server_ca(self):
        self.assert_handshake_rejected(
            cert=self.client_cert, key=self.client_key, trust_ca=self.rogue_ca_cert
        )

    def test_client_rejects_server_hostname_mismatch(self):
        self.assert_handshake_rejected(
            cert=self.client_cert, key=self.client_key,
            server_name="wrong.monitoring.nova.internal",
        )

    def test_openssl_rejects_certificate_and_private_key_mismatch(self):
        with self.assertRaises(bootstrap.MonitoringError):
            bootstrap.register_https_client(
                SERVER_NAME, self.ca_cert, self.client_cert, self.other_client_key
            )


if __name__ == "__main__":
    unittest.main()
