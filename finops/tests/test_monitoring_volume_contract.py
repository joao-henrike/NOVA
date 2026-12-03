import importlib.util
import pathlib
import unittest

path = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "check-monitoring-volume-contract.py"
spec = importlib.util.spec_from_file_location("volume_contract", path)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)

class VolumeContractTests(unittest.TestCase):
    def test_declared_volume_contract(self):
        for c, paths in v.PATHS.items():
            self.assertTrue(v.check(c, dict.fromkeys(paths, {})))
            with self.assertRaises(ValueError):
                v.check(c, dict.fromkeys(paths[1:], {}))

    def test_writable_mount_contract(self):
        mounts = [{"Destination": p, "RW": True} for p in v.PATHS["grafana"]]
        self.assertTrue(v.check("grafana", mounts, True))
        mounts[0]["RW"] = False
        with self.assertRaises(ValueError):
            v.check("grafana", mounts, True)
