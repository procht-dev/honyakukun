# Project: Honyakukun (ほんやく君)
**Windows Real-Time Japanese Audio Loopback Capture, Local Offline Neural Translation & Desktop Subtitle Overlay**

## Architecture
Honyakukun is engineered as a high-performance, decoupled two-process desktop software system:
1. `honyaku-core` (Python 3.13 / Native C++ DLL):
   - Background daemon executing real-time audio capture, MMCSS thread priority, DSP downmixing & resampling, Silero VAD v5, Kotoba-Whisper-v2.0 ASR (CTranslate2 INT8 on CUDA), Qwen2.5-1.5B translation (llama.cpp GGUF on CUDA), and Named Pipe servers.
2. `honyaku-ui` (C# .NET 9 WPF):
   - Transparent, always-on-top, click-through desktop overlay window using Win32 extended styles (`WS_EX_TOPMOST`, `WS_EX_TRANSPARENT`, `WS_EX_LAYERED`, `WS_EX_NOACTIVATE`), Per-Monitor V2 DPI awareness, 4-layer outlined text rendering, BudouX morphological phrase wrapping, hotkey management, and Named Pipe clients.
3. Dual Windows Named Pipes IPC:
   - `\\.\pipe\honyakukun_events`: Simplex outbound NDJSON stream broadcasting interim ASR hypotheses, final subtitles, VAD telemetry, and system health status.
   - `\\.\pipe\honyakukun_control`: Duplex message-mode RPC pipe for bidirectional UI commands and parameter tuning.

```
+--------------------------------------------------------------------------------------------------+
|                                        HONYAKUKUN SYSTEM                                         |
|                                                                                                  |
|  [ Media Player / System Audio ]                                                                 |
|                 │                                                                                |
|                 ▼                                                                                |
|  +--------------------------------------------------------------------------------------------+  |
|  | honyaku-core (Python 3.13 + wasapi_capture.dll)                                            |  |
|  |                                                                                            |  |
|  |   [WASAPI Capture Client] (Shared Loopback / Process Loopback via ActivateAudioInterface)   |  |
|  |              │                                                                             |  |
|  |              ▼ (10ms PCM packets @ 48kHz stereo, SPSC lock-free ring buffer, MMCSS)        |  |
|  |   [DSP Preprocessing] (5.1 Dialogue-Boost Downmix, 80Hz Biquad HPF, Sinc Resampler 16kHz)  |  |
|  |              │                                                                             |  |
|  |              ▼ (Clean 16kHz mono, 32ms frames)                                             |  |
|  |   [Silero VAD v5 ONNX Engine] (Calibrated Hysteresis: 0.42 Onset / 0.30 Offset)            |  |
|  |              │                                                                             |  |
|  |              ▼ (Bounded Chunks: 0.3s - 3.5s with 180ms pre / 200ms post-pad)               |  |
|  |   [Inference Pipeline]                                                                     |  |
|  |     ├─ Stage 1: Kotoba-Whisper-v2.0 (CTranslate2 int8_float16 on CUDA) -> Japanese text   |  |
|  |     ├─ Dialogue Context Buffer: Rolling K=2..3 turns FIFO (15s silence eviction)           |  |
|  |     └─ Stage 2: Qwen2.5-1.5B-Instruct (llama.cpp GGUF Q4_K_M on CUDA) -> English text      |  |
|  |              │                                                                             |  |
|  |              ▼                                                                             |  |
|  |   [IPC Server Subsystem]                                                                   |  |
|  |     ├─ \\.\pipe\honyakukun_events  (Simplex NDJSON Broadcaster)                            |  |
|  |     └─ \\.\pipe\honyakukun_control (Duplex Message-Mode RPC Server)                        |  |
|  +--------------------------------------------------------------------------------------------+  |
|                 │                                                              ▲                 |
|     NDJSON Stream (Events)                                              RPC Channel (Control)    |
|                 │                                                              │                 |
|                 ▼                                                              │                 |
|  +--------------------------------------------------------------------------------------------+  |
|  | honyaku-ui (C# .NET 9 WPF Desktop Overlay)                                                 |  |
|  |                                                                                            |  |
|  |   [Named Pipe Clients] (Auto-reconnect with exponential backoff)                           |  |
|  |              │                                                                             |  |
|  |              ▼                                                                             |  |
|  |   [Visual Presentation & Interaction]                                                      |  |
|  |     ├─ Win32 Window Styles (WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_LAYERED)            |  |
|  |     ├─ Per-Monitor V2 DPI Scaling & DirectWrite Rendering                                  |  |
|  |     ├─ 4-Layer High-Legibility Stack (Text Fill + 3.5px Round Stroke + Shadow + Acrylic)   |  |
|  |     ├─ BudouX Japanese Morphological Phrase Wrapping via ZWSP (\u200B)                     |  |
|  |     ├─ Interactive Calibration Drag Mode (Ctrl+Shift+O toggles WS_EX_TRANSPARENT)          |  |
|  |     └─ Global Hotkeys (Ctrl+Shift+H, Ctrl+Shift+O, Ctrl+Shift+C, Ctrl+Shift+R)             |  |
|  +--------------------------------------------------------------------------------------------+  |
+--------------------------------------------------------------------------------------------------+
```

## Feature Inventory
| # | Category | Feature | Description | Milestone | Source |
|---|----------|---------|-------------|-----------|--------|
| 1 | Audio Capture | WASAPI Shared Loopback | Captures default endpoint audio mix via COM `IAudioCaptureClient` | M1 | Survey |
| 2 | Audio Capture | Process-Specific Loopback | Targets audio session of single PID via `ActivateAudioInterfaceAsync` | M1 | Survey |
| 3 | Audio Capture | 0x80070002 Retry Backoff | Asynchronous retry loop (10 retries, 200ms initial, 1000ms max) | M1 | Survey |
| 4 | Audio Capture | Silent Stream Keep-Alive | 20ms silent output stream preventing audio clock sleep jitter | M1 | Survey |
| 5 | Audio Capture | MMCSS Pro Audio Scheduling | Registers audio capture thread with Windows MMCSS (`L"Pro Audio"`) | M1 | Survey |
| 6 | Audio Capture | SPSC Lock-Free Ring Buffer | 64-byte aligned lock-free circular ring buffer (2.0s 48kHz stereo, 768KB) | M1 | Survey |
| 7 | DSP Preprocessing | Dialogue-Boosted 5.1 Downmix | Downmixes 5.1 surround with Center +3dB and zeroed LFE | M1 | Survey |
| 8 | DSP Preprocessing | 80Hz High-Pass Biquad Filter | 4th-order Butterworth high-pass filter stripping sub-bass rumbles | M1 | Survey |
| 9 | DSP Preprocessing | SIMD Polyphase Sinc Resampling | Bandlimited sinc resampling (48k/44.1k -> 16kHz mono) | M1 | Survey |
| 10 | VAD | Silero VAD v5 ONNX Hysteresis | Deep RNN VAD with dual-threshold hysteresis (0.42 onset / 0.30 offset) | M1 | Survey |
| 11 | VAD Chunking | Bounded-Dynamic Chunking | Emits chunk on pause (>=350ms) or energy-valley split at 3.5s cap | M1 | Survey |
| 12 | Neural ASR | Kotoba-Whisper-v2.0 CTranslate2 | Distilled Japanese ASR running int8_float16 on CUDA (~45ms) | M2 | Survey |
| 13 | Neural Translation | Qwen2.5-1.5B llama.cpp GGUF | Instruction-tuned translation running Q4_K_M GGUF with n_ctx=512 (~95ms) | M2 | Survey |
| 14 | Neural Context | Rolling Dialogue Context Buffer | FIFO buffer storing K=2..3 turns with 15s silence auto-eviction | M2 | Survey |
| 15 | Neural Fallback | Tier 2 Ultra-Fast Inference | SenseVoiceSmall (ONNX) + NLLB-200-distilled-600M (CTranslate2) | M2 | Survey |
| 16 | IPC Server | Simplex Events Pipe Server | Outbound stream broadcasting NDJSON events over `\\.\pipe\honyakukun_events` | M3 | Survey |
| 17 | IPC Server | Duplex Control RPC Server | Message-mode server processing RPC commands over `\\.\pipe\honyakukun_control` | M3 | Survey |
| 18 | Desktop UI | WPF Direct3D Alpha Composition | Transparent overlay window using `AllowsTransparency` and MilCore | M3 | Survey |
| 19 | Win32 Windowing | Extended Styles Configuration | `WS_EX_TOPMOST \| WS_EX_TRANSPARENT \| WS_EX_LAYERED \| WS_EX_NOACTIVATE` | M3 | Survey |
| 20 | Win32 Windowing | Per-Monitor V2 DPI Awareness | Application manifest declaring `PerMonitorV2` DPI awareness | M3 | Survey |
| 21 | Win32 Windowing | Debounced Foreground Hook | `EVENT_SYSTEM_FOREGROUND` hook with PID filtering and 500ms debounce | M3 | Survey |
| 22 | Subtitle UX | 4-Layer High-Legibility Stack | Fill + 3.5px solid stroke (round joins) + drop shadow + dark acrylic pill | M3 | Survey |
| 23 | Subtitle UX | BudouX Japanese Phrase Wrapping | Inserts Zero-Width Spaces (`\u200B`) at grammatical phrase boundaries | M3 | Survey |
| 24 | Subtitle UX | Silence Auto-Fade Timer | 400ms smooth opacity fade-out after 4.5s of audio silence | M4 | Survey |
| 25 | UI Calibration | Interactive Calibration Mode | `Ctrl+Shift+O` toggles draggable dashed bounding box with resize grips | M3 | Survey |
| 26 | Integration | Global Windows Hotkeys | Registers `Ctrl+Shift+H`, `Ctrl+Shift+O`, `Ctrl+Shift+C`, `Ctrl+Shift+R` | M4 | Survey |
| 27 | Integration | Latency Profiling Telemetry | Tracks `QueryPerformanceCounter` from audio capture to DirectWrite flip | M4 | Survey |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Audio Capture & Preprocessing Daemon | WASAPI Shared/Process Loopback DLL, MMCSS, SPSC Ring Buffer, 5.1 Downmixing, 80Hz Filter, Sinc Resampling, Silero VAD v5 ONNX Hysteresis & Bounded Chunking | None | DONE |
| M2 | Local Offline Neural Inference Pipeline | Kotoba-Whisper-v2.0 CTranslate2 int8_float16 on CUDA, Qwen2.5-1.5B GGUF Q4_K_M via llama.cpp (n_ctx=512), Rolling Dialogue Context Buffer (K=2..3 turns, 15s eviction), Anti-hallucination guardrails, Tier 2 Fallback | None (Parallel with M1) | DONE |
| M3 | Desktop Subtitle Overlay & IPC Subsystem | C# .NET 9 WPF Overlay Window, Win32 Extended Styles (`WS_EX_*`), Per-Monitor V2 DPI, 4-Layer Outlined Text (`OutlinedTextBlock`), BudouX ZWSP phrase wrapping, Calibration Mode, Dual Named Pipes Server/Client | None (Parallel with M1/M2) | DONE |
| M4 | System Integration, Latency Profiling & Packaging | End-to-end integration of daemon & UI, Global Hotkeys, Silence Auto-Fade Timer, Sub-2.0s Latency Telemetry Profiler, Packaging scripts, 100% E2E test pass + adversarial coverage hardening | M1, M2, M3 | DONE |
| E2E | E2E Testing Track | Independent opaque-box test suite: harness, synthetic Japanese audio fixtures (speech, anime slang, music, silence), Named Pipe mock verifiers, Tiers 1-4 test execution, publication of `TEST_READY.md` | None (Runs parallel with M1-M3) | DONE |

## Interface Contracts

### 1. Named Pipe 1: Event Broadcast (`\\.\pipe\honyakukun_events`)
- **Transport**: Windows Named Pipe, Outbound from `honyaku-core`, Inbound to `honyaku-ui`.
- **Protocol**: UTF-8 Newline-Delimited JSON (NDJSON). Non-blocking broadcast.
- **Event Schemas**:
  1. `transcription_interim`:
     `{"event": "transcription_interim", "session_id": string, "timestamp_ms": number, "duration_ms": number, "ja_text": string, "en_text": null, "is_final": false}`
  2. `transcription_final`:
     `{"event": "transcription_final", "session_id": string, "timestamp_ms": number, "duration_ms": number, "display_duration_ms": number, "ja_text": string, "en_text": string, "confidence": number, "is_final": true, "meta": {"asr_model": string, "translation_model": string, "asr_latency_ms": number, "translation_latency_ms": number}}`
  3. `vad_state`:
     `{"event": "vad_state", "is_speech": boolean, "probability": number, "audio_rms_db": number}`
  4. `system_status`:
     `{"event": "system_status", "core_status": "ok"|"degraded"|"error", "gpu_vram_used_mb": number, "inference_latency_ms": number, "gpu_utilization_pct": number, "audio_dropped_frames": number, "current_chunk_buffer_ms": number}`

### 2. Named Pipe 2: UI Control RPC (`\\.\pipe\honyakukun_control`)
- **Transport**: Windows Named Pipe, Duplex Message Mode (`PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE`).
- **Protocol**: UTF-8 JSON Request / Response paired via integer or UUID `request_id`.
- **Command Schemas**:
  1. Request:
     `{"command": string, "request_id": number|string, "params": object}`
     Supported commands: `set_vad_threshold`, `set_capture_mode`, `set_translation_tier`, `clear_subtitles`, `reset_context_history`.
  2. Response:
     `{"response_to": number|string, "status": "success"|"error", "error_code": number|null, "message": string}`

### 3. Native C++ WASAPI Capture Interface (`wasapi_capture.dll`)
Exported C functions loaded via Python `ctypes`:
- `int InitCaptureEngine(int captureMode, unsigned long targetPid)`
  * `captureMode = 0`: Shared Device Loopback.
  * `captureMode = 1`: Process-Specific Loopback (`ActivateAudioInterfaceAsync`).
  * Returns: 0 on success, error code (e.g. `0x80070002`) on failure.
- `int ReadRingBuffer(float* destBuffer, int maxFrames, int* framesRead)`
  * Non-blocking atomic read from lock-free SPSC ring buffer.
- `void TerminateCaptureEngine()`
  * Safely releases COM objects and MMCSS task handles.

### 4. Internal Python Pipeline Queues
- Audio Capture -> `SPSC Ring Buffer` -> Preprocessing Thread
- Preprocessing Worker -> `CleanFrame (16kHz mono float32, 512 samples)` -> Silero VAD Engine
- VAD Engine -> `SpeechChunk (0.3s - 3.5s float32)` -> `SpeechQueue: queue.Queue(maxsize=8)`
- `SpeechQueue` -> Inference Worker (Kotoba-Whisper -> Context Injection -> Qwen2.5) -> `EventQueue: queue.Queue(maxsize=64)`
- `EventQueue` -> Named Pipe Broadcaster -> `\\.\pipe\honyakukun_events`

## Code Layout
```
C:\Users\oneze\Documents\antigravity\honyakukun\
├── native/                              # Milestone 1: Native C++ WASAPI Capture
│   ├── wasapi_capture.h
│   ├── wasapi_capture.cpp
│   ├── ring_buffer.h
│   └── CMakeLists.txt / build.bat
│
├── honyaku_core/                        # Python Backend Daemon
│   ├── __init__.py
│   ├── main.py                          # Milestone 4: Main daemon entry point & lifecycle
│   ├── audio/                           # Milestone 1: Audio Capture, Resampling & VAD
│   │   ├── __init__.py
│   │   ├── wasapi_backend.py            # ctypes bridge to wasapi_capture.dll + fallback
│   │   ├── dsp.py                       # 5.1 downmixing, 80Hz HPF, sinc resampling
│   │   ├── vad.py                       # Silero VAD v5 ONNX engine with 0.42/0.30 hysteresis
│   │   └── chunker.py                   # Bounded-dynamic chunking state machine
│   ├── inference/                       # Milestone 2: Neural Inference Pipeline
│   │   ├── __init__.py
│   │   ├── asr.py                       # Kotoba-Whisper-v2.0 CTranslate2 int8_float16
│   │   ├── translator.py                # Qwen2.5-1.5B llama.cpp GGUF Q4_K_M
│   │   ├── context_buffer.py            # Rolling dialogue FIFO (K=2..3, 15s eviction)
│   │   ├── filters.py                   # Anti-hallucination & deduplication regex
│   │   └── fallback_tier2.py            # SenseVoice + NLLB-200 Tier 2 engine
│   └── ipc/                             # Milestone 3: Named Pipe Servers
│       ├── __init__.py
│       ├── pipes.py                     # Named pipe server implementation
│       ├── events_publisher.py          # Simplex NDJSON broadcaster
│       └── control_server.py            # Duplex message-mode RPC server
│
├── src/                                 # Milestone 3: C# .NET 9 WPF Desktop Overlay
│   └── HonyakuKun.UI/
│       ├── HonyakuKun.UI.csproj         # Targets net9.0-windows, WPF enabled
│       ├── app.manifest                 # PerMonitorV2 DPI awareness
│       ├── App.xaml / App.xaml.cs
│       ├── MainWindow.xaml / MainWindow.xaml.cs # Win32 extended styles & calibration
│       ├── Controls/
│       │   └── OutlinedTextBlock.cs     # 4-layer 3.5px round stroke text rendering
│       ├── Services/
│       │   ├── NamedPipeEventClient.cs  # Simplex NDJSON reader with auto-reconnect
│       │   ├── NamedPipeRpcClient.cs    # Duplex RPC client
│       │   ├── HotkeyManager.cs         # Win32 RegisterHotKey integration
│       │   └── BudouxPhraseWrapper.cs   # Morphological ZWSP boundary handling
│       └── Models/
│           ├── SubtitleEvent.cs
│           └── UiCommand.cs
│
├── scripts/                             # Milestone 4: Packaging & System Scripts
│   ├── run_honyakukun.ps1               # Coordinated launcher for core + UI
│   └── package_dist.ps1                 # Standalone release packager
│
└── tests/                               # E2E & Verification Track
    ├── fixtures/                        # Synthetic WAV fixtures (mono/stereo/5.1)
    ├── test_audio_pipeline.py           # M1 unit & integration tests
    ├── test_inference_pipeline.py       # M2 unit & inference tests
    ├── test_ipc_pipeline.py             # M3 IPC integration tests
    ├── test_e2e_anime_playback.py       # M4 & E2E acceptance tests
    └── HonyakuKun.UI.Tests/             # C# xUnit test project for UI
        └── HonyakuKun.UI.Tests.csproj
```
