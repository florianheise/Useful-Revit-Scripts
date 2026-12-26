import re

from conftest import EXTENSION
from pc2rvt_addin import help_page


def add_button(extension, name, bundle):
    folder = extension / "Point Cloud.tab" / name
    folder.mkdir(parents=True)
    (folder / "bundle.yaml").write_text(bundle, encoding="utf-8")


def small_extension(root):
    """An extension with two buttons, of which only Measure has a topic."""
    (root / "help/topics").mkdir(parents=True)
    (root / "help/images").mkdir()
    (root / "help/page.html").write_text("{{menu}}<main>{{topics}}</main>")
    (root / "help/topics/10-measure.html").write_text(
        "<!--\ntitle: Measure\ngroup: Tools\nbuttons: A.panel/Measure.pushbutton\n-->\n"
        '<p><a href="#later">Later tool</a> and <a href="#problems">Problems</a></p>'
    )
    (root / "help/topics/20-later.html").write_text(
        "<!--\ntitle: Later\ngroup: Tools\nbuttons: A.panel/Later.pushbutton\n-->\n<p>Not here yet</p>"
    )
    (root / "help/topics/90-problems.html").write_text("<!--\ntitle: Problems\ngroup: Problems\n-->\n<p>Help</p>")
    add_button(root, "A.panel/Measure.pushbutton", "title: Measure\ntooltip: Measures.\n")
    add_button(root, "B.panel/New.pushbutton", 'title: "New\\ntool"\ntooltip: Makes doors & windows.\n')
    return root


def test_only_installed_buttons_are_explained_and_none_is_left_out(tmp_path):
    root = small_extension(tmp_path)
    assert [t["title"] for t in help_page.topics(str(root))] == ["Measure", "New tool", "Problems"]
    page = help_page.build(str(root))
    assert "Makes doors &amp; windows." in page and "Not here yet" not in page
    assert '<p>Later tool and <a href="#problems">Problems</a></p>' in page


def test_the_guide_is_one_file_with_working_links():
    page = help_page.build(str(EXTENSION))
    ids = re.findall(r'\bid="([^"]+)"', page)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'href="#([^"]+)"', page)) <= set(ids)
    assert all(src.startswith("data:") for src in re.findall(r'src="([^"]+)"', page))
    assert "{{" not in page


def test_every_topic_can_be_reached_and_uses_known_pictures():
    folder = EXTENSION / "help"
    topics = [help_page.read_topic(str(path)) for path in sorted((folder / "topics").glob("*.html"))]
    known = {t["id"] for t in topics} | set(re.findall(r'id="([^"]+)"', "".join(t["body"] for t in topics)))
    known.add("doors-and-windows")  # comes with its button, in another pull request
    for topic in topics:
        assert topic["group"] in ("Start here", "Tutorials", "Tools", "Problems"), topic["title"]
        assert set(re.findall(r'href="#([^"]+)"', topic["body"])) <= known, topic["title"]
        for name in re.findall(r'src="images/([^"]+)"', topic["body"]):
            assert (folder / "images" / name).is_file(), name
