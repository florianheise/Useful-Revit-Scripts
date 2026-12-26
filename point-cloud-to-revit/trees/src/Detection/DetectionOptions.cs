namespace TreeID.Detection;

public sealed class DetectionOptions
{
    /// <summary>Anything shorter is treated as a shrub or a hedge and left out.</summary>
    public double MinHeight { get; set; } = 3;

    /// <summary>Crowns narrower than this are treated as posts, signs and lights.</summary>
    public double MinCrownWidth { get; set; } = 1.2;
}
