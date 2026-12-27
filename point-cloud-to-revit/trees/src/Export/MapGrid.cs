using System;

namespace TreeID.Export;

/// <summary>Map Grid of Australia. Turns eastings and northings into latitude and longitude, and back.</summary>
/// <remarks>GDA94 and GDA2020 grids differ by about 1.8 m, which is less than a phone can tell apart, so both are read as GDA2020.</remarks>
public static class MapGrid
{
    private const double A = 6378137, F = 1 / 298.257222101, K0 = 0.9996, FalseEasting = 500000, FalseNorthing = 10000000;

    private static readonly double N = F / (2 - F);
    private static readonly double Radius = A / (1 + N) * (1 + N * N / 4 + N * N * N * N / 64);
    private static readonly double E = Math.Sqrt(F * (2 - F));

    private static readonly double[] Alpha =
    {
        N / 2 - 2 * N * N / 3 + 5 * N * N * N / 16,
        13 * N * N / 48 - 3 * N * N * N / 5,
        61 * N * N * N / 240,
    };

    private static readonly double[] Beta =
    {
        N / 2 - 2 * N * N / 3 + 37 * N * N * N / 96,
        N * N / 48 + N * N * N / 15,
        17 * N * N * N / 480,
    };

    public static int ZoneFor(double longitude) => (int)Math.Floor((longitude + 180) / 6) + 1;

    /// <summary>Whether shared coordinates look like a map grid in Australia, rather than distances from a corner of the site.</summary>
    public static bool LooksLikeGrid(double easting, double northing) =>
        easting is > 100_000 and < 900_000 && northing is > 5_000_000 and < 9_000_000;

    public static (double Latitude, double Longitude) ToLatLong(double easting, double northing, int zone)
    {
        double xi = (northing - FalseNorthing) / (K0 * Radius), eta = (easting - FalseEasting) / (K0 * Radius);
        double xi0 = xi, eta0 = eta;
        for (var j = 1; j <= 3; j++)
        {
            xi0 -= Beta[j - 1] * Math.Sin(2 * j * xi) * Math.Cosh(2 * j * eta);
            eta0 -= Beta[j - 1] * Math.Cos(2 * j * xi) * Math.Sinh(2 * j * eta);
        }
        var target = Math.Sin(xi0) / Math.Sqrt(Math.Sinh(eta0) * Math.Sinh(eta0) + Math.Cos(xi0) * Math.Cos(xi0));
        var tan = target;
        for (var i = 0; i < 5; i++)
        {
            var conformal = Conformal(tan);
            tan += (target - conformal) / Math.Sqrt(1 + conformal * conformal)
                   * (1 + (1 - E * E) * tan * tan) / ((1 - E * E) * Math.Sqrt(1 + tan * tan));
        }
        var longitude = Math.Atan2(Math.Sinh(eta0), Math.Cos(xi0)) * 180 / Math.PI + CentralMeridian(zone);
        return (Math.Atan(tan) * 180 / Math.PI, longitude);
    }

    public static (double Easting, double Northing) FromLatLong(double latitude, double longitude, int zone)
    {
        var t = Conformal(Math.Tan(latitude * Math.PI / 180));
        var away = (longitude - CentralMeridian(zone)) * Math.PI / 180;
        var xi0 = Math.Atan2(t, Math.Cos(away));
        var s = Math.Sin(away) / Math.Sqrt(t * t + Math.Cos(away) * Math.Cos(away));
        var eta0 = Math.Log(s + Math.Sqrt(s * s + 1));
        double xi = xi0, eta = eta0;
        for (var j = 1; j <= 3; j++)
        {
            xi += Alpha[j - 1] * Math.Sin(2 * j * xi0) * Math.Cosh(2 * j * eta0);
            eta += Alpha[j - 1] * Math.Cos(2 * j * xi0) * Math.Sinh(2 * j * eta0);
        }
        return (FalseEasting + K0 * Radius * eta, FalseNorthing + K0 * Radius * xi);
    }

    private static double CentralMeridian(int zone) => zone * 6 - 183;

    /// <summary>The tangent of the latitude on a sphere that keeps the ellipsoid's angles.</summary>
    private static double Conformal(double tan)
    {
        var sin = tan / Math.Sqrt(1 + tan * tan);
        var sigma = Math.Sinh(E * 0.5 * Math.Log((1 + E * sin) / (1 - E * sin)));
        return tan * Math.Sqrt(1 + sigma * sigma) - sigma * Math.Sqrt(1 + tan * tan);
    }
}
