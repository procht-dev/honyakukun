"""
Synthetic Audio Fixture Generator for Project Honyakukun
Path: tests/fixtures/generate_fixtures.py

Generates 20 deterministic, bit-exact synthetic audio WAV fixtures for testing:
1. WASAPI shared & process loopback audio capture
2. Dialogue-boosted 5.1 multichannel downmixing (Center +3dB, LFE rejection)
3. 80Hz 4th-order Butterworth high-pass filter
4. SIMD polyphase sinc resampling (48kHz/44.1kHz -> 16kHz mono)
5. Silero VAD v5 ONNX speech detection vs music/rumble rejection
6. Bounded-dynamic chunking (0.1s burst rejection, 1.5s normal chunk, 4.0s monologue hard split & interim ASR)
7. Boundary durations: 15s+ silence context eviction & 4.5s UI auto-fade timer
"""

import os
import sys
import math
import wave
import struct
import argparse
from pathlib import Path
import numpy as np
from scipy import signal

SR_16K = 16000
SR_44K = 44100
SR_48K = 48000

JAPANESE_FORMANTS = {
    'a': [800.0, 1200.0, 2500.0],
    'i': [300.0, 2300.0, 3000.0],
    'u': [350.0, 1250.0, 2500.0],
    'e': [500.0, 1900.0, 2600.0],
    'o': [500.0, 900.0, 2600.0]
}

def save_wav_16bit(filepath: Path, audio_data: np.ndarray, sample_rate: int):
    filepath.parent.mkdir(parents=True, exist_ok=True)
    if audio_data.ndim == 1:
        n_channels = 1
        samples = audio_data.reshape(-1, 1)
    else:
        n_channels = audio_data.shape[1]
        samples = audio_data
        
    clipped = np.clip(samples, -1.0, 1.0)
    int16_data = (clipped * 32767.0).astype(np.int16)
    raw_bytes = int16_data.tobytes()
    
    with wave.open(str(filepath), 'wb') as wav_out:
        wav_out.setnchannels(n_channels)
        wav_out.setsampwidth(2)
        wav_out.setframerate(sample_rate)
        wav_out.writeframes(raw_bytes)

def generate_silence(duration_sec: float, sample_rate: int, channels: int = 1) -> np.ndarray:
    n_samples = int(round(duration_sec * sample_rate))
    if channels == 1:
        return np.zeros(n_samples, dtype=np.float32)
    return np.zeros((n_samples, channels), dtype=np.float32)

