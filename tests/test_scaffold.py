import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class ScaffoldTest(unittest.TestCase):
    def test_contract_present(self):
        self.assertTrue((ROOT / "CONTRACT.md").is_file())
        self.assertTrue((ROOT / "LICENSE").is_file())


if __name__ == "__main__":
    unittest.main()
