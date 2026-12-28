"""Qwen3-ASR via native Transformers on T4, with automatic language choice."""
import torch
from transformers import AutoModelForMultimodalLM, AutoProcessor


class Qwen:
    def __init__(self, spec):
        self.processor = AutoProcessor.from_pretrained(spec['id'], revision=spec['revision'])
        self.model = AutoModelForMultimodalLM.from_pretrained(
            spec['id'], revision=spec['revision'], dtype=torch.float16,
            attn_implementation='eager').to('cuda').eval()

    @torch.inference_mode()
    def decode(self, samples, lang):
        inputs = self.processor.apply_transcription_request(audio=samples)
        inputs = inputs.to(self.model.device, self.model.dtype)
        ids = self.model.generate(**inputs, max_new_tokens=256, do_sample=False)
        tokens = ids[:, inputs['input_ids'].shape[1]:]
        return self.processor.decode(tokens, return_format='transcription_only')[0].strip()
