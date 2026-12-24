#!/usr/bin/env python3
"""Replay the append-only sampler_core PEX evidence and exercise incomplete responses."""
import gzip
import json
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SIM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM / "bin"))
from loadmod import load_module

sys.path.insert(0, str(SIM.parent / "layout/bin"))
from _hashing import sha256_file

SLUG = SIM / "pex-sampler-core"
RUN = SLUG / "runs/20261121-001303-7330672"
CITED_RUN = SLUG / "runs/20261210-222652-f69cdf6d"
INSTANCE_IDENTIFIERS = ("instance_id", "ami_id", "availability_zone")
CLIENT_PATH = re.compile(r"/home/|/Users/|/tmp/|\.loom/|i-0[0-9a-f]{8,}|ami-[0-9a-f]{8,}")
harness = load_module("pex_measure", SLUG / "harness/pex-measure.py")


def parasitic_cards(text):
    """(device cards, resistor values, capacitor values) of an extracted
    netlist, each a sorted multiset; continuation lines are joined first."""
    joined = []
    for line in text.split("\n"):
        if line.startswith("+") and joined:
            joined[-1] += " " + line[1:].strip()
        else:
            joined.append(line)
    devices, resistors, capacitors = [], [], []
    for line in joined:
        words = line.split()
        if not words or words[0][0] in ".*":
            continue
        kind = words[0][0].upper()
        if kind == "X":
            model = [i for i, word in enumerate(words) if "sky130" in word]
            devices.append((words[model[0]], tuple(w for w in words[model[0] + 1:] if "=" in w)))
        elif kind == "R":
            resistors.append(float(words[3]))
        elif kind == "C":
            capacitors.append(float(words[3]))
    return sorted(devices), sorted(resistors), sorted(capacitors)


class KltVersionRead(unittest.TestCase):
    """issue #653: the manifest's ``klt`` value comes from the shared
    ``_klt_common.klt_version`` reader -- BARE, and fail-closed -- not the
    ``klt --version`` banner scrape #597 regrew, which recorded a
    ``"klt "-prefixed`` string and failed OPEN (a failing klt left ``""``
    in harness-manifest.json instead of aborting the run)."""

    def _fake_klt(self, body):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        exe = Path(td.name) / "klt"
        exe.write_text("#!/usr/bin/env python3\n"
                       "import json, sys\n"
                       "argv = sys.argv[1:]\n" + body)
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        return str(exe)

    def test_records_the_bare_version(self):
        klt = self._fake_klt(
            'if argv[:1] != ["version"]:\n'
            '    sys.exit(2)\n'
            'print(json.dumps({"version": "0.8.0"}))\n')
        self.assertEqual(harness.read_klt_version(klt), "0.8.0")

    def test_a_failing_klt_version_aborts_the_run(self):
        klt = self._fake_klt('print("klt 0.9.3")\nsys.exit(1)\n')
        with self.assertRaisesRegex(harness.HarnessError,
                                    "no JSON response"):
            harness.read_klt_version(klt)


class LegReplay:
    """Shared replay of one run's two legs from its own responses."""

    def assert_legs_match_report(self, run, check_deck):
        """Every reported delta row of `run` is what the committed harness
        derives from that run's own responses, each checked against its deck."""
        delta = json.loads((run / "pex-report.json").read_text())["delta"]
        for side in ("schematic", "extracted"):
            expected = {(d["corner_id"], d["spec_row"]): (d[f"{side}_value"], d[f"{side}_status"])
                        for d in delta}
            actual = {}
            point = run / "pex/measure" / side
            for temp, vdd in harness.DEFAULT_POINTS:
                stem = f"{temp:g}c-{vdd:g}v"
                request = json.loads((point / f"req-{stem}.json").read_text())
                report = json.loads((point / f"resp-{stem}.json").read_text())
                with self.subTest(side=side, point=stem):
                    check_deck(side, point, stem, temp, vdd, request, report)
                for corner in harness.response_corners(report, request, vdd):
                    for m in corner["measurements"]:
                        key = (corner["corner_id"], m["name"])
                        self.assertNotIn(key, actual)
                        actual[key] = (m["value"], m["status"])
            self.assertEqual(len(actual), 132)
            self.assertEqual(actual, expected)


