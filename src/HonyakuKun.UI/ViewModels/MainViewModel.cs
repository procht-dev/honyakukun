using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows.Threading;
using HonyakuKun.UI.Models;
using HonyakuKun.UI.Services;

namespace HonyakuKun.UI.ViewModels;

public class MainViewModel : INotifyPropertyChanged
{
    private readonly BudouxPhraseWrapper _budoux;
    private readonly NamedPipeEventClient _eventClient;
    private readonly NamedPipeRpcClient? _rpcClient;
    private readonly Dispatcher? _dispatcher;
    private readonly DispatcherTimer? _silenceTimer;
    private readonly DispatcherTimer? _fadeTimer;
    private DateTime _fadeStartTime;
    private const double FadeDurationMs = 400.0;

    private string _japaneseText = string.Empty;
    private string _englishText = string.Empty;
    private bool _isCalibrationMode;
    private bool _isSpeechActive;
    private double _audioRmsDb = -60.0;
    private string _coreStatus = "disconnected";
    private double _subtitleOpacity = 1.0;
    private bool _isOverlayVisible = true;
    private bool _isPrivacyEnabled;

    public event PropertyChangedEventHandler? PropertyChanged;

    public string JapaneseText
    {
        get => _japaneseText;
        set => SetField(ref _japaneseText, value);
    }

    public string EnglishText
    {
        get => _englishText;
        set => SetField(ref _englishText, value);
    }

    public bool IsCalibrationMode
    {
        get => _isCalibrationMode;
        set => SetField(ref _isCalibrationMode, value);
    }

    public bool IsSpeechActive
    {
        get => _isSpeechActive;
        set => SetField(ref _isSpeechActive, value);
    }

    public double AudioRmsDb
    {
        get => _audioRmsDb;
        set => SetField(ref _audioRmsDb, value);
    }

    public string CoreStatus
    {
        get => _coreStatus;
        set => SetField(ref _coreStatus, value);
    }

    public double SubtitleOpacity
    {
        get => _subtitleOpacity;
        set => SetField(ref _subtitleOpacity, value);
    }

    public bool IsOverlayVisible
    {
        get => _isOverlayVisible;
        set => SetField(ref _isOverlayVisible, value);
    }

    public bool IsPrivacyEnabled
    {
        get => _isPrivacyEnabled;
        set => SetField(ref _isPrivacyEnabled, value);
    }

    public bool IsFading => _fadeTimer?.IsEnabled ?? false;

    public MainViewModel(
        BudouxPhraseWrapper? budoux = null,
        NamedPipeEventClient? eventClient = null,
        NamedPipeRpcClient? rpcClient = null,
        Dispatcher? dispatcher = null)
    {
        _budoux = budoux ?? BudouxPhraseWrapper.CreateDefault();
        _eventClient = eventClient ?? new NamedPipeEventClient();
        _rpcClient = rpcClient;
        _dispatcher = dispatcher;

        // Wire event client
        _eventClient.TranscriptionInterimReceived += OnTranscriptionInterim;
        _eventClient.TranscriptionFinalReceived += OnTranscriptionFinal;
        _eventClient.VadStateReceived += OnVadState;
        _eventClient.SystemStatusReceived += OnSystemStatus;
        _eventClient.ConnectionStateChanged += OnConnectionStateChanged;

        // Setup silence auto-fade timer (4.5s) and smooth fade timer (400ms) if running with a UI dispatcher
        if (_dispatcher != null)
        {
            _silenceTimer = new DispatcherTimer(DispatcherPriority.Normal, _dispatcher)
            {
                Interval = TimeSpan.FromSeconds(4.5)
            };
            _silenceTimer.Tick += OnSilenceTimerTick;

            _fadeTimer = new DispatcherTimer(DispatcherPriority.Normal, _dispatcher)
            {
                Interval = TimeSpan.FromMilliseconds(16)
            };
            _fadeTimer.Tick += OnFadeTimerTick;
        }
    }

