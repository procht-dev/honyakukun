using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

class Program
{
    // Win32 Constants
    const int GWL_EXSTYLE = -20;
    const int GWL_STYLE = -16;

    const uint WS_POPUP = 0x80000000;
    const uint WS_VISIBLE = 0x10000000;

    const uint WS_EX_TOPMOST = 0x00000008;
    const uint WS_EX_TRANSPARENT = 0x00000020;
    const uint WS_EX_TOOLWINDOW = 0x00000080;
    const uint WS_EX_LAYERED = 0x00080000;
    const uint WS_EX_NOACTIVATE = 0x08000000;

    const uint WM_NCHITTEST = 0x0084;
    const nint HTTRANSPARENT = -1;
    const nint HTCLIENT = 1;

    const uint LWA_ALPHA = 0x00000002;

    const uint EVENT_SYSTEM_FOREGROUND = 0x0003;
    const uint EVENT_OBJECT_LOCATIONCHANGE = 0x800B;
    const uint WINEVENT_OUTOFCONTEXT = 0;
    const uint WINEVENT_SKIPOWNPROCESS = 2;

    [StructLayout(LayoutKind.Sequential)]
    struct POINT
    {
        public int x;
        public int y;
    }

    delegate nint WndProcDelegate(IntPtr hWnd, uint msg, nuint wParam, nint lParam);
    delegate void WinEventDelegate(IntPtr hWinEventHook, uint eventType, IntPtr hwnd, int idObject, int idChild, uint dwEventThread, uint dwmsEventTime);

    [DllImport("user32.dll", SetLastError = true)]
    static extern IntPtr CreateWindowEx(
        uint dwExStyle, string lpClassName, string lpWindowName,
        uint dwStyle, int x, int y, int nWidth, int nHeight,
        IntPtr hWndParent, IntPtr hMenu, IntPtr hInstance, IntPtr lpParam);

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool DestroyWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    static extern nint DefWindowProc(IntPtr hWnd, uint uMsg, nuint wParam, nint lParam);

    [DllImport("user32.dll")]
    static extern nint SendMessage(IntPtr hWnd, uint Msg, nuint wParam, nint lParam);

    [DllImport("user32.dll")]
    static extern IntPtr WindowFromPoint(POINT Point);

    [DllImport("user32.dll")]
    static extern bool SetLayeredWindowAttributes(IntPtr hwnd, uint crKey, byte bAlpha, uint dwFlags);

    [DllImport("user32.dll", SetLastError = true)]
    static extern ushort RegisterClass(ref WNDCLASS lpWndClass);

    [DllImport("kernel32.dll")]
    static extern IntPtr GetModuleHandle(string? lpModuleName);

    [DllImport("user32.dll")]
    static extern IntPtr SetWinEventHook(uint eventMin, uint eventMax, IntPtr hmodWinEventProc, WinEventDelegate lpfnWinEventProc, uint idProcess, uint idThread, uint dwFlags);

    [DllImport("user32.dll")]
    static extern bool UnhookWinEvent(IntPtr hWinEventHook);

    [DllImport("user32.dll")]
    static extern bool PeekMessage(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin, uint wMsgFilterMax, uint wRemoveMsg);

    [DllImport("user32.dll")]
    static extern bool TranslateMessage(ref MSG lpMsg);

    [DllImport("user32.dll")]
    static extern nint DispatchMessage(ref MSG lpMsg);

