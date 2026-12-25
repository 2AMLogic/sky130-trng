#!/usr/bin/env python3
"""Target registry of the digital physical chain (issue #702) and the
target-dependent behaviour of the three harnesses that consume it.

    python3 sim/tests/test_digital_targets.py

Stdlib only: no klt, no PDK, no OpenROAD, no broker. The depth-2 netlist is
artifact-stored (not in git), so nothing here reads it; where a check depends
on it, the synthesis record that pins its digest is read instead.

* the registry: `depth2` (the default) and the retired `fourword` macro name
  their own request, pins and committed macro directory; the four-word target
  is exactly the pre-#702 file set, so nothing committed for it moves;
* the P&R harness reads the synthesis-side RTL digest from both synthesis
  record shapes and refuses a record whose netlist digest disagrees with the
  pins; `--target` selects request, pins and output directory; the committed
  macro reports and the stored (private) run files never share bytes;
* the verification harnesses bind a routed netlist to the newest P&R record
  that names its macro directory;
* the SDF harness derives its delay-shift instance from the routed netlist
  and keeps a would-be public run file private when its bytes are already in
  the artifact store (the committed-bytes rule of #347).
"""
from __future__ import annotations

import hashlib
import io
import json
import contextlib
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))
sys.path.insert(0, str(REPO_ROOT / "digital"))

import digital_targets as dt  # noqa: E402
from loadmod import load_module  # noqa: E402

