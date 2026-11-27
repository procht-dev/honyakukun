"""
honyaku_core.audio
Audio capture, DSP conditioning, voice activity detection, and speech chunking.
"""

from honyaku_core.audio.wasapi_backend import WasapiBackend, WasapiCapture
from honyaku_core.audio.dsp import DSPPreprocessor
from honyaku_core.audio.vad import SileroVAD, VoiceActivityDetector
from honyaku_core.audio.chunker import BoundedDynamicChunker, SpeechChunk, find_energy_valley

__all__ = [
    "WasapiBackend",
    "WasapiCapture",
    "DSPPreprocessor",
    "SileroVAD",
    "VoiceActivityDetector",
    "BoundedDynamicChunker",
    "SpeechChunk",
    "find_energy_valley",
]
