"""Contract checks for the 12 split Secrets Manager payload schemas."""
from __future__ import annotations

import json
import re
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "monitoring/split-secret-bundle.schema.json"


class MonitoringSplitSecretSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        cls.tasks = (ROOT / "monitoring_split_tasks.tf").read_text(encoding="utf-8")
        cls.identity = (ROOT / "monitoring_split_identity.tf").read_text(encoding="utf-8")
        cls.docs = (ROOT / "monitoring/SPLIT_TASK_DEFINITIONS.md").read_text(encoding="utf-8")

    def test_schema_slot_inventory_matches_terraform_secret_metadata(self):
        block = self.identity.split("monitoring_split_secret_keys = toset([", 1)[1].split("])", 1)[0]
        terraform_slots = set(re.findall(r'"([a-z][a-z-]+)"', block))
        self.assertEqual(set(self.schema["properties"]), terraform_slots)
        self.assertEqual(set(self.schema["required"]), terraform_slots)
        self.assertEqual(len(terraform_slots), 12)
        self.assertFalse(self.schema["additionalProperties"])

    def test_every_secret_field_selector_matches_schema_and_is_consumed(self):
        selectors = {}
        raw_slots = set()
        for match in re.finditer(
            r'aws_secretsmanager_secret\.monitoring_split\["([^"]+)"\]\.arn(?:, ""\))?\}:([a-z_]+)::',
            self.tasks,
        ):
            selectors.setdefault(match.group(1), set()).add(match.group(2))
        for line in self.tasks.splitlines():
            if "aws_secretsmanager_secret.monitoring_split[" in line and "::" not in line:
                match = re.search(
                    r'aws_secretsmanager_secret\.monitoring_split\["([^"]+)"\]\.arn',
                    line,
                )
                if match:
                    raw_slots.add(match.group(1))

        for slot, property_schema in self.schema["properties"].items():
            with self.subTest(slot=slot):
                self.assertIn("$ref", property_schema)
                definition_name = property_schema["$ref"].rsplit("/", 1)[1]
                definition = self.schema["$defs"][definition_name]
                if definition["type"] == "object":
                    self.assertEqual(set(definition.get("required", [])), set(definition["properties"]))
                    self.assertFalse(definition["additionalProperties"])
                    self.assertEqual(selectors.get(slot, set()), set(definition["required"]))
                    self.assertNotIn(slot, raw_slots)
                else:
                    self.assertEqual(definition["type"], "string")
                    self.assertIn(slot, raw_slots)
                    self.assertNotIn(slot, selectors)

        referenced = set(selectors) | raw_slots
        self.assertEqual(referenced, set(self.schema["properties"]))

    def test_pem_patterns_are_compilable_and_bound_materializer_formats(self):
        definitions = self.schema["$defs"]
        for name in ["certificatePem", "privateKeyPem", "dhParametersPem"]:
            with self.subTest(name=name):
                self.assertEqual(definitions[name]["type"], "string")
                self.assertGreater(definitions[name]["maxLength"], definitions[name]["minLength"])
                re.compile(definitions[name]["pattern"])
        self.assertIn("RSA ", definitions["privateKeyPem"]["pattern"])
        self.assertIn("EC ", definitions["privateKeyPem"]["pattern"])
        self.assertIn("X9\\.42", definitions["dhParametersPem"]["pattern"])

    def test_rds_ca_is_not_misclassified_as_a_secrets_manager_slot(self):
        self.assertNotIn("rds-ca", self.schema["properties"])
        self.assertIn("NOVA_TLS_RDS_CA_PEM", self.tasks)
        self.assertIn("rds_ca_bundle_pem", self.tasks)
        self.assertIn("CA do RDS não é segredo", self.docs)

    def test_documentation_points_to_the_bundle_schema_and_keeps_values_out_of_git(self):
        self.assertIn("split-secret-bundle.schema.json", self.docs)
        self.assertIn("não deve ser versionado", self.docs.lower())
        self.assertIn("Nenhum valor é criado por este candidato.", self.docs)


if __name__ == "__main__":
    unittest.main()