FLOW = REPO_ROOT / "digital" / "flow" / "place-and-route"
PNR_HARNESS = REPO_ROOT / "sim" / "digital-pnr" / "harness" / "pnr-and-verify.py"
SDF_HARNESS = REPO_ROOT / "sim" / "digital-sdf-timed-verification" / "harness" / "fv-sdf-cosim.py"
STUDY_REQUEST = REPO_ROOT / "sim" / "digital-floorplan-compaction" / "requests" / "util55.json"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Registry(unittest.TestCase):
    def test_default_is_the_two_word_production_target(self):
        from model import params

        t = dt.target(dt.DEFAULT_TARGET)
        self.assertEqual((t.name, t.fifo_depth_words), ("depth2", 2))
        self.assertEqual(t.fifo_depth_words, params.FIFO_DEPTH,
                         "the default target must be the design the model implements")

    def test_fourword_target_is_the_pre_702_file_set(self):
        import check_signoff_sim_freshness as chk

        t = dt.target("fourword")
        self.assertEqual(t.request_path, FLOW / "pnr-trng-digital-50khz.json")
        self.assertEqual(t.tool_pins_path, FLOW / "tool-pins.json")
        self.assertEqual(t.layout_path, REPO_ROOT / "layout" / "trng_digital")
        self.assertEqual(t.fifo_depth_words, 4)
        self.assertEqual(t.declared_request_path, REPO_ROOT / chk.DECLARED_REQUEST)

    def test_depth2_target_has_its_own_request_pins_and_macro_dir(self):
        t = dt.target("depth2")
        self.assertEqual(t.request_path, FLOW / "depth2" / "pnr-trng-digital-depth2.json")
        self.assertEqual(t.tool_pins_path, FLOW / "depth2" / "tool-pins.json")
        self.assertEqual(t.layout_path, REPO_ROOT / "layout" / "trng_digital_depth2")
        self.assertIsNone(t.declared_request, "no public sanitized request exists for this DUT yet")
        for p in (t.request_path, t.tool_pins_path):
            self.assertTrue(p.is_file(), p)
        self.assertNotEqual(t.layout_path, dt.target("fourword").layout_path,
                            "the four-word macro directory must never be written by the depth-2 flow")

    def test_derived_artifact_paths_sit_under_the_macro_dir(self):
        t = dt.target("depth2")
        self.assertEqual(t.routed_v, t.layout_path / "trng_digital.routed.v")
        self.assertEqual(t.sdf_gz, t.layout_path / "trng_digital.sdf.gz")
        self.assertEqual(t.sta_json, t.layout_path / "sta.json")
        self.assertEqual(t.klt_out, t.request_path.parent / ".klt" / "place-and-route")
        # the SDF harness's fast-clock control period is a property of the
        # routed design: the four-word macro fails at 5 ns, depth-2 only below 4
        self.assertEqual(dt.target("fourword").clock_fail_ns, 5)
        self.assertEqual(t.clock_fail_ns, 3)

    def test_unknown_target_is_refused(self):
        with self.assertRaises(ValueError):
            dt.target("eightword")
        with self.assertRaises(ValueError):
            dt.target(" Depth2")

    def test_both_requests_are_the_production_flow(self):
        for name in ("fourword", "depth2"):
            r = json.loads(dt.target(name).request_path.read_text())
            self.assertEqual(r["schema"], "klt.place-and-route.request/1")
            self.assertEqual(r["constraints"]["clock_period_ns"], 20000)
            self.assertEqual(r["floorplan"]["utilization_pct"], 40)
            self.assertEqual(r["seed"], 20260905)
            self.assertTrue(r["post_route_spef"] and r["post_route_sdf"])
            self.assertEqual(r["target_stage"], "route")
        four = json.loads(dt.target("fourword").request_path.read_text())["constraints"]
        two = json.loads(dt.target("depth2").request_path.read_text())["constraints"]
        self.assertNotIn("max_transition_ns", four, "the four-word request is unrepaired history")
        self.assertIn("max_transition_ns", two, "the depth-2 request carries the electrical repair")
        self.assertEqual(two["max_transition_ns"], 0.531)

    def test_depth2_pins_name_the_december_synthesis_record_and_its_digests(self):
        pins = json.loads(dt.target("depth2").tool_pins_path.read_text())
        rec_path = REPO_ROOT / pins["input_netlist_synthesis_record"]
        rec = json.loads(rec_path.read_text())
        self.assertEqual(pins["input_netlist_klt_content_hash"], "sha256:" + rec["rtl_sha256"],
                         "the pin is the RTL the synthesis consumed (the two-word RTL that was routed)")
        constrained = [c for c in rec["configs"] if c["label"] == "50khz-constrained"]
        self.assertEqual(pins["input_netlist_sha256"], "sha256:" + constrained[0]["netlist_sha256"])
        self.assertEqual(pins["input_rtl_sha256"], "sha256:" + rec["rtl_sha256"])
        # ... and the RTL the committed route was routed from
        pnr = dt.latest_pnr_record(REPO_ROOT / "sim" / "digital-pnr" / "records",
                                   dt.target("depth2").layout_path.relative_to(REPO_ROOT).as_posix())
        self.assertEqual(pins["input_rtl_sha256"], pnr["input_hashes"]["rtl"])
        # The committed RTL carries the #909 stream-pop fix, which has not been
        # routed: it differs from the pinned one until the depth-2 route is
        # repeated, and this is where that repetition restores the equality.
        committed = digest((REPO_ROOT / "digital" / "rtl" / "trng_digital.v").read_bytes())
        self.assertNotEqual(committed, rec["rtl_sha256"].split(":")[-1],
                            "the committed RTL is the routed one again: drop this guard")
        self.assertNotEqual(rec["rtl_sha256"].split(":")[-1],
                            "a29632d4b325dcf110f983dc25c26eac956d67984b5b6b21977e16e7e35a6e76",
                            "the #909 RTL is the pinned route input: restore "
                            "committed == pinned and drop this guard")
        # the pinned netlist is artifact-stored: restored locally, never tracked
        req = json.loads(dt.target("depth2").request_path.read_text())
        netlist = (dt.target("depth2").request_path.parent / req["netlist"]).resolve()
        self.assertEqual(netlist, REPO_ROOT / "sim" / "digital-synthesis" / "runs" /
                         "20261123-212218-18490379" / "50khz-constrained-trng_digital_synth.v")
        if netlist.exists():
            self.assertEqual("sha256:" + digest(netlist.read_bytes()), pins["input_netlist_sha256"])

    def test_fourword_pins_are_untouched_history(self):
        pins = json.loads(dt.target("fourword").tool_pins_path.read_text())
        self.assertEqual(pins["input_netlist_synthesis_record"],
                         "sim/digital-synthesis/records/20260910-001436-a4c3194.json")
        self.assertNotIn("input_rtl_sha256", pins)


