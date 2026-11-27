import sys

with open('TECHNICAL_ARCHITECTURE_PLAN.md', 'r', encoding='utf-8') as f:
    text = f.read()

checks = [
    ('SeamlessM4T-v2 in benchmark table', 'SeamlessM4T-v2 (large)' in text),
    ('Section 4.2.1 SeamlessM4T disqualification', '4.2.1 Architectural Evaluation & Disqualification of SeamlessM4T-v2' in text),
    ('fairseq2 Windows wheels absence', 'fairseq2' in text and 'pre-built Windows' in text),
    ('EMMA monotonic attention Japanese SOV', 'EMMA' in text and 'Head-Final (SOV)' in text),
    ('Section 4.2.2 Zero-Anaphora buffer', '4.2.2 Zero-Anaphora Disambiguation via Rolling Multi-Turn Context Buffer' in text),
    ('Rolling context K=2..3 turns', 'K=2..3' in text),
    ('15s silence eviction timeout', '15.0' in text and 'eviction' in text),
    ('ChatML prompt structure', '<|im_start|>system' in text and '<|im_end|>' in text),
    ('Asymmetric interim policy', 'transcription_interim' in text and 'SOV' in text),
    ('en_text null in interim', '"en_text": null' in text),
    ('EVENT_OBJECT_LOCATIONCHANGE removed from hook', 'EVENT_OBJECT_LOCATIONCHANGE' in text and 'completely removed' in text),
    ('EVENT_SYSTEM_FOREGROUND debounced', 'EVENT_SYSTEM_FOREGROUND' in text and 'DEBOUNCE_COOLDOWN_MS' in text),
    ('Direct3D FSE bypasses DWM', 'Direct3D Hardware Exclusive Fullscreen (FSE)' in text),
    ('Mandated Borderless Windowed', 'Borderless Windowed Fullscreen (Mandated)' in text),
    ('GW_HWNDPREV removed', 'GW_HWNDPREV' in text and 'completely deleted' in text),
    ('Win10 vs Win11 loopback', 'Build 22000+' in text and 'Build 19041' in text),
    ('0x80070002 retry backoff', '0x80070002' in text and 'ActivateProcessAudioCaptureWithRetry' in text),
    ('Silent stream keep-alive', 'InitializeSilentKeepAliveStream' in text),
    ('Dual named pipes', 'honyakukun_events' in text and 'honyakukun_control' in text),
    ('IPC command_response schema', 'command_response' in text and 'response_to' in text),
    ('llama.cpp n_ctx=512', 'n_ctx=512' in text and '14.0 MB' in text),
    ('VRAM budget <= 2.35 GB', '2.35 GB' in text or '<= 2.35 GB' in text),
    ('PerMonitorV2 DPI awareness', 'PerMonitorV2, PerMonitor' in text),
    ('BudouX Zero-Width Space ZWSP', 'Zero-Width Spaces' in text),
]

all_passed = True
for name, passed in checks:
    status = 'PASS' if passed else 'FAIL'
    print(f'[{status}] {name}')
    if not passed:
        all_passed = False

if all_passed:
    print('\nALL 24 DETAILED SPECIFICATION CHECKS PASSED!')
else:
    print('\nSOME CHECKS FAILED!')
    sys.exit(1)
