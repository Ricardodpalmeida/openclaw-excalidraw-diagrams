"""Consumer-aligned regressions for independently reproduced review blockers."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_diagram as bd
import validate as val

FENCE = chr(96) * 3
# Pinned official getJSON's uncompressed first-match rule (not our extractor):
# obsidian-excalidraw-plugin 37a3a68c55070234340d0603a5bb350b30efaeac,
# src/shared/excalidrawMarkdownParsing.ts:21,73-102. No Node/runtime dependency.
PLUGIN_SCENE = re.compile(r"\n##? Drawing\n[^" + chr(96) + r"]*" + FENCE +
                          r"json\n(.*?)" + FENCE + r"\n", re.S)


def plugin_scene(text):
    body = PLUGIN_SCENE.search(text).group(1)
    return json.loads(body[:body.rfind("}") + 1])


class ReviewTests(unittest.TestCase):
    def test_commented_text_wrappers_match_consumer(self):
        content, _ = bd.build({"nodes": [{"id": "a"}]}, "obsidian")
        hidden = content.replace("# Excalidraw Data", "%%\n# Excalidraw Data", 1)
        hidden = hidden.replace("\n%%\n## Drawing", "\n## Drawing", 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.md"
            for heading in ("## Drawing", "# Drawing"):
                candidate = hidden.replace("## Drawing", heading)
                path.write_text(candidate, encoding="utf-8")
                data, errors, _ = val.extract_scene(path)
                self.assertEqual(errors, [])
                self.assertEqual(data, plugin_scene(candidate))
                self.assertTrue(val.validate(path)["ok"])

    def test_ambiguity_is_reported_without_writes(self):
        content, _ = bd.build({"nodes": [{"id": "a"}]}, "obsidian")
        fake_scene = {"type": "excalidraw", "elements": []}
        fake = "## Drawing\n" + FENCE + "json\n" + json.dumps(fake_scene) + "\n" + FENCE + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.md"
            for injected in (fake, "%%\n" + fake + "%%\n"):
                ambiguous = content.replace("## Text Elements\n", "## Text Elements\n" + injected)
                self.assertEqual(plugin_scene(ambiguous), fake_scene)
                path.write_text(ambiguous, encoding="utf-8")
                original = path.read_bytes()
                data, errors, _ = val.extract_scene(path)
                self.assertIsNone(data)
                self.assertTrue(any("ambiguous" in error for error in errors))
                self.assertFalse(val.validate(path)["ok"])
                proc = subprocess.run([sys.executable, str(Path(val.__file__)), str(path)],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stderr, "")
                self.assertFalse(json.loads(proc.stdout)["ok"])
                self.assertEqual(path.read_bytes(), original)

    def test_conflicting_compression_marker_fails_without_writes(self):
        content, _ = bd.build({"nodes": [{"id": "a"}]}, "obsidian")
        # Official isCompressedMD is global, not scoped to the Drawing section.
        content = content.replace("## Text Elements\n", "## Text Elements\n" + FENCE + "compressed-json\n")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.md"
            path.write_text(content, encoding="utf-8")
            original = path.read_bytes()
            self.assertFalse(val.validate(path)["ok"])
            self.assertEqual(path.read_bytes(), original)

    def test_escaped_labels_match_consumer_exactly(self):
        label = "<&> &#37;\n%%\n## Drawing\n" + FENCE + "json\n^abcdefgh\n日本語"
        content, _ = bd.build({"nodes": [{"id": "a", "label": label}]}, "obsidian")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.md"
            path.write_text(content, encoding="utf-8")
            data, errors, _ = val.extract_scene(path)
            self.assertEqual(errors, [])
            self.assertEqual(data, plugin_scene(content))
            self.assertEqual([el["originalText"] for el in data["elements"] if el["type"] == "text"], [label])

    def test_outgoing_header_dogleg_keeps_label_on_horizontal_lane(self):
        for shape in ("rectangle", "ellipse", "diamond"):
            raw = {"direction": "LR", "groups": [{"id": "g", "label": "Group header"}],
                   "nodes": [{"id": n, "group": "g", "shape": shape} for n in "abc"],
                   "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"},
                             {"from": "a", "to": "c", "label": "Skip"}]}
            content, info = bd.build(raw, "excalidraw")
            self.assertEqual(info["warnings"], [])
            elements = json.loads(content)["elements"]
            arrow = next(el for el in elements if el["id"] == bd.make_id("edge", "2", "a", "c"))
            label = next(el for el in elements if el["id"] == bd.make_id("edge-label", "2", "a", "c"))
            points = [(arrow["x"] + x, arrow["y"] + y) for x, y in arrow["points"]]
            self.assertGreater(len(points), 4)
            self.assertEqual(label["y"] + label["height"] / 2, min(y for x, y in points))

    def test_cycle_clears_title_and_every_header_segment(self):
        for header in ("Group header", "Group header\nsecond line"):
            for label_text in ("", "Return", "Return\nwith detail"):
                with self.subTest(header=header, label=label_text):
                    raw = {"title": "Grouped cycle", "direction": "LR", "groups": [{"id": "g", "label": header}],
                           "nodes": [{"id": n, "group": "g"} for n in "abc"],
                           "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"},
                                     {"from": "c", "to": "a", "label": label_text}]}
                    content, info = bd.build(raw, "excalidraw")
                    self.assertEqual(info["warnings"], [])
                    self.assertEqual(content, bd.build(raw, "excalidraw")[0])
                    elements = json.loads(content)["elements"]
                    title = next(el for el in elements if el["id"] == bd.make_id("title"))
                    headers = [el for el in elements if el["id"] == bd.make_id("group-label", "g")]
                    arrow = next(el for el in elements if el["id"] == bd.make_id("edge", "2", "c", "a"))
                    if label_text:
                        label = next(el for el in elements if el["id"] == bd.make_id("edge-label", "2", "c", "a"))
                        self.assertFalse(val._overlap(title, label))
                        self.assertLessEqual(title["y"] + title["height"] + 16, label["y"])
                    route = [(arrow["x"] + x, arrow["y"] + y) for x, y in arrow["points"]]
                    # Independent inclusive orthogonal segment/rectangle intersections;
                    # do not rely on the builder's deliberately shrunken-box helper.
                    for text in [title, *headers]:
                        left, top = text["x"], text["y"]
                        right, bottom = left + text["width"], top + text["height"]
                        for (ax, ay), (bx, by) in zip(route, route[1:]):
                            horizontal = ay == by and top <= ay <= bottom and max(ax, bx) >= left and min(ax, bx) <= right
                            vertical = ax == bx and left <= ax <= right and max(ay, by) >= top and min(ay, by) <= bottom
                            self.assertFalse(horizontal or vertical, (header, route, text["text"]))


if __name__ == "__main__":
    unittest.main()
