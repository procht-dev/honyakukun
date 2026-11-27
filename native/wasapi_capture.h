// ============================================================================
// HONYAKUKUN WASAPI CAPTURE ENGINE - C INTERFACE SPECIFICATION
// File: native/wasapi_capture.h
// Description: Exported C functions and constants for ctypes integration.
// ============================================================================

#pragma once

#ifdef __cplusplus
extern "C" {
#endif

#ifdef WASAPI_CAPTURE_EXPORTS
#define WASAPI_API __declspec(dllexport)
#else
#define WASAPI_API __declspec(dllimport)
#endif

// Capture Modes
#define CAPTURE_MODE_SHARED_LOOPBACK   0
#define CAPTURE_MODE_PROCESS_SPECIFIC 1

// Error Codes
#define CAPTURE_SUCCESS                0
#define CAPTURE_ERR_ALREADY_INIT     -101
#define CAPTURE_ERR_NOT_INIT         -102
#define CAPTURE_ERR_COM_INIT         -103
#define CAPTURE_ERR_DEVICE_NOT_FOUND -104
#define CAPTURE_ERR_AUDIO_CLIENT     -105
#define CAPTURE_ERR_INVALID_PARAM    -106
#define CAPTURE_ERR_TIMEOUT          -107
#define CAPTURE_ERR_FALLBACK_FAILED  -108

// Primary M1 Exported Interfaces
WASAPI_API int InitCaptureEngine(int captureMode, unsigned long targetPid);
WASAPI_API int ReadRingBuffer(float* destBuffer, int maxFrames, int* framesRead);
WASAPI_API void TerminateCaptureEngine(void);

// Telemetry & Format Query Helpers
WASAPI_API int GetCaptureAudioFormat(int* sampleRate, int* channels, int* bitsPerSample);
WASAPI_API int GetActiveCaptureMode(void);
WASAPI_API unsigned long GetDroppedFramesCount(void);

#ifdef __cplusplus
}
#endif
