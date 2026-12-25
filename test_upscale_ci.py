"""CPU integration: archived processor parity plus real RRDB weights/inference.

Full-resolution parity uses a deterministic stand-in for the expensive model
call. The real model gets a separate small CPU inference test. Full-resolution
GPU validation is deliberately a separate, user-approved operation.
"""
import sys
sys.argv.append('--cpu')
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import urllib.request
from unittest.mock import patch
import zipfile

import numpy as np
from PIL import Image, ImageDraw
import torch
import folder_paths
from comfy.cli_args import args as comfy_args
comfy_args.cpu = True
import upscale_runpod as port

ORIGINAL_SHA = '24a0547c5c3231c77a85ef616093ccb8e81d51d8218e74b55b18d71bffbd1ace'
MODEL_SHA = '4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1'


def main():
    torch.set_num_threads(2)
    assert port.original.comfy.model_management.get_torch_device().type == 'cpu'
    assert hashlib.sha256(Path(port.__file__).with_name('upscale_original.py').read_bytes()).hexdigest() == ORIGINAL_SHA
    model = SimpleNamespace(scale=4, model=SimpleNamespace(state_dict=lambda: {'fixed': torch.tensor([1.0])}))
    calls = []

    def deterministic_upscale(upscaler, tensor):
        calls.append(tuple(tensor.shape))
        image = tensor.movedim(-1, 1)
        enlarged = torch.nn.functional.interpolate(image, scale_factor=4, mode='nearest')
        return port.original.IO.NodeOutput(enlarged.movedim(1, -1))

    with tempfile.TemporaryDirectory(prefix='upscale-parity-') as temp:
        root = Path(temp)
        volume, runtime = root / 'global', root / 'container'
        inputs, outputs = volume / 'input', volume / 'output'
        inputs.mkdir(parents=True)
        outputs.mkdir()
        for name, size in [('portrait.png', (144, 216)), ('landscape.png', (216, 144))]:
            image = Image.new('RGB', size, '#496888')
            draw = ImageDraw.Draw(image)
            draw.rectangle((10, 10, size[0] - 10, size[1] - 10), fill='#d2ae6a')
            draw.ellipse((30, 20, 90, 80), fill='#d84b75')
            image.save(root / name)
        with zipfile.ZipFile(inputs / 'mixed.zip', 'w') as bundle:
            for name in ['portrait.png', 'landscape.png']:
                bundle.write(root / name, name)
            bundle.writestr('../unsafe.png', b'not-an-image')
        source_sha = port.original.digest_file(inputs / 'mixed.zip')
        baseline = root / 'baseline'
        (baseline / 'input').mkdir(parents=True)
        shutil.copyfile(inputs / 'mixed.zip', baseline / 'input/mixed.zip')
        folder_paths.set_input_directory(str(inputs))
        folder_paths.set_output_directory(str(outputs))
        with patch.dict(os.environ, {'GLOBAL_VOLUME_PATH': str(volume), 'RUNTIME_PATH': str(runtime)}), \
                patch.object(port.original.ImageUpscaleWithModel, 'execute', deterministic_upscale):
            cases = [
                ('自動（元画像の縦横に合わせてA4）', '余白なし（切り抜き）', '上寄せ'),
                ('A4縦（2480×3508・300dpi）', '全体を収める（余白あり）', '中央'),
                ('A4横（3508×2480・300dpi）', '余白なし（切り抜き）', '右寄せ'),
                ('4K横（3840×2160）', '全体を収める（余白あり）', '中央'),
                ('4K縦（2160×3840）', '余白なし（切り抜き）', '下寄せ'),
            ]
            for mode, fit, position in cases:
                token = port._job.set(baseline)
                try:
                    expected = port.original.BatchUpscale4K.execute(model, 'mixed.zip', fit, position, True, True, mode)
                finally:
                    port._job.reset(token)
                actual = port.BatchUpscale4K.execute(model, 'mixed.zip', fit, position, True, True, mode)
                e, a = json.loads(expected.result[0]), json.loads(actual.result[0])
                assert not a['errors'] and a['new'] == 2 and a['already_done'] == 0, a
                em = json.loads((Path(e['output_directory']) / 'manifest.json').read_text())
                am = json.loads((Path(a['output_directory']) / 'manifest.json').read_text())
                assert em['recipe'] == am['recipe']
                for name in ['portrait.png', 'landscape.png']:
                    er, ar = em['images'][name], am['images'][name]
                    assert er['pixels'] == ar['pixels'] and er['crop_box'] == ar['crop_box']
                    with Image.open(Path(e['output_directory']) / er['output']) as ei, \
                            Image.open(Path(a['output_directory']) / ar['output']) as ai:
                        assert ai.size == tuple(ar['pixels'])
                        assert np.array_equal(np.asarray(ei), np.asarray(ai)), (mode, name)
                        assert ai.info.get('icc_profile')
                        if 'A4' in mode:
                            assert abs(ai.info['dpi'][0] - 300) < 0.1
                        if '余白あり' in fit:
                            assert ai.getpixel((0, 0)) == (255, 255, 255)
                with zipfile.ZipFile(a['download_zip']) as bundle:
                    assert bundle.testzip() is None
                    assert sum(n.endswith('.png') for n in bundle.namelist()) == 2
                    report_name = next(n for n in bundle.namelist() if n.startswith('report_'))
                    assert json.loads(bundle.read(report_name))['output_directory'].startswith(str(outputs))
                assert not list((runtime / 'upscale-jobs').iterdir())
                print('PASS: original/RunPod pixel-identical', mode, fit, flush=True)
            prior_calls = len(calls)
            resumed = port.BatchUpscale4K.execute(model, 'mixed.zip', cases[0][1], cases[0][2], True, True, cases[0][0])
            report = json.loads(resumed.result[0])
            assert report['new'] == 0 and report['already_done'] == 2 and len(calls) == prior_calls
            assert port.original.digest_file(inputs / 'mixed.zip') == source_sha
            shutil.copyfile(inputs / 'mixed.zip', volume / 'mixed.zip')
            notebook = port.BatchUpscale4K.execute(model, 'Notebook ZIP: mixed.zip', cases[0][1], cases[0][2], True, True, cases[0][0])
            assert json.loads(notebook.result[0])['already_done'] == 2
            try:
                port.stage_source('../outside.zip', runtime, volume, inputs)
            except ValueError:
                pass
            else:
                raise AssertionError('Path traversal accepted')
            print('PASS: resume, local staging cleanup, original ZIP unchanged, Notebook ZIP source, traversal rejection', flush=True)

        # The model is a test fixture only, outside the image and persistent data.
        model_path = Path(os.environ.get('UPSCALER_TEST_MODEL_PATH', str(root / 'RealESRGAN_x4plus.pth')))
        if not model_path.exists():
            urllib.request.urlretrieve('https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth', model_path)
        assert port.original.digest_file(model_path) == MODEL_SHA
        from spandrel import ModelLoader
        descriptor = ModelLoader().load_from_state_dict(torch.load(model_path, map_location='cpu', weights_only=True)).eval()
        assert descriptor.scale == 4
        with torch.inference_mode():
            result = descriptor(torch.zeros(1, 3, 16, 16))
        assert result.shape == (1, 3, 64, 64) and torch.isfinite(result).all()
        print('PASS: official RealESRGAN_x4plus SHA256, RRDB load and actual small CPU inference', flush=True)


if __name__ == '__main__':
    main()
