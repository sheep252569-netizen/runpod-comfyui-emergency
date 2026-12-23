"""Stdlib-only persistence tests; no ComfyUI, Docker, or GPU needed locally."""
import ast
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import contextlib
import shutil
import unittest
import uuid


source = Path(__file__).with_name("runtime.py").read_text(encoding="utf-8")
tree = ast.parse(source)
selected = [node for node in tree.body if
            isinstance(node, (ast.FunctionDef, ast.ClassDef))
            and node.name in {"valid_relative", "PersistentState"}]
scope = {"Path": Path, "PurePosixPath": PurePosixPath, "json": json, "hashlib": hashlib,
         "TEXT_SUFFIXES": {".json", ".ini", ".jupyterlab-settings"},
         "EXCLUDED": {"cache", "logs"}}
exec(compile(ast.Module(body=selected, type_ignores=[]), "runtime.py", "exec"), scope)
PersistentState = scope["PersistentState"]
valid_relative = scope["valid_relative"]


@contextlib.contextmanager
def temporary_root():
    parent = Path(__file__).resolve().parent / ".test-run"
    root = parent / uuid.uuid4().hex
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        # Only this test's resolved child directory may be recursively removed.
        if root.resolve().parent != parent.resolve():
            raise RuntimeError("Unsafe test cleanup path")
        shutil.rmtree(root)


class PersistenceTests(unittest.TestCase):
    def test_restores_after_container_discard_and_persists_deletion(self):
        with temporary_root() as root:
            root = Path(root)
            first = PersistentState(root / "container1", root / "global")
            first.restore()
            workflow = first.local / "default" / "workflows" / "日本語.json"
            workflow.write_text('{"nodes": []}', encoding="utf-8")
            (first.local / "comfyui.db").write_bytes(b"SQLite is never persisted")
            first.save()
            before = (first.remote / "index.json").stat().st_mtime_ns
            first.save()
            self.assertEqual(before, (first.remote / "index.json").stat().st_mtime_ns)
            second = PersistentState(root / "container2", root / "global")
            second.restore()
            self.assertEqual(json.loads((second.local / "default/comfy.settings.json").read_text())["Comfy.Locale"], "ja")
            restored = second.local / "default/workflows/日本語.json"
            self.assertTrue(restored.exists())
            self.assertFalse((second.local / "comfyui.db").exists())
            restored.unlink()
            second.save()
            third = PersistentState(root / "container3", root / "global")
            third.restore()
            self.assertFalse((third.local / "default/workflows/日本語.json").exists())

    def test_rejects_traversal_and_detects_corrupt_snapshot(self):
        for name in ("../secret", "/etc/passwd", "C:\\secret", "default/../../secret"):
            with self.assertRaises(ValueError):
                valid_relative(name)
        with temporary_root() as root:
            root = Path(root)
            state = PersistentState(root / "one", root / "global")
            state.restore()
            (state.remote / "files/default/comfy.settings.json").write_text("corrupted")
            with self.assertRaises(RuntimeError):
                PersistentState(root / "two", root / "global").restore()


if __name__ == "__main__":
    unittest.main()
