"""Resumable folder/ZIP upscaling to exact UHD 3840 x 2160."""
import hashlib
import io
import json
import math
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath

import numpy as np
import torch
from PIL import Image, ImageCms, ImageOps, PngImagePlugin
import folder_paths
import comfy.model_management
import comfy.utils
from comfy_api.latest import ComfyExtension, IO
from comfy_extras.nodes_upscale_model import ImageUpscaleWithModel

OUTPUT_FORMATS = {
    "A4縦（2480×3508・300dpi）": (2480, 3508),
    "A4横（3508×2480・300dpi）": (3508, 2480),
    "自動（元画像の縦横に合わせてA4）": None,
    "4K横（3840×2160）": (3840, 2160),
    "4K縦（2160×3840）": (2160, 3840),
}

def output_target(output_format, size):
    if output_format not in OUTPUT_FORMATS:
        raise ValueError('出力サイズを選択してください')
    return OUTPUT_FORMATS[output_format] or ((2480, 3508) if size[1] >= size[0] else (3508, 2480))

EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp'}

def digest_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def sources():
    root = Path(folder_paths.get_input_directory())
    names = ['upscale_4k']
    names += [p.name for p in root.iterdir() if p.is_dir() and p.name != 'upscale_4k']
    names += [p.name for p in root.iterdir() if p.is_file() and p.suffix.lower() == '.zip']
    notebook_root = Path(folder_paths.base_path).resolve().parent
    names += ['Notebook ZIP: ' + p.name for p in notebook_root.iterdir()
        if p.is_file() and p.suffix.lower() == '.zip']
    return names

def rgb_image(image):
    image = ImageOps.exif_transpose(image)
    profile = image.info.get('icc_profile')
    if profile:
        try:
            image = ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                ImageCms.createProfile('sRGB'), outputMode='RGBA' if 'A' in image.getbands() else 'RGB')
        except (ValueError, OSError, ImageCms.PyCMSError):
            image = image.convert('RGBA' if 'A' in image.getbands() else 'RGB')
    if 'A' in image.getbands() or image.mode == 'P':
        rgba = image.convert('RGBA')
        background = Image.new('RGBA', rgba.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, rgba)
    return image.convert('RGB')

def crop_box(width, height, target, position):
    ratio = target[0] / target[1]
    if width / height > ratio:
        crop_w, crop_h = max(1, round(height * ratio)), height
    else:
        crop_w, crop_h = width, max(1, round(width / ratio))
    x, y = (width - crop_w) // 2, (height - crop_h) // 2
    if position == '上寄せ': y = 0
    if position == '下寄せ': y = height - crop_h
    if position == '左寄せ': x = 0
    if position == '右寄せ': x = width - crop_w
    return x, y, x + crop_w, y + crop_h

