# E2E Test Infra: Honyakukun (ほんやく君)
**Windows Real-Time Japanese Audio Loopback Capture, Local Offline Neural Translation & Desktop Subtitle Overlay**

## Test Philosophy
- **Opaque-Box & Requirement-Driven**: Tests are derived strictly from `ORIGINAL_REQUEST.md` and `PROJECT.md § Feature Inventory`. Verification never inspects private class variables; it evaluates the system exclusively through public external interfaces: audio loopback buffers, Windows Named Pipe wire protocols (NDJSON simplex and duplex RPC), Direct3D/Win32 extended window styles, and DirectWrite presentation surfaces.
- **Systematic 4-Tier Methodology**:
  - **Tier 1 (Feature Coverage)**: Validates nominal happy-path functionality across all 27 features in the Feature Inventory, requiring $\ge 5$ discrete assertions per feature ($\ge 135$ assertions total).
  - **Tier 2 (Boundary & Corner Cases)**: Exhaustive boundary value analysis and error injection across all 27 features ($\ge 5$ adversarial tests per feature, $\ge 135$ boundary tests total): empty audio, 0x80070002 COM pauses, 3.5s hard cutoffs, 15s silence eviction, 4.5s UI auto-fade, broken pipes, multi-DPI transitions.
  - **Tier 3 (Cross-Feature Combinations)**: Pairwise and multi-stage coupling suites verifying end-to-end data flow (Capture $\to$ SPSC Ring Buffer $\to$ 5.1 Downmix $\to$ 80Hz Filter $\to$ Sinc Resample $\to$ Silero VAD $\to$ Dynamic Chunking $\to$ Kotoba-Whisper $\to$ Rolling Context $\to$ Qwen2.5 $\to$ Named Pipes $\to$ WPF 4-Layer DirectWrite Overlay).
  - **Tier 4 (Real-World Application Scenarios)**: Realistic multi-utterance anime playback workloads reproducing rapid comedy dialogue banter, emotional whispers over piano music, action battles with 5.1 explosions, commercial break scene cuts with 15s silence eviction, and media player pause/scrubbing.
- **Deterministic & Host-Calibrated**: All test audio is mathematically synthesized (harmonic glottal pulse train with Japanese vowel formant resonance IIR filters, multi-tone music chords, sub-bass rumbles, and multi-channel 5.1 surround matrices) ensuring 100% bit-exact reproducibility without external cloud dependencies.

---

## Feature Inventory Coverage Matrix (All 27 Features)

