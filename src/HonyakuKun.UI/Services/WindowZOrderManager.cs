using System.Diagnostics;
using System.Runtime.InteropServices;

namespace HonyakuKun.UI.Services;

public static class Win32Constants
{
    public const int GWL_EXSTYLE = -20;
    public const int GWL_STYLE = -16;

    public const uint WS_POPUP = 0x80000000;
    public const uint WS_VISIBLE = 0x10000000;

    // Extended Window Styles
    public const uint WS_EX_TOPMOST     = 0x00000008;
    public const uint WS_EX_TRANSPARENT = 0x00000020;
    public const uint WS_EX_TOOLWINDOW  = 0x00000080;
    public const uint WS_EX_LAYERED     = 0x00080000;
    public const uint WS_EX_NOACTIVATE  = 0x08000000;

    // SetWindowPos Flags
    public const uint SWP_NOSIZE        = 0x0001;
    public const uint SWP_NOMOVE        = 0x0002;
    public const uint SWP_NOZORDER      = 0x0004;
    public const uint SWP_NOACTIVATE    = 0x0010;
    public const uint SWP_FRAMECHANGED  = 0x0020;
    public const uint SWP_SHOWWINDOW    = 0x0040;
    public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);

    // ShowWindow Command
    public const int SW_SHOWNOACTIVATE  = 4;

    // SetWindowDisplayAffinity
    public const uint WDA_NONE               = 0x00000000;
    public const uint WDA_MONITOR            = 0x00000001;
    public const uint WDA_EXCLUDEFROMCAPTURE = 0x00000011;

    // WinEvents
    public const uint EVENT_SYSTEM_FOREGROUND = 0x0003;
    public const uint WINEVENT_OUTOFCONTEXT   = 0x0000;
    public const uint WINEVENT_SKIPOWNPROCESS = 0x0002;
}

public static class NativeMethods
{
    public static IntPtr GetWindowLongPtr(IntPtr hWnd, int nIndex)
    {
        return IntPtr.Size == 8 ? GetWindowLongPtr64(hWnd, nIndex) : new IntPtr(GetWindowLong32(hWnd, nIndex));
    }

    public static IntPtr SetWindowLongPtr(IntPtr hWnd, int nIndex, IntPtr dwNewLong)
    {
        return IntPtr.Size == 8
            ? SetWindowLongPtr64(hWnd, nIndex, dwNewLong)
            : new IntPtr(SetWindowLong32(hWnd, nIndex, dwNewLong.ToInt32()));
    }

    [DllImport("user32.dll", EntryPoint = "GetWindowLong", SetLastError = true)]
    private static extern int GetWindowLong32(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtr", SetLastError = true)]
    private static extern IntPtr GetWindowLongPtr64(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll", EntryPoint = "SetWindowLong", SetLastError = true)]
    private static extern int SetWindowLong32(IntPtr hWnd, int nIndex, int dwNewLong);

    [DllImport("user32.dll", EntryPoint = "SetWindowLongPtr", SetLastError = true)]
    private static extern IntPtr SetWindowLongPtr64(IntPtr hWnd, int nIndex, IntPtr dwNewLong);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetWindowPos(
        IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetWindowDisplayAffinity(IntPtr hWnd, uint dwAffinity);

    public delegate void WinEventDelegate(
        IntPtr hWinEventHook, uint eventType, IntPtr hwnd,
        int idObject, int idChild, uint dwEventThread, uint dwmsEventTime);

    [DllImport("user32.dll")]
    public static extern IntPtr SetWinEventHook(
        uint eventMin, uint eventMax, IntPtr hmodWinEventProc,
        WinEventDelegate lpfnWinEventProc, uint idProcess, uint idThread, uint dwFlags);

    [DllImport("user32.dll")]
    public static extern bool UnhookWinEvent(IntPtr hWinEventHook);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
}

/// <summary>
/// Z-order manager enforcing topmost display via debounced EVENT_SYSTEM_FOREGROUND hook
/// with PID filtering. Avoids aggressive GW_HWNDPREV polling to protect Japanese IME candidates.
/// </summary>
public class WindowZOrderManager : IDisposable
{
    private readonly IntPtr _hwnd;
    private IntPtr _hook = IntPtr.Zero;
    private NativeMethods.WinEventDelegate? _hookDelegate;
    private uint _targetPid = 0;
    private long _lastTicks = 0;
    private const double COOLDOWN_MS = 500.0;
    private bool _disposed;

    public WindowZOrderManager(IntPtr hwnd)
    {
        _hwnd = hwnd;
    }

    public void SetTargetPid(uint pid) => _targetPid = pid;

    public void Start()
    {
        if (_hook != IntPtr.Zero) return;

        _hookDelegate = (hHook, eventType, hwndFg, idObject, idChild, dwThread, dwTime) =>
        {
            if (eventType != Win32Constants.EVENT_SYSTEM_FOREGROUND) return;
            if (hwndFg == IntPtr.Zero || hwndFg == _hwnd) return;

            // 1. PID Filtering (if target PID configured)
            if (_targetPid != 0)
            {
                NativeMethods.GetWindowThreadProcessId(hwndFg, out uint fgPid);
                if (fgPid != _targetPid) return;
            }

            // 2. 500ms Debounce Cooldown
            long now = Stopwatch.GetTimestamp();
            double elapsed = (now - _lastTicks) * 1000.0 / Stopwatch.Frequency;
            if (elapsed < COOLDOWN_MS) return;
            _lastTicks = now;

            // 3. Non-activating Topmost Reassertion
            NativeMethods.SetWindowPos(_hwnd, Win32Constants.HWND_TOPMOST, 0, 0, 0, 0,
                Win32Constants.SWP_NOMOVE | Win32Constants.SWP_NOSIZE |
                Win32Constants.SWP_NOACTIVATE | Win32Constants.SWP_SHOWWINDOW);
        };

        _hook = NativeMethods.SetWinEventHook(
            Win32Constants.EVENT_SYSTEM_FOREGROUND, Win32Constants.EVENT_SYSTEM_FOREGROUND,
            IntPtr.Zero, _hookDelegate, 0, 0,
            Win32Constants.WINEVENT_OUTOFCONTEXT | Win32Constants.WINEVENT_SKIPOWNPROCESS);
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;

        if (_hook != IntPtr.Zero)
        {
            NativeMethods.UnhookWinEvent(_hook);
            _hook = IntPtr.Zero;
        }
    }
}
