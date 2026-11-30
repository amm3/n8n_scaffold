"""Offline tests of the toolkit. No network, no n8n, stdlib only.

    python3 -m unittest discover -s tests -v

The round-trip tests run over every directory in workflows/, so a workflow you
add is covered the day it lands.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_leaks  # noqa: E402
import disassemble  # noqa: E402
import push_workflow  # noqa: E402
from n8n_repo.assemble import reassemble_workflow  # noqa: E402
from n8n_repo.connections import flatten_connections, rebuild_connections  # noqa: E402
from n8n_repo.lint import check_expressions  # noqa: E402
from n8n_repo.nodefiles import is_node_def_file, list_node_def_files  # noqa: E402
from n8n_repo.sidecars import extract_sidecars, inline_sidecars, write_sidecars  # noqa: E402
from n8n_repo.slugify import node_stem, slugify  # noqa: E402

WORKFLOW_DIRS = sorted(p for p in (REPO_ROOT / "workflows").iterdir() if (p / "workflow.json").is_file())


def explode(workflow: dict, into: Path) -> Path:
    """Run disassemble.py's own code on `workflow`, writing under `into`."""
    original = disassemble.WORKFLOWS_DIR
    disassemble.WORKFLOWS_DIR = into
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            disassemble.process_workflow(workflow, dry_run=False, assume_yes=True)
    finally:
        disassemble.WORKFLOWS_DIR = original
    return into / slugify(workflow["name"])


class RoundTrip(unittest.TestCase):
    def test_there_is_something_to_test(self):
        self.assertTrue(WORKFLOW_DIRS, "no workflows/<slug>/workflow.json found")

    def test_reassemble_then_disassemble_changes_nothing(self):
        for wf_dir in WORKFLOW_DIRS:
            with self.subTest(workflow=wf_dir.name), tempfile.TemporaryDirectory() as tmp:
                first = reassemble_workflow(wf_dir)
                second = reassemble_workflow(explode(first, Path(tmp)))
                self.assertEqual(first, second)

    def test_node_files_are_named_as_disassemble_would_name_them(self):
        for wf_dir in WORKFLOW_DIRS:
            for def_path in list_node_def_files(wf_dir / "nodes"):
                with self.subTest(file=str(def_path.relative_to(REPO_ROOT))):
                    node = json.loads(def_path.read_text(encoding="utf-8"))
                    self.assertEqual(def_path.stem, node_stem(node["name"], node["id"]))

    def test_no_orphan_sidecars_and_no_dangling_refs(self):
        def refs(obj):
            if isinstance(obj, dict):
                if set(obj) == {"$ref"} and isinstance(obj["$ref"], str):
                    yield obj["$ref"]
                else:
                    for value in obj.values():
                        yield from refs(value)
            elif isinstance(obj, list):
                for value in obj:
                    yield from refs(value)

        for wf_dir in WORKFLOW_DIRS:
            nodes_dir = wf_dir / "nodes"
            with self.subTest(workflow=wf_dir.name):
                referenced = set()
                for def_path in list_node_def_files(nodes_dir):
                    referenced.update(refs(json.loads(def_path.read_text(encoding="utf-8"))))
                sidecars = {p.name for p in nodes_dir.iterdir() if p.is_file() and not is_node_def_file(p.name)}
                self.assertEqual(referenced - sidecars, set(), "a $ref names a file that is not there")
                self.assertEqual(sidecars - referenced, set(), "a sidecar file that no node references")

    def test_node_ids_and_names_are_unique(self):
        for wf_dir in WORKFLOW_DIRS:
            with self.subTest(workflow=wf_dir.name):
                nodes = reassemble_workflow(wf_dir)["nodes"]
                self.assertEqual(len({n["id"] for n in nodes}), len(nodes))
                self.assertEqual(len({n["name"] for n in nodes}), len(nodes))

    def test_every_workflow_passes_the_expression_lint(self):
        for wf_dir in WORKFLOW_DIRS:
            with self.subTest(workflow=wf_dir.name):
                self.assertEqual(check_expressions(reassemble_workflow(wf_dir)), [])


