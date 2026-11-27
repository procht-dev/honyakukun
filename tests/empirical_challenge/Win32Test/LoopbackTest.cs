using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

class LoopbackTest
{
    // GUID for IAudioClient: 1CB9AD4C-DBFA-4c32-B178-C2F568A703B2
    static readonly Guid IID_IAudioClient = new Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2");

    const string VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK";

    const int AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 0;
    const int PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0;
    const int PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE = 1;

    [StructLayout(LayoutKind.Sequential)]
    struct AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS
    {
        public uint TargetProcessId;
        public int ProcessLoopbackMode;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct AUDIOCLIENT_ACTIVATION_PARAMS
    {
        public int ActivationType;
        public AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS ProcessLoopbackParams;
    }

    [StructLayout(LayoutKind.Explicit)]
    struct PROPVARIANT
    {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(2)] public ushort wReserved1;
        [FieldOffset(4)] public ushort wReserved2;
        [FieldOffset(6)] public ushort wReserved3;
        [FieldOffset(8)] public BLOB blob;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct BLOB
    {
        public uint cbSize;
        public IntPtr pBlobData;
    }

    const ushort VT_BLOB = 65;

    [ComImport]
    [Guid("41D949AB-9862-444A-80F6-C261334DA5EB")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IActivateAudioInterfaceCompletionHandler
    {
        void ActivateCompleted(IActivateAudioInterfaceAsyncOperation activateOperation);
    }

    [ComImport]
    [Guid("72A22D78-CDE4-431D-B8CC-843A71199B6D")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IActivateAudioInterfaceAsyncOperation
    {
        void GetActivateResult(out int activateResult, [MarshalAs(UnmanagedType.IUnknown)] out object? activatedInterface);
    }

    [DllImport("mmdevapi.dll", ExactSpelling = true, PreserveSig = true)]
    static extern int ActivateAudioInterfaceAsync(
        [MarshalAs(UnmanagedType.LPWStr)] string deviceInterfacePath,
        [In, MarshalAs(UnmanagedType.LPStruct)] Guid riid,
        [In] ref PROPVARIANT currentActivationParams,
        [In] IActivateAudioInterfaceCompletionHandler completionHandler,
        out IActivateAudioInterfaceAsyncOperation? activationOperation);

    class CompletionHandler : IActivateAudioInterfaceCompletionHandler
    {
        public readonly ManualResetEvent Done = new(false);
        public int HResult = -1;
        public object? ActivatedInterface = null;

        public void ActivateCompleted(IActivateAudioInterfaceAsyncOperation activateOperation)
        {
            try
            {
                activateOperation.GetActivateResult(out HResult, out ActivatedInterface);
            }
            catch (Exception ex)
            {
                Console.WriteLine($"GetActivateResult threw: {ex.Message}");
            }
            finally
            {
                Done.Set();
            }
        }
    }

    static void Main()
    {
        Console.WriteLine("=== TESTING PROCESS LOOPBACK COM ACTIVATION ===");
        
        // Target: current process
        uint currentPid = (uint)Process.GetCurrentProcess().Id;
        Console.WriteLine($"Target PID: {currentPid}");

        var actParams = new AUDIOCLIENT_ACTIVATION_PARAMS
        {
            ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
            ProcessLoopbackParams = new AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS
            {
                TargetProcessId = currentPid,
                ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE
            }
        };

        int size = Marshal.SizeOf(actParams);
        IntPtr pBuf = Marshal.AllocHGlobal(size);
        Marshal.StructureToPtr(actParams, pBuf, false);

        var prop = new PROPVARIANT
        {
            vt = VT_BLOB,
            blob = new BLOB
            {
                cbSize = (uint)size,
                pBlobData = pBuf
            }
        };

        var handler = new CompletionHandler();

        try
        {
            Console.WriteLine("Calling ActivateAudioInterfaceAsync...");
            int hr = ActivateAudioInterfaceAsync(
                VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
                IID_IAudioClient,
                ref prop,
                handler,
                out var asyncOp);

            Console.WriteLine($"ActivateAudioInterfaceAsync return HRESULT: 0x{hr:X8}");

            if (hr >= 0)
            {
                Console.WriteLine("Waiting for completion callback (up to 5s)...");
                bool signaled = handler.Done.WaitOne(5000);
                if (signaled)
                {
                    Console.WriteLine($"Callback fired! ActivateResult HRESULT: 0x{handler.HResult:X8}");
                    Console.WriteLine($"ActivatedInterface null? {handler.ActivatedInterface == null}");
                    if (handler.HResult == 0)
                    {
                        Console.WriteLine("SUCCESS: Process Loopback AudioClient activated successfully!");
                    }
                    else
                    {
                        Console.WriteLine($"Activation failed with HRESULT: 0x{handler.HResult:X8} (unchecked: {handler.HResult})");
                    }
                }
                else
                {
                    Console.WriteLine("TIMEOUT: CompletionHandler never received callback!");
                }
            }
        }
        catch (Exception ex)
        {
            Console.WriteLine($"Exception during test: {ex}");
        }
        finally
        {
            Marshal.FreeHGlobal(pBuf);
        }
    }
}
