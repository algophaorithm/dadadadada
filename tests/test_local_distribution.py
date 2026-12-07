import tempfile
import unittest

from multiuser import AppStore


class LocalDistributionSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.store = AppStore(self.tempdir.name, local_distribution=True)
        self.principal, _ = self.store.authenticate_or_create(None)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_local_distribution_uses_custom_model_and_persists_asr_engine(self):
        public = self.store.public_config(self.principal["id"])
        self.assertEqual(public["distribution"], "local")
        self.assertEqual(public["llm"]["mode"], "custom")
        self.assertEqual(public["asr"]["engine"], "local")

        self.store.update_settings(
            self.principal["id"],
            {
                "llm": {
                    "provider": "Ollama",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "model": "qwen3-vl:4b",
                },
                "asr": {"engine": "local"},
                "vision": {"enabled": True},
            },
        )
        with self.assertRaises(ValueError):
            self.store.update_settings(
                self.principal["id"],
                {
                    "llm": {
                        "provider": "Ollama",
                        "base_url": "http://127.0.0.1:11434/v1",
                        "model": "qwen3-vl:4b",
                    },
                    "asr": {"engine": "cloud"},
                },
            )

        self.store.update_settings(
            self.principal["id"],
            {
                "llm": {
                    "provider": "Ollama",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "model": "qwen3-vl:4b",
                },
                "asr": {
                    "engine": "cloud",
                    "cloud": {
                        "base_url": "https://asr.example/v1",
                        "model": "whisper-1",
                        "api_key": "test-key",
                    },
                },
                "vision": {"enabled": True},
            },
        )
        public = self.store.public_config(self.principal["id"])
        resolved = self.store.resolve_config(self.principal["id"])
        self.assertEqual(public["asr"]["engine"], "cloud")
        self.assertEqual(resolved["asr"]["engine"], "cloud")
        self.assertEqual(resolved["asr"]["cloud"]["model"], "whisper-1")


if __name__ == "__main__":
    unittest.main()
