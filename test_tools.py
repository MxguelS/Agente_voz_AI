import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tools


class ExistingToolsTests(unittest.TestCase):
    def test_output_is_confined_to_generated(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(tools, "GENERATED_DIR", Path(directory)):
                result = tools.save_to_txt({"filename": "nota", "data": "hola"})
                self.assertEqual(Path(directory, "nota.txt").read_text(), "hola\n")
                self.assertIn("nota.txt", result)

    def test_output_rejects_traversal_and_env(self):
        for filename in ("../escape", ".env", "/tmp/escape"):
            with self.subTest(filename=filename):
                with self.assertRaises(ValueError):
                    tools.safe_output_path(filename, ".txt")

    @patch("tools.WEB_SEARCH.invoke", return_value="resultado")
    def test_search_executes_query(self, invoke):
        self.assertEqual(tools.search_web({"query": "Python 3.14"}), "resultado")
        invoke.assert_called_once_with("Python 3.14")
