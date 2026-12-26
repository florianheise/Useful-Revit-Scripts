using TreeID.Export;

namespace TreeID.Tests;

public class ServerTests
{
    [Fact]
    public void Reads_what_TreeID_knows_about_each_tree()
    {
        var site = TreeIdServer.Read(true, """
            {"site":{"id":"s"},"deleted":[{"id":"c","at":"2026-01-01T00:00:00.000Z"}],"plants":[
              {"id":"a","species":{"scientificName":"Banksia integrifolia","commonName":"Coast Banksia","family":"Proteaceae","gbifId":"1","score":0.812},
               "verified":true,"origin":"native","notes":"Hollow at 3 m"},
              {"id":"b","species":null,"verified":false,"origin":"unknown","notes":""},
              {"id":"d","species":{"scientificName":"Ficus","commonName":"","family":"","score":null},"verified":false,"origin":"unknown"},
              {"id":"e","species":{"scientificName":"Ficus","score":0.5,"offline":true}}]}
            """);

        Assert.Equal(new Identification("a", "Coast Banksia", "Banksia integrifolia", "Proteaceae", "Native", "Pl@ntNet, 81%", true, "Hollow at 3 m"), site.Trees[0]);
        Assert.False(site.Trees[1].Named);
        Assert.Equal("", site.Trees[1].Origin);
        Assert.Equal(["Entered by hand", "Offline database, 50%"], site.Trees.Skip(2).Select(t => t.IdentifiedBy));
        Assert.Equal(["c"], site.Deleted);
    }

    [Theory]
    [InlineData("""{"error":{"code":"access_code","message":"Enter the access code."}}""", true, false)]
    [InlineData("""{"error":{"code":"not_shared","message":"Gone."}}""", false, true)]
    [InlineData("""{"error":{"code":"not_found","message":"Nothing here."}}""", false, false)]
    [InlineData("<html>", false, false)]
    [InlineData("[]", false, false)]
    public void Explains_a_refusal(string answer, bool needsCode, bool notShared)
    {
        var refusal = Assert.Throws<TreeIdException>(() => TreeIdServer.Read(false, answer));
        Assert.Equal((needsCode, notShared), (refusal.NeedsCode, refusal.NotShared));
        Assert.NotEqual("", refusal.Message);
    }

    [Theory]
    [InlineData(" trees.example.com/#/site/1 ", "https://trees.example.com")]
    [InlineData("https://trees.example.com/", "https://trees.example.com")]
    [InlineData("http://localhost:8787", "http://localhost:8787")]
    [InlineData("http://trees.example.com", null)]
    [InlineData("file:///c:/x", null)]
    [InlineData("", null)]
    public void Only_takes_safe_addresses(string typed, string? address) => Assert.Equal(address, TreeIdServer.CleanAddress(typed));

    [Fact]
    public void Makes_keys_the_server_accepts() => Assert.Matches("^[0-9a-f]{32}$", TreeIdServer.NewKey());
}