class Connections(unittest.TestCase):
    IDS = {"If": "id-if", "Yes": "id-yes", "No": "id-no", "Model": "id-model", "Chain": "id-chain"}
    NAMES = {v: k for k, v in IDS.items()}

    def test_flatten_and_rebuild_are_inverses(self):
        native = {
            "If": {"main": [[{"node": "Yes", "type": "main", "index": 0}], [{"node": "No", "type": "main", "index": 0}]]},
            "Model": {"ai_languageModel": [[{"node": "Chain", "type": "ai_languageModel", "index": 0}]]},
        }
        edges = flatten_connections(native, self.IDS)
        self.assertEqual(len(edges), 3)
        self.assertEqual(rebuild_connections(edges, self.NAMES, self.IDS), native)

    def test_a_gap_before_a_wired_output_is_kept(self):
        # Only the false branch is wired: output 0 must come back as an empty slot,
        # or the edge would silently move to the true branch.
        native = {"If": {"main": [[], [{"node": "No", "type": "main", "index": 0}]]}}
        edges = flatten_connections(native, self.IDS)
        self.assertEqual(edges[0]["outputIndex"], 1)
        self.assertEqual(rebuild_connections(edges, self.NAMES, self.IDS), native)

    def test_an_edge_written_by_hand_with_names_only_resolves(self):
        edges = [{"from": {"name": "If"}, "output": "main", "outputIndex": 0, "to": {"name": "Yes"}}]
        rebuilt = rebuild_connections(edges, self.NAMES, self.IDS)
        self.assertEqual(rebuilt, {"If": {"main": [[{"node": "Yes", "type": "main", "index": 0}]]}})

    def test_a_stale_name_is_corrected_by_the_id(self):
        edges = [{"from": {"id": "id-if", "name": "Old Name"}, "output": "main", "outputIndex": 0,
                  "to": {"id": "id-yes", "name": "Yes"}, "inputIndex": 0}]
        self.assertIn("If", rebuild_connections(edges, self.NAMES, self.IDS))

    def test_an_unknown_node_is_an_error(self):
        with self.assertRaises(ValueError):
            rebuild_connections([{"from": {"name": "Nope"}, "output": "main", "outputIndex": 0, "to": {"name": "Yes"}}],
                                self.NAMES, self.IDS)
        with self.assertRaises(ValueError):
            flatten_connections({"Nope": {"main": [[]]}}, self.IDS)


class Sidecars(unittest.TestCase):
    def test_multiline_strings_move_out_and_come_back_exactly(self):
        node = {
            "name": "Code", "id": "12345678-aaaa", "notes": "line one\nline two",
            "parameters": {"jsCode": "return [];\n", "mode": "runOnceForAllItems",
                           "nested": {"list": ["one line", "two\nlines, no trailing newline"]}},
        }
        stripped, files = extract_sidecars(node, "code__12345678")
        self.assertEqual(sorted(files), [
            "code__12345678.notes.md",
            "code__12345678.parameters.jsCode.js",
            "code__12345678.parameters.nested.list.1.txt",
        ])
        self.assertEqual(stripped["parameters"]["jsCode"], {"$ref": "code__12345678.parameters.jsCode.js"})
        self.assertEqual(stripped["parameters"]["mode"], "runOnceForAllItems")
        self.assertEqual(stripped["parameters"]["nested"]["list"][0], "one line")
        with tempfile.TemporaryDirectory() as tmp:
            write_sidecars(Path(tmp), files)
            self.assertEqual(inline_sidecars(stripped, Path(tmp)), node)

    def test_the_input_node_is_not_modified(self):
        node = {"name": "N", "id": "x", "parameters": {"text": "a\nb"}}
        extract_sidecars(node, "n__x")
        self.assertEqual(node["parameters"]["text"], "a\nb")

    def test_node_files_and_sidecars_are_told_apart_by_their_dots(self):
        self.assertTrue(is_node_def_file("code__12345678.json"))
        self.assertFalse(is_node_def_file("code__12345678.parameters.jsonBody.json"))
        self.assertFalse(is_node_def_file("code__12345678.notes.md"))