| # | Feature | Category | Source Requirement | Tier 1 (Nominal) | Tier 2 (Boundary) | Tier 3 (Pairwise) | Tier 4 (Scenario) |
|---|---|---|---|:---:|:---:|:---:|:---:|
| 1 | WASAPI Shared Loopback | Audio Capture | ORIGINAL_REQUEST § R1, PROJECT #1 | 5 assertions | 5 boundary tests | ✓ (Suite C01) | ✓ (Scenario E) |
| 2 | Process-Specific Loopback | Audio Capture | ORIGINAL_REQUEST § R1, PROJECT #2 | 5 assertions | 5 boundary tests | ✓ (Suite C07) | ✓ (Scenario E) |
| 3 | 0x80070002 Retry Backoff | Audio Capture | ORIGINAL_REQUEST § R1, PROJECT #3 | 5 assertions | 5 boundary tests | ✓ (Suite C07) | ✓ (Scenario E) |
| 4 | Silent Stream Keep-Alive | Audio Capture | ORIGINAL_REQUEST § R1, PROJECT #4 | 5 assertions | 5 boundary tests | ✓ (Suite C01) | ✓ (Scenario E) |
| 5 | MMCSS Pro Audio Scheduling | Audio Capture | ORIGINAL_REQUEST § R1, PROJECT #5 | 5 assertions | 5 boundary tests | ✓ (Suite C01) | ✓ (Scenario A) |
| 6 | SPSC Lock-Free Ring Buffer | Audio Capture | ORIGINAL_REQUEST § R1, PROJECT #6 | 5 assertions | 5 boundary tests | ✓ (Suite C01) | ✓ (Scenario A) |
| 7 | Dialogue-Boosted 5.1 Downmix | DSP Preprocessing | ORIGINAL_REQUEST § R1, PROJECT #7 | 5 assertions | 5 boundary tests | ✓ (Suite C01, C02) | ✓ (Scenario C) |
| 8 | 80Hz High-Pass Biquad Filter | DSP Preprocessing | ORIGINAL_REQUEST § R1, PROJECT #8 | 5 assertions | 5 boundary tests | ✓ (Suite C01, C02) | ✓ (Scenario C) |
| 9 | SIMD Polyphase Sinc Resampling | DSP Preprocessing | ORIGINAL_REQUEST § R1, PROJECT #9 | 5 assertions | 5 boundary tests | ✓ (Suite C01, C02) | ✓ (Scenario B) |
| 10 | Silero VAD v5 ONNX Hysteresis | VAD & Chunking | ORIGINAL_REQUEST § R1, PROJECT #10 | 5 assertions | 5 boundary tests | ✓ (Suite C02, C03) | ✓ (Scenario B, C) |
| 11 | Bounded-Dynamic Chunking | VAD & Chunking | ORIGINAL_REQUEST § R1, PROJECT #11 | 5 assertions | 5 boundary tests | ✓ (Suite C02, C03) | ✓ (Scenario A, D) |
| 12 | Kotoba-Whisper-v2.0 CTranslate2 | Neural ASR | ORIGINAL_REQUEST § R2, PROJECT #12 | 5 assertions | 5 boundary tests | ✓ (Suite C03, C04) | ✓ (Scenario A, B) |
| 13 | Qwen2.5-1.5B llama.cpp GGUF | Neural Translation | ORIGINAL_REQUEST § R2, PROJECT #13 | 5 assertions | 5 boundary tests | ✓ (Suite C04) | ✓ (Scenario A, B) |
| 14 | Rolling Dialogue Context Buffer | Neural Context | ORIGINAL_REQUEST § R2, PROJECT #14 | 5 assertions | 5 boundary tests | ✓ (Suite C04, C05) | ✓ (Scenario D) |
| 15 | Tier 2 Ultra-Fast Inference | Neural Fallback | ORIGINAL_REQUEST § R2, PROJECT #15 | 5 assertions | 5 boundary tests | ✓ (Suite C04) | ✓ (Scenario A) |
| 16 | Simplex Events Pipe Server | IPC Subsystem | ORIGINAL_REQUEST § R3, PROJECT #16 | 5 assertions | 5 boundary tests | ✓ (Suite C03, C08) | ✓ (Scenario A, D) |
| 17 | Duplex Control RPC Server | IPC Subsystem | ORIGINAL_REQUEST § R3, PROJECT #17 | 5 assertions | 5 boundary tests | ✓ (Suite C08) | ✓ (Scenario E) |
| 18 | WPF Direct3D Alpha Composition | Desktop UI | ORIGINAL_REQUEST § R3, PROJECT #18 | 5 assertions | 5 boundary tests | ✓ (Suite C06) | ✓ (Scenario B) |
| 19 | Win32 Extended Styles | Win32 Windowing | ORIGINAL_REQUEST § R3, PROJECT #19 | 5 assertions | 5 boundary tests | ✓ (Suite C06) | ✓ (Scenario E) |
| 20 | Per-Monitor V2 DPI Awareness | Win32 Windowing | ORIGINAL_REQUEST § R3, PROJECT #20 | 5 assertions | 5 boundary tests | ✓ (Suite C06) | ✓ (Scenario E) |
| 21 | Debounced Foreground Hook | Win32 Windowing | ORIGINAL_REQUEST § R3, PROJECT #21 | 5 assertions | 5 boundary tests | ✓ (Suite C07) | ✓ (Scenario E) |
| 22 | 4-Layer High-Legibility Stack | Subtitle UX | ORIGINAL_REQUEST § R3, PROJECT #22 | 5 assertions | 5 boundary tests | ✓ (Suite C06) | ✓ (Scenario B, C) |
| 23 | BudouX Japanese Phrase Wrapping | Subtitle UX | ORIGINAL_REQUEST § R3, PROJECT #23 | 5 assertions | 5 boundary tests | ✓ (Suite C06) | ✓ (Scenario A) |
| 24 | Silence Auto-Fade Timer | Subtitle UX | ORIGINAL_REQUEST § R4, PROJECT #24 | 5 assertions | 5 boundary tests | ✓ (Suite C05) | ✓ (Scenario D) |
| 25 | Interactive Calibration Mode | UI Calibration | ORIGINAL_REQUEST § R3, PROJECT #25 | 5 assertions | 5 boundary tests | ✓ (Suite C06) | ✓ (Scenario E) |
| 26 | Global Windows Hotkeys | Integration | ORIGINAL_REQUEST § R4, PROJECT #26 | 5 assertions | 5 boundary tests | ✓ (Suite C08) | ✓ (Scenario E) |
| 27 | Latency Profiling Telemetry | Integration | ORIGINAL_REQUEST § R4, PROJECT #27 | 5 assertions | 5 boundary tests | ✓ (Suite C03, C04) | ✓ (Scenario A, C) |

---

## Test Architecture

