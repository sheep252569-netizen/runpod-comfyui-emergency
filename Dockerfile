FROM pytorch/pytorch:2.9.1-cuda12.8-cudnn9-runtime@sha256:7b324d212a4450795b49edba9949b7cdc72429148a64e974334bfe5774d51385

ARG COMFYUI_COMMIT=0044fea85e9e7d1bfadddbcae4140d52c21fbdcc
LABEL org.opencontainers.image.title="Personal RunPod ComfyUI emergency environment"
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    GLOBAL_VOLUME_PATH=/workspace-global RUNTIME_PATH=/opt/runtime \
    HF_HOME=/opt/runtime/cache/huggingface XDG_CACHE_HOME=/opt/runtime/cache \
    DO_NOT_TRACK=1 HF_HUB_DISABLE_TELEMETRY=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    git ca-certificates libgl1 libglib2.0-0 tini \
    && rm -rf /var/lib/apt/lists/*
RUN git init /opt/ComfyUI \
    && git -C /opt/ComfyUI remote add origin https://github.com/Comfy-Org/ComfyUI.git \
    && git -C /opt/ComfyUI fetch --depth=1 origin "${COMFYUI_COMMIT}" \
    && git -C /opt/ComfyUI checkout --detach FETCH_HEAD \
    && test "$(git -C /opt/ComfyUI rev-parse HEAD)" = "${COMFYUI_COMMIT}"

# PyTorch/CUDA are supplied by the pinned base image. Never replace them implicitly.
RUN python -c "import torch,torchvision; from pathlib import Path; Path('/opt/torch-constraints.txt').write_text('torch=='+torch.__version__+'\ntorchvision=='+torchvision.__version__+'\n')" \
    && python -m pip install -c /opt/torch-constraints.txt \
       -r /opt/ComfyUI/requirements.txt -r /opt/ComfyUI/manager_requirements.txt \
       'jupyterlab==4.5.6' 'jupyterlab-language-pack-ja-JP==4.5.post3' \
    && python -m pip check \
    && python -m pip freeze > /opt/installed-packages.txt

COPY runtime.py smoke_test.py plant_setup.py plant_nodes.py PlantMilk_LoRA5.json /opt/boot/
COPY README_日本語.md /opt/boot/README_日本語.md
RUN python -m compileall -q /opt/boot && mkdir -p /opt/runtime
WORKDIR /opt/ComfyUI
EXPOSE 8188 8888
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=3 \
    CMD python /opt/boot/smoke_test.py --health-only
ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "/opt/boot/runtime.py"]