class Slugs(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(slugify("Valid?"), "valid")
        self.assertEqual(slugify("  Get  Rows -- v2 "), "get-rows-v2")
        self.assertEqual(slugify("search_knowledge"), "search_knowledge")
        self.assertEqual(slugify("Don’t Stop"), "dont-stop")
        self.assertEqual(slugify("???"), "unnamed")

    def test_node_stem(self):
        self.assertEqual(node_stem("Build Prompt", "a1b0150f-0000-4000-8000-000000000000"), "build-prompt__a1b0150f")


class ExpressionLint(unittest.TestCase):
    @staticmethod
    def problems(value: str) -> list[str]:
        return check_expressions({"nodes": [{"name": "N", "parameters": {"field": value}}]})

    def test_ordinary_expressions_pass(self):
        self.assertEqual(self.problems("={{ $json.a }} and {{ $json.b }}"), [])
        self.assertEqual(self.problems("={{ JSON.stringify({ ok: true }) }}"), [])

    def test_a_literal_is_not_an_expression(self):
        self.assertEqual(self.problems('{"a": {"b": 1}}'), [])

    def test_a_nested_object_that_ends_in_two_braces_is_caught(self):
        found = self.problems('={{ $fromAI("q", "e.g. {"filter": {"status": "open"}}") }}')
        self.assertEqual(len(found), 1)
        self.assertIn("parameters.field", found[0])


class PushHelpers(unittest.TestCase):
    def test_the_request_body_is_built_from_a_whitelist(self):
        source = {"name": "W", "nodes": [], "connections": {}, "settings": {}, "id": "x",
                  "active": True, "versionId": "v", "meta": {}, "tags": []}
        self.assertEqual(sorted(push_workflow.build_body(source)), ["connections", "name", "nodes", "settings"])

    def test_the_diff_names_the_parameter_that_moved(self):
        live = [{"id": "1", "name": "A", "parameters": {"x": 1, "y": {"z": [1, 2]}}},
                {"id": "2", "name": "Gone", "parameters": {}}]
        src = [{"id": "1", "name": "A2", "parameters": {"x": 1, "y": {"z": [1, 3]}}},
               {"id": "3", "name": "New", "parameters": {}}]
        diff = push_workflow.diff_nodes(live, src)
        self.assertEqual([n["name"] for n in diff["added"]], ["New"])
        self.assertEqual([n["name"] for n in diff["removed"]], ["Gone"])
        self.assertEqual(diff["renamed"], [("A", "A2")])
        self.assertEqual(diff["changed"], [("A2", ["name", "parameters.y.z[1]"])])

    def test_identical_workflows_have_an_empty_diff(self):
        for wf_dir in WORKFLOW_DIRS:
            with self.subTest(workflow=wf_dir.name):
                wf = reassemble_workflow(wf_dir)
                self.assertTrue(push_workflow.is_empty(push_workflow.diff_workflow(wf, wf)))


class LeakCheck(unittest.TestCase):
    @staticmethod
    def kinds(text: str, denylist=()) -> list[str]:
        return [kind for _line, kind, _detail in check_leaks.scan_lines(text, list(denylist))]

    def test_private_addresses_are_found_and_public_ones_are_not(self):
        private = ["10." + "1.2.3", "172." + "20.0.5", "192." + "168.1.1"]
        for address in private:
            self.assertEqual(self.kinds(f"host {address} port 80"), ["private-ip"], address)
        for address in ["8.8.8.8", "172.32.0.1", "1.10.2.3", "version 110.1.2.3"]:
            self.assertEqual(self.kinds(f"host {address}"), [], address)

    def test_documentation_addresses_are_not_emails_worth_flagging(self):
        self.assertEqual(self.kinds("mail someone" + "@corp.io now"), ["email"])
        self.assertEqual(self.kinds("a@example.com b@sub.example.org c@mail.invalid noreply@anthropic.com"), [])

    def test_the_ignore_marker_skips_a_line(self):
        line = "see 192." + "168.0.1"
        self.assertEqual(self.kinds(line), ["private-ip"])
        self.assertEqual(self.kinds(line + "  # " + check_leaks.IGNORE_MARKER), [])

    def test_instance_id_and_denylist(self):
        self.assertEqual(self.kinds('"instanceId": "' + "ab" * 32 + '"'), ["instance-id"])
        import re
        rules = [("acme", re.compile("acme", re.I)), (r"re:\bhq\b", re.compile(r"\bhq\b", re.I))]
        self.assertEqual(self.kinds("ACME Corp", rules), ["denylist"])
        self.assertEqual(self.kinds("the hq box", rules), ["denylist"])
        self.assertEqual(self.kinds("a headquarters", rules), [])

    def test_structural_checks_on_workflow_files(self):
        node = {"name": "N", "id": "1", "credentials": {"smtp": {"id": "abc", "name": "Mailer"}},
                "parameters": {"table": {"__rl": True, "mode": "list", "value": "AbCdEfGh12345678",
                                         "cachedResultUrl": "/projects/p/datatables/t"},
                               "other": {"__rl": True, "mode": "name", "value": "My Table"}}}
        found = [kind for _l, kind, _d in check_leaks.scan_workflow_json(Path("nodes/n__1.json"), node)]
        self.assertEqual(sorted(found), ["credential", "n8n-id", "n8n-id"])
        meta = {"name": "W", "id": "AbCdEfGh12345678", "settings": {"errorWorkflow": "ZyXwVuTs87654321"}}
        found = [kind for _l, kind, _d in check_leaks.scan_workflow_json(Path("workflow.json"), meta)]
        self.assertEqual(found, ["n8n-id", "n8n-id"])


if __name__ == "__main__":
    unittest.main()