class SamplerCorePEX(LegReplay, unittest.TestCase):
    def setUp(self):
        point = RUN / "pex/measure/schematic"
        self.report = json.loads((point / "resp-27c-1.8v.json").read_text())
        self.request = json.loads((point / "req-27c-1.8v.json").read_text())
        self.corners = self.report["corners"]

    def assert_native_netlist(self, tb, request, report):
        """Bind this point's native response to the deck and included DUT it used."""
        self.assertEqual(request["netlist"], tb.name)
        reference = {"scope": "repo", "path": tb.relative_to(SIM.parent).as_posix()}
        self.assertEqual(report["netlist"], reference)
        digest = sha256_file(tb)
        provenance = report["provenance"]["input"]
        self.assertEqual(provenance["role"], "netlist")
        self.assertEqual(provenance["content_hash"], f"sha256:{digest}")
        environment = report["environment"]
        self.assertEqual(environment["netlist_sha256"], digest)
        dut = tb.with_name("dut.spice")
        self.assertCountEqual(environment["netlist_closure"], [
            dict(reference, sha256=digest),
            {"scope": "repo", "path": dut.relative_to(SIM.parent).as_posix(), "sha256": sha256_file(dut)},
        ])

    def test_recorded_legs_match_every_delta(self):
        """The historical run only: check_signoff_sim_freshness.py runs this
        method as the substitute gate for that run's exempt harness pin, in a
        private tree that holds nothing else."""
        self.assert_legs_match_report(
            RUN, lambda side, point, stem, temp, vdd, request, report:
            self.assert_native_netlist(point / f"tb-{stem}.spice", request, report))

    def assert_rejected(self, reason):
        with self.assertRaisesRegex(harness.HarnessError, reason):
            harness.response_corners(self.report, self.request, 1.8)

    def test_missing_corner(self):
        self.corners.pop()
        self.assert_rejected("missing process corners.*ff")

    def test_duplicate_corner(self):
        self.corners[-1] = self.corners[0]
        self.assert_rejected("duplicate corner")

    def test_unrequested_process(self):
        self.corners[0].update(process="sf", corner_id="sf/novdd/27C")
        self.assert_rejected("unexpected corner")

    def test_unrequested_temperature(self):
        self.corners[0].update(temperature_c=125, corner_id="tt/novdd/125C")
        self.assert_rejected("unexpected corner")

    def test_missing_ring_crossing(self):
        c = self.corners[0]
        c["measurements"] = [m for m in c["measurements"] if m["name"] != "t4b"]
        self.assert_rejected("missing measurements.*t4b")

    def test_duplicate_raw_measurement(self):
        measurements = self.corners[0]["measurements"]
        measurements.append(measurements[0])
        self.assert_rejected("duplicate measurement")

    def test_strict_power_bound(self):
        values = {m["name"]: m["value"] for m in self.corners[0]["measurements"]}
        for i in range(1, 5):
            values[f"i{i}a"] = 0.0
        for power, status in [(499.0, "pass"), (500.0, "fail"), (501.0, "fail")]:
            with self.subTest(power=power):
                values["iba"] = -power / 2e6
                rows = harness.derive_rows(values, 2.0)
                [active] = [m for m in rows if m["name"] == "active_power_uw"]
                self.assertAlmostEqual(active["value"], power)
                self.assertEqual(active["status"], status)


