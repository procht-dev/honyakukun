// ============================================================================
// HONYAKUKUN WASAPI CAPTURE ENGINE - CORE IMPLEMENTATION
// File: native/wasapi_capture.cpp
// Description: Shared & Process-Specific Loopback capture engine with
//              exponential backoff for 0x80070002, silent stream keep-alive,
//              MMCSS Pro Audio scheduling, and lock-free SPSC ring buffer.
// ============================================================================

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#ifndef NTDDI_VERSION
#define NTDDI_VERSION 0x0A000008 // NTDDI_WIN10_VB
#endif

#include "wasapi_capture.h"
#include "ring_buffer.h"

#include <windows.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>
#include <mmdeviceapi.h>
#include <avrt.h>
#include <wrl/client.h>
#include <wrl/implements.h>

#include <atomic>
#include <thread>
#include <chrono>
#include <algorithm>
#include <vector>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "avrt.lib")
#pragma comment(lib, "mmdevapi.lib")
#pragma comment(lib, "windowsapp.lib")

using Microsoft::WRL::ComPtr;
using Microsoft::WRL::RuntimeClass;
using Microsoft::WRL::RuntimeClassFlags;
using Microsoft::WRL::ClassicCom;
using Microsoft::WRL::FtmBase;

namespace {

// ============================================================================
// COM Completion Handler for ActivateAudioInterfaceAsync
// ============================================================================
class AudioCaptureActivationHandler :
    public RuntimeClass<RuntimeClassFlags<ClassicCom>, FtmBase, IActivateAudioInterfaceCompletionHandler>
{
private:
    HANDLE m_hCompletedEvent;
    ComPtr<IAudioClient> m_pAudioClient;
    HRESULT m_activationResult;

public:
    AudioCaptureActivationHandler()
        : m_hCompletedEvent(CreateEventW(nullptr, FALSE, FALSE, nullptr)),
          m_activationResult(E_FAIL) {}

    ~AudioCaptureActivationHandler() {
        if (m_hCompletedEvent) {
            CloseHandle(m_hCompletedEvent);
            m_hCompletedEvent = nullptr;
        }
    }

    STDMETHODIMP ActivateCompleted(IActivateAudioInterfaceAsyncOperation* pAsyncOp) override {
        if (!pAsyncOp) return E_POINTER;

        IUnknown* pUnk = nullptr;
        HRESULT hr = pAsyncOp->GetActivateResult(&m_activationResult, &pUnk);
        if (SUCCEEDED(hr) && SUCCEEDED(m_activationResult) && pUnk) {
            pUnk->QueryInterface(IID_PPV_ARGS(&m_pAudioClient));
            pUnk->Release();
        }
        if (m_hCompletedEvent) {
            SetEvent(m_hCompletedEvent);
        }
        return S_OK;
    }

    HRESULT WaitForCompletion(DWORD timeoutMs) {
        if (!m_hCompletedEvent) return E_FAIL;
        DWORD dwWait = WaitForSingleObject(m_hCompletedEvent, timeoutMs);
        if (dwWait == WAIT_OBJECT_0) {
            return m_activationResult;
        } else if (dwWait == WAIT_TIMEOUT) {
            return HRESULT_FROM_WIN32(ERROR_TIMEOUT);
        }
        return E_FAIL;
    }

    ComPtr<IAudioClient> GetAudioClient() const {
        return m_pAudioClient;
    }
};

// ============================================================================
// Capture Engine Singleton State
// ============================================================================
class WasapiCaptureEngine {
private:
    std::atomic<bool> m_isRunning{false};
    std::atomic<bool> m_isInitialized{false};
    int m_requestedMode{CAPTURE_MODE_SHARED_LOOPBACK};
    int m_activeMode{CAPTURE_MODE_SHARED_LOOPBACK};
    DWORD m_targetPid{0};

    // Format metadata
    int m_sampleRate{48000};
    int m_channels{2};
    int m_bitsPerSample{32};
    bool m_isFloat{true};

    // Core Audio COM Interfaces
    ComPtr<IMMDeviceEnumerator> m_pEnumerator;
    ComPtr<IMMDevice> m_pRenderDevice;
    ComPtr<IAudioClient> m_pAudioClient;
    ComPtr<IAudioCaptureClient> m_pCaptureClient;
    ComPtr<IAudioClient> m_pKeepAliveClient; // Silent keep-alive

    // Synchronization handles
    HANDLE m_hCaptureEvent{nullptr};
    HANDLE m_hStopEvent{nullptr};
    std::thread m_workerThread;

