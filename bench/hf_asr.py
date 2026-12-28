"""Native Hugging Face ASR adapters. Use one model on each T4."""
import torch
from transformers import AutoModelForRNNT, AutoModelForSpeechSeq2Seq, AutoModelForTDT, AutoProcessor


class NativeASR:
    def __init__(self, key, spec):
        self.key = key
        cls = {'cohere2': AutoModelForSpeechSeq2Seq,
               'parakeet-hf': AutoModelForTDT, 'nemotron-hf': AutoModelForRNNT}[key]
        self.processor = AutoProcessor.from_pretrained(spec['id'], revision=spec['revision'])
        self.model = cls.from_pretrained(spec['id'], revision=spec['revision'],
                                         dtype=torch.float32).to('cuda').eval()

    @torch.inference_mode()
    def decode(self, samples, lang):
        if self.key == 'cohere2':
            inputs = self.processor.apply_transcription_request(samples, language='en')
            inputs = inputs.to('cuda', dtype=self.model.dtype)
            ids = self.model.generate(**inputs)
            text = self.processor.decode(ids, skip_special_tokens=True,
                                         audio_chunk_index=inputs['audio_chunk_index'])
        else:
            settings = {}
            if self.key == 'nemotron-hf':
                settings['language'] = 'en-US' if lang == 'en' else 'hi-IN'
            inputs = self.processor(samples, sampling_rate=16000, **settings)
            inputs = inputs.to('cuda', dtype=self.model.dtype)
            ids = self.model.generate(**inputs, return_dict_in_generate=True)
            text = self.processor.decode(ids.sequences, skip_special_tokens=True)
        return (text[0] if isinstance(text, list) else text).strip()