class CitedRun(LegReplay, unittest.TestCase):
    """The run `7.analog` cites (issue #952), measured on the klayout-tools
    0.8.0 `sampler_core` layout. Its decks are committed with the DUT named by
    its repo-relative path (sim/README.md "Public evidence content"), so a
    response's deck digest cannot be re-hashed from the committed copy; the
    committed deck is checked as the committed harness's rendering of the
    committed template instead, and the DUT is still bound by sha256."""

    def check_public_deck(self, side, point, stem, temp, vdd, request, report):
        tb, dut = point / f"tb-{stem}.spice", point / "dut.spice"
        expected = harness.EXPECTED_EXTRACTED_PINS if side == "extracted" else harness.EXPECTED_PINS
        pins = harness.check_dut_interface(dut.read_text(), "dut.spice", expected)
        self.assertEqual(
            tb.read_text(),
            harness.render_body(Path(dut.relative_to(SIM.parent).as_posix()), vdd, pins,
                                "xdut." if side == "extracted" else ""),
        )
        reference = {"scope": "repo", "path": tb.relative_to(SIM.parent).as_posix()}
        self.assertEqual(request["netlist"], tb.name)
        self.assertEqual(report["netlist"], reference)
        digest = report["environment"]["netlist_sha256"]
        provenance = report["provenance"]["input"]
        self.assertEqual(provenance["role"], "netlist")
        self.assertEqual(provenance["content_hash"], f"sha256:{digest}")
        self.assertEqual(report["environment"]["netlist_closure"], [
            dict(reference, sha256=digest),
            {"scope": "repo", "path": dut.relative_to(SIM.parent).as_posix(), "sha256": sha256_file(dut)},
        ])

    def test_legs_match_every_delta(self):
        self.assert_legs_match_report(CITED_RUN, self.check_public_deck)

    def test_is_the_manifest_citation(self):
        """The run replayed as CITED_RUN is the one the manifest cites, pinned
        to the committed sampler_core GDS the report was measured on, and the
        report's netlist digests are the committed files."""
        entry = json.loads((SIM.parent / "signoff" / "block-manifest.json").read_text())["evidence"]["7.analog"]
        report_path = CITED_RUN / "pex-report.json"
        report = json.loads(report_path.read_text())
        self.assertEqual(entry["file"], report_path.relative_to(SIM.parent).as_posix())
        pin = report["provenance"]["input"]["content_hash"]
        self.assertEqual(entry["content_hash"], pin)
        self.assertEqual(pin, sha256_file(SIM.parent / "layout/sampler_core/sampler_core.gds", prefix=True))
        self.assertEqual(report["layout"], {"scope": "repo", "path": "layout/sampler_core/sampler_core.gds"})
        self.assertEqual(report["extraction"]["netlist_sha256"],
                         sha256_file(CITED_RUN / "sampler_core.extracted.spice"))
        self.assertEqual(report["schematic_flatten"]["netlist_sha256"],
                         sha256_file(CITED_RUN / "pex/schematic-dut.flat.spice", prefix=True))
        self.assertEqual(report["reference_netlist_sha256"],
                         sha256_file(SIM.parent / "design/sampler_core.spice", prefix=True))
        record = json.loads((SLUG / "records" / f"{CITED_RUN.name}.json").read_text())
        self.assertEqual(record["record_id"], CITED_RUN.name)
        self.assertEqual(record["input_hashes"], f"runs/{CITED_RUN.name}/input-hashes.json")
        pins = json.loads((CITED_RUN / "input-hashes.json").read_text())
        self.assertEqual(pins["layout/sampler_core/sampler_core.gds"], pin)

    def test_renamed_extraction_is_the_measured_extracted_leg(self):
        raw = CITED_RUN / "sampler_core.extracted.spice"
        dut = CITED_RUN / "pex/measure/extracted/dut.spice"
        self.assertNotEqual(raw.read_text(), (RUN / "sampler_core.extracted.spice").read_text())
        self.assertEqual(harness.rename_extracted_netlist(raw.read_text()), dut.read_text())
        self.assertEqual((CITED_RUN / "pex/measure/schematic/dut.spice").read_bytes(),
                         (CITED_RUN / "pex/schematic-dut.flat.spice").read_bytes())

    def test_extraction_is_the_committed_library_extraction(self):
        """Device, resistance and capacitance multisets equal those of
        layout/pex-sampler-core's extraction of the same GDS on the same klt
        0.8.0 build, so the signoff leg and the library are one extraction."""
        library = (SIM.parent / "layout/pex-sampler-core/raw/sampler_core_pex.pex.spice").read_text()
        cited = (CITED_RUN / "sampler_core.extracted.spice").read_text()
        self.assertEqual(parasitic_cards(library), parasitic_cards(cited))
        devices, _, capacitors = parasitic_cards(cited)
        self.assertEqual(len(devices), 264)
        self.assertEqual(len(capacitors), 244)

    def test_responses_are_public_evidence(self):
        """issue #708: nothing committed for the cited run names a fleet
        instance or a client path, each .gz twin is its JSON, each harness
        manifest names the measured DUT by a repo-relative path, and its job
        ids are the ones its responses record."""
        files = [p for p in CITED_RUN.rglob("*") if p.is_file() and p.suffix != ".gz"]
        files += [SLUG / "records" / f"{CITED_RUN.name}{ext}" for ext in (".md", ".json")]
        for path in files:
            with self.subTest(path=path.relative_to(SIM.parent).as_posix()):
                self.assertIsNone(CLIENT_PATH.search(path.read_text()))
        for side in ("schematic", "extracted"):
            point = CITED_RUN / "pex/measure" / side
            manifest = json.loads((point / "harness-manifest.json").read_text())
            self.assertFalse(manifest["dut"].startswith("/"), manifest["dut"])
            self.assertTrue((SIM.parent / manifest["dut"]).is_file(), manifest["dut"])
            jobs = {job["point"]: job["job_id"] for job in manifest["jobs"]}
            for temp, vdd in harness.DEFAULT_POINTS:
                stem = f"{temp:g}c-{vdd:g}v"
                text = (point / f"resp-{stem}.json").read_text()
                report = json.loads(text)
                environment = report["environment"]
                with self.subTest(side=side, point=stem):
                    for key in INSTANCE_IDENTIFIERS:
                        self.assertNotIn(key, environment["remote"])
                    self.assertIsNone(environment.get("client_ngspice_binary"))
                    self.assertEqual(
                        gzip.decompress((point / f"resp-{stem}.json.gz").read_bytes()).decode(), text)
                    self.assertEqual(harness.fleet_job_ids(report), [jobs[f"{temp:g}C/{vdd:g}V"]])


