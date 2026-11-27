import ctypes
from ctypes import wintypes
import time
import sys

# Win32 Constants
GWL_EXSTYLE = -20
GWL_STYLE = -16

WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000

WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1
HTCLIENT = 1

LWA_ALPHA = 0x00000002

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]

def create_test_window(title, ex_style, wnd_proc):
    class_name = f"TestClass_{title}"
    hInstance = kernel32.GetModuleHandleW(None)
    
    wndclass = WNDCLASSEXW()
    wndclass.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wndclass.style = 0
    wndclass.lpfnWndProc = wnd_proc
    wndclass.cbClsExtra = 0
    wndclass.cbWndExtra = 0
    wndclass.hInstance = hInstance
    wndclass.hIcon = 0
    wndclass.hCursor = user32.LoadCursorW(0, 32512) # IDC_ARROW
    wndclass.hbrBackground = 6 # COLOR_WINDOW + 1
    wndclass.lpszMenuName = None
    wndclass.lpszClassName = class_name
    wndclass.hIconSm = 0
    
    atom = user32.RegisterClassExW(ctypes.byref(wndclass))
    
    hwnd = user32.CreateWindowExW(
        ex_style,
        class_name,
        title,
        WS_POPUP | WS_VISIBLE,
        100, 100, 300, 200,
        0, 0, hInstance, 0
    )
    if ex_style & WS_EX_LAYERED:
        user32.SetLayeredWindowAttributes(hwnd, 0, 200, LWA_ALPHA)
        
    return hwnd

def main():
    results = {}
    
    # Define a default DefWindowProc handler
    def def_wnd_proc(hwnd, msg, wparam, lparam):
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        
    wnd_proc_cb = WNDPROC(def_wnd_proc)
    
    # Test 1: Window with WS_EX_TRANSPARENT only
    hwnd_trans_only = create_test_window("TransOnly", WS_EX_TRANSPARENT, wnd_proc_cb)
    hit_trans_only = user32.SendMessageW(hwnd_trans_only, WM_NCHITTEST, 0, (150 & 0xFFFF) | ((150 & 0xFFFF) << 16))
    
    # Test 2: Window with WS_EX_LAYERED only
    hwnd_layered_only = create_test_window("LayeredOnly", WS_EX_LAYERED, wnd_proc_cb)
    hit_layered_only = user32.SendMessageW(hwnd_layered_only, WM_NCHITTEST, 0, (150 & 0xFFFF) | ((150 & 0xFFFF) << 16))
    
    # Test 3: Window with both WS_EX_LAYERED | WS_EX_TRANSPARENT
    hwnd_both = create_test_window("Both", WS_EX_LAYERED | WS_EX_TRANSPARENT, wnd_proc_cb)
    hit_both = user32.SendMessageW(hwnd_both, WM_NCHITTEST, 0, (150 & 0xFFFF) | ((150 & 0xFFFF) << 16))

    # Test 4: WindowFromPoint test
    # Point at (150, 150)
    pt = wintypes.POINT(150, 150)
    # Note: WindowFromPoint ignores disabled, invisible, and transparent windows in some conditions
    wfp_trans_only = user32.WindowFromPoint(pt)
    
    print(f"WM_NCHITTEST for WS_EX_TRANSPARENT only: {hit_trans_only} (HTTRANSPARENT={HTTRANSPARENT}, HTCLIENT={HTCLIENT})")
    print(f"WM_NCHITTEST for WS_EX_LAYERED only: {hit_layered_only}")
    print(f"WM_NCHITTEST for WS_EX_LAYERED | WS_EX_TRANSPARENT: {hit_both}")
    print(f"WindowFromPoint returned: {wfp_trans_only} (hwnd_trans_only={hwnd_trans_only}, hwnd_layered_only={hwnd_layered_only}, hwnd_both={hwnd_both})")

    # Clean up
    user32.DestroyWindow(hwnd_trans_only)
    user32.DestroyWindow(hwnd_layered_only)
    user32.DestroyWindow(hwnd_both)

if __name__ == "__main__":
    main()