### Directory Layout
```
C:\Users\oneze\Documents\antigravity\honyakukun\
├── tests/
│   ├── fixtures/
│   │   ├── generate_fixtures.py             # Deterministic synthetic audio generator
│   │   ├── mono16k_silence_100ms.wav        # 100ms silence floor check
│   │   ├── mono16k_silence_350ms.wav        # 350ms pause boundary
│   │   ├── mono16k_silence_4500ms.wav       # 4.5s UI auto-fade trigger
│   │   ├── mono16k_silence_16s.wav          # 16.0s dialogue context buffer eviction
│   │   ├── mono16k_speech_burst_100ms.wav   # Sub-threshold 100ms speech burst (rejected)
│   │   ├── mono16k_speech_normal_1500ms.wav # Normal 1.5s utterance (onset P >= 0.85)
│   │   ├── mono16k_speech_monologue_4000ms.wav # 4.0s monologue: 2.0s interim + 3.5s hard split
│   │   ├── mono16k_music_chord_2000ms.wav   # C-Major multi-tone chord (VAD P < 0.10)
│   │   ├── mono16k_hpf_sweep_10_to_500hz.wav# 10Hz-500Hz chirp for 80Hz HPF cutoff
│   │   ├── mono16k_hpf_composite_40hz_500hz.wav # 40Hz rumble + 500Hz tone
│   │   ├── stereo44k_sine_1khz_1000ms.wav   # 44.1kHz polyphase sinc resample check
│   │   ├── stereo44k_speech_formants_2000ms.wav # 44.1kHz stereo speech loopback
│   │   ├── stereo44k_silence_keepalive_20ms.wav # 20ms silence packet (882 frames)
│   │   ├── stereo48k_sine_1khz_1000ms.wav   # 48kHz 3:1 integer decimation check
│   │   ├── stereo48k_speech_formants_2000ms.wav # 48kHz stereo speech loopback
│   │   ├── stereo48k_silence_keepalive_20ms.wav # 20ms silence packet (960 frames)
│   │   ├── stereo48k_quantum_packet_10ms.wav# 10ms hardware quantum (480 frames)
│   │   ├── surround51_center_speech_dialogue.wav # Center speech only (+3.01dB boost check)
│   │   ├── surround51_lfe_rumble_50hz.wav   # LFE rumble only (0.0 zero rejection check)
│   │   └── surround51_balanced_full_mix.wav # Complete 5.1 action mix
│   │
│   └── test_e2e_anime_playback.py           # OPAQUE-BOX ACCEPTANCE TEST SUITE (Tiers 1-4)
│       ├── TestTier1FeatureCoverage         # 27 methods x 5 assertions = 135 assertions
│       ├── TestTier2BoundaryCornerCases     # 27 methods x 5 boundary tests = 135 tests
│       ├── TestTier3CrossFeatureCombinations# 8 cross-subsystem interaction test suites
│       └── TestTier4RealWorldAnimeScenarios # 5 full anime playback workload simulations
```

### Test Runner Invocation
Full test suite execution:
```powershell
pytest tests/test_e2e_anime_playback.py -v --tb=short
```

Fixture generation:
```powershell
python tests/fixtures/generate_fixtures.py --verify
```

---

## Real-World Application Scenarios (Tier 4)

| Scenario | Title | Features Exercised | Scene Description & Complexity |
|---|---|---|---|
| **Scenario A** | Rapid Comedy Dialogue Banter | F05, F06, F11, F12, F13, F15, F16, F23, F27 | Fast-paced comedic exchange (9 mora/sec, 180ms pauses, overlapping dialogue). Tests low-latency audio capture, MMCSS scheduling, 160ms minimum speech threshold, 2.0s interim ASR emission, BudouX ZWSP phrase wrapping, and sub-550ms latency. |
| **Scenario B** | Emotional Confession with Piano BGM | F09, F10, F12, F13, F18, F22 | Whispered dialogue (*sasayaki*) with breathy vowels accompanied by acoustic piano. Tests 0.42 onset / 0.30 offset hysteresis, delicate speech transcription, Qwen2.5 emotional translation, and 4-layer legibility over bright background animation. |
| **Scenario C** | Action Battle with 5.1 Explosions | F07, F08, F10, F22, F27 | Intense battle scene with loud brass music, sub-60Hz LFE explosion rumbles, and shouting dialogue. Tests Center +3dB downmixing, LFE silencing, 80Hz 4th-order HPF attenuation (>24dB), deep RNN non-speech rejection, and dark acrylic pill rendering. |
| **Scenario D** | Eyecatch Scene Cut & Silence Eviction | F11, F14, F16, F24 | Dramatic cliffhanger dialogue followed by an anime eyecatch and 16.0s of continuous silence / commercial break. Tests 4.5s UI auto-fade timer (400ms fade), 15.0s dialogue context buffer auto-eviction, and subsequent zero-anaphora cold-start accuracy. |
| **Scenario E** | Player Pause, Scrubbing & DPI Transition | F01, F02, F03, F04, F17, F19, F20, F21, F25, F26 | User watching anime in borderless windowed mode pauses video for 4s, scrubs backward 10s, resumes playback, and drags overlay to a secondary 150% DPI monitor. Tests 0x80070002 retry backoff, keep-alive stream, Per-Monitor V2 DirectWrite vector scaling, and click pass-through. |

---

## Coverage Thresholds & Quality Gates
- **Tier 1**: Exactly 27 test methods, each asserting $\ge 5$ distinct specifications = **135 assertions**.
- **Tier 2**: Exactly 27 test methods, each validating 5 pathological boundary/corner cases = **135 boundary tests**.
- **Tier 3**: 8 integrated cross-subsystem test suites verifying pairwise data flows and error recovery.
- **Tier 4**: 5 realistic anime playback scenarios.
- **Total Minimum Test Count**: $\ge 67$ test methods encompassing $\ge 270$ individual verification checkpoints.
- **Pass Semantics**: All test methods must pass with exit code 0 under `pytest`.
