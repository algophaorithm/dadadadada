import os
import subprocess
import sys
import tempfile
import unittest
import zipfile


class PackagingTests(unittest.TestCase):
    def test_zip_marks_utf8_names_and_excludes_python_cache(self):
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        helper = os.path.join(project_root, "packaging", "make_zip.py")
        with tempfile.TemporaryDirectory() as tempdir:
            stage_root = os.path.join(tempdir, "jiji-test")
            os.makedirs(os.path.join(stage_root, "runtime", "__pycache__"))
            with open(
                os.path.join(stage_root, "使用说明.txt"),
                "w",
                encoding="utf-8",
            ) as handle:
                handle.write("说明")
            with open(
                os.path.join(stage_root, "runtime", "keep.txt"),
                "w",
                encoding="utf-8",
            ) as handle:
                handle.write("keep")
            with open(
                os.path.join(stage_root, "runtime", "__pycache__", "skip.pyc"),
                "wb",
            ) as handle:
                handle.write(b"cache")

            profile = os.path.join(stage_root, "data", "browser-profiles", "tongji-look")
            os.makedirs(profile)
            with open(os.path.join(profile, "Cookies"), "wb") as handle:
                handle.write(b"test")
            zip_path = os.path.join(tempdir, "package.zip")
            result = subprocess.run(
                [sys.executable, helper, stage_root, zip_path],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

            with zipfile.ZipFile(zip_path) as archive:
                names = archive.namelist()
                self.assertFalse(any("browser-profiles" in name for name in names))
                guide = archive.getinfo("jiji-test/使用说明.txt")

        self.assertTrue(guide.flag_bits & 0x800)
        self.assertIn("jiji-test/runtime/keep.txt", names)
        self.assertFalse(any("__pycache__" in name for name in names))
        self.assertFalse(any(name.endswith(".pyc") for name in names))


if __name__ == "__main__":
    unittest.main()
