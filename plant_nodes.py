"""MIT: optional LoRA wrapper using ComfyUI's existing loader, no extra packages."""
import folder_paths
from nodes import LoraLoader


class RunPodOptionalLoRA:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "model": ("MODEL",), "clip": ("CLIP",),
            "enabled": ("BOOLEAN", {"default": False, "label_on": "ON", "label_off": "OFF"}),
            "lora_name": (["None"] + folder_paths.get_filename_list("loras"),),
            "strength_model": ("FLOAT", {"default": 0.8, "min": -10., "max": 10., "step": 0.01}),
            "strength_clip": ("FLOAT", {"default": 0.8, "min": -10., "max": 10., "step": 0.01}),
        }}

    RETURN_TYPES = ("MODEL", "CLIP")
    FUNCTION = "apply"
    CATEGORY = "RunPod/モデル"

    def __init__(self):
        self.loader = LoraLoader()

    def apply(self, model, clip, enabled, lora_name, strength_model, strength_clip):
        if not enabled or lora_name == "None" or (strength_model == 0 and strength_clip == 0):
            return model, clip
        return self.loader.load_lora(model, clip, lora_name, strength_model, strength_clip)


NODE_CLASS_MAPPINGS = {"RunPodOptionalLoRA": RunPodOptionalLoRA}
NODE_DISPLAY_NAME_MAPPINGS = {"RunPodOptionalLoRA": "LoRA選択（未選択はバイパス）"}
