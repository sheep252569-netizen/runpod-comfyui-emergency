# Extend the exact CPU/GPU-verified image; keep all application/Python packages unchanged.
FROM ghcr.io/sheep252569-netizen/runpod-comfyui-emergency@sha256:4e77ba07a9e94867295dcc9cd7cf65a145135124b03c193e2af7ae677c0401e2
LABEL org.opencontainers.image.title="RunPod ComfyUI Plant Milk LoRA5"
COPY runtime.py smoke_test.py plant_setup.py plant_nodes.py jupyter_model_routes.py PlantMilk_LoRA5.json /opt/boot/
COPY upscale_original.py upscale_runpod.py upscale_setup.py test_upscale_ci.py A4_4K_一括高画質化_縦横自動.json /opt/boot/
RUN python -m compileall -q /opt/boot
ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "/opt/boot/runtime.py"]
