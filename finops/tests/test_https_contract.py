import datetime as dt
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


acm = load("acm", "scripts/https-acm-preflight.py")
guard = load("guard", "scripts/check-https-plan.py")


class HTTPSContract(unittest.TestCase):
    def test_single_label_wildcard(self):
        self.assertTrue(acm.covers("*.example.com", "nova.example.com"))
        self.assertFalse(acm.covers("*.example.com", "a.nova.example.com"))
        self.assertFalse(acm.covers("*.example.com", "example.com"))

    def test_hostname(self):
        self.assertEqual(acm.hostname("NOVA.example.com"), "nova.example.com")
        for value in ("https://nova.example.com", "a..com", "-a.com", "a.com/path"):
            with self.assertRaises(ValueError):
                acm.hostname(value)

    def test_certificate_state_and_expiration(self):
        now = dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc)
        cert = dict(CertificateArn="example", Status="ISSUED",
                    SubjectAlternativeNames=["nova.example.com"],
                    NotBefore="2026-01-01T00:00:00Z", NotAfter="2027-01-01T00:00:00Z")
        acm.validate(cert, "example", "nova.example.com", now)
        for change in ({"Status": "PENDING_VALIDATION"}, {"NotAfter": "2026-12-05T00:00:00Z"},
                       {"SubjectAlternativeNames": ["other.example.com"]}):
            with self.assertRaises(ValueError):
                acm.validate(dict(cert, **change), "example", "nova.example.com", now)

    def test_guard(self):
        def plan(address, actions):
            return {"resource_changes": [{"address": address, "mode": "managed",
                                          "change": {"actions": actions}}]}
        guard.validate(plan("aws_lb_listener.http[0]", ["update"]))
        guard.validate(plan("aws_lb_listener.https[0]", ["create"]))
        for address, actions in (("aws_db_instance.this", ["update"]),
                                 ("aws_lb.this[0]", ["delete", "create"]),
                                 ("aws_lb_listener.http[0]", ["delete"]),
                                 ("aws_iam_role.ecs_execution", ["update"])):
            with self.assertRaises(ValueError):
                guard.validate(plan(address, actions))
        with self.assertRaises(ValueError):
            guard.validate({})