def generate_formant_speech(
    syllables=['a', 'o', 'e', 'i', 'u'],
    duration_sec: float = 1.5,
    sample_rate: int = 16000,
    f0_base: float = 150.0
) -> np.ndarray:
    n_samples = int(round(duration_sec * sample_rate))
    mora_count = len(syllables)
    samples_per_mora = n_samples // mora_count
    remainder = n_samples - (samples_per_mora * mora_count)
    
    mora_blocks = []
    for idx, syl in enumerate(syllables):
        block_len = samples_per_mora + (remainder if idx == mora_count - 1 else 0)
        t = np.arange(block_len) / sample_rate
        f0 = f0_base * (1.0 + 0.015 * np.sin(2 * np.pi * 5.5 * t) + 0.08 * np.sin(np.pi * t / (block_len / sample_rate)))
        phase = 2 * np.pi * np.cumsum(f0) / sample_rate
        
        excitation = np.zeros(block_len, dtype=np.float32)
        for h in range(1, 26):
            excitation += (1.0 / (h ** 0.95)) * np.sin(h * phase).astype(np.float32)
            
        f_list = JAPANESE_FORMANTS.get(syl, JAPANESE_FORMANTS['a'])
        vocal_output = np.zeros(block_len, dtype=np.float32)
        for f in f_list:
            if f < sample_rate / 2:
                b, a = signal.iirpeak(f, Q=4.0, fs=sample_rate)
                vocal_output += signal.lfilter(b, a, excitation).astype(np.float32)
                
        env = np.ones(block_len, dtype=np.float32)
        att = min(int(0.02 * sample_rate), block_len // 4)
        rel = min(int(0.02 * sample_rate), block_len // 4)
        if att > 0:
            env[:att] = np.linspace(0.1, 1.0, att, dtype=np.float32)
        if rel > 0:
            env[-rel:] = np.linspace(1.0, 0.1, rel, dtype=np.float32)
            
        mora_blocks.append(vocal_output * env)
        
    full_audio = np.concatenate(mora_blocks)
    peak = np.max(np.abs(full_audio)) + 1e-6
    return (full_audio / peak * 0.8).astype(np.float32)

def generate_music_chord(
    frequencies=[261.63, 329.63, 392.00, 523.25],
    duration_sec: float = 2.0,
    sample_rate: int = 16000
) -> np.ndarray:
    n_samples = int(round(duration_sec * sample_rate))
    t = np.arange(n_samples) / sample_rate
    chord = np.zeros(n_samples, dtype=np.float32)
    for freq in frequencies:
        chord += np.sin(2 * np.pi * freq * t).astype(np.float32)
    chord = chord / len(frequencies) * 0.7
    return chord.astype(np.float32)

def generate_subbass_rumble(
    freq: float = 40.0,
    duration_sec: float = 2.0,
    sample_rate: int = 16000
) -> np.ndarray:
    n_samples = int(round(duration_sec * sample_rate))
    t = np.arange(n_samples) / sample_rate
    return 0.8 * np.sin(2 * np.pi * freq * t).astype(np.float32)

def generate_chirp_sweep(
    f_start: float = 10.0,
    f_end: float = 500.0,
    duration_sec: float = 3.0,
    sample_rate: int = 16000
) -> np.ndarray:
    n_samples = int(round(duration_sec * sample_rate))
    t = np.arange(n_samples) / sample_rate
    return 0.7 * signal.chirp(t, f0=f_start, t1=duration_sec, f1=f_end, method='linear').astype(np.float32)

def generate_all_fixtures(output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    
    # 1. Mono 16k
    mono_fixtures = [
        ("mono16k_silence_100ms.wav", generate_silence(0.1, SR_16K), SR_16K, "100ms digital zero (sub-quantum)"),
        ("mono16k_silence_350ms.wav", generate_silence(0.35, SR_16K), SR_16K, "350ms digital zero (VAD pause boundary)"),
        ("mono16k_silence_4500ms.wav", generate_silence(4.5, SR_16K), SR_16K, "4.5s digital zero (UI auto-fade trigger)"),
        ("mono16k_silence_16s.wav", generate_silence(16.0, SR_16K), SR_16K, "16.0s digital zero (15s context eviction)"),
        ("mono16k_speech_burst_100ms.wav", generate_formant_speech(['a'], 0.1, SR_16K), SR_16K, "100ms speech burst (sub-min rejection)"),
        ("mono16k_speech_normal_1500ms.wav", generate_formant_speech(['a', 'o', 'e', 'i', 'u'], 1.5, SR_16K), SR_16K, "1.5s normal speech chunk"),
        ("mono16k_speech_monologue_4000ms.wav", generate_formant_speech(['a', 'o', 'e', 'i', 'u'] * 3, 4.0, SR_16K), SR_16K, "4.0s speech monologue (3.5s hard ceiling & interim ASR)"),
        ("mono16k_music_chord_2000ms.wav", generate_music_chord([261.63, 329.63, 392.00, 523.25], 2.0, SR_16K), SR_16K, "2.0s C-Major chord (VAD music rejection)"),
        ("mono16k_hpf_sweep_10_to_500hz.wav", generate_chirp_sweep(10.0, 500.0, 3.0, SR_16K), SR_16K, "3.0s chirp sweep (80Hz HPF testing)"),
        ("mono16k_hpf_composite_40hz_500hz.wav", (generate_subbass_rumble(40.0, 2.0, SR_16K) * 0.5 + 0.5 * np.sin(2 * np.pi * 500.0 * np.arange(int(2.0*SR_16K))/SR_16K)).astype(np.float32), SR_16K, "2.0s composite 40Hz rumble + 500Hz tone")
    ]
    for filename, data, sr, desc in mono_fixtures:
        filepath = output_dir / filename
        save_wav_16bit(filepath, data, sr)
        manifest.append({"file": filename, "sr": sr, "channels": 1, "samples": len(data), "duration_s": round(len(data)/sr, 3), "desc": desc})

    # 2. Stereo 44.1k
    t_44k_1s = np.arange(int(1.0 * SR_44K)) / SR_44K
    sine_44k = (0.5 * np.sin(2 * np.pi * 1000.0 * t_44k_1s)).astype(np.float32)
    stereo_sine_44k = np.column_stack([sine_44k, sine_44k])
    speech_mono_44k = generate_formant_speech(['a', 'o', 'e', 'i'], 2.0, SR_44K)
    stereo_speech_44k = np.column_stack([speech_mono_44k, speech_mono_44k])
    silence_keepalive_44k = generate_silence(0.02, SR_44K, channels=2)
    
    stereo_44k_fixtures = [
        ("stereo44k_sine_1khz_1000ms.wav", stereo_sine_44k, SR_44K, "1.0s 1kHz stereo tone (44.1k->16k polyphase resampling)"),
        ("stereo44k_speech_formants_2000ms.wav", stereo_speech_44k, SR_44K, "2.0s stereo speech formants (44.1k loopback)"),
        ("stereo44k_silence_keepalive_20ms.wav", silence_keepalive_44k, SR_44K, "20ms stereo silence (keep-alive packet)")
    ]
    for filename, data, sr, desc in stereo_44k_fixtures:
        filepath = output_dir / filename
        save_wav_16bit(filepath, data, sr)
        manifest.append({"file": filename, "sr": sr, "channels": 2, "samples": len(data), "duration_s": round(len(data)/sr, 3), "desc": desc})

    # 3. Stereo 48k
    t_48k_1s = np.arange(int(1.0 * SR_48K)) / SR_48K
    sine_48k = (0.5 * np.sin(2 * np.pi * 1000.0 * t_48k_1s)).astype(np.float32)
    stereo_sine_48k = np.column_stack([sine_48k, sine_48k])
    speech_mono_48k = generate_formant_speech(['a', 'o', 'e', 'i'], 2.0, SR_48K)
    stereo_speech_48k = np.column_stack([speech_mono_48k, speech_mono_48k])
    silence_keepalive_48k = generate_silence(0.02, SR_48K, channels=2)
    quantum_10ms_48k = generate_silence(0.01, SR_48K, channels=2)
    
    stereo_48k_fixtures = [
        ("stereo48k_sine_1khz_1000ms.wav", stereo_sine_48k, SR_48K, "1.0s 1kHz stereo tone (48k->16k 3:1 integer decimation)"),
        ("stereo48k_speech_formants_2000ms.wav", stereo_speech_48k, SR_48K, "2.0s stereo speech formants (48k loopback)"),
        ("stereo48k_silence_keepalive_20ms.wav", silence_keepalive_48k, SR_48K, "20ms stereo silence (keep-alive packet)"),
        ("stereo48k_quantum_packet_10ms.wav", quantum_10ms_48k, SR_48K, "10ms stereo quantum (WASAPI 480 frames buffer)")
    ]
    for filename, data, sr, desc in stereo_48k_fixtures:
        filepath = output_dir / filename
        save_wav_16bit(filepath, data, sr)
        manifest.append({"file": filename, "sr": sr, "channels": 2, "samples": len(data), "duration_s": round(len(data)/sr, 3), "desc": desc})

    # 4. 5.1 Surround Sound 48k
    n_surround_2s = int(2.0 * SR_48K)
    surround_center = np.zeros((n_surround_2s, 6), dtype=np.float32)
    speech_center = generate_formant_speech(['a', 'o', 'e', 'i'], 2.0, SR_48K)
    surround_center[:, 2] = speech_center
    
    surround_lfe = np.zeros((n_surround_2s, 6), dtype=np.float32)
    t_lfe = np.arange(n_surround_2s) / SR_48K
    rumble_50hz = (0.9 * np.sin(2 * np.pi * 50.0 * t_lfe)).astype(np.float32)
    surround_lfe[:, 3] = rumble_50hz
    
    n_surround_3s = int(3.0 * SR_48K)
    surround_composite = np.zeros((n_surround_3s, 6), dtype=np.float32)
    t_comp = np.arange(n_surround_3s) / SR_48K
    speech_3s = generate_formant_speech(['a', 'o', 'e', 'i', 'u', 'a'], 3.0, SR_48K)
    surround_composite[:, 2] = speech_3s
    bgm = (0.25 * (np.sin(2*np.pi*261.63*t_comp) + np.sin(2*np.pi*392.0*t_comp))).astype(np.float32)
    surround_composite[:, 0] = bgm
    surround_composite[:, 1] = bgm
    surround_composite[:, 3] = (0.8 * np.sin(2 * np.pi * 50.0 * t_comp)).astype(np.float32)
    ambient = (0.15 * np.sin(2 * np.pi * 220.0 * t_comp)).astype(np.float32)
    surround_composite[:, 4] = ambient
    surround_composite[:, 5] = ambient
    
    surround_fixtures = [
        ("surround51_center_speech_dialogue.wav", surround_center, SR_48K, "2.0s 5.1 surround Center speech only (Center +3dB boost test)"),
        ("surround51_lfe_rumble_50hz.wav", surround_lfe, SR_48K, "2.0s 5.1 surround LFE 50Hz rumble only (LFE rejection test)"),
        ("surround51_balanced_full_mix.wav", surround_composite, SR_48K, "3.0s 5.1 full mix (Center speech + stereo BGM + LFE rumble + surrounds)")
    ]
    for filename, data, sr, desc in surround_fixtures:
        filepath = output_dir / filename
        save_wav_16bit(filepath, data, sr)
        manifest.append({"file": filename, "sr": sr, "channels": 6, "samples": len(data), "duration_s": round(len(data)/sr, 3), "desc": desc})
        
    return manifest

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate synthetic audio fixtures for Project Honyakukun")
    parser.add_argument("--output-dir", default="tests/fixtures", help="Target directory for fixtures")
    parser.add_argument("--verify", action="store_true", help="Run verification checks after generation")
    args = parser.parse_args()
    
    out_path = Path(args.output_dir)
    manifest = generate_all_fixtures(out_path)
    print(f"Generated {len(manifest)} fixtures in {out_path}")
    
    if args.verify:
        print("Running verification checks...")
        for item in manifest:
            p = out_path / item["file"]
            assert p.exists(), f"Missing fixture {p}"
            with wave.open(str(p), "rb") as w:
                assert w.getnchannels() == item["channels"]
                assert w.getframerate() == item["sr"]
                assert w.getnframes() == item["samples"]
        print("All verification checks PASSED.")
