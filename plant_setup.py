"""Persistent deployment data; no network access or package installation at boot."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil


def prepare(global_path, runtime_path, state, comfy_root=Path('/opt/ComfyUI')):
    boot = Path(__file__).parent
    custom = global_path / 'custom_nodes' / 'RunPodOptionalLoRA'
    custom.mkdir(parents=True, exist_ok=True)
    source = custom / '__init__.py'
    if not source.exists():
        source.write_bytes((boot / 'plant_nodes.py').read_bytes())
    # Executable code runs on the local filesystem; Global Volume retains sources.
    local_custom = comfy_root / 'custom_nodes' / 'RunPodOptionalLoRA'
    local_custom.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, local_custom / '__init__.py')
    workflows = global_path / 'workflows'
    workflows.mkdir(exist_ok=True)
    workflow = workflows / 'PlantMilk_LoRA5.json'
    if not workflow.exists():
        workflow.write_bytes((boot / 'PlantMilk_LoRA5.json').read_bytes())
    saved = state.local / 'default' / 'workflows' / workflow.name
    saved.parent.mkdir(parents=True, exist_ok=True)
    # Seed once. A workflow edited and saved in ComfyUI must win on later boots.
    if not saved.exists():
        saved.write_bytes(workflow.read_bytes())
    shutil.copyfile(saved, comfy_root / 'default_workflow.json')
    from upscale_setup import prepare_upscale
    prepare_upscale(global_path, runtime_path, state, comfy_root)
    # User-added nodes are kept as source on Global Volume. Dependencies must be
    # baked into the image; never run arbitrary pip/install scripts at startup.
    for child in (global_path / 'custom_nodes').iterdir():
        if child.name.startswith('.') or child.name == 'RunPodOptionalLoRA':
            continue
        if child.is_dir() and (child / '__init__.py').is_file():
            shutil.copytree(child, comfy_root / 'custom_nodes' / child.name,
                            dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pyc'))
    state.save()
    return workflow


def access_token(global_path):
    """One high-entropy credential reused across Pods; never put it in an image."""
    override = os.getenv('RUNPOD_ACCESS_TOKEN')
    if override:
        return override
    private = global_path / 'private'
    private.mkdir(exist_ok=True)
    path = private / 'access_token.txt'
    if path.exists():
        token = path.read_text(encoding='utf-8').strip()
        if len(token) < 40:
            raise RuntimeError('永続アクセスキーが不正です。自動で上書きしません。')
        return token
    token = secrets.token_urlsafe(48)
    with path.open('x', encoding='utf-8') as handle:
        handle.write(token + '\n')
        handle.flush()
    print('初回のみ表示する永続アクセスキー（安全に保管）: ' + token, flush=True)
    return token
