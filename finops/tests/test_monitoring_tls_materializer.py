"""Offline safety tests for monitoring TLS secret file materialization."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "monitoring/tls_materialize.py"
SPEC = importlib.util.spec_from_file_location("tls_materialize", SCRIPT)
tls = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tls)


def pem_for(markers):
    begin, end = markers[0]
    return begin + "\n" + ("A" * 64) + "\n" + end + "\n"


def values_for(profile):
    return {
        variable: pem_for(markers)
        for variable, _filename, markers, _mode in tls.PROFILES[profile]["files"]
    }


class MonitoringTlsMaterializerTests(unittest.TestCase):
    def test_every_profile_materializes_only_its_declared_files(self):
        for profile, spec in tls.PROFILES.items():
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as temp:
                output = Path(temp) / "tls"
                names = tls.materialize(profile, values_for(profile), output)
                expected = tuple(item[1] for item in spec["files"])
                self.assertEqual(names, expected)
                self.assertEqual({p.name for p in output.iterdir()}, set(expected))
                self.assertEqual(output.stat().st_mode & 0o777, 0o700)
                for _variable, filename, _markers, mode in spec["files"]:
                    path = output / filename
                    self.assertTrue(path.is_file())
                    self.assertEqual(path.stat().st_mode & 0o777, mode)
                    self.assertIn("A" * 64, path.read_text())

    def test_profiles_pin_file_ownership_to_the_consuming_container(self):
        expected = {
            "zabbix-web": (1997, 1995),
            "zabbix-server": (1997, 1995),
            "grafana-zabbix-client": (472, 0),
            "grafana-proxy-server": (0, 0),
            "collector-sender": (10001, 10001),
            "collector-grafana-proxy-client": (10001, 10001),
            "collector-zabbix-web-client": (10001, 10001),
            "collector-grafana-datasource-client": (10001, 10001),
        }
        for profile, owner in expected.items():
            with self.subTest(profile=profile):
                self.assertEqual(
                    (tls.PROFILES[profile]["owner_uid"], tls.PROFILES[profile]["owner_gid"]),
                    owner,
                )

    def test_web_profile_contains_both_nginx_and_frontend_client_identities(self):
        files = {item[1] for item in tls.PROFILES["zabbix-web"]["files"]}
        self.assertTrue({
            "ssl.crt", "ssl.key", "dhparam.pem", "client-ca.crt",
            "zabbix-server-ca.crt", "zabbix-web-client.crt", "zabbix-web-client.key", "rds-ca.pem",
        }.issubset(files))

    def test_private_keys_are_owner_only_and_public_certificates_are_readable(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "tls"
            tls.materialize("grafana-zabbix-client", values_for("grafana-zabbix-client"), output)
            self.assertEqual((output / "client.key").stat().st_mode & 0o777, 0o400)
            self.assertEqual((output / "client.crt").stat().st_mode & 0o777, 0o444)
            self.assertEqual((output / "ca.pem").stat().st_mode & 0o777, 0o444)

    def test_missing_secret_fails_before_creating_any_pem_files(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "tls"
            env = values_for("zabbix-web")
            env.pop("NOVA_TLS_SERVER_KEY_PEM")
            with self.assertRaisesRegex(tls.MaterializationError, "missing"):
                tls.materialize("zabbix-web", env, output)
            self.assertEqual(list(output.iterdir()), [])

    def test_invalid_pem_fails_without_partial_materialization(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "tls"
            env = values_for("zabbix-web")
            env["NOVA_TLS_CLIENT_CA_PEM"] = "not-a-certificate"
            with self.assertRaisesRegex(tls.MaterializationError, "PEM"):
                tls.materialize("zabbix-web", env, output)
            self.assertEqual(list(output.iterdir()), [])

    def test_multiple_profiles_materialize_as_one_task_scoped_operation(self):
        profiles = ["grafana-zabbix-client", "collector-grafana-proxy-client", "collector-grafana-datasource-client"]
        env = {**values_for(profiles[0]), **values_for(profiles[1]), **values_for(profiles[2])}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output_dirs = {
                profile: str(root / profile) for profile in profiles
            }
            result = tls.materialize_profiles(profiles, env, output_dirs)
            self.assertEqual(set(result), set(profiles))
            self.assertEqual((root / profiles[0] / "client.key").stat().st_mode & 0o777, 0o400)
            self.assertEqual((root / profiles[1] / "client.key").stat().st_mode & 0o777, 0o400)

    def test_multiple_profiles_reject_duplicates_and_unknown_profiles(self):
        with self.assertRaisesRegex(tls.MaterializationError, "unsupported or duplicate"):
            tls.materialize_profiles("zabbix-server,zabbix-server", {})
        with self.assertRaisesRegex(tls.MaterializationError, "unsupported or duplicate"):
            tls.materialize_profiles("zabbix-server,../../tmp/escape", {})

    def test_profile_is_allowlisted_and_destination_is_not_user_controlled(self):
        with self.assertRaisesRegex(tls.MaterializationError, "not a supported"):
            tls.materialize("../../tmp/attacker", {}, "/tmp/unused")
        self.assertEqual(
            tls.PROFILES["zabbix-web"]["directory"],
            "/etc/ssl/nginx",
        )
        self.assertEqual(
            tls.PROFILES["collector-sender"]["directory"],
            "/run/nova/tls/collector",
        )

    def test_symlink_output_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real = root / "real"
            real.mkdir()
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaisesRegex(tls.MaterializationError, "symlink"):
                tls.materialize("zabbix-web", values_for("zabbix-web"), link)
            self.assertEqual(list(real.iterdir()), [])

    def test_symlink_destination_is_rejected_without_following_it(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "tls"
            output.mkdir()
            outside = root / "outside"
            outside.write_text("do-not-overwrite")
            (output / "ssl.key").symlink_to(outside)
            with self.assertRaisesRegex(tls.MaterializationError, "unsafe path"):
                tls.materialize("zabbix-web", values_for("zabbix-web"), output)
            self.assertEqual(outside.read_text(), "do-not-overwrite")
            self.assertFalse(any(p.name.startswith(".nova-tls-") for p in output.iterdir()))

    def test_invalid_profile_values_never_echo_secret_content(self):
        secret = "PRIVATE-KEY-CONTENT-DO-NOT-LOG"
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "tls"
            env = values_for("collector-sender")
            env["NOVA_TLS_CLIENT_KEY_PEM"] = secret
            with self.assertRaises(tls.MaterializationError) as caught:
                tls.materialize("collector-sender", env, output)
            self.assertNotIn(secret, str(caught.exception))
            self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
