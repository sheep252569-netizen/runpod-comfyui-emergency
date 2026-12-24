# Extend the exact CPU/GPU-verified image; keep all application/Python packages unchanged.
FROM ghcr.io/sheep252569-netizen/runpod-comfyui-emergency@sha256:ba412bc1a9efa5d10335f38bc494dfd907f5f4e15317fa9fe436427822e1f573
LABEL org.opencontainers.image.title="RunPod ComfyUI Plant Milk LoRA5"
COPY runtime.py smoke_test.py plant_setup.py plant_nodes.py jupyter_model_routes.py PlantMilk_LoRA5.json /opt/boot/
RUN python -m compileall -q /opt/boot
ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "/opt/boot/runtime.py"]
