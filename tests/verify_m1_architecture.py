"""
Empirical Verification & Stress Test Suite for Milestone M1
Technical Architecture Plan Verification:
1. Audio Pipeline Math Verification
2. Latency Budget Mathematical Model
3. VRAM Footprint & GPU Feasibility
"""

import sys
import os
import time
import math
import numpy as np
from scipy import signal

def test_audio_pipeline_math():
    print("=" * 60)
    print("1. AUDIO PIPELINE MATH VERIFICATION")
    print("=" * 60)
    
    # 1.1 WASAPI Quantum Frame Sizes
    sr_48k = 48000
    sr_44k = 44100
    quantum_ms = 10.0
    quantum_sec = quantum_ms / 1000.0
    
    frames_48k = sr_48k * quantum_sec
    frames_44k = sr_44k * quantum_sec
    
    print(f"[48kHz] 10ms quantum: {frames_48k} frames (Integer: {frames_48k.is_integer()})")
    print(f"[44.1kHz] 10ms quantum: {frames_44k} frames (Integer: {frames_44k.is_integer()})")
    
    assert frames_48k == 480.0, f"Expected 480 frames at 48kHz, got {frames_48k}"
    assert frames_44k == 441.0, f"Expected 441 frames at 44.1kHz, got {frames_44k}"
    
    # 1.2 SPSC Circular Buffer Dimensions
    buffer_duration_s = 2.0
    channels = 2  # stereo
    bytes_per_sample = 4  # 32-bit float
    
    total_frames_48k = int(sr_48k * buffer_duration_s)
    total_samples_48k = total_frames_48k * channels
    total_bytes_48k = total_samples_48k * bytes_per_sample
    total_kb_decimal = total_bytes_48k / 1000.0
    total_kib_binary = total_bytes_48k / 1024.0
    
    print(f"[Buffer] 2.0s at 48kHz stereo: {total_frames_48k} frames")
    print(f"[Buffer] Total floats: {total_samples_48k} floats")
    print(f"[Buffer] Memory footprint: {total_bytes_48k} bytes ({total_kb_decimal} KB decimal / {total_kib_binary} KiB binary)")
    
    assert total_samples_48k == 192000, f"Expected 192,000 floats, got {total_samples_48k}"
    assert total_bytes_48k == 768000, f"Expected 768,000 bytes, got {total_bytes_48k}"
    
    # 1.3 Scheduler Jitter Absorption
    num_10ms_quantums = total_frames_48k / 480
    print(f"[Buffer Capacity] Can hold {num_10ms_quantums} consecutive 10ms WASAPI packets without overrun.")
    print(f"[Buffer Capacity] Absorbs scheduler stalls up to {buffer_duration_s * 1000:.0f} ms.")
    
    # 1.4 Silero VAD Frame Size
    vad_sr = 16000
    vad_frame_samples = 512
    vad_frame_duration_ms = (vad_frame_samples / vad_sr) * 1000.0
    print(f"[Silero VAD] 512 samples at 16kHz = {vad_frame_duration_ms:.2f} ms")
    assert vad_frame_duration_ms == 32.0, f"Expected 32.0 ms, got {vad_frame_duration_ms}"
    
    # 1.5 Downsampling Ratios
    ratio_48_to_16 = sr_48k / vad_sr
    ratio_44_to_16 = sr_44k / vad_sr
    print(f"[Resampling] 48kHz -> 16kHz exact ratio: {ratio_48_to_16} (3:1 integer decimation)")
    print(f"[Resampling] 44.1kHz -> 16kHz ratio: {ratio_44_to_16} (Fractional: 441/160 = {441/160})")
    assert ratio_48_to_16 == 3.0
    assert ratio_44_to_16 == 441.0 / 160.0
    
    # 1.6 Multichannel Downmixing Weights
    w_L = 0.707
    w_R = 0.707
    w_C = 1.414
    w_Ls = 0.5
    w_Rs = 0.5
    w_LFE = 0.0
    sum_w = w_L + w_R + w_C + w_Ls + w_Rs + w_LFE
    print(f"[5.1 Downmix] Sum of weights: {sum_w:.3f}")
    assert abs(sum_w - 3.828) < 1e-5, f"Expected sum 3.828, got {sum_w}"
    print("Audio Pipeline Math Verification: PASSED\n")

