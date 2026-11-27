using System.Runtime.InteropServices;
using System.Windows.Interop;

namespace HonyakuKun.UI.Services;

/// <summary>
/// Win32 Global Hotkey Manager using RegisterHotKey and HwndSource hook.
/// Supports Ctrl+Shift+O, Ctrl+Shift+H, Ctrl+Shift+C, Ctrl+Shift+R.
/// </summary>
public class HotkeyManager : IDisposable
{
    private readonly IntPtr _hwnd;
    private readonly HwndSource _source;
    private readonly Dictionary<int, Action> _hotkeyActions = new();
    private int _currentId = 9000;
    private bool _disposed;

    private const int WM_HOTKEY = 0x0312;
    public const uint MOD_ALT = 0x0001;
    public const uint MOD_CONTROL = 0x0002;
    public const uint MOD_SHIFT = 0x0004;
    public const uint MOD_WIN = 0x0008;
    public const uint MOD_NOREPEAT = 0x4000;

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

    public HotkeyManager(IntPtr hwnd)
    {
        _hwnd = hwnd;
        _source = HwndSource.FromHwnd(hwnd)
            ?? throw new InvalidOperationException("Failed to acquire HwndSource from HWND.");
        _source.AddHook(HwndHook);
    }

    public int Register(uint modifiers, uint vk, Action callback)
    {
        int id = Interlocked.Increment(ref _currentId);
        bool success = RegisterHotKey(_hwnd, id, modifiers | MOD_NOREPEAT, vk);
        if (!success)
        {
            // Try without MOD_NOREPEAT if older OS
            success = RegisterHotKey(_hwnd, id, modifiers, vk);
        }

        if (success)
        {
            _hotkeyActions[id] = callback;
            return id;
        }

        return -1;
    }

    private IntPtr HwndHook(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        if (msg == WM_HOTKEY)
        {
            int id = wParam.ToInt32();
            if (_hotkeyActions.TryGetValue(id, out var callback))
            {
                callback.Invoke();
                handled = true;
            }
        }
        return IntPtr.Zero;
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;

        foreach (var id in _hotkeyActions.Keys)
        {
            UnregisterHotKey(_hwnd, id);
        }
        _hotkeyActions.Clear();

        _source.RemoveHook(HwndHook);
    }
}
