using System.IO;
using System.Reflection;
using System.Text;
using System.Text.Json;

namespace HonyakuKun.UI.Services;

/// <summary>
/// Morphological Japanese phrase wrapping based on Google's BudouX algorithm.
/// Evaluates AdaBoost decision list features and inserts Zero-Width Space (\u200B)
/// at semantic phrase boundaries so WPF's text engine wraps text naturally per UAX #14.
/// </summary>
public class BudouxPhraseWrapper
{
    private readonly Dictionary<string, Dictionary<string, int>> _model;
    public const char ZeroWidthSpace = '\u200B';

    public BudouxPhraseWrapper(Dictionary<string, Dictionary<string, int>> model)
    {
        _model = model;
    }

    public static BudouxPhraseWrapper CreateDefault()
    {
        var assembly = Assembly.GetExecutingAssembly();
        using var stream = assembly.GetManifestResourceStream("HonyakuKun.UI.Resources.ja.json")
            ?? throw new InvalidOperationException("Embedded ja.json model resource not found in assembly.");
        using var reader = new StreamReader(stream, Encoding.UTF8);
        var json = reader.ReadToEnd();
        var model = JsonSerializer.Deserialize<Dictionary<string, Dictionary<string, int>>>(json)
            ?? new Dictionary<string, Dictionary<string, int>>();
        return new BudouxPhraseWrapper(model);
    }

    public List<int> GetBoundaries(string sentence)
    {
        var result = new List<int>();
        if (string.IsNullOrEmpty(sentence)) return result;

        int n = sentence.Length;
        for (int i = 1; i < n; i++)
        {
            int score = 0;

            // Unigram features (UW1..UW6)
            score += GetWeight("UW1", i - 3 >= 0 ? sentence.Substring(i - 3, 1) : null);
            score += GetWeight("UW2", i - 2 >= 0 ? sentence.Substring(i - 2, 1) : null);
            score += GetWeight("UW3", i - 1 >= 0 ? sentence.Substring(i - 1, 1) : null);
            score += GetWeight("UW4", i < n ? sentence.Substring(i, 1) : null);
            score += GetWeight("UW5", i + 1 < n ? sentence.Substring(i + 1, 1) : null);
            score += GetWeight("UW6", i + 2 < n ? sentence.Substring(i + 2, 1) : null);

            // Bigram features (BW1..BW3)
            score += GetWeight("BW1", i - 2 >= 0 ? sentence.Substring(i - 2, 2) : null);
            score += GetWeight("BW2", i - 1 >= 0 && i + 1 <= n ? sentence.Substring(i - 1, 2) : null);
            score += GetWeight("BW3", i + 2 <= n ? sentence.Substring(i, 2) : null);

            // Trigram features (TW1..TW4)
            score += GetWeight("TW1", i - 3 >= 0 ? sentence.Substring(i - 3, 3) : null);
            score += GetWeight("TW2", i - 2 >= 0 && i + 1 <= n ? sentence.Substring(i - 2, 3) : null);
            score += GetWeight("TW3", i - 1 >= 0 && i + 2 <= n ? sentence.Substring(i - 1, 3) : null);
            score += GetWeight("TW4", i + 3 <= n ? sentence.Substring(i, 3) : null);

            if (score > 0)
            {
                result.Add(i);
            }
        }
        return result;
    }

    public List<string> Parse(string sentence)
    {
        if (string.IsNullOrEmpty(sentence)) return new List<string>();
        var boundaries = GetBoundaries(sentence);
        var chunks = new List<string>();
        int start = 0;
        foreach (int b in boundaries)
        {
            chunks.Add(sentence[start..b]);
            start = b;
        }
        if (start < sentence.Length)
        {
            chunks.Add(sentence[start..]);
        }
        return chunks;
    }

    public string Wrap(string sentence)
    {
        if (string.IsNullOrEmpty(sentence) || sentence.Length <= 1)
        {
            return sentence;
        }

        var boundaries = GetBoundaries(sentence);
        if (boundaries.Count == 0)
        {
            return sentence;
        }

        var sb = new StringBuilder(sentence.Length + boundaries.Count);
        int start = 0;
        foreach (int b in boundaries)
        {
            sb.Append(sentence[start..b]);
            sb.Append(ZeroWidthSpace);
            start = b;
        }
        if (start < sentence.Length)
        {
            sb.Append(sentence[start..]);
        }
        return sb.ToString();
    }

    private int GetWeight(string feature, string? token)
    {
        if (token == null) return 0;
        if (_model.TryGetValue(feature, out var featureMap) &&
            featureMap.TryGetValue(token, out int weight))
        {
            return weight;
        }
        return 0;
    }
}
