"""Guards on the plugin's static assets.

These exist because of a real defect: the bar icon's glyph was a Private Use
Area character, and it was silently lost in transcription, leaving
`text: ""`. The widget still occupied its slot in the bar and still polled
correctly — it simply painted nothing, so the plugin looked broken while
every other check passed. Nothing in a QML lint or a Python unit test could
see it.

The bar icon is an SVG now, so the failure modes moved but did not go away:
the file can be missing, the artwork can be black, or the QML can name a file
that was never shipped. Each of those paints nothing, or paints an invisible
icon, without erroring anywhere.
"""

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUA_RANGES = ((0xE000, 0xF8FF), (0xF0000, 0xFFFFD))


def private_use_chars(text):
    return [c for c in text
            if any(lo <= ord(c) <= hi for lo, hi in PUA_RANGES)]


def declared_icon_sources(qml):
    """Every .svg asset the QML resolves at runtime."""
    return re.findall(r'Qt\.resolvedUrl\(\s*"([^"]+\.svg)"\s*\)', qml)


class BarVisibleContentTest(unittest.TestCase):
    """The bar widget must paint something a person can see."""

    def setUp(self):
        self.source = (ROOT / "BarWidget.qml").read_text(encoding="utf-8")

    def test_bar_widget_declares_an_icon_asset(self):
        self.assertTrue(
            declared_icon_sources(self.source),
            "BarWidget.qml names no .svg icon, so the bar slot paints nothing")

    def test_every_declared_icon_file_is_shipped(self):
        for name in declared_icon_sources(self.source):
            path = ROOT / name
            self.assertTrue(
                path.is_file(),
                "BarWidget.qml resolves %s, which does not exist" % name)
            self.assertGreater(path.stat().st_size, 0, "%s is empty" % name)

    def test_every_declared_icon_parses_as_svg(self):
        for name in declared_icon_sources(self.source):
            root = ET.parse(ROOT / name).getroot()
            self.assertTrue(root.tag.endswith("svg"),
                            "%s is not an <svg> document" % name)
            self.assertIsNotNone(
                root.get("viewBox"),
                "%s has no viewBox, so it cannot scale to the icon slot"
                % name)

    def test_no_declared_icon_is_painted_black(self):
        # MultiEffect colorization preserves source luminance and swaps hue,
        # so a black icon stays black whatever colour it is tinted with. The
        # bar background is dark: a black icon is an invisible icon.
        black = {"#000", "#000000", "black", "rgb(0,0,0)"}
        for name in declared_icon_sources(self.source):
            text = (ROOT / name).read_text(encoding="utf-8")
            fills = [f.strip().lower()
                     for f in re.findall(r'fill\s*[:=]\s*"?([^";]+)', text)]
            self.assertTrue(fills, "%s declares no fill at all" % name)
            for fill in fills:
                self.assertNotIn(
                    fill, black,
                    "%s is filled %s; colorization keeps source luminance, so "
                    "it would stay invisible on the dark bar" % (name, fill))

    def test_no_text_property_is_set_to_an_empty_string(self):
        for line in self.source.splitlines():
            stripped = line.strip()
            if stripped.startswith("text:"):
                value = stripped.split("text:", 1)[1].split("//")[0].strip()
                self.assertNotEqual(
                    '""', value,
                    "bar content is an empty string, so it paints nothing: %s"
                    % stripped)

    def test_any_glyph_used_is_a_real_codepoint(self):
        # If someone reintroduces a glyph, guard the failure that started this:
        # a Private Use Area character silently lost in transcription.
        for line in self.source.splitlines():
            if "nf-" in line and "text:" in line:
                self.assertTrue(
                    private_use_chars(line),
                    "line claims a nerd-font glyph but carries no PUA "
                    "character: %s" % line.strip())


class ManifestEntryPointTest(unittest.TestCase):
    def test_every_entry_point_file_exists(self):
        import json
        manifest = json.loads((ROOT / "manifest.json").read_text())
        for key, filename in manifest["entryPoints"].items():
            self.assertTrue((ROOT / filename).is_file(),
                            "entryPoints.%s names %s, which does not exist"
                            % (key, filename))


if __name__ == "__main__":
    unittest.main()