    // Lock-free ring buffer
    honyakukun::SpscRingBuffer m_ringBuffer{honyakukun::DEFAULT_RING_BUFFER_CAPACITY_SAMPLES};

public:
    WasapiCaptureEngine() = default;

    ~WasapiCaptureEngine() {
        Terminate();
    }

    // Windows 11 Build Detection (Universal via ntdll RtlGetVersion)
    static DWORD GetWindowsBuildNumber() {
        typedef LONG(WINAPI* RtlGetVersionPtr)(PRTL_OSVERSIONINFOW);
        HMODULE hNtdll = GetModuleHandleW(L"ntdll.dll");
        if (hNtdll) {
            auto pRtlGetVersion = reinterpret_cast<RtlGetVersionPtr>(GetProcAddress(hNtdll, "RtlGetVersion"));
            if (pRtlGetVersion) {
                RTL_OSVERSIONINFOW rovi = { sizeof(rovi) };
                if (pRtlGetVersion(&rovi) == 0) {
                    return rovi.dwBuildNumber;
                }
            }
        }
        return 0;
    }

    // Shared Device Loopback Activation
    HRESULT ActivateSharedDeviceLoopback(ComPtr<IAudioClient>& outAudioClient) {
        outAudioClient.Reset();
        HRESULT hr = CoCreateInstance(
            __uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
            IID_PPV_ARGS(&m_pEnumerator));
        if (FAILED(hr)) return hr;

        hr = m_pEnumerator->GetDefaultAudioEndpoint(eRender, eMultimedia, &m_pRenderDevice);
        if (FAILED(hr)) return hr;

        return m_pRenderDevice->Activate(
            __uuidof(IAudioClient), CLSCTX_ALL, nullptr,
            reinterpret_cast<void**>(outAudioClient.GetAddressOf()));
    }

    // Process-Specific Loopback Activation with Exponential Backoff for 0x80070002
    HRESULT ActivateProcessAudioCaptureWithRetry(
        DWORD targetPid,
        DWORD maxRetries,
        DWORD initialDelayMs,
        DWORD maxDelayMs,
        DWORD maxTotalCapMs,
        HANDLE hCancelEvent,
        ComPtr<IAudioClient>& outAudioClient)
    {
        outAudioClient.Reset();

        // 1. Verify process liveness
        HANDLE hProcess = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, targetPid);
        if (!hProcess) {
            return HRESULT_FROM_WIN32(GetLastError());
        }

        PROPVARIANT propvar;
        PropVariantInit(&propvar);
        propvar.vt = VT_BLOB;
        propvar.blob.cbSize = sizeof(AUDIOCLIENT_ACTIVATION_PARAMS);
        auto* pParams = reinterpret_cast<AUDIOCLIENT_ACTIVATION_PARAMS*>(CoTaskMemAlloc(sizeof(AUDIOCLIENT_ACTIVATION_PARAMS)));
        if (!pParams) {
            CloseHandle(hProcess);
            return E_OUTOFMEMORY;
        }
        ZeroMemory(pParams, sizeof(AUDIOCLIENT_ACTIVATION_PARAMS));
        pParams->ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;
        pParams->ProcessLoopbackParams.TargetProcessId = targetPid;
        pParams->ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE;
        propvar.blob.pBlobData = reinterpret_cast<BYTE*>(pParams);

        DWORD currentDelay = initialDelayMs;
        DWORD totalElapsedMs = 0;
        HRESULT lastHr = E_FAIL;

        for (DWORD attempt = 0; attempt < maxRetries && totalElapsedMs < maxTotalCapMs; ++attempt) {
            // Confirm process has not exited
            DWORD exitCode = 0;
            if (GetExitCodeProcess(hProcess, &exitCode) && exitCode != STILL_ACTIVE) {
                CloseHandle(hProcess);
                PropVariantClear(&propvar);
                return HRESULT_FROM_WIN32(ERROR_PROCESS_ABORTED);
            }

            // Check for early cancellation
            if (hCancelEvent && WaitForSingleObject(hCancelEvent, 0) == WAIT_OBJECT_0) {
                CloseHandle(hProcess);
                PropVariantClear(&propvar);
                return HRESULT_FROM_WIN32(ERROR_CANCELLED);
            }

            auto handler = Microsoft::WRL::Make<AudioCaptureActivationHandler>();
            ComPtr<IActivateAudioInterfaceAsyncOperation> asyncOp;

            HRESULT hr = ActivateAudioInterfaceAsync(
                VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
                __uuidof(IAudioClient),
                &propvar,
                handler.Get(),
                &asyncOp
            );

            if (SUCCEEDED(hr)) {
                // Wait up to 1000ms for completion callback
                HRESULT actResult = handler->WaitForCompletion(1000);
                if (SUCCEEDED(actResult)) {
                    outAudioClient = handler->GetAudioClient();
                    CloseHandle(hProcess);
                    PropVariantClear(&propvar);
                    return S_OK;
                }

                lastHr = actResult;
                // 0x80070002 indicates target has no active audio session; retry with backoff
                if (lastHr != HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND)) {
                    CloseHandle(hProcess);
                    PropVariantClear(&propvar);
                    return lastHr;
                }
            } else {
                lastHr = hr;
            }

