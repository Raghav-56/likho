"""Two public NVIDIA transducer exports via sherpa-onnx."""
import numpy as np
import sherpa_onnx


class Transducer:
    def __init__(self, directory, streaming):
        self.streaming = streaming
        cls = sherpa_onnx.OnlineRecognizer if streaming else sherpa_onnx.OfflineRecognizer
        self.recognizer = cls.from_transducer(
            tokens=f'{directory}/tokens.txt', encoder=f'{directory}/encoder.int8.onnx',
            decoder=f'{directory}/decoder.int8.onnx', joiner=f'{directory}/joiner.int8.onnx',
            num_threads=2, model_type='nemo_transducer', decoding_method='greedy_search')

    def decode(self, samples, lang):
        rec = self.recognizer
        stream = rec.create_stream()
        if self.streaming:
            stream.set_option('language', lang)
        stream.accept_waveform(16000, samples)
        if not self.streaming:
            rec.decode_stream(stream)
            return stream.result.text.strip()
        stream.accept_waveform(16000, np.zeros(2 * 16000, dtype=np.float32))
        stream.input_finished()
        while rec.is_ready(stream):
            rec.decode_stream(stream)
        return rec.get_result(stream).strip()