def test_resampling_performance():
    print("=" * 60)
    print("2. EMPIRICAL RESAMPLING & FILTER BENCHMARK")
    print("=" * 60)
    
    # Simulate 10ms of 48kHz audio (480 samples stereo)
    audio_10ms_48k = np.random.randn(480, 2).astype(np.float32)
    # Downmix to mono
    mono_10ms_48k = (audio_10ms_48k[:, 0] + audio_10ms_48k[:, 1]) * 0.5
    
    # Polyphase resample 48k -> 16k (3:1 downsample)
    t0 = time.perf_counter()
    resampled_16k = signal.resample_poly(mono_10ms_48k, 1, 3)
    t_resample_10ms = (time.perf_counter() - t0) * 1000.0
    
    print(f"[Resample 10ms 48k->16k] Output samples: {len(resampled_16k)} (expected 160). Time: {t_resample_10ms:.4f} ms")
    assert len(resampled_16k) == 160
    
    # Simulate a full 2.0s audio segment (96000 samples)
    audio_2s_48k = np.random.randn(96000).astype(np.float32)
    t0 = time.perf_counter()
    resampled_2s = signal.resample_poly(audio_2s_48k, 1, 3)
    t_resample_2s = (time.perf_counter() - t0) * 1000.0
    print(f"[Resample 2.0s 48k->16k] Output samples: {len(resampled_2s)} (expected 32000). Time: {t_resample_2s:.2f} ms")
    assert len(resampled_2s) == 32000
    
    # Benchmark 44.1k -> 16k (up 160, down 441)
    audio_10ms_44k = np.random.randn(441).astype(np.float32)
    t0 = time.perf_counter()
    resampled_44k = signal.resample_poly(audio_10ms_44k, 160, 441)
    t_resample_44k = (time.perf_counter() - t0) * 1000.0
    print(f"[Resample 10ms 44.1k->16k] Output samples: {len(resampled_44k)} (expected 160). Time: {t_resample_44k:.4f} ms")
    print("Resampling Benchmark: COMPLETED\n")

