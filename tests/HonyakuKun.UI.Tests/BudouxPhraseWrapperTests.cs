using HonyakuKun.UI.Services;

namespace HonyakuKun.UI.Tests;

public class BudouxPhraseWrapperTests
{
    [Fact]
    public void CreateDefault_LoadsEmbeddedModelSuccessfully()
    {
        var wrapper = BudouxPhraseWrapper.CreateDefault();
        Assert.NotNull(wrapper);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("a")]
    [InlineData("日")]
    public void Wrap_NullOrShortString_ReturnsOriginal(string? input)
    {
        var wrapper = BudouxPhraseWrapper.CreateDefault();
        var result = wrapper.Wrap(input!);
        Assert.Equal(input, result);
    }

    [Fact]
    public void Wrap_StandardJapaneseSentence_InsertsZwspAtSemanticPhrases()
    {
        var wrapper = BudouxPhraseWrapper.CreateDefault();
        string sentence = "今日はいい天気ですね";
        string wrapped = wrapper.Wrap(sentence);

        Assert.Contains(BudouxPhraseWrapper.ZeroWidthSpace, wrapped);

        // Stripping ZWSP should yield exactly the original string
        string reconstructed = wrapped.Replace(BudouxPhraseWrapper.ZeroWidthSpace.ToString(), "");
        Assert.Equal(sentence, reconstructed);
    }

    [Fact]
    public void Wrap_ColloquialAnimeDialogue_PreservesAllOriginalCharacters()
    {
        var wrapper = BudouxPhraseWrapper.CreateDefault();
        string dialogue = "おい、何やってんだよ、お前！";
        string wrapped = wrapper.Wrap(dialogue);

        string reconstructed = wrapped.Replace(BudouxPhraseWrapper.ZeroWidthSpace.ToString(), "");
        Assert.Equal(dialogue, reconstructed);
    }

    [Fact]
    public void Parse_ReturnsExpectedChunkList()
    {
        var wrapper = BudouxPhraseWrapper.CreateDefault();
        string sentence = "今日はいい天気ですね";
        var chunks = wrapper.Parse(sentence);

        Assert.NotEmpty(chunks);
        Assert.True(chunks.Count >= 2);
        Assert.Equal(sentence, string.Join("", chunks));
    }
}