class PnrRecordBinding(unittest.TestCase):
    def records(self, tmp: Path, rows):
        d = tmp / "records"
        d.mkdir()
        for rid, summary in rows:
            (d / f"{rid}.json").write_text(json.dumps(summary))
        return d

    def test_newest_record_naming_the_macro_dir_wins(self):
        with tempfile.TemporaryDirectory() as t:
            d = self.records(Path(t), [
                ("20261003-212010-fa76b17", {"geometry_sha256": {"trng_digital.routed.v": "sha256:4"}}),
                ("20261224-000000-1111111", {"macro_dir": "layout/trng_digital_depth2",
                                             "geometry_sha256": {"trng_digital.routed.v": "sha256:2"}}),
                ("20261225-000000-2222222", {"macro_dir": "layout/trng_digital_depth2",
                                             "geometry_sha256": {"trng_digital.routed.v": "sha256:2b"}}),
            ])
            two = dt.latest_pnr_record(d, "layout/trng_digital_depth2")
            four = dt.latest_pnr_record(d, "layout/trng_digital")
            self.assertEqual(two["geometry_sha256"]["trng_digital.routed.v"], "sha256:2b")
            self.assertEqual(four["geometry_sha256"]["trng_digital.routed.v"], "sha256:4",
                             "records minted before macro_dir existed are the four-word macro's")

    def test_no_record_for_a_macro_dir_is_none_not_another_macros_record(self):
        with tempfile.TemporaryDirectory() as t:
            d = self.records(Path(t), [("20261224-000000-1111111",
                                        {"macro_dir": "layout/trng_digital_depth2"})])
            self.assertIsNone(dt.latest_pnr_record(d, "layout/trng_digital"))
            self.assertIsNone(dt.latest_pnr_record(Path(t) / "absent", "layout/trng_digital"))


