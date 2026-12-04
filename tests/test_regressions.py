"""Synthetic boundary and geometry regressions; no renderer or network required."""

import html
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_diagram as bd
import validate as val

FENCE = chr(96) * 3


def minimal(**extra):
    return {"nodes": [{"id": "a"}], **extra}


class BoundaryTests(unittest.TestCase):
    def test_tags_are_losslessly_quoted_and_deduplicated(self):
        tags = ["excalidraw", "a,b", "]", "x: y", "true", "line\nbreak", "a,b", "é", "quote\"\\", "😀", "\x85\u2028\u2029"]
        content, _ = bd.build(minimal(), "obsidian", tags)
        line = next(line for line in content.splitlines() if line.startswith("tags: "))
        # JSON string arrays are valid YAML flow sequences; no YAML dependency.
        self.assertEqual(json.loads(line[6:]), list(dict.fromkeys(tags)))
        self.assertIn("😀", line)  # YAML must not receive isolated surrogate escapes.
        self.assertNotIn("\x85", line)
        self.assertNotIn("\u2028", line)
        self.assertNotIn("\u2029", line)

    def test_wrapper_labels_are_reversible_without_changing_scene(self):
        label = "<&> &#37;\n%%\n## Drawing\n" + FENCE + "json\n^abcdefgh\n日本語"
        raw = {"title": label, "groups": [{"id": "g", "label": label}],
               "nodes": [{"id": "a", "label": label, "group": "g"}, {"id": "b"}],
               "edges": [{"from": "a", "to": "b", "label": label}]}
        content, _ = bd.build(raw, "obsidian")
        wrapper = content.split("## Text Elements\n", 1)[1].split("\n%%\n", 1)[0]
        self.assertNotIn("## Drawing", wrapper)
        self.assertNotIn(FENCE, wrapper)
        self.assertNotIn("%%", wrapper)
        self.assertNotIn("^abcdefgh", wrapper)
        self.assertIn(label, html.unescape(wrapper))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.md"
            path.write_text(content, encoding="utf-8")
            data, errors, _ = val.extract_scene(path)
            self.assertEqual(errors, [])
            labels = [el for el in data["elements"] if el["type"] == "text" and el["text"] == label]
            self.assertEqual(len(labels), 4)
            self.assertTrue(all(el["originalText"] == label for el in labels))
            self.assertTrue(val.validate(path)["ok"])

    def test_historical_wrapper_label_reports_ambiguity(self):
        content, _ = bd.build(minimal(), "obsidian")
        fake = "## Drawing\n" + FENCE + "json\n{}\n" + FENCE + "\n"
        enclosed_fake = "%%\n" + fake + "%%\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.md"
            for injected in (fake, enclosed_fake):
                path.write_text(content.replace("## Text Elements\n", "## Text Elements\n" + injected), encoding="utf-8")
                data, errors, _ = val.extract_scene(path)
                self.assertIsNone(data)
                self.assertTrue(any("ambiguous" in error for error in errors))

    def test_wrapper_variants_and_compressed_scene(self):
        content, _ = bd.build(minimal(), "obsidian")
        variants = [content, content.replace("## Drawing", "# Drawing"),
                    content.replace("%%\n## Drawing", "%%\n\n## Drawing\n"),
                    content.replace("\n", "\r\n")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene.md"
            for variant in variants:
                path.write_bytes(variant.encode("utf-8"))
                self.assertTrue(val.validate(path)["ok"])
            compressed = content.replace(FENCE + "json", FENCE + "compressed-json")
            path.write_text(compressed, encoding="utf-8")
            result = val.validate(path)
            self.assertTrue(result["ok"])
            self.assertEqual(result["stats"], {})
            self.assertIn("only the frontmatter", result["warnings"][0])
            path.write_text(content.replace("\n%%\n", "\n"), encoding="utf-8")
            self.assertFalse(val.validate(path)["ok"])

    def test_cli_examples_from_stdin_and_no_write_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            for example in sorted((ROOT / "examples").glob("*.json")):
                for extension in ("excalidraw", "excalidraw.md"):
                    out = Path(tmp) / (example.stem + "." + extension)
                    command = [sys.executable, str(ROOT / "scripts/build_diagram.py"),
                               "--spec", "-", "--out", str(out), "--tag", "a,b", "--tag", "a,b"]
                    proc = subprocess.run(command + ["--stdout"], input=example.read_text(encoding="utf-8"),
                                          capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertFalse(out.exists())
                    preview = proc.stdout
                    proc = subprocess.run(command, input=example.read_text(encoding="utf-8"),
                                          capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(json.loads(proc.stdout)["warnings"], [])
                    self.assertEqual(out.read_text(encoding="utf-8"), preview)
                    proc = subprocess.run([sys.executable, str(ROOT / "scripts/validate.py"), str(out)],
                                          capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertTrue(json.loads(proc.stdout)["ok"])
                    if extension.endswith("md"):
                        tags = next(line[6:] for line in preview.splitlines() if line.startswith("tags: "))
                        self.assertEqual(json.loads(tags), ["excalidraw", "a,b"])

    def test_malformed_specs_have_structured_cli_errors(self):
        cases = []
        for field in ("groups", "nodes", "edges"):
            cases.extend(minimal(**{field: value}) for value in (1, True, "bad", {}, None))
        cases.extend([minimal(groups=[{"id": "g", "color": value}]) for value in ("unknown", [], None, True)])
        cases.extend([minimal(nodes=[{"id": "a", "rank": value}]) for value in (True, False, -1, 1.5, "1")])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "no.excalidraw"
            for raw in cases:
                with self.subTest(raw=raw):
                    proc = subprocess.run([sys.executable, str(ROOT / "scripts/build_diagram.py"),
                                           "--spec", "-", "--out", str(out)],
                                          input=json.dumps(raw), capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 1)
                    self.assertEqual(proc.stderr, "")
                    self.assertFalse(json.loads(proc.stdout)["ok"])
                    self.assertFalse(out.exists())


class GeometryTests(unittest.TestCase):
    def test_grouped_lr_detour_clears_header(self):
        examples = [json.loads((ROOT / "examples/rag-architecture.json").read_text(encoding="utf-8")),
                    {"title": "Grouped cycle", "direction": "LR", "groups": [{"id": "g"}],
                     "nodes": [{"id": n, "group": "g"} for n in "abc"],
                     "edges": [{"from": a, "to": b} for a, b in (("a", "b"), ("b", "c"), ("c", "a"))]}]
        for raw in examples:
            for title in (raw["title"], ""):
                with self.subTest(title=title, nodes=len(raw["nodes"])):
                    raw["title"] = title
                    content, _ = bd.build(raw, "excalidraw")
                    self.assertEqual(content, bd.build(raw, "excalidraw")[0])
                    elements = json.loads(content)["elements"]
                    frames = [el for el in elements if el["type"] == "rectangle" and el["opacity"] == 35]
                    detours = [el for el in elements if el["type"] == "arrow" and len(el["points"]) == 4]
                    self.assertTrue(frames)
                    self.assertTrue(detours)
                    for arrow in detours:
                        lane_y = arrow["y"] + arrow["points"][1][1]
                        self.assertLessEqual(lane_y, min(el["y"] for el in frames) - 40)

    def test_empty_groups_do_not_move_title_or_nodes(self):
        for direction in ("LR", "TB"):
            raw = minimal(title="Title", direction=direction, nodes=[{"id": "a"}, {"id": "b"}],
                          edges=[{"from": "a", "to": "b"}])
            plain, _ = bd.build(raw, "excalidraw")
            grouped, info = bd.build({**raw, "groups": [{"id": "empty"}]}, "excalidraw")
            self.assertEqual(json.loads(plain)["elements"], json.loads(grouped)["elements"])
            self.assertEqual(info["warnings"], ["group empty has no nodes; skipped"])


if __name__ == "__main__":
    unittest.main()