    private void OnSilenceTimerTick(object? sender, EventArgs e)
    {
        _silenceTimer?.Stop();
        StartFadeOut();
    }

    private void StartFadeOut()
    {
        if (_fadeTimer == null)
        {
            SubtitleOpacity = 0.0;
            JapaneseText = string.Empty;
            EnglishText = string.Empty;
            return;
        }

        _fadeStartTime = DateTime.UtcNow;
        _fadeTimer.Start();
    }

    private void OnFadeTimerTick(object? sender, EventArgs e)
    {
        double elapsed = (DateTime.UtcNow - _fadeStartTime).TotalMilliseconds;
        if (elapsed >= FadeDurationMs)
        {
            _fadeTimer?.Stop();
            SubtitleOpacity = 0.0;
            JapaneseText = string.Empty;
            EnglishText = string.Empty;
        }
        else
        {
            SubtitleOpacity = Math.Clamp(1.0 - (elapsed / FadeDurationMs), 0.0, 1.0);
        }
    }

    private void CancelFade()
    {
        if (_fadeTimer != null && _fadeTimer.IsEnabled)
        {
            _fadeTimer.Stop();
        }
    }

    public void StartIpc()
    {
        _eventClient.Start();
    }

    private void RunOnUi(Action action)
    {
        if (_dispatcher != null && !_dispatcher.CheckAccess())
        {
            _dispatcher.Invoke(action);
        }
        else
        {
            action();
        }
    }

    private void ResetSilenceTimer()
    {
        RunOnUi(() =>
        {
            CancelFade();
            SubtitleOpacity = 1.0;
            if (_silenceTimer != null)
            {
                _silenceTimer.Stop();
                _silenceTimer.Start();
            }
        });
    }

    public void OnTranscriptionInterim(TranscriptionInterimEvent evt)
    {
        RunOnUi(() =>
        {
            JapaneseText = _budoux.Wrap(evt.JaText);
            EnglishText = string.Empty;
            ResetSilenceTimer();
        });
    }

    public void OnTranscriptionFinal(TranscriptionFinalEvent evt)
    {
        RunOnUi(() =>
        {
            JapaneseText = _budoux.Wrap(evt.JaText);
            EnglishText = evt.EnText;
            ResetSilenceTimer();
        });
    }

    public void OnVadState(VadStateEvent evt)
    {
        RunOnUi(() =>
        {
            IsSpeechActive = evt.IsSpeech;
            AudioRmsDb = evt.AudioRmsDb;
            if (evt.IsSpeech)
            {
                ResetSilenceTimer();
            }
        });
    }

    public void OnSystemStatus(SystemStatusEvent evt)
    {
        RunOnUi(() =>
        {
            CoreStatus = evt.CoreStatus;
        });
    }

    private void OnConnectionStateChanged(bool connected)
    {
        RunOnUi(() =>
        {
            CoreStatus = connected ? "ok" : "disconnected";
        });
    }

    public void ToggleCalibrationMode()
    {
        IsCalibrationMode = !IsCalibrationMode;
    }

    public void ToggleVisibility()
    {
        IsOverlayVisible = !IsOverlayVisible;
    }

    public async Task ClearSubtitlesAsync()
    {
        RunOnUi(() =>
        {
            CancelFade();
            _silenceTimer?.Stop();
            SubtitleOpacity = 0.0;
            JapaneseText = string.Empty;
            EnglishText = string.Empty;
        });

        if (_rpcClient != null)
        {
            try
            {
                await _rpcClient.SendCommandAsync("clear_subtitles", new { });
            }
            catch { }
        }
    }

    public async Task ResetContextHistoryAsync()
    {
        if (_rpcClient != null)
        {
            try
            {
                await _rpcClient.SendCommandAsync("reset_context_history", new { });
            }
            catch { }
        }
    }

    protected void SetField<T>(ref T field, T value, [CallerMemberName] string? propertyName = null)
    {
        if (!EqualityComparer<T>.Default.Equals(field, value))
        {
            field = value;
            PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(propertyName));
        }
    }
}
