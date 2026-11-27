using System.ComponentModel;
using System.Windows;
using System.Windows.Input;
using System.Windows.Interop;
using HonyakuKun.UI.Services;
using HonyakuKun.UI.ViewModels;

namespace HonyakuKun.UI;

/// <summary>
/// Interaction logic for MainWindow.xaml
/// Implements transparent, borderless, click-through overlay window with
/// Win32 extended styles and interactive calibration mode.
/// </summary>
public partial class MainWindow : Window
{
    private readonly MainViewModel _viewModel;
    private readonly NamedPipeRpcClient _rpcClient;
    private IntPtr _hwnd = IntPtr.Zero;
    private WindowZOrderManager? _zOrderManager;
    private HotkeyManager? _hotkeyManager;

    public MainWindow()
    {
        InitializeComponent();
        _rpcClient = new NamedPipeRpcClient();
        _viewModel = new MainViewModel(rpcClient: _rpcClient, dispatcher: Dispatcher);
        DataContext = _viewModel;

        _viewModel.PropertyChanged += OnViewModelPropertyChanged;
        Loaded += OnLoaded;
    }

    private void OnLoaded(object sender, RoutedEventArgs e)
    {
        _viewModel.StartIpc();
    }

    protected override void OnSourceInitialized(EventArgs e)
    {
        base.OnSourceInitialized(e);

        _hwnd = new WindowInteropHelper(this).Handle;

        // Apply Win32 Extended Styles: TOPMOST, LAYERED, TRANSPARENT, NOACTIVATE, TOOLWINDOW
        IntPtr exStyle = NativeMethods.GetWindowLongPtr(_hwnd, Win32Constants.GWL_EXSTYLE);
        long newExStyle = exStyle.ToInt64()
            | Win32Constants.WS_EX_TOPMOST
            | Win32Constants.WS_EX_LAYERED
            | Win32Constants.WS_EX_TRANSPARENT
            | Win32Constants.WS_EX_NOACTIVATE
            | Win32Constants.WS_EX_TOOLWINDOW;

        NativeMethods.SetWindowLongPtr(_hwnd, Win32Constants.GWL_EXSTYLE, new IntPtr(newExStyle));

        // Present window without focus activation
        NativeMethods.ShowWindow(_hwnd, Win32Constants.SW_SHOWNOACTIVATE);

        // Start debounced EVENT_SYSTEM_FOREGROUND hook
        _zOrderManager = new WindowZOrderManager(_hwnd);
        _zOrderManager.Start();

        // Register Global Hotkeys
        _hotkeyManager = new HotkeyManager(_hwnd);
        uint ctrlShift = HotkeyManager.MOD_CONTROL | HotkeyManager.MOD_SHIFT;

        // Ctrl+Shift+O: Toggle Calibration Mode
        _hotkeyManager.Register(ctrlShift, 0x4F, () => _viewModel.ToggleCalibrationMode());

        // Ctrl+Shift+H: Toggle Overlay Visibility
        _hotkeyManager.Register(ctrlShift, 0x48, () => _viewModel.ToggleVisibility());

        // Ctrl+Shift+C: Clear Subtitles
        _hotkeyManager.Register(ctrlShift, 0x43, () => _ = _viewModel.ClearSubtitlesAsync());

        // Ctrl+Shift+R: Reset Context History
        _hotkeyManager.Register(ctrlShift, 0x52, () => _ = _viewModel.ResetContextHistoryAsync());
    }

    private void OnViewModelPropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName == nameof(MainViewModel.IsCalibrationMode))
        {
            SetCalibrationMode(_viewModel.IsCalibrationMode);
        }
        else if (e.PropertyName == nameof(MainViewModel.IsPrivacyEnabled))
        {
            SetPrivacyMode(_viewModel.IsPrivacyEnabled);
        }
    }

    public void SetCalibrationMode(bool enabled)
    {
        if (_hwnd == IntPtr.Zero) return;

        IntPtr exStyle = NativeMethods.GetWindowLongPtr(_hwnd, Win32Constants.GWL_EXSTYLE);
        long current = exStyle.ToInt64();

        if (enabled)
        {
            // Remove WS_EX_TRANSPARENT to allow dragging and resizing
            current &= ~Win32Constants.WS_EX_TRANSPARENT;
        }
        else
        {
            // Re-apply WS_EX_TRANSPARENT for click-through
            current |= Win32Constants.WS_EX_TRANSPARENT;
        }

        NativeMethods.SetWindowLongPtr(_hwnd, Win32Constants.GWL_EXSTYLE, new IntPtr(current));

        // Critical: Tell Windows to recalculate window frame & hit-testing immediately
        NativeMethods.SetWindowPos(_hwnd, IntPtr.Zero, 0, 0, 0, 0,
            Win32Constants.SWP_NOMOVE | Win32Constants.SWP_NOSIZE |
            Win32Constants.SWP_NOZORDER | Win32Constants.SWP_FRAMECHANGED);
    }

    public void SetPrivacyMode(bool excludeFromCapture)
    {
        if (_hwnd == IntPtr.Zero) return;
        uint affinity = excludeFromCapture ? Win32Constants.WDA_EXCLUDEFROMCAPTURE : Win32Constants.WDA_NONE;
        NativeMethods.SetWindowDisplayAffinity(_hwnd, affinity);
    }

    private void OnCalibrationDrag(object sender, MouseButtonEventArgs e)
    {
        if (_viewModel.IsCalibrationMode && e.LeftButton == MouseButtonState.Pressed)
        {
            DragMove();
        }
    }

    protected override void OnClosed(EventArgs e)
    {
        _ = _rpcClient.DisposeAsync();
        _hotkeyManager?.Dispose();
        _zOrderManager?.Dispose();
        base.OnClosed(e);
    }
}