class PnrHarness(unittest.TestCase):
    def setUp(self):
        self.h = load_module("pnr_and_verify_targets", PNR_HARNESS)

    def test_synthesis_digests_read_from_both_record_shapes(self):
        h = self.h
        october = {"configs": [{"label": "unconstrained"},
                               {"label": "50khz-constrained",
                                "netlist_content_hash_input": "sha256:" + "a" * 64}]}
        december = {"rtl_sha256": "sha256:" + "b" * 64,
                    "configs": [{"label": "unconstrained", "netlist_sha256": "sha256:" + "c" * 64},
                                {"label": "50khz-constrained", "netlist_sha256": "sha256:" + "d" * 64}]}
        self.assertEqual(h.synthesis_rtl_hash(october), "sha256:" + "a" * 64)
        self.assertEqual(h.synthesis_rtl_hash(december), "sha256:" + "b" * 64)
        self.assertEqual(h.synthesis_netlist_hash(october), None,
                         "the October record carries no netlist file digest")
        self.assertEqual(h.synthesis_netlist_hash(december), "sha256:" + "d" * 64)
        bare = json.loads(json.dumps(december))
        bare["rtl_sha256"] = bare["rtl_sha256"].split(":")[1]
        bare["configs"][1]["netlist_sha256"] = "d" * 64
        self.assertEqual((h.synthesis_rtl_hash(bare), h.synthesis_netlist_hash(bare)),
                         ("sha256:" + "b" * 64, "sha256:" + "d" * 64),
                         "the committed December record spells both digests bare")
        for broken in ({}, {"configs": []}, {"configs": [{"label": "unconstrained"}]},
                       {"configs": [{"label": "50khz-constrained"}]}):
            with self.subTest(broken=broken), self.assertRaises(KeyError):
                h.synthesis_rtl_hash(broken)

    def test_target_selects_request_pins_and_output_directory(self):
        h = self.h
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = h.main(["--request", str(STUDY_REQUEST), "--emit-record", "--target", "fourword"])
        self.assertEqual(rc, 2)
        self.assertIn("refused", err.getvalue())
        self.assertEqual(h.PINS, FLOW / "tool-pins.json")
        self.assertEqual(h.LAYOUT_DIR, REPO_ROOT / "layout" / "trng_digital")
        h2 = load_module("pnr_and_verify_targets_default", PNR_HARNESS)
        with contextlib.redirect_stderr(io.StringIO()):
            rc = h2.main(["--request", str(STUDY_REQUEST), "--emit-record"])
        self.assertEqual(rc, 2)
        self.assertEqual(h2.REQUEST, FLOW / "depth2" / "pnr-trng-digital-depth2.json")
        self.assertEqual(h2.PINS, FLOW / "depth2" / "tool-pins.json")
        self.assertEqual(h2.LAYOUT_DIR, REPO_ROOT / "layout" / "trng_digital_depth2")

    def test_unknown_target_is_a_usage_error_before_any_tool_runs(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                self.h.main(["--target", "eightword"])
        self.assertEqual(cm.exception.code, 2)

    def test_power_connectivity_gates_over_the_supply_rails(self):
        rail = self.h.rail_connectivity
        vnb = {"rule": "power.inconsistent_pin_net", "pin": "VNB", "description": "x" * 400}
        vpwr = {"rule": "power.inconsistent_pin_net", "pin": "VPWR", "description": "split rail"}
        pins = ["VGND", "VNB", "VPB", "VPWR"]
        clean = {"status": "match", "power_pins": pins, "findings": []}
        self.assertTrue(rail({"power_connectivity": clean})["ok"])
        # klt 0.8.0 on abstracted stubs: the tool says mismatch, every finding is VNB
        stub = rail({"power_connectivity": {**clean, "status": "mismatch", "findings": [vnb]}})
        self.assertTrue(stub["ok"])
        self.assertEqual((stub["status"], stub["substrate_pin_findings"], stub["rail_findings"]),
                         ("mismatch", 1, []), "the tool's own status is kept, not rewritten")
        split = rail({"power_connectivity": {**clean, "status": "mismatch", "findings": [vnb, vpwr]}})
        self.assertFalse(split["ok"], "a finding on a rail pin fails the run")
        self.assertEqual(split["rail_findings"], ["split rail"])
        for bad, why in (({}, "no block"), ({"power_connectivity": None}, "null block"),
                         ({"power_connectivity": {**clean, "status": "mismatch", "findings": []}},
                          "mismatch without findings"),
                         ({"power_connectivity": {**clean, "status": "unchecked"}}, "not run"),
                         ({"power_connectivity": {**clean, "status": "mismatch", "findings": [vpwr]}},
                          "rail only")):
            with self.subTest(why=why):
                self.assertFalse(rail(bad)["ok"])

    def test_annotation_summary_is_read_from_the_sta_rows(self):
        row = lambda a, n: {"corner": "c", "spef_annotation": {"design_nets_annotated": a,  # noqa: E731
                                                               "design_nets_total": n}}
        self.assertEqual(self.h.annotation_summary([row(2309, 2309), row(2309, 2309)]),
                         "2309/2309 design nets annotated")
        self.assertEqual(self.h.annotation_summary([row(10, 12), row(9, 12)]),
                         "per corner: c 10/12, c 9/12 design nets annotated")


class StoredBytes(unittest.TestCase):
    def test_stored_objects_are_every_manifest_entry(self):
        with tempfile.TemporaryDirectory() as t:
            m = Path(t)
            (m / "a.manifest.json").write_text(json.dumps({"schema_version": 1, "entries": [
                {"sha256": "1" * 64, "size": 5, "kind": "evidence", "uri": "artifact:e/x",
                 "producer": {"tool": "klt", "version": "0.8.0"}},
                {"sha256": "2" * 64, "size": 0, "kind": "evidence", "uri": "artifact:e/y",
                 "producer": {"tool": "klt", "version": "0.8.0"}}]}))
            (m / "README.md").write_text("not a manifest")
            self.assertEqual(dt.stored_objects(m), {("1" * 64, 5)})
            self.assertEqual(dt.stored_objects(m / "absent"), set())

    def test_committed_macro_files_may_not_share_bytes_with_stored_run_files(self):
        h = load_module("pnr_and_verify_stored", PNR_HARNESS)
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            committed, arts = d / "macro", d / "arts"
            committed.mkdir()
            arts.mkdir()
            (committed / "trng_digital.gds").write_bytes(b"geometry")
            (committed / "sta.json").write_bytes(b"report")
            (arts / "negative-controls.json").write_bytes(b"controls")
            (arts / "copy.json").write_bytes(b"report")
            manifests = d / "manifests"
            manifests.mkdir()
            (manifests / "x.manifest.json").write_text(json.dumps({"entries": [
                {"sha256": digest(b"geometry"), "size": len(b"geometry")}]}))
            clash = h.stored_clashes(sorted(committed.iterdir()), sorted(arts.iterdir()), manifests)
            self.assertEqual([Path(c).name for c in clash], ["sta.json", "trng_digital.gds"])
            self.assertEqual(h.stored_clashes([committed / "sta.json"], [], d / "none"), [])

class PrivateArchive(unittest.TestCase):
    def test_archive_holds_every_staged_file_once_under_its_basename(self):
        with tempfile.TemporaryDirectory() as t:
            stage = Path(t) / "private-evidence"
            stage.mkdir()
            (stage / "negative-controls.json").write_bytes(b"controls")
            (stage / "routed-gate-cosim-stimulus.txt").write_bytes(b"stimulus")
            (stage / "electrical-audit").mkdir()  # a directory is not a member
            archive = Path(t) / dt.PRIVATE_EVIDENCE
            members = dt.archive_files(stage, archive)
            self.assertEqual(members, {"negative-controls.json": digest(b"controls"),
                                       "routed-gate-cosim-stimulus.txt": digest(b"stimulus")})
            with tarfile.open(archive) as tar:
                self.assertEqual(sorted(tar.getnames()), sorted(members))
                stimulus = tar.extractfile("routed-gate-cosim-stimulus.txt").read()
            self.assertEqual(stimulus, b"stimulus", "member bytes are retained")
            self.assertNotEqual(digest(archive.read_bytes()), digest(b"stimulus"),
                                "the stored object is the archive, never the committed trace bytes")


class SdfHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = load_module("fv_sdf_targets", SDF_HARNESS)

    def test_shift_instance_is_derived_from_the_routed_netlist(self):
        flop = ("sky130_fd_sc_hd__%s %s (.CLK(clknet_leaf_38_clk),\n"
                "    .D(_0027_),\n    .RESET_B(rst_n),\n    .Q(%s));\n")
        find = self.s.find_shift_instance
        alias = ("module trng_digital (startup_done);\n output startup_done;\n"
                 + flop % ("dfrtp_1", "_3399_", "startup_done_r")
                 + "assign startup_done = startup_done_r;\nendmodule\n")
        self.assertEqual(find(alias, "startup_done"), "_3399_")
        direct = ("module trng_digital (startup_done);\n output startup_done;\n"
                  + flop % ("dfxtp_1", "_0070_", "startup_done") + "endmodule\n")
        self.assertEqual(find(direct, "startup_done"), "_0070_")
        bit_alias = alias.replace("assign startup_done = startup_done_r;",
                                  "assign startup_done[0] = startup_done_r;")
        self.assertEqual(find(bit_alias, "startup_done"), "_3399_")
        two = alias + flop % ("dfrtp_1", "_3400_", "startup_done_r")
        # the flow's inserted buffer between the register and the port (the
        # depth-2 route: `buf_4 place98` on startup_done), the same flop also
        # feeding unrelated logic, and an escaped memory bus in the netlist
        buffered = ("module trng_digital (startup_done);\n output startup_done;\n"
                    "wire [31:0] \\raw_mem[1] ;\n"
                    + flop % ("dfrtp_1", "_2635_", "startup_done_r")
                    + "sky130_fd_sc_hd__buf_4 place98 (.A(startup_done_r),\n"
                    "    .X(startup_done97));\n"
                    "sky130_fd_sc_hd__and2_1 _1304_ (.A(startup_done_r),\n"
                    "    .B(\\raw_mem[1] [3]),\n    .X(_1305_));\n"
                    "sky130_fd_sc_hd__inv_1 _1306_ (.A(_1305_),\n    .Y(_1307_));\n"
                    "sky130_fd_sc_hd__mux2i_1 _1308_ (.A0(_1307_),\n    .A1(1'b0),\n"
                    "    .S(\\raw_mem[1] [4]),\n    .Y(_1309_));\n"
                    "sky130_fd_sc_hd__clkbuf_1 clkload3 (.A(clk));\n"
                    "assign startup_done = startup_done97;\nendmodule\n")
        self.assertEqual(find(buffered, "startup_done"), "_2635_")
        # one flop reached along two combinational paths is still one flop
        twice = ("module trng_digital (o);\n output o;\n"
                 + flop % ("dfrtp_1", "_9_", "q")
                 + "sky130_fd_sc_hd__nand2_1 _3_ (.A(q),\n    .B(q),\n    .Y(o));\nendmodule\n")
        self.assertEqual(find(twice, "o"), "_9_")
        logic = ("module trng_digital (startup_done);\n output startup_done;\n"
                 + flop % ("dfrtp_1", "_1_", "a") + flop % ("dfxtp_1", "_2_", "b")
                 + "sky130_fd_sc_hd__nand2_1 _3_ (.A(a),\n    .B(b),\n    .Y(startup_done));\n"
                 "endmodule\n")
        for bad, why in ((alias.replace("_3399_", "_1_").replace(
                              "sky130_fd_sc_hd__dfrtp_1", "sky130_fd_sc_hd__buf_1"), "not flop-driven"),
                         (two, "two flops"),
                         (logic, "two flops behind logic"),
                         (alias.replace("assign startup_done = startup_done_r;\n", ""), "no flop"),
                         (buffered.replace("    .Q(startup_done_r));\n", "    .Q(gone));\n"),
                         "buffer input is not a flop")):
            with self.subTest(why=why), self.assertRaises(ValueError):
                find(bad, "startup_done")

    def test_public_run_file_whose_bytes_are_stored_stays_private(self):
        with tempfile.TemporaryDirectory() as t:
            stage = Path(t) / "stage"
            stage.mkdir()
            trace = b"model trace bytes"
            for name in self.s.PUBLIC_RUN_FILES:
                (stage / name).write_bytes(trace if name.endswith("observations.txt")
                                           else name.encode())
            archive, public = self.s.partition_artifacts(stage)
            self.assertEqual(sorted(p.name for p in public), sorted(self.s.PUBLIC_RUN_FILES),
                             "without a stored-set argument the public set is unchanged (#771)")
            archive, public = self.s.partition_artifacts(
                stage, stored={(digest(trace), len(trace))})
            self.assertEqual(sorted(p.name for p in public),
                             ["input-hashes.json", "timed-declared.report.json",
                              "trng_digital.baseline.sdf.gz"])
            with tarfile.open(archive) as tar:
                self.assertIn("timed-declared.model-observations.txt", tar.getnames())
            archive, public = self.s.partition_artifacts(stage, stored={("0" * 64, 1)})
            self.assertEqual(len(public), 4)


if __name__ == "__main__":
    unittest.main()