            // Exponential backoff sleep
            if (attempt + 1 < maxRetries) {
                DWORD waitSlice = (std::min)(currentDelay, maxTotalCapMs - totalElapsedMs);
                if (hCancelEvent) {
                    if (WaitForSingleObject(hCancelEvent, waitSlice) == WAIT_OBJECT_0) {
                        CloseHandle(hProcess);
                        PropVariantClear(&propvar);
                        return HRESULT_FROM_WIN32(ERROR_CANCELLED);
                    }
                } else {
                    Sleep(waitSlice);
                }
                totalElapsedMs += waitSlice;
                currentDelay = (std::min)(currentDelay * 2, maxDelayMs);
            }
        }

        CloseHandle(hProcess);
        PropVariantClear(&propvar);
        return lastHr;
    }

    // Silent Output Stream Keep-Alive (Prevents audiodg.exe Clock Sleep)
    HRESULT InitializeSilentKeepAliveStream() {
        if (!m_pEnumerator) {
            HRESULT hr = CoCreateInstance(
                __uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                IID_PPV_ARGS(&m_pEnumerator));
            if (FAILED(hr)) return hr;
        }

        if (!m_pRenderDevice) {
            HRESULT hr = m_pEnumerator->GetDefaultAudioEndpoint(eRender, eMultimedia, &m_pRenderDevice);
            if (FAILED(hr)) return hr;
        }

        HRESULT hr = m_pRenderDevice->Activate(
            __uuidof(IAudioClient), CLSCTX_ALL, nullptr,
            reinterpret_cast<void**>(m_pKeepAliveClient.GetAddressOf()));
        if (FAILED(hr)) return hr;

        WAVEFORMATEX* pwfx = nullptr;
        hr = m_pKeepAliveClient->GetMixFormat(&pwfx);
        if (FAILED(hr)) return hr;

        REFERENCE_TIME hnsBuffer = 200000; // 20ms buffer
        hr = m_pKeepAliveClient->Initialize(
            AUDCLNT_SHAREMODE_SHARED, 0, hnsBuffer, 0, pwfx, nullptr);
        CoTaskMemFree(pwfx);
        if (FAILED(hr)) return hr;

        ComPtr<IAudioRenderClient> pRenderClient;
        hr = m_pKeepAliveClient->GetService(IID_PPV_ARGS(&pRenderClient));
        if (FAILED(hr)) return hr;

        UINT32 bufferFrames = 0;
        m_pKeepAliveClient->GetBufferSize(&bufferFrames);
        BYTE* pData = nullptr;
        if (SUCCEEDED(pRenderClient->GetBuffer(bufferFrames, &pData))) {
            pRenderClient->ReleaseBuffer(bufferFrames, AUDCLNT_BUFFERFLAGS_SILENT);
        }

        return m_pKeepAliveClient->Start();
    }

    // Audio Capture Worker Thread Function
    void CaptureThreadProc() {
        // Initialize COM for this worker thread
        CoInitializeEx(nullptr, COINIT_MULTITHREADED);

        // Register with Windows MMCSS for Real-Time "Pro Audio" Prioritization
        DWORD taskIndex = 0;
        HANDLE hMmcss = AvSetMmThreadCharacteristicsW(L"Pro Audio", &taskIndex);
        if (hMmcss) {
            AvSetMmThreadPriority(hMmcss, AVRT_PRIORITY_CRITICAL);
        }

        HANDLE waitEvents[2] = { m_hStopEvent, m_hCaptureEvent };

        while (m_isRunning.load(std::memory_order_relaxed)) {
            DWORD dwWait = WaitForMultipleObjects(2, waitEvents, FALSE, INFINITE);
            if (dwWait == WAIT_OBJECT_0) {
                // Stop event signaled
                break;
            } else if (dwWait == WAIT_OBJECT_0 + 1) {
                // Capture buffer ready
                UINT32 packetLength = 0;
                HRESULT hr = m_pCaptureClient->GetNextPacketSize(&packetLength);

                while (SUCCEEDED(hr) && packetLength > 0) {
                    BYTE* pData = nullptr;
                    UINT32 numFramesRead = 0;
                    DWORD flags = 0;

                    hr = m_pCaptureClient->GetBuffer(&pData, &numFramesRead, &flags, nullptr, nullptr);
                    if (SUCCEEDED(hr)) {
                        const size_t totalSamples = static_cast<size_t>(numFramesRead) * m_channels;

                        if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                            // Audio engine detected silence; write zeroes without allocation
                            m_ringBuffer.WriteZeroes(totalSamples);
                        } else if (pData) {
                            if (m_isFloat) {
                                m_ringBuffer.Write(reinterpret_cast<const float*>(pData), totalSamples);
                            } else if (m_bitsPerSample == 16) {
                                // Convert 16-bit signed PCM to float [-1.0, 1.0]
                                const int16_t* pPcm16 = reinterpret_cast<const int16_t*>(pData);
                                std::vector<float> tempFloats(totalSamples);
                                for (size_t i = 0; i < totalSamples; ++i) {
                                    tempFloats[i] = pPcm16[i] / 32768.0f;
                                }
                                m_ringBuffer.Write(tempFloats.data(), totalSamples);
                            } else if (m_bitsPerSample == 32) {
                                // Convert 32-bit signed integer PCM to float [-1.0, 1.0]
                                const int32_t* pPcm32 = reinterpret_cast<const int32_t*>(pData);
                                std::vector<float> tempFloats(totalSamples);
                                for (size_t i = 0; i < totalSamples; ++i) {
                                    tempFloats[i] = pPcm32[i] / 2147483648.0f;
                                }
                                m_ringBuffer.Write(tempFloats.data(), totalSamples);
                            } else if (m_bitsPerSample == 24) {
                                // Convert 24-bit packed PCM to float [-1.0, 1.0]
                                const uint8_t* pByte = pData;
                                std::vector<float> tempFloats(totalSamples);
                                for (size_t i = 0; i < totalSamples; ++i) {
                                    int32_t val = (static_cast<int32_t>(pByte[0]) << 8) |
                                                  (static_cast<int32_t>(pByte[1]) << 16) |
                                                  (static_cast<int32_t>(pByte[2]) << 24);
                                    tempFloats[i] = val / 2147483648.0f;
                                    pByte += 3;
                                }
                                m_ringBuffer.Write(tempFloats.data(), totalSamples);
                            }
                        }

                        m_pCaptureClient->ReleaseBuffer(numFramesRead);
                    } else if (hr == AUDCLNT_E_DEVICE_INVALIDATED) {
                        // Device disconnected or session lost
                        break;
                    }

                    hr = m_pCaptureClient->GetNextPacketSize(&packetLength);
                }
            }
        }

        if (hMmcss) {
            AvRevertMmThreadCharacteristics(hMmcss);
        }

        CoUninitialize();
    }

    // Initialize Capture Pipeline
    int Initialize(int captureMode, unsigned long targetPid) {
        if (m_isInitialized.load(std::memory_order_relaxed)) {
            Terminate();
        }

        m_requestedMode = captureMode;
        m_targetPid = targetPid;

        HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) {
            return CAPTURE_ERR_COM_INIT;
        }

        m_hStopEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        m_hCaptureEvent = CreateEventW(nullptr, FALSE, FALSE, nullptr);

        bool activated = false;
        DWORD buildNum = GetWindowsBuildNumber();

        // 1. Attempt Process-Specific Loopback if requested and OS is Windows 11 (Build >= 22000)
        if (captureMode == CAPTURE_MODE_PROCESS_SPECIFIC) {
            if (buildNum >= 22000 && targetPid > 0) {
                hr = ActivateProcessAudioCaptureWithRetry(
                    targetPid,
                    10,    // 10 retries
                    200,   // 200ms initial
                    1000,  // 1000ms max per wait
                    5000,  // 5.0s max total cap
                    m_hStopEvent,
                    m_pAudioClient
                );
                if (SUCCEEDED(hr) && m_pAudioClient) {
                    activated = true;
                    m_activeMode = CAPTURE_MODE_PROCESS_SPECIFIC;
                }
            }

            // Fallback to Shared Loopback if process activation failed or OS is Windows 10
            if (!activated) {
                hr = ActivateSharedDeviceLoopback(m_pAudioClient);
                if (SUCCEEDED(hr) && m_pAudioClient) {
                    activated = true;
                    m_activeMode = CAPTURE_MODE_SHARED_LOOPBACK;
                }
            }
        } else {
            // Shared Loopback
            hr = ActivateSharedDeviceLoopback(m_pAudioClient);
            if (SUCCEEDED(hr) && m_pAudioClient) {
                activated = true;
                m_activeMode = CAPTURE_MODE_SHARED_LOOPBACK;
            }
        }

        if (!activated || !m_pAudioClient) {
            Terminate();
            return CAPTURE_ERR_AUDIO_CLIENT;
        }

        // 2. Start Silent Keep-Alive Stream (Ignores failure if already running)
        InitializeSilentKeepAliveStream();

        // 3. Negotiate Audio Format
        WAVEFORMATEX* pwfx = nullptr;
        hr = m_pAudioClient->GetMixFormat(&pwfx);
        if (FAILED(hr) || !pwfx) {
            // Process loopback clients may return E_NOTIMPL (0x80004001).
            // Fall back to querying mix format from the default render device.
            if (!m_pEnumerator) {
                CoCreateInstance(
                    __uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                    IID_PPV_ARGS(&m_pEnumerator));
            }
            if (m_pEnumerator && !m_pRenderDevice) {
                m_pEnumerator->GetDefaultAudioEndpoint(eRender, eMultimedia, &m_pRenderDevice);
            }
            if (m_pRenderDevice) {
                ComPtr<IAudioClient> pDeviceClient;
                if (SUCCEEDED(m_pRenderDevice->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(pDeviceClient.GetAddressOf())))) {
                    pDeviceClient->GetMixFormat(&pwfx);
                }
            }
        }
        if (!pwfx) {
            // Fallback: 48kHz stereo 32-bit float
            auto* pExt = reinterpret_cast<WAVEFORMATEXTENSIBLE*>(CoTaskMemAlloc(sizeof(WAVEFORMATEXTENSIBLE)));
            if (pExt) {
                ZeroMemory(pExt, sizeof(WAVEFORMATEXTENSIBLE));
                pExt->Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
                pExt->Format.nChannels = 2;
                pExt->Format.nSamplesPerSec = 48000;
                pExt->Format.wBitsPerSample = 32;
                pExt->Format.nBlockAlign = (pExt->Format.nChannels * pExt->Format.wBitsPerSample) / 8;
                pExt->Format.nAvgBytesPerSec = pExt->Format.nSamplesPerSec * pExt->Format.nBlockAlign;
                pExt->Format.cbSize = sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX);
                pExt->Samples.wValidBitsPerSample = 32;
                pExt->dwChannelMask = SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT;
                pExt->SubFormat = KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
                pwfx = reinterpret_cast<WAVEFORMATEX*>(pExt);
            }
        }
        if (!pwfx) {
            Terminate();
            return CAPTURE_ERR_AUDIO_CLIENT;
        }

        m_sampleRate = pwfx->nSamplesPerSec;
        m_channels = pwfx->nChannels;
        m_bitsPerSample = pwfx->wBitsPerSample;

        if (pwfx->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) {
            m_isFloat = true;
        } else if (pwfx->wFormatTag == WAVE_FORMAT_EXTENSIBLE) {
            auto* pEx = reinterpret_cast<WAVEFORMATEXTENSIBLE*>(pwfx);
            m_isFloat = (pEx->SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT);
        } else {
            m_isFloat = false;
        }

        // 4. Initialize WASAPI Client with Event Callback
        REFERENCE_TIME hnsBufferDuration = 2000000; // 200ms audio engine buffer
        DWORD streamFlags = AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK;

        hr = m_pAudioClient->Initialize(
            AUDCLNT_SHAREMODE_SHARED,
            streamFlags,
            hnsBufferDuration,
            0,
            pwfx,
            nullptr
        );
        CoTaskMemFree(pwfx);

        if (FAILED(hr)) {
            Terminate();
            return CAPTURE_ERR_AUDIO_CLIENT;
        }

        hr = m_pAudioClient->SetEventHandle(m_hCaptureEvent);
        if (FAILED(hr)) {
            Terminate();
            return CAPTURE_ERR_AUDIO_CLIENT;
        }

        hr = m_pAudioClient->GetService(IID_PPV_ARGS(&m_pCaptureClient));
        if (FAILED(hr)) {
            Terminate();
            return CAPTURE_ERR_AUDIO_CLIENT;
        }

        // 5. Reset Ring Buffer and Start Worker Thread
        m_ringBuffer.Reset();
        m_isRunning.store(true, std::memory_order_seq_cst);

        hr = m_pAudioClient->Start();
        if (FAILED(hr)) {
            Terminate();
            return CAPTURE_ERR_AUDIO_CLIENT;
        }

        m_workerThread = std::thread(&WasapiCaptureEngine::CaptureThreadProc, this);
        m_isInitialized.store(true, std::memory_order_seq_cst);

        return CAPTURE_SUCCESS;
    }

    // Terminate Capture Pipeline
    void Terminate() {
        m_isRunning.store(false, std::memory_order_seq_cst);

        if (m_hStopEvent) {
            SetEvent(m_hStopEvent);
        }

        if (m_workerThread.joinable()) {
            m_workerThread.join();
        }

        if (m_pAudioClient) {
            m_pAudioClient->Stop();
            m_pAudioClient.Reset();
        }

        if (m_pCaptureClient) {
            m_pCaptureClient.Reset();
        }

        if (m_pKeepAliveClient) {
            m_pKeepAliveClient->Stop();
            m_pKeepAliveClient.Reset();
        }

        if (m_pRenderDevice) {
            m_pRenderDevice.Reset();
        }

        if (m_pEnumerator) {
            m_pEnumerator.Reset();
        }

        if (m_hCaptureEvent) {
            CloseHandle(m_hCaptureEvent);
            m_hCaptureEvent = nullptr;
        }

        if (m_hStopEvent) {
            CloseHandle(m_hStopEvent);
            m_hStopEvent = nullptr;
        }

        m_isInitialized.store(false, std::memory_order_seq_cst);
        CoUninitialize();
    }

    // Read Frames from Lock-Free Ring Buffer
    int ReadFrames(float* destBuffer, int maxFrames, int* framesRead) {
        if (!destBuffer || !framesRead || maxFrames <= 0) {
            return CAPTURE_ERR_INVALID_PARAM;
        }
        *framesRead = 0;

        if (!m_isInitialized.load(std::memory_order_relaxed)) {
            return CAPTURE_ERR_NOT_INIT;
        }

        const size_t maxSamples = static_cast<size_t>(maxFrames) * m_channels;
        const size_t samplesRead = m_ringBuffer.Read(destBuffer, maxSamples);
        *framesRead = static_cast<int>(samplesRead / (m_channels > 0 ? m_channels : 1));
        return CAPTURE_SUCCESS;
    }

    int GetAudioFormat(int* sampleRate, int* channels, int* bitsPerSample) const {
        if (!sampleRate || !channels || !bitsPerSample) return CAPTURE_ERR_INVALID_PARAM;
        *sampleRate = m_sampleRate;
        *channels = m_channels;
        *bitsPerSample = m_bitsPerSample;
        return CAPTURE_SUCCESS;
    }

    int GetActiveMode() const noexcept {
        return m_activeMode;
    }

    unsigned long GetDroppedFrames() const noexcept {
        return static_cast<unsigned long>(m_ringBuffer.GetDroppedSamples() / (m_channels > 0 ? m_channels : 1));
    }
};

// Global singleton instance
WasapiCaptureEngine g_engine;

} // anonymous namespace

// ============================================================================
// Exported C API Functions
// ============================================================================

WASAPI_API int InitCaptureEngine(int captureMode, unsigned long targetPid) {
    return g_engine.Initialize(captureMode, targetPid);
}

WASAPI_API int ReadRingBuffer(float* destBuffer, int maxFrames, int* framesRead) {
    return g_engine.ReadFrames(destBuffer, maxFrames, framesRead);
}

WASAPI_API void TerminateCaptureEngine(void) {
    g_engine.Terminate();
}

WASAPI_API int GetCaptureAudioFormat(int* sampleRate, int* channels, int* bitsPerSample) {
    return g_engine.GetAudioFormat(sampleRate, channels, bitsPerSample);
}

WASAPI_API int GetActiveCaptureMode(void) {
    return g_engine.GetActiveMode();
}

WASAPI_API unsigned long GetDroppedFramesCount(void) {
    return g_engine.GetDroppedFrames();
}