class BatchUpscale4K(IO.ComfyNode):
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id="BatchUpscale4K", display_name="一括高画質化（A4縦・横・自動／4K）", category="画像 / 4K一括", is_output_node=True,
            inputs=[IO.UpscaleModel.Input("upscale_model", display_name="高画質化モデル"),
                IO.Combo.Input("source", options=sources(), display_name="入力フォルダー・ZIP"),
                IO.Combo.Input("fit_mode", options=["余白なし（切り抜き）", "全体を収める（余白あり）"], display_name="画面への収め方"),
                IO.Combo.Input("crop_position", options=["中央", "上寄せ", "下寄せ", "左寄せ", "右寄せ"], display_name="切抜き位置"),
                IO.Boolean.Input("include_subfolders", default=True, display_name="サブフォルダーも処理"),
                IO.Boolean.Input("make_download_zip", default=True, display_name="まとめZIPを保存"),
                IO.Combo.Input("output_format", options=list(OUTPUT_FORMATS), default="4K横（3840×2160）", display_name="出力サイズ・縦横")],
            outputs=[IO.String.Output(display_name="処理結果")])

    @classmethod
    def fingerprint_inputs(cls, **kwargs):
        return float('nan')

    @classmethod
    def execute(cls, upscale_model, source, fit_mode, crop_position,
                include_subfolders=True, make_download_zip=True, output_format="4K横（3840×2160）"):
        root = Path(folder_paths.get_input_directory()).resolve()
        if source.startswith('Notebook ZIP: '):
            root = Path(folder_paths.base_path).resolve().parent
            source_path = (root / source[len('Notebook ZIP: '):]).resolve()
            if not source_path.is_file() or source_path.suffix.lower() != '.zip':
                raise ValueError('NotebookへアップロードしたZIPを選択してください')
        else:
            source_path = (root / source).resolve()
        if not source_path.is_relative_to(root):
            raise ValueError('入力はComfyUI/input内のフォルダーまたはZIPを選んでください')
        archive = None
        entries = []
        if source_path.is_dir():
            candidates = source_path.rglob('*') if include_subfolders else source_path.glob('*')
            entries = [(p.relative_to(source_path).as_posix(), p) for p in candidates
                if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(source_path)
                and p.suffix.lower() in EXTENSIONS]
        elif source_path.is_file() and source_path.suffix.lower() == '.zip':
            archive = zipfile.ZipFile(source_path)
            for item in archive.infolist():
                name = PurePosixPath(item.filename.replace('\\', '/'))
                if item.is_dir() or name.is_absolute() or '..' in name.parts or '__MACOSX' in name.parts:
                    continue
                if (item.external_attr >> 16) & 0o170000 == 0o120000:
                    continue
                if not include_subfolders and len(name.parts) > 1:
                    continue
                if name.suffix.lower() in EXTENSIONS:
                    if item.file_size > 256 * 1024**2:
                        raise ValueError('ZIP内の画像1枚が256MiBを超えています。通常のPNG/JPEGへ変換してください')
                    entries.append((name.as_posix(), item))
        else:
            raise ValueError('画像をinput/upscale_4kにまとめるか、ZIPをinputにアップロードしてください')
        entries.sort(key=lambda pair: pair[0].casefold())
        if not entries:
            if archive: archive.close()
            raise ValueError('画像がありません。PNG/JPEG/WebP/TIFF/BMPをまとめて入れてください')
        # Include the actual model weights so changing the upscaler cannot reuse stale results.
        model_hash = hashlib.sha256()
        for key, tensor in sorted(upscale_model.model.state_dict().items()):
            model_hash.update(key.encode())
            model_hash.update(tensor.detach().cpu().contiguous().numpy().tobytes())
        recipe = {'version': 3, 'output_format': output_format, 'fit_mode': fit_mode, 'crop_position': crop_position,
            'model_sha256': model_hash.hexdigest()}
        recipe_hash = hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()[:12]
        label = re.sub(r'[^\w.-]+', '_', source_path.stem)[:60] or 'images'
        outdir = Path(folder_paths.get_output_directory()) / ('A4_300dpi' if 'A4' in output_format else ('4K_2160x3840' if '縦' in output_format else '4K_3840x2160')) / (label + '_' + recipe_hash)
        outdir.mkdir(parents=True, exist_ok=True)
        manifest_path = outdir / 'manifest.json'
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {'recipe': recipe, 'images': {}}
        progress = comfy.utils.ProgressBar(len(entries))
        done, skipped, errors, previews, output_names = 0, 0, [], [], []
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
        try:
            for index, (name, item) in enumerate(entries):
                comfy.model_management.throw_exception_if_processing_interrupted()
                try:
                    if archive:
                        data = archive.read(item)
                        source_hash = hashlib.sha256(data).hexdigest()
                        opened = Image.open(io.BytesIO(data))
                    else:
                        source_hash = digest_file(item)
                        opened = Image.open(item)
                    old = manifest['images'].get(name)
                    if old and old['source_sha256'] == source_hash:
                        old_path = outdir / old['output']
                        if old_path.is_file() and digest_file(old_path) == old['output_sha256']:
                            opened.close()
                            skipped += 1
                            output_names.append(old['output'])
                            if len(previews) < 6:
                                previews.append({'filename': old['output'],
                                    'subfolder': outdir.relative_to(folder_paths.get_output_directory()).as_posix(), 'type': 'output'})
                            continue
                    with opened:
                        image = rgb_image(opened)
                    target = output_target(output_format, image.size)
                    original_size = image.size
                    box = crop_box(*image.size, target, crop_position) if fit_mode == "余白なし（切り抜き）" else (0, 0, image.width, image.height)
                    cropped = image.crop(box)
                    content_target = target if fit_mode == "余白なし（切り抜き）" else ImageOps.contain(cropped, target, Image.Resampling.LANCZOS).size
                    ai_applied = cropped.width < content_target[0] or cropped.height < content_target[1]
                    if ai_applied:
                        cropped.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                        factor = max(1, content_target[0] / (cropped.width * upscale_model.scale),
                            content_target[1] / (cropped.height * upscale_model.scale))
                        if factor > 1:
                            cropped = cropped.resize((math.ceil(cropped.width * factor),
                                math.ceil(cropped.height * factor)), Image.Resampling.LANCZOS)
                        tensor = torch.from_numpy(np.asarray(cropped).astype(np.float32) / 255)[None, ...]
                        result = ImageUpscaleWithModel.execute(upscale_model, tensor).result
                        pixels = result[0][0].detach().float().cpu().numpy()
                        enlarged = Image.fromarray(np.clip(np.rint(pixels * 255), 0, 255).astype(np.uint8))
                        del result, tensor, pixels
                    else:
                        enlarged = cropped
                    if fit_mode == "余白なし（切り抜き）":
                        final = ImageOps.fit(enlarged, target, method=Image.Resampling.LANCZOS)
                    else:
                        contained = ImageOps.contain(enlarged, target, Image.Resampling.LANCZOS)
                        final = Image.new('RGB', target, (255, 255, 255))
                        final.paste(contained, ((target[0] - contained.width) // 2, (target[1] - contained.height) // 2))
                    required = target[0] * target[1] * 3 + 128 * 1024**2
                    if shutil.disk_usage(outdir).free < required:
                        raise OSError('出力先の空き容量が不足しています')
                    stem = re.sub(r'[^\w.-]+', '_', PurePosixPath(name).stem)[:70] or 'image'
                    identity = hashlib.sha256((name + source_hash).encode()).hexdigest()[:12]
                    filename = stem + '_' + identity + '_upscaled.png'
                    if (outdir / filename).exists():
                        filename = stem + '_' + identity + '_' + uuid.uuid4().hex[:6] + '_upscaled.png'
                    metadata = PngImagePlugin.PngInfo()
                    metadata.add_text('4K source sha256', source_hash)
                    metadata.add_text('4K recipe', recipe_hash)
                    with (outdir / filename).open('xb') as output:
                        final.save(output, 'PNG', icc_profile=srgb, pnginfo=metadata, **({'dpi': (300, 300)} if 'A4' in output_format else {}))
                    record = {'source_sha256': source_hash, 'output': filename,
                        'output_sha256': digest_file(outdir / filename), 'pixels': target,
                        'original_pixels': original_size, 'crop_box': box, 'ai_applied': ai_applied}
                    manifest['images'][name] = record
                    temp = manifest_path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
                    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
                    temp.replace(manifest_path)
                    done += 1
                    output_names.append(filename)
                    if len(previews) < 6:
                        previews.append({'filename': filename,
                            'subfolder': outdir.relative_to(folder_paths.get_output_directory()).as_posix(), 'type': 'output'})
                except Exception as error:
                    comfy.model_management.throw_exception_if_processing_interrupted()
                    errors.append({'source': name, 'error': str(error)})
                finally:
                    progress.update_absolute(index + 1, len(entries))
        finally:
            if archive: archive.close()
        report = {'new': done, 'already_done': skipped, 'errors': errors,
            'source': source, 'output_directory': str(outdir), 'output_format': output_format, 'fit_mode': fit_mode}
        report_name = 'report_' + time.strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:6] + '.json'
        (outdir / report_name).write_text(json.dumps(report, ensure_ascii=False, indent=2))
        if make_download_zip and output_names:
            size = sum((outdir / n).stat().st_size for n in output_names)
            if shutil.disk_usage(outdir).free < size + 64 * 1024**2:
                raise OSError('PNGは保存済みですが、まとめZIP用の空き容量が不足しています')
            # A new archive each run; never replace earlier files or source images.
            zip_name = '4K_results_' + time.strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:6] + '.zip'
            with zipfile.ZipFile(outdir / zip_name, 'x', compression=zipfile.ZIP_STORED) as bundle:
                for filename in output_names:
                    bundle.write(outdir / filename, filename)
                bundle.write(outdir / report_name, report_name)
            report['download_zip'] = str(outdir / zip_name)
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if done + skipped == 0:
            raise RuntimeError('処理できた画像がありません: ' + text)
        return IO.NodeOutput(text, ui={'images': previews, 'text': [text]})

class Upscale4KExtension(ComfyExtension):
    async def get_node_list(self):
        return [BatchUpscale4K]


async def comfy_entrypoint():
    return Upscale4KExtension()
