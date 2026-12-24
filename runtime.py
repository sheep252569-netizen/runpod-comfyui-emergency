"""Minimal startup, durable text settings, and authenticated ComfyUI proxy.

Application/Python/SQLite live on the container disk. Only data lives on Global
Volume. The proxy commits settings/workflows before acknowledging UI mutations.
No model downloads, package installations, or updates happen at startup.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import secrets
import signal
import sys

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web
from plant_setup import prepare, access_token

LOG = logging.getLogger("runpod-boot")
TEXT_SUFFIXES = {".json", ".yaml", ".yml", ".ini", ".toml", ".txt", ".css",
                 ".jupyterlab-settings", ".jupyterlab-workspace"}
EXCLUDED = {"cache", "__pycache__", "logs", "node_modules", ".git"}
MODEL_DIRS = ("checkpoints", "loras", "vae", "text_encoders", "clip", "clip_vision",
              "diffusion_models", "unet", "embeddings", "controlnet", "upscale_models")


def valid_relative(name: str) -> Path:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
        raise ValueError("Invalid persistent state path")
    return Path(path)


class PersistentState:
    """Small text files only; no SQLite, locks, executable environments or caches."""

    def __init__(self, local: Path, remote: Path, seed_comfy: bool = True):
        self.local, self.remote = local, remote
        self.seed_comfy = seed_comfy
        self.hashes: dict[str, str] = {}

    def restore(self) -> None:
        self.local.mkdir(parents=True, exist_ok=True)
        self.remote.mkdir(parents=True, exist_ok=True)
        index_path = self.remote / "index.json"
        if index_path.exists():
            index = json.loads(index_path.read_text(encoding="utf-8"))
            for name, expected_hash in index.items():
                relative = valid_relative(name)
                data = (self.remote / "files" / relative).read_bytes()
                if hashlib.sha256(data).hexdigest() != expected_hash:
                    raise RuntimeError(f"Persistent settings checksum mismatch: {name}")
                target = self.local / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            self.hashes = index
        if self.seed_comfy:
            settings_path = self.local / "default" / "comfy.settings.json"
            if not settings_path.exists():
                settings_path.parent.mkdir(parents=True, exist_ok=True)
                settings_path.write_text(json.dumps({"Comfy.Locale": "ja"}), encoding="utf-8")
            (self.local / "default" / "workflows").mkdir(parents=True, exist_ok=True)
        self.save()

    def save(self) -> None:
        current: dict[str, str] = {}
        for source in self.local.rglob("*"):
            relative = source.relative_to(self.local)
            if (source.is_symlink() or not source.is_file()
                    or source.suffix.lower() not in TEXT_SUFFIXES
                    or any(part in EXCLUDED for part in relative.parts)
                    or source.stat().st_size > 20_000_000):
                continue
            data = source.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            name = relative.as_posix()
            current[name] = digest
            if self.hashes.get(name) != digest:
                target = self.remote / "files" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                # Object-backed Global Volume does not support atomic rename.
                with target.open("wb") as handle:
                    handle.write(data)
                    handle.flush()
        if current != self.hashes:
            with (self.remote / "index.json").open("w", encoding="utf-8") as handle:
                json.dump(current, handle, ensure_ascii=False, sort_keys=True)
                handle.flush()
            self.hashes = current


def configure_paths(global_path: Path, runtime_path: Path) -> PersistentState:
    if not os.path.ismount(global_path) and os.getenv("RUNPOD_SMOKE_TEST") != "1":
        raise RuntimeError(f"Global Volumeが {global_path} にマウントされていません。起動を中止します。")
    for name in ("models", "input", "output", "state"):
        (global_path / name).mkdir(parents=True, exist_ok=True)
    for name in MODEL_DIRS:
        (global_path / "models" / name).mkdir(exist_ok=True)
    for name in ("temp", "cache", "jupyter", "user"):
        (runtime_path / name).mkdir(parents=True, exist_ok=True)
    state = PersistentState(runtime_path / "user", global_path / "state" / "comfy-user")
    state.restore()
    return state


async def serve() -> None:
    global_path = Path(os.getenv("GLOBAL_VOLUME_PATH", "/workspace-global")).resolve()
    runtime_path = Path(os.getenv("RUNTIME_PATH", "/opt/runtime")).resolve()
    state = configure_paths(global_path, runtime_path)
    prepare(global_path, runtime_path, state)
    jupyter_state = PersistentState(runtime_path / "jupyter" / "settings",
                                    global_path / "state" / "jupyter", seed_comfy=False)
    jupyter_state.restore()
    language_settings = jupyter_state.local / "@jupyterlab" / "translation-extension" / "plugin.jupyterlab-settings"
    if not language_settings.exists():
        language_settings.parent.mkdir(parents=True, exist_ok=True)
        language_settings.write_text(json.dumps({"locale": "ja_JP"}), encoding="utf-8")
        jupyter_state.save()
    state_lock = asyncio.Lock()
    token = access_token(global_path)
    cookie_value = secrets.token_urlsafe(48)
    cookie_name = "runpod_comfy_session"
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)

    async def persist() -> None:
        async with state_lock:
            await asyncio.to_thread(state.save)
            await asyncio.to_thread(jupyter_state.save)

    comfy_args = [sys.executable, "/opt/ComfyUI/main.py", "--listen", "127.0.0.1",
                  "--port", "8189", "--enable-manager", "--disable-auto-launch",
                  "--user-directory", str(runtime_path / "user"),
                  "--models-directory", str(global_path / "models"),
                  "--input-directory", str(global_path / "input"),
                  "--output-directory", str(global_path / "output"),
                  "--temp-directory", str(runtime_path / "temp"),
                  "--database-url", f"sqlite:///{runtime_path / 'comfyui.db'}",
                  "--disable-assets", "--use-pytorch-cross-attention"]
    if os.getenv("RUNPOD_SMOKE_TEST") == "1":
        comfy_args.append("--cpu")

    jupyter_config = runtime_path / "jupyter_config.json"
    jupyter_config.write_text(json.dumps({
        "ServerApp": {"ip": "0.0.0.0", "port": 8888, "port_retries": 0,
                      "open_browser": False, "allow_root": True,
                      "root_dir": str(global_path), "allow_remote_access": True,
                      "extra_services": ["jupyter_model_routes"]},
        "IdentityProvider": {"token": token},
        "LabApp": {"default_url": "/lab", "user_settings_dir": str(jupyter_state.local),
                   "workspaces_dir": str(runtime_path / "jupyter" / "workspaces")},
    }), encoding="utf-8")
    jupyter_config.chmod(0o600)
    jupyter_env = os.environ.copy()
    jupyter_env["PYTHONPATH"] = str(Path(__file__).parent) + os.pathsep + jupyter_env.get("PYTHONPATH", "")
    processes = [
        await asyncio.create_subprocess_exec(*comfy_args, cwd="/opt/ComfyUI"),
        await asyncio.create_subprocess_exec(sys.executable, "-m", "jupyterlab",
                                            "--config", str(jupyter_config), env=jupyter_env),
    ]
    session = ClientSession(timeout=ClientTimeout(total=None, sock_connect=15))

    async def login(request: web.Request) -> web.Response:
        if request.method == "POST":
            form = await request.post()
            if secrets.compare_digest(str(form.get("token", "")), token):
                response = web.HTTPSeeOther("/")
                response.set_cookie(cookie_name, cookie_value, httponly=True,
                                    secure=bool(os.getenv("RUNPOD_POD_ID")), samesite="Lax")
                return response
            return web.Response(status=403, text="アクセスキーが一致しません。")
        return web.Response(content_type="text/html", text='''<!doctype html>
<html lang="ja"><meta charset="utf-8"><title>ComfyUI にログイン</title>
<body style="font:18px sans-serif;max-width:600px;margin:80px auto;background:#15171c;color:#eee">
<h1>専用 ComfyUI</h1><p>初回に受け取った永続アクセスキーを入力してください。Podを作り直しても同じキーを使用できます。</p>
<form method="post"><input name="username" value="comfyui" autocomplete="username" hidden><input name="token" type="password" required autocomplete="current-password"
style="width:95%;padding:12px"><p><button>ComfyUIを開く</button></p></form>
<p>キーは公開せず、パスワード管理アプリ等で保管してください。</p></body></html>''')

    async def health(request: web.Request) -> web.Response:
        try:
            async with session.get("http://127.0.0.1:8189/api/system_stats",
                                   timeout=ClientTimeout(total=3)) as response:
                ready = response.status == 200
        except Exception:
            ready = False
        return web.json_response({"ready": ready}, status=200 if ready else 503)

    async def proxy(request: web.Request) -> web.StreamResponse:
        if not secrets.compare_digest(request.cookies.get(cookie_name, ""), cookie_value):
            raise web.HTTPSeeOther("/__login")
        target = "http://127.0.0.1:8189" + str(request.rel_url)
        headers = {key: value for key, value in request.headers.items()
                   if key.lower() not in {"host", "connection", "upgrade", "cookie", "accept-encoding"}
                   and not key.lower().startswith("sec-websocket-")}
        if "Origin" in headers:
            headers["Origin"] = "http://127.0.0.1:8189"
        if request.headers.get("Upgrade", "").lower() == "websocket":
            async with session.ws_connect(target, headers=headers, max_msg_size=0) as upstream:
                downstream = web.WebSocketResponse(max_msg_size=0)
                await downstream.prepare(request)

                async def relay(source, destination):
                    async for message in source:
                        if message.type == WSMsgType.TEXT:
                            await destination.send_str(message.data)
                        elif message.type == WSMsgType.BINARY:
                            await destination.send_bytes(message.data)
                        elif message.type == WSMsgType.ERROR:
                            break
                    await destination.close()

                await asyncio.gather(relay(upstream, downstream), relay(downstream, upstream))
                return downstream
        try:
            async with session.request(request.method, target, data=request.content,
                                       headers=headers, allow_redirects=False,
                                       auto_decompress=False) as upstream:
                # A successful settings/workflow save is not acknowledged before persistence.
                mutation = request.method in {"POST", "PUT", "PATCH", "DELETE"}
                if mutation and upstream.status < 400:
                    await persist()
                response = web.StreamResponse(status=upstream.status,
                    headers={key: value for key, value in upstream.headers.items()
                             if key.lower() not in {"connection", "transfer-encoding"}})
                await response.prepare(request)
                async for chunk in upstream.content.iter_chunked(1024 * 1024):
                    await response.write(chunk)
                await response.write_eof()
                return response
        except (OSError, asyncio.TimeoutError) as error:
            LOG.error("Request/persistence failed: %s", error)
            return web.Response(status=503, text="起動中、または保存に失敗しました。起動ログを確認してください。")

    app = web.Application(client_max_size=100 * 1024 * 1024)
    app.router.add_get("/healthz", health)
    app.router.add_route("*", "/__login", login)
    app.router.add_route("*", "/{path:.*}", proxy)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", 8188).start()

    print("\n=== 専用 ComfyUI / JupyterLab ===", flush=True)
    print("ComfyUI: RunPod Connect → HTTP 8188", flush=True)
    print("JupyterLab: RunPod Connect → HTTP 8888", flush=True)
    print("永続アクセスキーは /workspace-global/private/access_token.txt に保管されています。", flush=True)
    print(f"永続保存先: {global_path}", flush=True)
    print("モデルとLoRAは自動ダウンロードしません。", flush=True)

    async def watch_processes():
        tasks = [asyncio.create_task(process.wait()) for process in processes]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        LOG.error("Service exited unexpectedly: %s", [task.result() for task in done])
        stopping.set()

    async def sync_loop():
        while not stopping.is_set():
            await asyncio.sleep(2)
            try:
                await persist()
            except Exception:
                LOG.exception("Global Volumeへの設定保存に失敗しました。")

    watcher = asyncio.create_task(watch_processes())
    syncer = asyncio.create_task(sync_loop())
    await stopping.wait()
    # Stop services before the final settings snapshot, avoiding partial local writes.
    for process in processes:
        if process.returncode is None:
            process.terminate()
    for process in processes:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(process.wait(), timeout=15)
        if process.returncode is None:
            process.kill()
            await process.wait()
    watcher.cancel()
    syncer.cancel()
    await asyncio.gather(watcher, syncer, return_exceptions=True)
    await persist()
    await runner.cleanup()
    await session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())
