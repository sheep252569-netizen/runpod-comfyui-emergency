"""Model-free integration test, run inside the built image on a CPU CI runner."""
import argparse
import http.cookiejar
import json
import os
import subprocess
import sys
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request


def wait_ready(url, timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(1)
    raise RuntimeError(f"Service did not become ready: {url}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--health-only", action="store_true")
    parser.add_argument("--check-restart", action="store_true")
    args = parser.parse_args()
    wait_ready("http://127.0.0.1:8188/healthz", timeout=3 if args.health_only else 240)
    if args.health_only:
        return
    wait_ready("http://127.0.0.1:8888/login")
    client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    token = os.environ["RUNPOD_ACCESS_TOKEN"]
    client.open("http://127.0.0.1:8188/__login",
                urllib.parse.urlencode({"token": token}).encode()).close()
    with client.open("http://127.0.0.1:8188/system_stats") as response:
        assert "system" in json.load(response)
    with client.open("http://127.0.0.1:8188/object_info") as response:
        info = json.load(response)
        assert "KSampler" in info
        assert "BatchUpscale4K" in info
        assert info['RunPodOptionalLoRA']['input']['required']['lora_name'][0][0] == 'None'
    with client.open("http://127.0.0.1:8188/default_workflow") as response:
        default = json.load(response)
        assert sum(n['type'] == 'RunPodOptionalLoRA' for n in default['nodes']) == 5
        assert next(n for n in default['nodes'] if n['type'] == 'CheckpointLoaderSimple')['widgets_values'] == ['Plant Milk.safetensors']
        for link_id, source, source_slot, target, target_slot, kind in default['links']:
            by_id = {n['id']: n for n in default['nodes']}
            assert link_id in by_id[source]['outputs'][source_slot]['links']
            assert by_id[target]['inputs'][target_slot]['link'] == link_id
            assert by_id[source]['outputs'][source_slot]['type'] == by_id[target]['inputs'][target_slot]['type'] == kind
    with client.open("http://127.0.0.1:8188/settings") as response:
        assert json.load(response)["Comfy.Locale"] == "ja"
    with client.open("http://127.0.0.1:8188/object_info/BatchUpscale4K") as response:
        batch = json.load(response)['BatchUpscale4K']['input']['required']
        def options(spec):
            return spec[0] if isinstance(spec[0], list) else spec[1]['options']
        assert 'A4縦（2480×3508・300dpi）' in options(batch['output_format']), batch
        assert '全体を収める（余白あり）' in options(batch['fit_mode']), batch
    with client.open("http://127.0.0.1:8188/v2/manager/version") as response:
        assert response.status == 200
    request = urllib.request.Request("http://127.0.0.1:8888/api/status",
                                     headers={"Authorization": "token " + token})
    with urllib.request.urlopen(request) as response:
        assert "connections" in json.load(response)
    request = urllib.request.Request("http://127.0.0.1:8888/api/contents/models/checkpoints?content=1",
                                     headers={"Authorization": "token " + token})
    with urllib.request.urlopen(request) as response:
        directory = json.load(response)
        assert directory['type'] == 'directory' and directory['name'] == 'checkpoints'
    global_path = Path(os.environ["GLOBAL_VOLUME_PATH"])
    state_root = global_path / "state" / "comfy-user"
    name = "default/workflows/起動確認.json"
    if args.check_restart:
        assert json.loads((Path(os.environ["RUNTIME_PATH"]) / "user" / name).read_text())["version"] == 0.4
        print("PASS: Terminate相当のコンテナ破棄後、同じVolumeからワークフローと日本語設定を復元")
    else:
        payload = json.dumps({"version": 0.4, "nodes": [], "links": []}).encode()
        url = "http://127.0.0.1:8188/userdata/" + urllib.parse.quote("workflows/起動確認.json", safe="")
        request = urllib.request.Request(url, data=payload,
                                        headers={"Content-Type": "application/json"}, method="POST")
        client.open(request).close()
        index = json.loads((state_root / "index.json").read_text())
        assert name in index
        assert json.loads((state_root / "files" / name).read_text())["version"] == 0.4
        print("PASS: ComfyUI, Manager, JupyterLab, 日本語設定、UI保存直後のGlobal Volume永続化")
    assert not list((global_path / "models").rglob("*.safetensors"))
    assert not list((global_path / "models").rglob("*.ckpt"))
    if not args.check_restart:
        env = os.environ.copy()
        env['PYTHONPATH'] = '/opt/ComfyUI'
        subprocess.run([sys.executable, '/opt/boot/test_upscale_ci.py'],
                       cwd='/opt/ComfyUI', env=env, check=True)


if __name__ == "__main__":
    main()