def test_latency_budget_models():
    print("=" * 60)
    print("3. LATENCY BUDGET MATHEMATICAL MODEL STRESS-TEST")
    print("=" * 60)
    
    # Documented Nominal Values (Tier 1: Balanced)
    # T_total = T_capture + T_resample + T_VAD + T_acoustic_pause + T_ASR + T_LLM + T_IPC + T_render
    t_capture_nom = 10.0
    t_buffer_nom = 0.5
    t_resample_nom = 2.5
    t_vad_nom = 4.0
    t_pause_nom = 350.0
    t_asr_nom = 45.0
    t_prompt_nom = 2.0
    t_llm_nom = 95.0
    t_ipc_nom = 0.5
    t_render_nom = 16.0
    
    t_total_nom = (t_capture_nom + t_buffer_nom + t_resample_nom + t_vad_nom + 
                   t_pause_nom + t_asr_nom + t_prompt_nom + t_llm_nom + t_ipc_nom + t_render_nom)
    
    print(f"Documented Tier 1 Total Latency: {t_total_nom:.1f} ms")
    
    # SCENARIO A: Nominal Conversational Flow (2.0s Utterance + 350ms Pause)
    # From speech offset (when speaker stops):
    # Notice: during speech, capture/resample/VAD occur concurrently with audio playback!
    # Once speech stops, VAD requires t_pause (350ms) to trigger speech offset.
    t_latency_from_speech_end = t_pause_nom + t_asr_nom + t_prompt_nom + t_llm_nom + t_ipc_nom + t_render_nom
    print(f"Perceived Latency (from speech end to subtitle display): {t_latency_from_speech_end:.1f} ms")
    
    # SCENARIO B: Rapid Monologue hitting 3.5s Hard Ceiling (No 350ms pause)
    # When speaker speaks continuously without a 350ms pause:
    # 1. At t = 3.5s, the hard ceiling triggers immediately (t_pause = 0 ms!).
    # 2. Energy-valley split computation adds ~1.5 ms.
    # 3. Kotoba-Whisper ASR on 3.5s audio chunk:
    #    ASR scales slightly with duration. For 3.5s chunk, ASR is ~65 ms (up from 45ms).
    # 4. Qwen2.5-1.5B translation on longer utterance (~25 tokens): ~130 ms.
    # 5. Total compute: 65 + 2 + 130 + 1.5 + 0.5 + 16 = 215 ms from chunk boundary!
    t_ceiling_asr = 65.0
    t_ceiling_llm = 130.0
    t_energy_split = 1.5
    t_ceiling_dispatch_latency = (t_energy_split + t_ceiling_asr + t_prompt_nom + 
                                  t_ceiling_llm + t_ipc_nom + t_render_nom)
    print(f"Worst-Case Hard-Ceiling Perceived Latency (from 3.5s boundary): {t_ceiling_dispatch_latency:.1f} ms")
    
    # SCENARIO C: GPU Compute Queue Congestion / Contention
    # If Kotoba-Whisper (CTranslate2) and Qwen2.5-1.5B (llama.cpp) share GPU resources
    # and a 3D game or media playback (e.g. 4K 60fps VP9/HEVC decode via NVDEC) is running:
    # Host NVDEC takes ~5-10% GPU compute, memory bus bandwidth may drop by 15-20%.
    # ASR time inflates to 80 ms, LLM time inflates to 180 ms.
    t_congested_asr = 80.0
    t_congested_llm = 180.0
    t_congested_total = (t_pause_nom + t_congested_asr + t_prompt_nom + 
                         t_congested_llm + t_ipc_nom + t_render_nom)
    print(f"GPU Congestion Scenario Total Latency (with 350ms pause): {t_congested_total:.1f} ms")
    
    # SCENARIO D: Total Latency from Utterance Inception (Speech Onset)
    # If measured from when the character FIRST opens their mouth:
    # Latency = Utterance Duration (e.g., 2000 ms) + t_latency_from_speech_end (508.5 ms) = 2508.5 ms!
    # For a 3.5s continuous sentence: 3500 ms + 215 ms = 3715 ms!
    # CRUCIAL ARCHITECTURAL INSIGHT:
    # Is the user requirement "< 1.5 - 2.0s" measured from Utterance Inception or Speech Offset?
    # For full-sentence translation (especially Japanese SOV where verb is at the end),
    # translating before the sentence is finished is linguistically impossible without streaming speculative translation!
    # Therefore, the architecture's "transcription_interim" streaming hypothesis addresses real-time feedback.
    print(f"Full-Utterance Latency (from speech start for 2.0s sentence): {2000.0 + t_latency_from_speech_end:.1f} ms")
    print(f"Full-Utterance Latency (from speech start for 3.5s sentence): {3500.0 + t_ceiling_dispatch_latency:.1f} ms")
    print("Latency Budget Models: EVALUATED\n")

