import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from plant_setup import access_token


class PlantTests(unittest.TestCase):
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
