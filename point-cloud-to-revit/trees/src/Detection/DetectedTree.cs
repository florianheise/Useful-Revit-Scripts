namespace TreeID.Detection;

public enum Confidence
{
    Low,
    Medium,
    High,
}

/// <summary>One tree found in a scan. All lengths are in metres, in the coordinates the points came in.</summary>
public sealed class DetectedTree
{
    /// <summary>Where the trunk meets the ground, or the middle of the crown when no trunk was seen.</summary>
    public double X { get; set; }
    public double Y { get; set; }
    public double GroundZ { get; set; }

    public double Height { get; set; }
    public double CrownWidth { get; set; }
    /// <summary>The middle of the crown, which is often not above the trunk.</summary>
    public double CrownX { get; set; }
    public double CrownY { get; set; }
    /// <summary>Height above ground where the crown starts.</summary>
    public double CrownBase { get; set; }

    public bool TrunkSeen { get; set; }
    /// <summary>Trunk diameter at <see cref="TrunkFitter.BreastHeight"/>, or null when it could not be measured.</summary>
    public double? TrunkDiameter { get; set; }

    public Confidence Confidence { get; set; }
}
