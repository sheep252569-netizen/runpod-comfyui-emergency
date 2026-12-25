"""Seed the migrated upscaler without replacing Plant Milk or user settings."""
from pathlib import Path
import shutil


def prepare_upscale(global_path, runtime_path, state, comfy_root):
    boot = Path(__file__).parent
    custom = global_path / 'custom_nodes' / 'RunPodA4Upscale'
    custom.mkdir(parents=True, exist_ok=True)
    for name, source in [('__init__.py', 'upscale_runpod.py'),
                         ('upscale_original.py', 'upscale_original.py')]:
        target = custom / name
        if not target.exists():
            target.write_bytes((boot / source).read_bytes())
    workflow_name = 'A4_4K_一括高画質化_縦横自動.json'
    canonical = global_path / 'workflows' / workflow_name
    canonical.parent.mkdir(parents=True, exist_ok=True)
    if not canonical.exists():
        canonical.write_bytes((boot / workflow_name).read_bytes())
    saved = state.local / 'default' / 'workflows' / workflow_name
    saved.parent.mkdir(parents=True, exist_ok=True)
    if not saved.exists():
        shutil.copyfile(canonical, saved)
    (global_path / 'input' / 'upscale_4k').mkdir(parents=True, exist_ok=True)
    (global_path / 'models' / 'upscale_models').mkdir(parents=True, exist_ok=True)
    (runtime_path / 'upscale-jobs').mkdir(parents=True, exist_ok=True)
    # The caller copies persistent custom node sources locally afterwards.
    # The default Plant Milk workflow and credential code are left untouched.
