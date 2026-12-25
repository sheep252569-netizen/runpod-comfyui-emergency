"""RunPod filesystem adapter for the unmodified Paperspace A4/4K processor.

Only storage locations and publication are adapted. Resampling, model calls,
colour management, crop rules, PNG encoding and node widgets stay upstream.
"""
from contextvars import ContextVar
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile

import folder_paths

_spec = importlib.util.spec_from_file_location(
    __name__ + '_paperspace', Path(__file__).with_name('upscale_original.py'))
original = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(original)
_job = ContextVar('upscale_job_paths', default=None)


class StoragePaths:
    @property
    def base_path(self):
        job = _job.get()
        return str((job or Path(os.environ.get('GLOBAL_VOLUME_PATH', '/workspace-global'))) / 'ComfyUI')

    def get_input_directory(self):
        job = _job.get()
        return str(job / 'input') if job else folder_paths.get_input_directory()

    def get_output_directory(self):
        job = _job.get()
        return str(job / 'output') if job else folder_paths.get_output_directory()


# This proxy is private to the archived processor; never monkeypatch ComfyUI.
original.folder_paths = StoragePaths()


def copy_file(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target.parent).free < source.stat().st_size + 64 * 1024**2:
        raise OSError('Pod内の一時作業領域の空き容量が不足しています')
    shutil.copyfile(source, target)


def stage_source(source, job, global_root, input_root):
    if source.startswith('Notebook ZIP: '):
        root = global_root.resolve()
        path = (root / source[len('Notebook ZIP: '):]).resolve()
        target = job / path.name
    else:
        root = input_root.resolve()
        path = (root / source).resolve()
        target = job / 'input' / source
    if not path.is_relative_to(root):
        raise ValueError('入力は永続保存先のフォルダーまたはZIPを選んでください')
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for item in path.rglob('*'):
            if (item.is_file() and not item.is_symlink()
                    and item.resolve().is_relative_to(path)
                    and item.suffix.lower() in original.EXTENSIONS):
                copy_file(item, target / item.relative_to(path))
    elif path.is_file() and path.suffix.lower() == '.zip':
        copy_file(path, target)
    else:
        raise ValueError('入力フォルダーまたはZIPが見つかりません')
    return path


def restore_resume_files(output_root, local_output, source_path, output_format):
    category = ('A4_300dpi' if 'A4' in output_format else
                ('4K_2160x3840' if '縦' in output_format else '4K_3840x2160'))
    label = re.sub(r'[^\w.-]+', '_', source_path.stem)[:60] or 'images'
    parent = output_root / category
    if not parent.exists():
        return
    for directory in parent.iterdir():
        if not directory.is_dir() or not directory.name.startswith(label + '_'):
            continue
        for file in directory.iterdir():
            if file.is_file() and (file.name == 'manifest.json' or file.suffix.lower() == '.png'):
                copy_file(file, local_output / file.relative_to(output_root))


def rewrite_report(report, local_output, output_root):
    result = dict(report)
    for key in ('output_directory', 'download_zip'):
        if key in result:
            result[key] = str(output_root / Path(result[key]).relative_to(local_output))
    return result


def publish(local_output, output_root):
    if not local_output.exists():
        return
    # ZIP creation/repacking stays local; only finished files go to the volume.
    for file in local_output.rglob('report_*.json'):
        report = rewrite_report(json.loads(file.read_text()), local_output, output_root)
        file.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    for file in local_output.rglob('*.zip'):
        replacement = file.with_suffix('.repack')
        with zipfile.ZipFile(file) as src, zipfile.ZipFile(replacement, 'x', compression=zipfile.ZIP_STORED) as dst:
            for entry in src.infolist():
                nearby = file.parent / entry.filename
                if entry.filename.startswith('report_') and nearby.is_file():
                    dst.write(nearby, entry.filename)
                else:
                    with src.open(entry) as reader, dst.open(entry, 'w') as writer:
                        shutil.copyfileobj(reader, writer, 1024 * 1024)
        replacement.replace(file)
    files = sorted((p for p in local_output.rglob('*') if p.is_file()),
                   key=lambda p: p.name == 'manifest.json')
    for file in files:
        target = output_root / file.relative_to(local_output)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and original.digest_file(target) == original.digest_file(file):
            continue
        # The processor's manifest can be updated; generated PNGs/ZIPs cannot.
        if target.exists() and target.name != 'manifest.json':
            raise FileExistsError('既存の出力を上書きしません: ' + str(target))
        with file.open('rb') as reader, target.open('wb' if target.name == 'manifest.json' else 'xb') as writer:
            shutil.copyfileobj(reader, writer, 1024 * 1024)
        if original.digest_file(target) != original.digest_file(file):
            raise OSError('永続保存先への書き込み検証に失敗しました: ' + str(target))


class BatchUpscale4K(original.BatchUpscale4K):
    @classmethod
    def execute(cls, upscale_model, source, fit_mode, crop_position,
                include_subfolders=True, make_download_zip=True,
                output_format='4K横（3840×2160）'):
        global_root = Path(os.environ.get('GLOBAL_VOLUME_PATH', '/workspace-global'))
        input_root = Path(folder_paths.get_input_directory())
        output_root = Path(folder_paths.get_output_directory())
        scratch = Path(os.environ.get('RUNTIME_PATH', '/opt/runtime')) / 'upscale-jobs'
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='batch-', dir=scratch) as temp:
            job = Path(temp)
            (job / 'input').mkdir()
            source_path = stage_source(source, job, global_root, input_root)
            local_output = job / 'output'
            restore_resume_files(output_root, local_output, source_path, output_format)
            token = _job.set(job)
            try:
                result = original.BatchUpscale4K.execute(
                    upscale_model, source, fit_mode, crop_position,
                    include_subfolders, make_download_zip, output_format)
            finally:
                _job.reset(token)
                # Keep completed images even if cancelled/another input fails.
                publish(local_output, output_root)
            report = rewrite_report(json.loads(result.result[0]), local_output, output_root)
            text = json.dumps(report, ensure_ascii=False, indent=2)
            ui = dict(result.ui or {})
            ui['text'] = [text]
            return original.IO.NodeOutput(text, ui=ui)


class Upscale4KExtension(original.ComfyExtension):
    async def get_node_list(self):
        return [BatchUpscale4K]


async def comfy_entrypoint():
    return Upscale4KExtension()
