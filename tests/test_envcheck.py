import os
import shutil
import socket
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import environment_check as env  # noqa: E402
import studio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class EnvCheckModuleTest(unittest.TestCase):
    def test_check_python_ok_on_test_runner(self):
        c = env.check_python()
        self.assertEqual(c["status"], "ok")
        self.assertTrue(c["detail"].startswith("3."))

    def test_check_modules_fails_on_missing_required(self):
        orig = dict(env.REQUIRED_MODULES)
        try:
            env.REQUIRED_MODULES["definitely_not_installed_xyz"] = "fake"
            c = env.check_modules()
            self.assertEqual(c["status"], "fail")
            self.assertIn("definitely_not_installed_xyz", c["detail"])
            self.assertIn("pip install", c["fix"])
        finally:
            env.REQUIRED_MODULES.clear()
            env.REQUIRED_MODULES.update(orig)

    def test_check_gpu_warns_without_nvidia_smi(self):
        orig = env.NVIDIA_SMI
        try:
            env.NVIDIA_SMI = "/nonexistent/nvidia-smi"
            c = env.check_gpu()
            self.assertEqual(c["status"], "warn")
        finally:
            env.NVIDIA_SMI = orig

    def test_check_ports_free_and_occupied(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            busy_port = s.getsockname()[1]
            c = env.check_ports(ports=(busy_port, 55901), own=())
            self.assertIn(str(busy_port), c["detail"])
            self.assertIn("55901", c["detail"])

    def test_check_models_ok_missing_and_hash_mismatch(self):
        tmp = tempfile.mkdtemp()
        try:
            c = env.check_models(tmp)
            self.assertEqual(c["status"], "fail")
            self.assertIn("НЕТ", c["detail"])
            mdir = os.path.join(tmp, "models")
            os.makedirs(mdir, exist_ok=True)
            import json
            man = {}
            for rel in env.REQUIRED_MODELS:
                with open(os.path.join(tmp, rel), "wb") as f:
                    f.write(b"data-" + rel.encode())
                man[rel] = env._sha256_of(os.path.join(tmp, rel))
            with open(os.path.join(tmp, env.MANIFEST_FILE), "w") as f:
                json.dump(man, f)
            self.assertEqual(env.check_models(tmp)["status"], "ok")
            self.assertEqual(env.check_models(tmp, verify_hash=True)["status"], "ok")
            first = env.REQUIRED_MODELS[0]
            with open(os.path.join(tmp, first), "wb") as f:
                f.write(b"corrupted!")
            bad = env.check_models(tmp, verify_hash=True)
            self.assertEqual(bad["status"], "fail")
            self.assertIn("sha256", bad["detail"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_run_checks_structure(self):
        tmp = tempfile.mkdtemp()
        try:
            res = env.run_checks(base_dir=tmp)
            self.assertIn("ok", res)
            self.assertIn("at", res)
            names = [c["name"] for c in res["checks"]]
            for expected in ("Python", "Python-модули", "GPU", "VRAM",
                             "Модели", "Порты", "Движки", "Ollama"):
                self.assertIn(expected, names)
            for c in res["checks"]:
                self.assertIn(c["status"], ("ok", "warn", "fail", "skip"))
                self.assertIsInstance(c["detail"], str)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_format_report_has_markers_and_summary(self):
        tmp = tempfile.mkdtemp()
        try:
            res = env.run_checks(base_dir=tmp)
            text = env.format_report(res)
            self.assertIn("[XX]", text)
            self.assertIn("ИТОГ:", text)
            self.assertIn("Environment check", text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cli_main_returns_one_in_empty_dir(self):
        tmp = tempfile.mkdtemp()
        try:
            old_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                self.assertEqual(env.main([]), 1)
            finally:
                os.chdir(old_cwd)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class EnvCheckApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_envcheck_endpoint(self):
        r = self.client.get("/api/envcheck")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertIn("ok", d)
        self.assertGreater(len(d["checks"]), 5)

    def test_envcheck_endpoint_hash_flag(self):
        r = self.client.get("/api/envcheck?hash=1")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertIn("ok", d)


if __name__ == "__main__":
    unittest.main()
