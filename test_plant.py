import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from plant_setup import access_token, prepare
from test_persistence import temporary_root, PersistentState


class PlantTests(unittest.TestCase):
    def test_saved_default_workflow_survives_recreation(self):
        with temporary_root() as root:
            volume = root / 'global'
            first = PersistentState(root / 'container1/user', volume / 'state/comfy-user')
            first.restore()
            prepare(volume, root / 'container1', first, root / 'comfy1')
            saved = first.local / 'default/workflows/PlantMilk_LoRA5.json'
            workflow = json.loads(saved.read_text(encoding='utf-8'))
            next(n for n in workflow['nodes'] if n['type'] == 'KSampler')['widgets_values'][3] = 4.4
            saved.write_text(json.dumps(workflow), encoding='utf-8')
            first.save()
            second = PersistentState(root / 'container2/user', volume / 'state/comfy-user')
            second.restore()
            prepare(volume, root / 'container2', second, root / 'comfy2')
            restored = json.loads((root / 'comfy2/default_workflow.json').read_text(encoding='utf-8'))
            self.assertEqual(next(n for n in restored['nodes'] if n['type'] == 'KSampler')['widgets_values'][3], 4.4)

    def test_persistent_key_is_reused_without_printing_again(self):
        import contextlib
        import io
        with temporary_root() as root, patch.dict(os.environ, {}, clear=True):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                first = access_token(root)
            self.assertGreaterEqual(len(first), 40)
            self.assertIn(first, output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                second = access_token(root)
            self.assertEqual(first, second)
            self.assertEqual(output.getvalue(), '')

    def test_build_context_includes_runtime_sources(self):
        root = Path(__file__).parent
        allowed = (root / '.dockerignore').read_text().splitlines()
        for name in ['runtime.py', 'smoke_test.py', 'plant_setup.py', 'plant_nodes.py', 'jupyter_model_routes.py', 'PlantMilk_LoRA5.json']:
            self.assertIn('!' + name, allowed)
            self.assertTrue((root / name).is_file())

    def test_optional_lora_bypass_and_active_chain(self):
        calls = []
        class Loader:
            def load_lora(self, *args):
                calls.append(args)
                return args[0] + 1, args[1] + 1
        with patch.dict(sys.modules, {'folder_paths': types.SimpleNamespace(get_filename_list=lambda _: ['test.safetensors']), 'nodes': types.SimpleNamespace(LoraLoader=Loader)}):
            spec = importlib.util.spec_from_file_location('optional_test', Path(__file__).with_name('plant_nodes.py'))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            node = mod.RunPodOptionalLoRA()
            self.assertEqual(node.apply(0, 0, True, 'None', .8, .8), (0, 0))
            self.assertEqual(node.apply(0, 0, False, 'test.safetensors', .8, .8), (0, 0))
            m, c = 0, 0
            for _ in range(5):
                m, c = node.apply(m, c, True, 'test.safetensors', .8, .8)
            self.assertEqual((m, c), (5, 5))
            self.assertEqual(len(calls), 5)

    def test_workflow_link_integrity_and_api_defaults(self):
        root = Path(__file__).parent
        gui = json.loads((root / 'PlantMilk_LoRA5.json').read_text(encoding='utf-8'))
        by_id = {n['id']: n for n in gui['nodes']}
        for lid, a, ao, b, bi, kind in gui['links']:
            self.assertIn(lid, by_id[a]['outputs'][ao]['links'])
            self.assertEqual(by_id[b]['inputs'][bi]['link'], lid)
            self.assertEqual(by_id[a]['outputs'][ao]['type'], kind)
            self.assertEqual(by_id[b]['inputs'][bi]['type'], kind)
        api = json.loads((root / 'PlantMilk_LoRA5_API.json').read_text(encoding='utf-8'))
        self.assertEqual(api['10']['inputs']['steps'], 28)
        self.assertEqual(api['10']['inputs']['cfg'], 3.5)
        self.assertEqual(api['9']['inputs']['width'], 896)
        self.assertEqual(api['9']['inputs']['height'], 1264)
        self.assertEqual(sum(n['type'] == 'RunPodOptionalLoRA' for n in gui['nodes']), 5)


if __name__ == '__main__':
    unittest.main()
