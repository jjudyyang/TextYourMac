import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import env


class EnvLoaderTest(unittest.TestCase):
    def test_root_env_is_global_and_backend_env_is_fallback_only(self):
        with tempfile.TemporaryDirectory() as tempdir:
            root_env = Path(tempdir) / ".env"
            backend_env = Path(tempdir) / "backend.env"
            root_env.write_text(
                "\n".join(
                    [
                        "FROM_ROOT=root",
                        "ROOT_WINS=root-value",
                        "BLANK_BACKEND_CANNOT_CLEAR=root-value",
                        "PROCESS_WINS=root-value",
                    ]
                )
            )
            backend_env.write_text(
                "\n".join(
                    [
                        "ROOT_WINS=backend-value",
                        "BACKEND_FALLBACK=backend-value",
                        "BLANK_BACKEND_CANNOT_CLEAR=",
                        "PROCESS_WINS=backend-value",
                    ]
                )
            )

            with (
                patch.object(env, "ROOT_ENV_PATH", root_env),
                patch.object(env, "BACKEND_ENV_PATH", backend_env),
                patch.dict(
                    os.environ,
                    {"PROCESS_WINS": "process-value"},
                    clear=True,
                ),
            ):
                env.load_backend_env()

                self.assertEqual(os.environ["FROM_ROOT"], "root")
                self.assertEqual(os.environ["ROOT_WINS"], "root-value")
                self.assertEqual(os.environ["BACKEND_FALLBACK"], "backend-value")
                self.assertEqual(os.environ["BLANK_BACKEND_CANNOT_CLEAR"], "root-value")
                self.assertEqual(os.environ["PROCESS_WINS"], "process-value")


if __name__ == "__main__":
    unittest.main()
