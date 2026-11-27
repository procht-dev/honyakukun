using HonyakuKun.UI.Models;
using HonyakuKun.UI.Services;
using HonyakuKun.UI.ViewModels;

namespace HonyakuKun.UI.Tests;

public class MainViewModelTests
{
    [Fact]
    public void OnTranscriptionInterim_UpdatesJapaneseText_WithBudouxWrapping_AndClearsEnglish()
    {
        var budoux = BudouxPhraseWrapper.CreateDefault();
        var vm = new MainViewModel(budoux: budoux);

        var interim = new TranscriptionInterimEvent("s1", 100, 200, "おい、何やってんだよ...", null, false);
        vm.OnTranscriptionInterim(interim);

        Assert.NotEmpty(vm.JapaneseText);
        Assert.Equal(string.Empty, vm.EnglishText);
        Assert.Equal(1.0, vm.SubtitleOpacity);
        // Stripping ZWSP matches original
        Assert.Equal("おい、何やってんだよ...", vm.JapaneseText.Replace(BudouxPhraseWrapper.ZeroWidthSpace.ToString(), ""));
    }

    [Fact]
    public void OnTranscriptionFinal_UpdatesBothJapaneseAndEnglish_WithBudouxWrapping()
    {
        var budoux = BudouxPhraseWrapper.CreateDefault();
        var vm = new MainViewModel(budoux: budoux);

        var final = new TranscriptionFinalEvent("s1", 100, 200, 2000, "おい、何やってんだよ、お前！", "Hey, what are you doing?!", 0.95, true, null);
        vm.OnTranscriptionFinal(final);

        Assert.NotEmpty(vm.JapaneseText);
        Assert.Equal("Hey, what are you doing?!", vm.EnglishText);
        Assert.Equal(1.0, vm.SubtitleOpacity);
        Assert.Equal("おい、何やってんだよ、お前！", vm.JapaneseText.Replace(BudouxPhraseWrapper.ZeroWidthSpace.ToString(), ""));
    }

    [Fact]
    public void OnVadState_UpdatesSpeechAndRms()
    {
        var vm = new MainViewModel();
        var vad = new VadStateEvent(true, 0.92, -18.4);
        vm.OnVadState(vad);

        Assert.True(vm.IsSpeechActive);
        Assert.Equal(-18.4, vm.AudioRmsDb);
    }

    [Fact]
    public void OnSystemStatus_UpdatesCoreStatus()
    {
        var vm = new MainViewModel();
        var status = new SystemStatusEvent("degraded", 3100, 280, 85, 2, 400);
        vm.OnSystemStatus(status);

        Assert.Equal("degraded", vm.CoreStatus);
    }

    [Fact]
    public void ToggleCalibrationMode_InvertsState()
    {
        var vm = new MainViewModel();
        Assert.False(vm.IsCalibrationMode);

        vm.ToggleCalibrationMode();
        Assert.True(vm.IsCalibrationMode);

        vm.ToggleCalibrationMode();
        Assert.False(vm.IsCalibrationMode);
    }

    [Fact]
    public void ToggleVisibility_InvertsOverlayVisibility()
    {
        var vm = new MainViewModel();
        Assert.True(vm.IsOverlayVisible);

        vm.ToggleVisibility();
        Assert.False(vm.IsOverlayVisible);

        vm.ToggleVisibility();
        Assert.True(vm.IsOverlayVisible);
    }

    [Fact]
    public async Task ClearSubtitlesAsync_ClearsDisplayedText()
    {
        var vm = new MainViewModel();
        vm.JapaneseText = "テスト日本語";
        vm.EnglishText = "Test English";

        await vm.ClearSubtitlesAsync();

        Assert.Equal(string.Empty, vm.JapaneseText);
        Assert.Equal(string.Empty, vm.EnglishText);
    }
}