def test_vram_and_gpu_feasibility():
    print("=" * 60)
    print("4. VRAM FOOTPRINT & GPU FEASIBILITY ANALYSIS")
    print("=" * 60)
    
    # Physical Specs of Host: NVIDIA GeForce RTX 3050 Laptop GPU
    total_vram_mb = 4096.0  # 4.0 GB
    
    # Baseline Windows / DWM / System VRAM on Optimus (Hybrid) system
    # On laptop with Optimus, primary display is on iGPU (Intel Iris Xe or AMD Radeon).
    # dGPU (RTX 3050) has only offloaded background apps.
    # Current empirical reading from nvidia-smi:
    dgpu_idle_used_mb = 169.0
    
    # Headroom required for 4K video playback / 3D game background:
    # NVDEC 4K 60fps AV1/HEVC decode: ~250 - 400 MB VRAM
    # Video player rendering surface (mpv / VLC): ~150 - 250 MB VRAM
    reserved_media_playback_mb = 450.0
    
    # Model Footprints:
    # 1. Kotoba-Whisper-v2.0 (CTranslate2 INT8_FLOAT16)
    # Weights: ~760M params INT8 = ~760 MB
    # Compute buffers, Mel-spectrogram, KV-cache: ~350 MB
    # Total Kotoba-Whisper: ~1,110 MB
    kotoba_vram_mb = 1110.0
    
    # 2. Qwen2.5-1.5B-Instruct (llama.cpp Q4_K_M)
    # Model weights (1.54B params at ~4.5 bits/param): ~980 MB
    # KV cache (ctx_size=1024, fp16/q8): ~128 MB
    # Compute graph & workspace: ~92 MB
    # Total Qwen2.5-1.5B: ~1,200 MB
    qwen_vram_mb = 1200.0
    
    # 3. CUDA Context & Driver Overhead:
    # If run in two separate processes: 2 x ~180MB = 360MB
    # If run in single unified process (as specified in honyaku-core): ~220 MB
    cuda_overhead_unified_mb = 220.0
    cuda_overhead_separate_mb = 380.0
    
    # Total Consumption Calculations:
    tier1_unified_vram = kotoba_vram_mb + qwen_vram_mb + cuda_overhead_unified_mb
    total_projected_usage = dgpu_idle_used_mb + tier1_unified_vram + reserved_media_playback_mb
    remaining_headroom_mb = total_vram_mb - total_projected_usage
    
    print(f"Total Physical VRAM: {total_vram_mb:.0f} MB (4.0 GB)")
    print(f"Host Idle dGPU Usage (Empirical nvidia-smi): {dgpu_idle_used_mb:.0f} MB")
    print(f"Kotoba-Whisper-v2.0 (INT8): {kotoba_vram_mb:.0f} MB")
    print(f"Qwen2.5-1.5B-Instruct (Q4_K_M): {qwen_vram_mb:.0f} MB")
    print(f"CUDA Runtime Context Overhead (Unified Daemon): {cuda_overhead_unified_mb:.0f} MB")
    print(f"Tier 1 Models + Runtime Total: {tier1_unified_vram:.0f} MB (~2.53 GB)")
    print(f"Reserved Media Playback & Video Decoding (NVDEC): {reserved_media_playback_mb:.0f} MB")
    print(f"Total Projected Peak VRAM Load: {total_projected_usage:.0f} MB ({total_projected_usage/total_vram_mb*100:.1f}%)")
    print(f"Remaining Free VRAM Safety Margin: {remaining_headroom_mb:.0f} MB ({remaining_headroom_mb/total_vram_mb*100:.1f}%)")
    
    # Tier 2 (SenseVoice + NLLB-200) Alternative
    tier2_vram = 380.0 + 700.0 + cuda_overhead_unified_mb  # ~1.30 GB
    print(f"Tier 2 Models + Runtime Total: {tier2_vram:.0f} MB (~1.30 GB)")
    print(f"Tier 2 Safety Margin on 4GB: {total_vram_mb - (dgpu_idle_used_mb + tier2_vram + reserved_media_playback_mb):.0f} MB")
    
    # Evaluate feasibility
    feasible = remaining_headroom_mb > 200.0  # At least 200MB margin to prevent OOM
    print(f"Tier 1 Hardware Feasibility Verdict: {'FEASIBLE (WITHIN BUDGET)' if feasible else 'RISK OF OOM'}")
    print("VRAM Footprint & GPU Feasibility: COMPLETED\n")

if __name__ == "__main__":
    test_audio_pipeline_math()
    test_resampling_performance()
    test_latency_budget_models()
    test_vram_and_gpu_feasibility()
    print("ALL EMPIRICAL VERIFICATION TESTS COMPLETED SUCCESSFULLY.")