class RenameExtractedNetlist(unittest.TestCase):
    """issue #638: the extracted leg's rename is the SAME code as the
    library builder's (layout/bin/_pex_rewrite.py), so it must reproduce
    the committed dut.spice byte for byte and reject the two
    silent-corruption shapes the pre-#638 harness fork let through."""

    # The exact bytes klt pex measured the extracted leg on (pinned by the
    # run's input-hashes.json), and the alias-renamed netlist the committed
    # run wrote from them.
    RAW = RUN / "sampler_core.extracted.spice"
    DUT = RUN / "pex/measure/extracted/dut.spice"
    #: One complete single-line device card from RAW, the mutation anchor.
    ANCHOR = ("X$1 \\$17__t1 rst_n__t0 vss__t0 vss__t86 "
              "sky130_fd_pr__nfet_01v8 L=0.15 W=0.84")

    def test_reproduces_the_committed_dut_spice(self):
        self.assertEqual(
            harness.rename_extracted_netlist(self.RAW.read_text()),
            self.DUT.read_text(),
        )

    def _rejects(self, raw, fragment):
        with self.assertRaisesRegex(harness.HarnessError, fragment):
            harness.rename_extracted_netlist(raw)

    def test_unit_suffixed_geometry_is_rejected(self):
        """A stray `U` suffix mis-scales the device by 1e-6 under
        .option scale=1u and simulates cleanly -- it must be an error."""
        raw = self.RAW.read_text()
        self.assertIn(self.ANCHOR, raw)
        self._rejects(
            raw.replace(self.ANCHOR, self.ANCHOR.replace("W=0.84", "W=0.84U"), 1),
            "not a bare unitless number",
        )

    def test_raw_m_card_is_rejected(self):
        """A deck-native M card (an extraction run without --pdk) must be
        an error, not a silently accepted card. The card reuses the
        anchor's own node names so the rejection can only come from the
        device-card contract, not from a rename collision."""
        raw = self.RAW.read_text()
        self.assertIn(self.ANCHOR, raw)
        mcard = ("M0 \\$17__t1 rst_n__t0 vss__t0 vss__t86 "
                 "sky130_fd_pr__pfet_01v8 W=0.84 L=0.15")
        self._rejects(raw.replace(self.ANCHOR, self.ANCHOR + "\n" + mcard, 1),
                      "is not a subcircuit call")

    #: the sampler outputs whose aliases issue #942 rebuilt in the descriptor
    OUTPUTS = {"raw_bit", "raw_valid", "ring_bit1", "ring_bit2", "ring_bit3", "ring_bit4"}

    def test_net_aliases_match_the_layout_descriptor(self):
        """net-aliases.json must stay the verbatim copy of the layout
        descriptor's cells[0].net_aliases it documents itself as, pinned by
        the cited run (CITED_RUN/input-hashes.json;
        check_signoff_sim_freshness.py --item 7.analog re-hashes it).

        They are equal again: the klt 0.8.0 layout (PR #951) restored the LVS
        correspondence the table encodes, and the 7.analog re-mint (issue #952)
        pinned the committed bytes. The rest guards the state between the two:
        issue #942 rebuilt the descriptor's six sampler-output aliases while the
        harness copy could not follow, because it was a pinned input of the
        then-cited run (RUN/input-hashes.json). Only a sampler output may
        differ, the divergence must re-label the same six ports, the copy must
        stay pinned to that run's digest, and the #942 re-read record must show
        the stale table moved no reported row."""
        layout_aliases = json.loads(
            (SIM.parent / "layout" / "pex-sampler-core" / "pex.json").read_text()
        )["cells"][0]["net_aliases"]
        committed = json.loads((SLUG / "net-aliases.json").read_text())["aliases"]
        if committed == layout_aliases:
            pinned = json.loads((CITED_RUN / "input-hashes.json").read_text())[
                "sim/pex-sampler-core/net-aliases.json"]
            self.assertEqual(sha256_file(SLUG / "net-aliases.json", prefix=True), pinned,
                             "net-aliases.json drifted from the cited run's pin: re-mint that "
                             "run and update the citation, do not edit it")
            return
        self.assertEqual(set(committed), set(layout_aliases), "the two tables alias the same nets")
        moved = {k for k in committed if committed[k] != layout_aliases[k]}
        for key in moved:
            self.assertIn(committed[key], self.OUTPUTS, f"{key}: only a sampler output may differ")
            self.assertIn(layout_aliases[key], self.OUTPUTS, f"{key}: only a sampler output may differ")
        self.assertEqual({committed[k] for k in moved}, {layout_aliases[k] for k in moved},
                         "the divergence re-labels the same six ports; it adds and drops none")
        self.assertGreaterEqual(len(moved), 4, "the #942 re-labelling moves at least four outputs")
        # frozen to the cited run's pin: it may move only with a re-minted run
        pinned = json.loads((RUN / "input-hashes.json").read_text())["sim/pex-sampler-core/net-aliases.json"]
        self.assertEqual(sha256_file(SLUG / "net-aliases.json", prefix=True), pinned,
                         "net-aliases.json drifted from the signoff-cited run's pin: re-mint that "
                         "run from the corrected descriptor and update the citation, do not edit it")
        # the stale six do not move a reported row of that run (re-read record)
        reread = [json.loads(p.read_text()) for p in
                  (SIM / "post-layout-sampler-core" / "records").glob("*.json")]
        reread = [r for r in reread if r.get("issue") == 942]
        self.assertEqual(len(reread), 1, "exactly one #942 re-read record under post-layout-sampler-core")
        formal = reread[0]["formal_pex_597"]
        self.assertTrue(formal["carries_the_stale_table"])
        self.assertEqual(formal["rows_affected"], [])


