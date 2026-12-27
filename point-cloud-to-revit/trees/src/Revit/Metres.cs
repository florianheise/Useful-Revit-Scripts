namespace TreeID.Revit;

/// <summary>Revit works in feet inside, whatever units the project shows.</summary>
internal static class Metres
{
    public const double PerFoot = 0.3048;

    public static double ToMetres(this double feet) => feet * PerFoot;

    public static double ToFeet(this double metres) => metres / PerFoot;
}