    [DllImport("user32.dll")]
    static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    const uint SWP_NOMOVE = 0x0002;
    const uint SWP_NOSIZE = 0x0001;
    const uint SWP_NOACTIVATE = 0x0010;
    const uint SWP_SHOWWINDOW = 0x0040;
    static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);

    [StructLayout(LayoutKind.Sequential)]
    struct MSG
    {
        public IntPtr hwnd;
        public uint message;
        public nuint wParam;
        public nint lParam;
        public uint time;
        public POINT pt;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct WNDCLASS
    {
        public uint style;
        public WndProcDelegate lpfnWndProc;
        public int cbClsExtra;
        public int cbWndExtra;
        public IntPtr hInstance;
        public IntPtr hIcon;
        public IntPtr hCursor;
        public IntPtr hbrBackground;
        [MarshalAs(UnmanagedType.LPWStr)]
        public string lpszMenuName;
        [MarshalAs(UnmanagedType.LPWStr)]
        public string lpszClassName;
    }

    static int locationChangeCount = 0;
    static int foregroundChangeCount = 0;

    static void WinEventCallback(IntPtr hWinEventHook, uint eventType, IntPtr hwnd, int idObject, int idChild, uint dwEventThread, uint dwmsEventTime)
    {
        if (eventType == EVENT_OBJECT_LOCATIONCHANGE)
        {
            Interlocked.Increment(ref locationChangeCount);
        }
        else if (eventType == EVENT_SYSTEM_FOREGROUND)
        {
            Interlocked.Increment(ref foregroundChangeCount);
        }
    }

    static void Main()
    {
        Console.WriteLine("=== EMPIRICAL TEST HARNESS: HONYAKUKUN M1 ARCHITECTURE ===");
        Console.WriteLine($"OS Version: {Environment.OSVersion}");
        Console.WriteLine($"Is 64-bit Process: {Environment.Is64BitProcess}");

        TestWindowStylesAndHitTesting();
        TestWinEventHookFrequency();
        TestProcessLoopbackApiDirect();
    }

    static void TestWindowStylesAndHitTesting()
    {
        Console.WriteLine("\n--- 1. Win32 Extended Window Styles & Hit-Testing Test ---");

        var wndProc = new WndProcDelegate(DefWindowProc);
        var wc = new WNDCLASS
        {
            lpfnWndProc = wndProc,
            hInstance = GetModuleHandle(null),
            lpszClassName = "HonyakuHitTestClass",
            hbrBackground = (IntPtr)6
        };
        RegisterClass(ref wc);

        // Underneath window
        var hwndUnder = CreateWindowEx(0, "HonyakuHitTestClass", "UnderWindow", WS_POPUP | WS_VISIBLE,
            200, 200, 400, 300, IntPtr.Zero, IntPtr.Zero, wc.hInstance, IntPtr.Zero);

        // Case A: WS_EX_TRANSPARENT only (without WS_EX_LAYERED)
        var hwndTransOnly = CreateWindowEx(WS_EX_TRANSPARENT | WS_EX_TOPMOST, "HonyakuHitTestClass", "TransOnly", WS_POPUP | WS_VISIBLE,
            200, 200, 400, 300, IntPtr.Zero, IntPtr.Zero, wc.hInstance, IntPtr.Zero);

        // Case B: WS_EX_LAYERED only (without WS_EX_TRANSPARENT)
        var hwndLayeredOnly = CreateWindowEx(WS_EX_LAYERED | WS_EX_TOPMOST, "HonyakuHitTestClass", "LayeredOnly", WS_POPUP | WS_VISIBLE,
            200, 200, 400, 300, IntPtr.Zero, IntPtr.Zero, wc.hInstance, IntPtr.Zero);
        SetLayeredWindowAttributes(hwndLayeredOnly, 0, 128, LWA_ALPHA);

        // Case C: WS_EX_LAYERED | WS_EX_TRANSPARENT
        var hwndBoth = CreateWindowEx(WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST, "HonyakuHitTestClass", "Both", WS_POPUP | WS_VISIBLE,
            200, 200, 400, 300, IntPtr.Zero, IntPtr.Zero, wc.hInstance, IntPtr.Zero);
        SetLayeredWindowAttributes(hwndBoth, 0, 128, LWA_ALPHA);

        POINT testPt = new POINT { x = 250, y = 250 };
        nint lParamPt = (nint)((testPt.x & 0xFFFF) | ((testPt.y & 0xFFFF) << 16));

        // Test SendMessage WM_NCHITTEST
        nint hitTrans = SendMessage(hwndTransOnly, WM_NCHITTEST, 0, lParamPt);
        nint hitLayered = SendMessage(hwndLayeredOnly, WM_NCHITTEST, 0, lParamPt);
        nint hitBoth = SendMessage(hwndBoth, WM_NCHITTEST, 0, lParamPt);

        Console.WriteLine($"DefWindowProc WM_NCHITTEST for WS_EX_TRANSPARENT only: {hitTrans} (HTCLIENT=1, HTTRANSPARENT=-1)");
        Console.WriteLine($"DefWindowProc WM_NCHITTEST for WS_EX_LAYERED only: {hitLayered}");
        Console.WriteLine($"DefWindowProc WM_NCHITTEST for WS_EX_LAYERED | WS_EX_TRANSPARENT: {hitBoth}");

        // Now test WindowFromPoint resolution
        ShowWindow(hwndBoth, 0); // SW_HIDE
        ShowWindow(hwndLayeredOnly, 0);
        ShowWindow(hwndTransOnly, 5); // SW_SHOW
        ShowWindow(hwndUnder, 5);
        IntPtr hitWfpTransOnly = WindowFromPoint(testPt);
        Console.WriteLine($"WindowFromPoint (Under vs WS_EX_TRANSPARENT alone): {(hitWfpTransOnly == hwndUnder ? "PASSED THROUGH TO UNDER" : hitWfpTransOnly == hwndTransOnly ? "INTERCEPTED BY TRANS" : "OTHER: " + hitWfpTransOnly)}");

        // Now test WS_EX_LAYERED | WS_EX_TRANSPARENT
        ShowWindow(hwndTransOnly, 0);
        ShowWindow(hwndBoth, 5);
        IntPtr hitWfpBoth = WindowFromPoint(testPt);
        Console.WriteLine($"WindowFromPoint (Under vs WS_EX_LAYERED|WS_EX_TRANSPARENT): {(hitWfpBoth == hwndUnder ? "PASSED THROUGH TO UNDER" : hitWfpBoth == hwndBoth ? "INTERCEPTED BY OVERLAY" : "OTHER: " + hitWfpBoth)}");

        // Test WS_EX_NOACTIVATE focus stealing
        IntPtr fgBefore = GetForegroundWindow();
        SetWindowPos(hwndBoth, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
        IntPtr fgAfter = GetForegroundWindow();
        Console.WriteLine($"Focus check: Foreground before={fgBefore}, after SetWindowPos(SWP_NOACTIVATE)={fgAfter}. Stole focus: {fgBefore != fgAfter}");

        DestroyWindow(hwndTransOnly);
        DestroyWindow(hwndLayeredOnly);
        DestroyWindow(hwndBoth);
        DestroyWindow(hwndUnder);
    }

    [DllImport("user32.dll")]
    static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    static void TestWinEventHookFrequency()
    {
        Console.WriteLine("\n--- 2. WinEventHook EVENT_OBJECT_LOCATIONCHANGE Frequency Test ---");

        var callback = new WinEventDelegate(WinEventCallback);
        // Hook location change globally across all processes
        IntPtr hHookLoc = SetWinEventHook(EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE,
            IntPtr.Zero, callback, 0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS);

        IntPtr hHookFg = SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND,
            IntPtr.Zero, callback, 0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS);

        if (hHookLoc == IntPtr.Zero || hHookFg == IntPtr.Zero)
        {
            Console.WriteLine($"Failed to set WinEventHook! LastError={Marshal.GetLastWin32Error()}");
            return;
        }

        Console.WriteLine("Monitoring WinEvents for 3.0 seconds (simulating background system event load)...");
        var sw = Stopwatch.StartNew();
        MSG msg;
        while (sw.ElapsedMilliseconds < 3000)
        {
            while (PeekMessage(out msg, IntPtr.Zero, 0, 0, 1))
            {
                TranslateMessage(ref msg);
                DispatchMessage(ref msg);
            }
            Thread.Sleep(10);
        }

        UnhookWinEvent(hHookLoc);
        UnhookWinEvent(hHookFg);

        Console.WriteLine($"Results over {sw.ElapsedMilliseconds} ms:");
        Console.WriteLine($"  EVENT_SYSTEM_FOREGROUND count: {foregroundChangeCount} (Rate: {foregroundChangeCount * 1000.0 / sw.ElapsedMilliseconds:F1} events/sec)");
        Console.WriteLine($"  EVENT_OBJECT_LOCATIONCHANGE count: {locationChangeCount} (Rate: {locationChangeCount * 1000.0 / sw.ElapsedMilliseconds:F1} events/sec)");
        
        if (locationChangeCount > 50)
        {
            Console.WriteLine($"WARNING: Hooking global EVENT_OBJECT_LOCATIONCHANGE generates high event volume ({locationChangeCount} events in 3s)!");
            Console.WriteLine("If SetWindowPos is invoked unconditionally on every EVENT_OBJECT_LOCATIONCHANGE, it will cause severe DWM thrashing and Z-order contention!");
        }
        else
        {
            Console.WriteLine("Note: System was mostly idle; under active mouse move or video playback, location changes fire on every cursor/caret/window move.");
        }
    }

    static void TestProcessLoopbackApiDirect()
    {
        Console.WriteLine("\n--- 3. Windows Process Loopback API Activation Test ---");

        // Load mmdevapi.dll
        IntPtr hMmdevapi = LoadLibrary("mmdevapi.dll");
        Console.WriteLine($"mmdevapi.dll handle: {hMmdevapi}");

        IntPtr pfnActivate = GetProcAddress(hMmdevapi, "ActivateAudioInterfaceAsync");
        Console.WriteLine($"ActivateAudioInterfaceAsync proc address: {pfnActivate}");

        if (pfnActivate == IntPtr.Zero)
        {
            Console.WriteLine("CRITICAL: ActivateAudioInterfaceAsync NOT FOUND in mmdevapi.dll!");
            return;
        }

        Console.WriteLine("ActivateAudioInterfaceAsync is exported and available.");
        
        // Let's check Windows build number
        var build = Environment.OSVersion.Version.Build;
        Console.WriteLine($"Current Windows Build: {build}");
        Console.WriteLine($"Windows 11 minimum: 22000. Windows Server 2022: 20348. Windows 10 client (22H2): 19045.");
        
        if (build < 22000)
        {
            Console.WriteLine("Running on Windows 10 or Server.");
            if (build < 20348)
            {
                Console.WriteLine("CRITICAL FINDING: Build < 20348 does NOT support VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK!");
            }
        }
        else
        {
            Console.WriteLine("Running on Windows 11 Build >= 22000. Process Loopback is supported natively.");
        }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr LoadLibrary(string lpLibFileName);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr GetProcAddress(IntPtr hModule, string lpProcName);
}