class RereadMint(unittest.TestCase):
    """issue #935 follow-up: `output-alias-reread.py --emit` goes through the real
    `mint_record` (which owns the provenance keys) and what it writes replays
    under `--check`. Nothing else reached `mint()`, so a writer-contract change
    could leave `--emit` raising while CI stayed green."""

    def test_emit_mints_records_that_replay_under_check(self):
        reread = load_module("output_alias_reread", SIM / "post-layout-sampler-core/analysis/output-alias-reread.py")
        # under the repo root: mint_record reports the written path relative to it
        with tempfile.TemporaryDirectory(dir=reread.REPO, prefix=".tmp-reread-mint-") as td:
            recs = {slug: Path(td) / slug for slug in reread.RECORDS}
            with mock.patch.dict(reread.RECORDS, recs):
                self.assertEqual(reread.mint("tester@example.invalid"), 0)
                minted = sorted(p for d in recs.values() for p in d.glob("*.json"))
                self.assertEqual(len(minted), len(recs))
                for path in minted:
                    rec = json.loads(path.read_text())
                    self.assertEqual(rec["supersedes"], "(none) -- re-reads")
                    self.assertEqual(rec["author"], "tester@example.invalid")
                    self.assertIn("Supersedes: (none) -- re-reads", path.with_suffix(".md").read_text())
                    self.assertEqual(reread.check(path), 0, path)


if __name__ == "__main__":
    unittest.main()
