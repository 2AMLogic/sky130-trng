#!/usr/bin/env python3
"""Unit tests for the digital section's behavioural model.

Runs with the standard library only, no simulator and no PDK::

    python3 sim/tests/test_digital_section.py

These are the fast, always-runnable checks. The evidence records under
``sim/digital-*/`` are the slower campaign runs that produce citable
numbers; this file is what keeps a refactor from silently breaking the
model those records describe -- the health-test and raw-path invariants
that DR-0004 (the digital section architecture) depends on. Following
``design/test_netlist_erc.py``'s convention, it is a standalone script
rather than part of a pytest suite -- this repository has no pytest
configuration.

The streaming-port and alarm-clear tests (issues #909, #1002 and #1003)
also replay their stimulus through
``digital/rtl/trng_digital.v`` with Icarus Verilog and skip when
``iverilog``/``vvp`` are not installed.
"""

from __future__ import annotations

import random
import shutil
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "digital"))
sys.path.insert(0, str(REPO_ROOT / "sim" / "bin"))

from loadmod import load_module  # noqa: E402

from model import params, regmap as rm  # noqa: E402
from model.conditioner import (Crc32Conditioner, bit_reverse32,  # noqa: E402
                               crc32_polynomial_remainder, lfsr_over_bits)
from model.digital_top import TrngDigital  # noqa: E402
from model.health import (AdaptiveProportionTest, HealthMonitor,  # noqa: E402
                          RepetitionCountTest)

# sim/digital-rtl-equivalence/harness/rtl-cosim.py's hyphenated filename
# keeps it off the import path; loadmod is the repo's shared loader for it.
rtl_cosim = load_module(
    "rtl_cosim", REPO_ROOT / "sim" / "digital-rtl-equivalence" / "harness" / "rtl-cosim.py")
IVERILOG = bool(shutil.which("iverilog") and shutil.which("vvp"))


def healthy(n: int, seed: int = 1234) -> list[int]:
    rng = random.Random(seed)
    return [rng.getrandbits(1) for _ in range(n)]


class TestCutoffFormulas(unittest.TestCase):
    """SP 800-90B §4.4.1/§4.4.2, evaluated rather than asserted."""

    def test_adopted_cutoffs_match_the_formulas(self):
        # The committed constants must BE the formula evaluation at the
        # committed H, not a number someone typed in.
        self.assertEqual(params.C_RCT, params.c_rct(params.H_DESIGN))
        self.assertEqual(params.C_APT, params.c_apt(params.H_DESIGN))

    def test_rct_formula(self):
        self.assertEqual(params.c_rct(0.5), 81)     # 1 + ceil(40/0.5)
        self.assertEqual(params.c_rct(1.0), 41)
        self.assertEqual(params.c_rct(0.5, alpha_log2=30), 61)

    def test_apt_tail_brackets_the_cutoff(self):
        # The cutoff is the SMALLEST C with Pr(X >= C) <= alpha, so C-1 must
        # exceed alpha. This is the property, not the value.
        from decimal import Decimal
        w, alpha_log2 = params.W_APT, params.ALPHA_LOG2
        alpha = Decimal(2) ** -alpha_log2
        for h in (0.3, 0.5, 1.0):
            c = params.c_apt(h, w, alpha_log2)
            p = Decimal(2) ** Decimal(str(-h))
            self.assertLessEqual(params.binomial_upper_tail(w, p, c), alpha)
            self.assertGreater(params.binomial_upper_tail(w, p, c - 1), alpha)

    def test_cutoffs_are_monotone_in_h(self):
        grid = [0.1, 0.2, 0.3, 0.4, 0.5, 0.7, 1.0]
        rct = [params.c_rct(h) for h in grid]
        apt = [params.c_apt(h) for h in grid]
        self.assertEqual(rct, sorted(rct, reverse=True))
        self.assertEqual(apt, sorted(apt, reverse=True))

    def test_apt_degeneracy_floor_is_exact(self):
        floor = params.apt_degeneracy_floor()
        self.assertAlmostEqual(floor, 40 / 1024, places=12)
        self.assertIsNone(params.c_apt(floor - 0.001))
        self.assertIsNotNone(params.c_apt(floor + 0.001))

    def test_design_target_is_clear_of_the_degeneracy_floor(self):
        # DR-0004 §2.4: the risk is that a measured H lands near the floor.
        self.assertGreater(params.H_DESIGN, 10 * params.apt_degeneracy_floor())
        self.assertLess(params.C_APT, params.W_APT - 100)


class TestConditioner(unittest.TestCase):

    def test_matches_polynomial_long_division(self):
        rng = random.Random(99)
        for _ in range(8):
            bits = [rng.getrandbits(1) for _ in range(params.COND_BLOCK_BITS)]
            cond = Crc32Conditioner()
            words = [w for w in (cond.push(b) for b in bits) if w is not None]
            self.assertEqual(len(words), 1)
            self.assertEqual(words[0], crc32_polynomial_remainder(bits))

    def test_polynomial_is_really_crc32(self):
        rng = random.Random(100)
        for n in (0, 1, 7, 32, 100):
            data = bytes(rng.getrandbits(8) for _ in range(n))
            bits = [(byte >> i) & 1 for byte in data for i in range(8)]
            got = bit_reverse32(lfsr_over_bits(bits)) ^ 0xFFFFFFFF
            self.assertEqual(got, zlib.crc32(data) & 0xFFFFFFFF)

    def test_emits_one_word_per_block_and_nothing_between(self):
        cond = Crc32Conditioner()
        out = [cond.push(1) for _ in range(3 * params.COND_BLOCK_BITS)]
        emitted = [i for i, w in enumerate(out) if w is not None]
        self.assertEqual(emitted, [params.COND_BLOCK_BITS - 1,
                                   2 * params.COND_BLOCK_BITS - 1,
                                   3 * params.COND_BLOCK_BITS - 1])

    def test_reset_discards_a_partial_block(self):
        bits = healthy(params.COND_BLOCK_BITS, seed=5)
        cond = Crc32Conditioner()
        for b in bits[:57]:
            cond.push(b)
        cond.reset()
        words = [w for w in (cond.push(b) for b in bits) if w is not None]
        ref = Crc32Conditioner()
        expect = [w for w in (ref.push(b) for b in bits) if w is not None]
        self.assertEqual(words, expect)


class TestHealthTests(unittest.TestCase):

    def test_rct_trips_exactly_at_the_cutoff(self):
        rct = RepetitionCountTest(params.C_RCT)
        for i in range(params.C_RCT - 1):
            self.assertFalse(rct.update(1), f"tripped early at {i + 1}")
        self.assertTrue(rct.update(1))

    def test_rct_run_restarts_on_a_change(self):
        rct = RepetitionCountTest(params.C_RCT)
        for _ in range(params.C_RCT - 1):
            rct.update(1)
        self.assertFalse(rct.update(0))
        for _ in range(params.C_RCT - 2):
            self.assertFalse(rct.update(0))
        self.assertTrue(rct.update(0))

    def test_rct_never_trips_on_alternating(self):
        rct = RepetitionCountTest(params.C_RCT)
        for i in range(10_000):
            self.assertFalse(rct.update(i & 1))

    def test_apt_decides_only_on_a_window_boundary(self):
        apt = AdaptiveProportionTest(params.W_APT, params.C_APT)
        results = [apt.update(1) for _ in range(params.W_APT)]
        self.assertTrue(results[-1])
        self.assertFalse(any(results[:-1]))

    def test_apt_passes_a_balanced_window(self):
        apt = AdaptiveProportionTest(params.W_APT, params.C_APT)
        for i in range(4 * params.W_APT):
            self.assertFalse(apt.update(i & 1))

    def test_apt_cutoff_is_the_boundary(self):
        # exactly C_APT-1 matches passes; exactly C_APT fails.
        for matches, expect_fail in ((params.C_APT - 1, False),
                                     (params.C_APT, True)):
            apt = AdaptiveProportionTest(params.W_APT, params.C_APT)
            seq = [1] * matches + [0] * (params.W_APT - matches)
            fails = [apt.update(b) for b in seq]
            self.assertEqual(fails[-1], expect_fail, f"matches={matches}")

    def test_startup_completes_at_the_specified_length(self):
        mon = HealthMonitor()
        bits = healthy(params.STARTUP_SAMPLES)
        for bit in bits[:-1]:
            mon.update(bit)
            self.assertFalse(mon.startup_done)
            self.assertTrue(mon.gated)
        mon.update(bits[-1])
        self.assertTrue(mon.startup_done)
        self.assertFalse(mon.gated)

    def test_alarm_is_sticky_and_write_one_to_clear(self):
        mon = HealthMonitor()
        for bit in healthy(params.STARTUP_SAMPLES):
            mon.update(bit)
        self.assertFalse(mon.gated)
        for _ in range(params.C_RCT):
            mon.update(1)
        self.assertTrue(mon.alarm_rct)
        self.assertTrue(mon.gated)
        # a healthy stream alone does not clear it
        for bit in healthy(2 * params.STARTUP_SAMPLES, seed=7):
            mon.update(bit)
        self.assertTrue(mon.alarm_rct)
        self.assertTrue(mon.gated)
        mon.clear_alarm(rm.AL_MASK)
        self.assertFalse(mon.alarm)
        self.assertFalse(mon.gated)


class TestRegisterInterface(unittest.TestCase):

    def enabled_dut(self, conditioned: bool = False) -> TrngDigital:
        dut = TrngDigital()
        dut.write(rm.CTRL, rm.CTRL_EN | (rm.CTRL_OUT_MODE if conditioned else 0))
        return dut

    def feed(self, dut: TrngDigital, bits) -> None:
        for bit in bits:
            dut.cycle(raw_bit=bit, raw_valid=1)

    def test_identification_and_parameter_registers(self):
        dut = TrngDigital()
        self.assertEqual(dut.read(rm.ID), rm.ID_VALUE)
        self.assertEqual(dut.read(rm.HT_RCT_CUTOFF), params.C_RCT)
        self.assertEqual(dut.read(rm.HT_APT_CUTOFF), params.C_APT)
        self.assertEqual(dut.read(rm.HT_APT_WINDOW), params.W_APT)
        self.assertEqual(dut.read(rm.HT_STARTUP), params.STARTUP_SAMPLES)
        self.assertEqual(dut.read(rm.HT_COND_BLOCK), params.COND_BLOCK_BITS)

    def test_disabled_block_consumes_nothing(self):
        dut = TrngDigital()
        self.feed(dut, healthy(4096))
        self.assertEqual(dut.read(rm.STATUS) & rm.ST_STARTUP_DONE, 0)
        self.assertEqual(dut.raw_fifo.level, 0)

    def test_raw_word_packing_is_lsb_first(self):
        dut = self.enabled_dut()
        pattern = [1, 0, 1, 1] + [0] * 28          # 0b1101 -> 0x0000000D
        self.feed(dut, pattern)
        self.assertEqual(dut.read(rm.RAW_DATA), 0x0000000D)

    def test_conditioned_word_is_the_crc_of_the_bits_that_produced_it(self):
        dut = self.enabled_dut(conditioned=True)
        self.feed(dut, healthy(params.STARTUP_SAMPLES))     # clear the gate
        block = healthy(params.COND_BLOCK_BITS, seed=42)
        self.feed(dut, block)
        self.assertEqual(dut.read(rm.DATA), crc32_polynomial_remainder(block))

    def test_conditioned_path_is_gated_until_startup_completes(self):
        dut = self.enabled_dut(conditioned=True)
        self.feed(dut, healthy(params.STARTUP_SAMPLES - 1))
        self.assertTrue(dut.read(rm.STATUS) & rm.ST_GATED)
        self.assertEqual(dut.read(rm.DATA), 0)

    def test_raw_path_is_never_gated(self):
        dut = self.enabled_dut()
        self.feed(dut, [1] * (params.C_RCT + 3 * params.WORD_BITS))
        status = dut.read(rm.STATUS)
        self.assertTrue(status & rm.ST_GATED)
        self.assertTrue(status & rm.ST_ALARM)
        self.assertTrue(status & rm.ST_RAW_FIFO_VALID)
        self.assertNotEqual(dut.read(rm.RAW_DATA), 0)   # stuck-at-1 -> 0xFFFFFFFF
        self.assertEqual(dut.read(rm.DATA), 0)

    def test_alarm_register_is_write_one_to_clear(self):
        dut = self.enabled_dut()
        self.feed(dut, [1] * params.C_RCT)
        # A trip inside the start-up window raises BOTH bits: the RCT bit
        # says which test failed, the START-UP bit says the block never
        # reached a state where conditioned output was permissible.
        self.assertEqual(dut.read(rm.ALARM), rm.AL_RCT | rm.AL_STARTUP)
        dut.write(rm.ALARM, rm.AL_APT)          # clearing a different bit
        self.assertEqual(dut.read(rm.ALARM), rm.AL_RCT | rm.AL_STARTUP)
        dut.write(rm.ALARM, rm.AL_RCT)
        self.assertEqual(dut.read(rm.ALARM), rm.AL_STARTUP)
        dut.write(rm.ALARM, rm.AL_MASK)
        self.assertEqual(dut.read(rm.ALARM), 0)

    def test_alarm_clear_on_the_trip_edge_keeps_the_flag(self):
        # The write lands after the same-edge health update and must not
        # erase the failure it would have acknowledged (#1003).
        dut = self.enabled_dut()
        self.feed(dut, [(i & 1) for i in range(params.STARTUP_SAMPLES)])
        self.feed(dut, [0] * (params.C_RCT - 1))
        self.assertEqual(dut.observe()["alarm"], 0)
        dut.cycle(raw_bit=0, raw_valid=1, addr=rm.ALARM, we=1, wdata=rm.AL_RCT)
        self.assertEqual(dut.observe()["alarm"], 1)
        self.assertEqual(dut.read(rm.ALARM), rm.AL_RCT)
        dut.write(rm.ALARM, rm.AL_RCT)                  # any later edge: clears
        self.assertEqual(dut.observe()["alarm"], 0)
        self.assertEqual(dut.read(rm.ALARM), 0)

    def test_mid_run_trip_raises_only_the_failing_test_bit(self):
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.STARTUP_SAMPLES))   # start-up passes
        self.feed(dut, [1] * params.C_RCT)                # then trip
        self.assertEqual(dut.read(rm.ALARM), rm.AL_RCT)

    def test_mode_switch_flushes_both_paths(self):
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.STARTUP_SAMPLES + 2 * params.COND_BLOCK_BITS))
        self.assertTrue(dut.raw_fifo.level > 0 and dut.cond_fifo.level > 0)
        dut.write(rm.CTRL, rm.CTRL_EN | rm.CTRL_OUT_MODE)
        self.assertEqual(dut.raw_fifo.level, 0)
        self.assertEqual(dut.cond_fifo.level, 0)
        self.assertEqual(dut.cond.count, 0)
        self.assertEqual(dut.cond.state, params.CRC32_INIT)

    def test_gate_flushes_the_conditioned_path_but_not_the_raw_one(self):
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS))
        self.assertTrue(dut.cond_fifo.level > 0)
        raw_level = dut.raw_fifo.level
        self.feed(dut, [1] * params.C_RCT)      # trip
        self.assertEqual(dut.cond_fifo.level, 0)
        self.assertGreaterEqual(dut.raw_fifo.level, raw_level)

    def test_streaming_port_follows_out_mode(self):
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS))
        obs = dut.observe()
        self.assertEqual(obs["out_valid"], 1)
        self.assertEqual(obs["out_data"], dut.raw_fifo.head)
        # a stream pop removes exactly one word
        level = dut.raw_fifo.level
        dut.cycle(out_ready=1)
        self.assertEqual(dut.raw_fifo.level, level - 1)

    def test_soft_reset_clears_the_datapath_but_not_the_mode(self):
        dut = self.enabled_dut(conditioned=True)
        self.feed(dut, healthy(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS))
        dut.write(rm.CTRL, rm.CTRL_EN | rm.CTRL_OUT_MODE | rm.CTRL_SOFT_RST)
        self.assertEqual(dut.ctrl, rm.CTRL_EN | rm.CTRL_OUT_MODE)
        self.assertFalse(dut.health.startup_done)
        self.assertEqual(dut.cond_fifo.level, 0)
        self.assertEqual(dut.raw_fifo.level, 0)

    def test_fifo_overflow_is_reported_not_hidden(self):
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.WORD_BITS * (params.FIFO_DEPTH + 2)))
        self.assertTrue(dut.read(rm.STATUS) & rm.ST_RAW_OVF)
        self.assertEqual(dut.raw_fifo.level, params.FIFO_DEPTH)


    def test_production_depth_is_two_words_per_path(self):
        self.assertEqual(params.FIFO_DEPTH, 2)
        dut = TrngDigital()
        self.assertEqual(dut.raw_fifo.depth, 2)
        self.assertEqual(dut.cond_fifo.depth, 2)

    def _level(self, dut, path):
        shift = rm.ST_RAW_LEVEL_SHIFT if path == "raw" else rm.ST_COND_LEVEL_SHIFT
        return (dut.read(rm.STATUS) >> shift) & 0xF

    def _check_two_word_path(self, path):
        conditioned = path == "cond"
        dut = self.enabled_dut(conditioned=conditioned)
        reg = rm.DATA if conditioned else rm.RAW_DATA
        ovf = rm.ST_COND_OVF if conditioned else rm.ST_RAW_OVF
        if conditioned:
            self.feed(dut, healthy(params.STARTUP_SAMPLES))   # clear the gate
            nbits = params.COND_BLOCK_BITS
            blocks = [healthy(nbits, seed=s) for s in (11, 22, 33, 44)]
            words = [crc32_polynomial_remainder(b) for b in blocks]
        else:
            nbits = params.WORD_BITS
            blocks = [[(w >> k) & 1 for k in range(32)]
                      for w in (0xA5A5A5A5, 0x0F0F1234, 0xDEADBEEF, 0x13579BDF)]
            words = [0xA5A5A5A5, 0x0F0F1234, 0xDEADBEEF, 0x13579BDF]
        self.assertEqual(self._level(dut, path), 0)
        self.feed(dut, blocks[0])
        self.assertEqual(self._level(dut, path), 1)
        self.feed(dut, blocks[1])
        self.assertEqual(self._level(dut, path), 2)
        self.assertEqual(dut.read(rm.STATUS) & ovf, 0)
        # A third arrival at full drops the incoming word, keeps both queued.
        self.feed(dut, blocks[2])
        self.assertEqual(self._level(dut, path), 2)
        self.assertTrue(dut.read(rm.STATUS) & ovf)
        self.assertEqual(dut.read(reg), words[0])
        self.assertEqual(self._level(dut, path), 1)
        self.assertEqual(dut.read(reg), words[1])
        self.assertEqual(self._level(dut, path), 0)
        self.assertEqual(dut.read(reg), 0)
        self.assertTrue(dut.read(rm.STATUS) & ovf)         # sticky
        # Refill after draining.
        self.feed(dut, blocks[3])
        self.assertEqual(self._level(dut, path), 1)
        self.assertEqual(dut.read(reg), words[3])

    def test_raw_path_two_words_third_dropped(self):
        self._check_two_word_path("raw")

    def test_conditioned_path_two_words_third_dropped(self):
        self._check_two_word_path("cond")


# Issue #909: an always-ready receiver on the streaming port. The words it
# must see are derived from the input bits alone -- LSB-first packing for raw,
# crc32_polynomial_remainder() per 256-bit post-start-up block for conditioned
# -- never from the model's own FIFO or stream-pop state, which is the logic
# under test.
STREAM_SEED = 20260905
STREAM_RAW_WORDS = [0xBA463973, 0x94769F5B, 0xBD70D1A4]
STREAM_COND_WORDS = [0x5118E124, 0x93D29317, 0xC0ACF36B]
FIFO_LEVELS = (0xF << rm.ST_RAW_LEVEL_SHIFT) | (0xF << rm.ST_COND_LEVEL_SHIFT)
# Issue #1002: the equivalence program induces an RCT trip with the receiver
# ready, with and without a coincident DATA read. The gate flush on that edge
# discards every waiting conditioned word, so neither phase holds a handshake.
TRIP_EDGE_PHASES = ("no stream transfer on the RCT trip edge, with a DATA read (#1002)",
                    "no stream transfer on the RCT trip edge, receiver ready (#1002)")


def stream_stimulus(conditioned: bool) -> tuple[list[tuple], list[int]]:
    """CTRL write, ``out_ready`` held high over every sampled bit and the one
    idle cycle that follows (the last word completes on the final sample's
    edge and is taken in that idle cycle)."""
    rng = random.Random(STREAM_SEED)
    n = (params.STARTUP_SAMPLES + len(STREAM_COND_WORDS) * params.COND_BLOCK_BITS
         if conditioned else len(STREAM_RAW_WORDS) * params.WORD_BITS)
    bits = [rng.getrandbits(1) for _ in range(n)]
    ctrl = rm.CTRL_EN | (rm.CTRL_OUT_MODE if conditioned else 0)
    cycles = [(0, 0, rm.CTRL, 1, 0, ctrl, 1)]
    cycles += [(bit, 1, 0, 0, 0, 0, 1) for bit in bits]
    cycles.append((0, 0, 0, 0, 0, 0, 1))
    return cycles, bits


def words_from_bits(bits: list[int], conditioned: bool) -> list[int]:
    """The three words the receiver must see, in transfer order, from the bits."""
    if conditioned:
        post = bits[params.STARTUP_SAMPLES:]
        return [crc32_polynomial_remainder(
            post[i * params.COND_BLOCK_BITS:(i + 1) * params.COND_BLOCK_BITS])
            for i in range(len(STREAM_COND_WORDS))]
    return [sum(bit << i for i, bit in enumerate(
        bits[k * params.WORD_BITS:(k + 1) * params.WORD_BITS]))
        for k in range(len(STREAM_RAW_WORDS))]


def received(trace: list[str], cycles: list[tuple]) -> list[int]:
    """A receiver's view of a co-simulation trace: ``out_data`` on every cycle
    whose start-of-cycle ``out_valid`` and whose ``out_ready`` input are both
    high, i.e. every completed valid/ready handshake."""
    return [int(line.split()[2], 16)
            for line, c in zip(trace, cycles, strict=True)
            if int(line.split()[1]) and c[6]]


def model_and_rtl_traces(case, cycles: list[tuple]):
    """The model trace, then the RTL trace (``case`` skips without a simulator)."""
    yield "model", rtl_cosim.model_trace(cycles)
    if not IVERILOG:
        case.skipTest("iverilog/vvp required for the RTL trace")
    with tempfile.TemporaryDirectory() as td:
        trace, _ = rtl_cosim.rtl_trace(cycles, Path(td))
    yield "RTL", trace


class TestAlwaysReadyStreamingReceiver(unittest.TestCase):
    """Issue #909: a word completed this cycle is visible before it can be popped."""

    PATHS = ((False, STREAM_RAW_WORDS), (True, STREAM_COND_WORDS))

    def test_expected_words_come_from_the_input_bits(self):
        # The constants are the issue's reproduction values; re-deriving them
        # from the seeded bits pins the seed and the packing / CRC rules the
        # receiver regression rests on.
        for conditioned, expected in self.PATHS:
            _, bits = stream_stimulus(conditioned)
            self.assertEqual(words_from_bits(bits, conditioned), expected,
                             "conditioned" if conditioned else "raw")

    def test_model_streams_every_word_to_an_always_ready_receiver(self):
        for conditioned, expected in self.PATHS:
            with self.subTest(path="conditioned" if conditioned else "raw"):
                cycles, _ = stream_stimulus(conditioned)
                trace = rtl_cosim.model_trace(cycles)
                self.assertEqual(received(trace, cycles), expected)
        # the conditioned run cleared start-up and never raised an alarm
        self.assertEqual(trace[-1].split()[3:], ["0", "0", "1"])

    @unittest.skipUnless(IVERILOG, "iverilog/vvp not installed: RTL stream check NOT run")
    def test_rtl_streams_every_word_to_an_always_ready_receiver(self):
        for conditioned, expected in self.PATHS:
            with self.subTest(path="conditioned" if conditioned else "raw"):
                cycles, _ = stream_stimulus(conditioned)
                with tempfile.TemporaryDirectory() as td:
                    trace, _ = rtl_cosim.rtl_trace(cycles, Path(td))
                self.assertEqual(received(trace, cycles), expected)
                self.assertEqual(trace, rtl_cosim.model_trace(cycles))

    @unittest.skipUnless(IVERILOG, "iverilog/vvp required for RTL register reads")
    def test_gated_rtl_returns_raw_words_and_blocks_conditioned_reads(self):
        cycles, phases = rtl_cosim.build_program(rtl_cosim.DEFAULT_SEED)
        start, end = next((s, e) for name, s, e in phases
                          if name == "gated: DATA blocked, RAW_DATA still readable")
        with tempfile.TemporaryDirectory() as td:
            trace, _ = rtl_cosim.rtl_trace(cycles[:end], Path(td))
        reads = {rm.RAW_DATA: [], rm.DATA: []}
        for i in range(start, end):
            addr, _, re = cycles[i][2:5]
            if re and addr in reads:
                self.assertEqual(trace[i].split()[4], "1")
                # The bus registers the read result at the rising edge.
                reads[addr].append(int(trace[i + 1].split()[0], 16))
        self.assertEqual(len(reads[rm.RAW_DATA]), 4)
        self.assertTrue(any(reads[rm.RAW_DATA]))
        self.assertEqual(reads[rm.DATA], [0] * 4)

    def test_directed_program_streams_through_each_coincident_flush(self):
        # The equivalence program's #909 flush phases only mean something if
        # the transfer really does coincide with the flush; pin that, per
        # phase.
        cycles, phases = rtl_cosim.build_program(rtl_cosim.DEFAULT_SEED)
        trace = rtl_cosim.model_trace(cycles)
        handshakes = {i for i, line in enumerate(trace)
                      if int(line.split()[1]) and cycles[i][6]}

        def handshakes_in(name):
            start, end = next((s, e) for n, s, e in phases if n == name)
            return sorted(i for i in handshakes if start <= i < end)

        always = "always-ready receiver, conditioned FIFO starting empty (#909)"
        self.assertEqual(len(handshakes_in(always)), 3)
        for name in ("stream transfer in the same cycle as an OUT_MODE switch (#909)",
                     "stream transfer in the same cycle as SOFT_RST (#909)"):
            with self.subTest(phase=name):
                (cycle,) = handshakes_in(name)
                c = cycles[cycle]
                self.assertEqual((c[0], c[1], c[3]), (0, 0, 1))

    def test_directed_program_counts_no_transfer_on_the_gate_flush_edge(self):
        # The #1002 phases only mean something if a word is waiting and the
        # receiver really is ready on the tripping edge; there the conditioned
        # stream shows no valid from that edge on, and the phase holds no
        # handshake.
        cycles, phases = rtl_cosim.build_program(rtl_cosim.DEFAULT_SEED)
        trace = rtl_cosim.model_trace(cycles)
        for name in TRIP_EDGE_PHASES:
            with self.subTest(phase=name):
                start, end = next((s, e) for n, s, e in phases if n == name)
                valid = [int(line.split()[1]) for line in trace[start:end]]
                ready = [i - start for i in range(start, end) if cycles[i][6]]
                self.assertEqual(len(ready), 2)          # the tripping edge, then the cycle after
                trip = ready[0]
                self.assertEqual(cycles[start + trip][:2], (1, 1))
                self.assertEqual(valid[trip - 1], 1)     # a word was waiting, receiver not ready
                self.assertEqual(valid[trip:], [0] * (end - start - trip))
                # alarm clear before the edge, raised after it
                self.assertEqual((trace[start + trip].split()[3], trace[start + trip + 1].split()[3]),
                                 ("0", "1"))
                self.assertFalse(any(v and c[6] for v, c in zip(valid, cycles[start:end])))


class TestHealthTripEdge(unittest.TestCase):
    """Issue #1002: on the edge that trips a health test the conditioned
    stream shows no valid, with or without a coincident ``DATA`` read, so
    the receiver counts nothing; the raw stream still transfers there."""

    ID_WORD = f"{rm.ID_VALUE:08x}"

    @staticmethod
    def bits(health_test: str) -> tuple[list[int], int]:
        """``(bits, trip_bit)``: the start-up test passes, the first word
        queues on each path, then the run-up to the trip. The receiver is not
        ready throughout, and the returned ``trip_bit`` is the sample that
        trips."""
        startup = [i & 1 for i in range(params.STARTUP_SAMPLES)]
        if health_test == "rct":
            # alternating bits complete the first conditioned word; 80 zeros
            # leave RCT one short, so the next zero trips
            return (startup + [(i & 1) for i in range(params.COND_BLOCK_BITS)]
                    + [0] * (params.C_RCT - 1)), 0
        # apt: window 1 was the start-up test. Window 2 takes the first
        # conditioned word's bits (reference 1), then enough matches -- a 0
        # every 40th sample keeps RCT quiet -- for the verdict on the last
        # sample, a 1, to trip
        body = [1] + [(i & 1) for i in range(1, params.COND_BLOCK_BITS)]
        assert params.STARTUP_SAMPLES == params.W_APT
        rest = [0 if (i % 40 == 39) else 1 for i in range(params.W_APT - 1 - len(body))]
        return startup + body + rest, 1

    def stimulus(self, health_test, conditioned, data_read):
        """``(cycles, trip index)`` for one case."""
        bits, trip_bit = self.bits(health_test)
        ctrl = rm.CTRL_EN | (rm.CTRL_OUT_MODE if conditioned else 0)
        cycles = [(0, 0, rm.CTRL, 1, 0, ctrl, 0)]
        cycles += [(b, 1, 0, 0, 0, 0, 0) for b in bits]
        cycles += [(0, 0, rm.ID, 0, 1, 0, 0)]               # prime the readback with ID
        # the tripping sample: the receiver is ready, with or without a DATA read
        cycles += [(trip_bit, 1, rm.DATA if data_read else 0, 0, int(data_read), 0, 1)]
        cycles += [(0, 0, rm.ALARM, 0, 1, 0, 0), (0, 0, 0, 0, 0, 0, 0)]
        return cycles, len(cycles) - 3

    def _check(self, health_test, conditioned, data_read):
        cycles, trip = self.stimulus(health_test, conditioned, data_read)
        alarm_bit = {"rct": rm.AL_RCT, "apt": rm.AL_APT}[health_test]
        # the first raw word, LSB-first (the raw FIFO is never gated, so it
        # filled during start-up and overflowed; its head is still word 0)
        raw_word = sum(c[0] << i for i, c in enumerate(cycles[1:params.WORD_BITS + 1]))
        expected_after = "00000000" if data_read else self.ID_WORD
        traces = []
        for implementation, trace in model_and_rtl_traces(self, cycles):
            with self.subTest(implementation=implementation):
                traces.append(trace)
                before = trace[trip].split()
                after = trace[trip + 1].split()
                self.assertEqual(before[0], self.ID_WORD)       # the readback was primed
                self.assertEqual(before[3:], ["0", "0", "1"])   # alarm clear, ungated, started up
                self.assertEqual(after[3:5], ["1", "1"])        # alarm raised, gated by the edge
                self.assertEqual(trace[-1].split()[0], f"{alarm_bit:08x}")
                if conditioned:
                    # no valid on the edge: the flush discards every waiting word
                    self.assertEqual(before[1], "0")
                    self.assertEqual(after[1], "0")
                    self.assertEqual(received(trace, cycles), [])
                else:
                    # the raw path is never gated: the receiver takes the head word
                    self.assertEqual(before[1:3], ["1", f"{raw_word:08x}"])
                    self.assertEqual(received(trace, cycles), [raw_word])
                # a DATA read on that edge returned 0, not the word nor a stale value
                self.assertEqual(after[0], expected_after)
        self.assertEqual(traces[0], traces[1])

    def test_trip_preview_only_when_it_can_change_stream_valid(self):
        dut = TrngDigital()
        dut.write(rm.CTRL, rm.CTRL_EN | rm.CTRL_OUT_MODE)
        bits, trip_bit = self.bits("rct")
        first_word_edge = params.STARTUP_SAMPLES + params.COND_BLOCK_BITS
        with patch.object(dut, "_trips_this_edge", wraps=dut._trips_this_edge) as preview:
            for bit in bits[:first_word_edge]:
                dut.cycle(raw_bit=bit, raw_valid=1)
            self.assertEqual(preview.call_count, 0, "the FIFO was empty before each edge")

        for bit in bits[first_word_edge:]:
            dut.cycle(raw_bit=bit, raw_valid=1)
        self.assertEqual(dut.cond_fifo.level, 1)
        self.assertEqual(dut.observe(raw_bit=1 - trip_bit, raw_valid=1)["out_valid"], 1)

        with patch.object(dut, "_trips_this_edge", wraps=dut._trips_this_edge) as preview:
            self.assertEqual(dut.observe(raw_bit=trip_bit, raw_valid=1)["out_valid"], 0)
            preview.assert_called_once_with(trip_bit, 1)
        with patch.object(dut, "_trips_this_edge", wraps=dut._trips_this_edge) as preview:
            obs = dut.observe(addr=rm.DATA, re=1, raw_bit=trip_bit, raw_valid=1)
            self.assertEqual(obs["out_valid"], 0)
            preview.assert_not_called()

    def test_conditioned_stream_counts_no_transfer_on_the_trip_edge(self):
        for health_test in ("rct", "apt"):
            for data_read in (True, False):
                with self.subTest(health_test=health_test, data_read=data_read):
                    self._check(health_test, True, data_read)

    def test_raw_stream_still_transfers_on_the_trip_edge(self):
        for health_test in ("rct", "apt"):
            for data_read in (True, False):
                with self.subTest(health_test=health_test, data_read=data_read):
                    self._check(health_test, False, data_read)


class TestStreamPopQualification(unittest.TestCase):
    """The stream pop is qualified by the port as the receiver saw it before
    the edge, and only takes a word that is still there."""

    def enabled_dut(self, conditioned: bool = False) -> TrngDigital:
        dut = TrngDigital()
        dut.write(rm.CTRL, rm.CTRL_EN | (rm.CTRL_OUT_MODE if conditioned else 0))
        return dut

    def feed(self, dut: TrngDigital, bits) -> None:
        for bit in bits:
            dut.cycle(raw_bit=bit, raw_valid=1)

    def levels(self, dut: TrngDigital) -> tuple[int, int]:
        return dut.raw_fifo.level, dut.cond_fifo.level

    def test_a_word_completed_this_cycle_is_visible_only_from_the_next_cycle(self):
        dut = self.enabled_dut()
        for bit in healthy(params.WORD_BITS - 1):
            dut.cycle(raw_bit=bit, raw_valid=1, out_ready=1)
        self.assertEqual(self.levels(dut), (0, 0))
        dut.cycle(raw_bit=1, raw_valid=1, out_ready=1)       # completes the word
        self.assertEqual(self.levels(dut), (1, 0))           # still queued behind the edge
        self.assertEqual(dut.observe()["out_valid"], 1)
        dut.cycle(out_ready=1)                               # the receiver takes it
        self.assertEqual(self.levels(dut), (0, 0))
        self.assertEqual(dut.observe()["out_valid"], 0)

    def test_register_read_of_the_same_fifo_owns_the_word_raw(self):
        dut = self.enabled_dut()
        bits = healthy(2 * params.WORD_BITS)
        self.feed(dut, bits)                                # A then B queued
        self.assertEqual(self.levels(dut), (2, 0))
        a = sum(bit << i for i, bit in enumerate(bits[:params.WORD_BITS]))
        b = sum(bit << i for i, bit in enumerate(bits[params.WORD_BITS:]))
        obs = dut.cycle(addr=rm.RAW_DATA, re=1, out_ready=1)
        self.assertEqual(obs["out_valid"], 0)               # no handshake on that edge
        self.assertEqual(dut.observe()["bus_rdata"], a)     # the register got A
        self.assertEqual(self.levels(dut), (1, 0))          # one dequeue, not two
        obs = dut.cycle(out_ready=1)
        self.assertEqual((obs["out_valid"], obs["out_data"]), (1, b))
        self.assertEqual(self.levels(dut), (0, 0))          # the stream got B exactly once
        self.assertEqual(dut.cycle(out_ready=1)["out_valid"], 0)

    def test_register_read_of_the_same_fifo_owns_the_word_conditioned(self):
        dut = self.enabled_dut(conditioned=True)
        self.feed(dut, healthy(params.STARTUP_SAMPLES + 2 * params.COND_BLOCK_BITS))
        self.assertEqual(self.levels(dut)[1], 2)
        a, b = dut.cond_fifo.items[0], dut.cond_fifo.items[1]
        obs = dut.cycle(addr=rm.DATA, re=1, out_ready=1)
        self.assertEqual(obs["out_valid"], 0)
        self.assertEqual(dut.observe()["bus_rdata"], a)
        self.assertEqual(self.levels(dut)[1], 1)
        obs = dut.cycle(out_ready=1)
        self.assertEqual(obs["out_valid"], 1)
        self.assertEqual(obs["out_data"], b)
        self.assertEqual(self.levels(dut)[1], 0)
        self.assertEqual(dut.cycle(out_ready=1)["out_valid"], 0)

    def test_a_single_queued_word_is_delivered_once_on_a_collision(self):
        for conditioned, addr in ((False, rm.RAW_DATA), (True, rm.DATA)):
            with self.subTest(conditioned=conditioned):
                dut = self.enabled_dut(conditioned=conditioned)
                if conditioned:
                    self.feed(dut, healthy(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS))
                else:
                    self.feed(dut, healthy(params.WORD_BITS))
                self.assertEqual(dut.observe()["out_valid"], 1)
                word = dut.observe()["out_data"]
                self.assertEqual(dut.cycle(addr=addr, re=1, out_ready=1)["out_valid"], 0)
                self.assertEqual(dut.observe()["bus_rdata"], word)
                self.assertEqual(dut.cycle(out_ready=1)["out_valid"], 0)   # not delivered twice

    def test_a_read_that_does_not_pop_the_selected_fifo_does_not_claim_its_word(self):
        # DATA while the raw stream is selected, and a STATUS read, do not pop
        # the selected FIFO: the receiver keeps its handshake. (The health-trip
        # edge, where DATA returns 0 and the conditioned stream shows no
        # valid, is covered by TestHealthTripEdge.)
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.WORD_BITS))
        obs = dut.cycle(addr=rm.DATA, re=1, out_ready=1)    # DATA while raw is selected
        self.assertEqual(obs["out_valid"], 1)
        self.assertEqual(self.levels(dut), (0, 0))          # the stream took it
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.WORD_BITS))
        obs = dut.cycle(addr=rm.STATUS, re=1, out_ready=1)  # a non-popping read
        self.assertEqual(obs["out_valid"], 1)

    def test_register_read_of_the_other_path_does_not_block_the_stream_pop(self):
        dut = self.enabled_dut(conditioned=True)
        self.feed(dut, healthy(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS))
        before = self.levels(dut)
        self.assertEqual(before[1], 1)
        dut.cycle(addr=rm.RAW_DATA, re=1, out_ready=1)
        self.assertEqual(self.levels(dut), (before[0] - 1, 0))

    def test_mode_switch_in_the_same_cycle_as_a_stream_transfer_leaves_both_fifos_empty(self):
        dut = self.enabled_dut()
        self.feed(dut, healthy(params.WORD_BITS))
        self.assertEqual(dut.observe()["out_valid"], 1)
        dut.cycle(addr=rm.CTRL, we=1, wdata=rm.CTRL_EN | rm.CTRL_OUT_MODE, out_ready=1)
        self.assertEqual(self.levels(dut), (0, 0))
        self.assertEqual(dut.read(rm.STATUS) & FIFO_LEVELS, 0)
        self.assertEqual(dut.observe()["out_valid"], 0)

    def test_soft_reset_in_the_same_cycle_as_a_stream_transfer_leaves_both_fifos_empty(self):
        dut = self.enabled_dut(conditioned=True)
        self.feed(dut, healthy(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS))
        self.assertEqual(dut.observe()["out_valid"], 1)
        dut.cycle(addr=rm.CTRL, we=1,
                  wdata=rm.CTRL_EN | rm.CTRL_OUT_MODE | rm.CTRL_SOFT_RST, out_ready=1)
        self.assertEqual(self.levels(dut), (0, 0))
        self.assertEqual(dut.read(rm.STATUS) & FIFO_LEVELS, 0)
        self.assertEqual(dut.observe()["out_valid"], 0)

    def test_health_trip_edge_shows_no_stream_valid_and_empties_the_conditioned_fifo(self):
        dut = self.enabled_dut(conditioned=True)
        self.feed(dut, healthy(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS))
        self.feed(dut, [0] + [1] * (params.C_RCT - 1))
        self.assertEqual(self.levels(dut)[1], 1)
        self.assertFalse(dut.health.alarm)
        obs = dut.cycle(raw_bit=1, raw_valid=1, out_ready=1)  # the sample that trips RCT
        self.assertEqual(obs["out_valid"], 0)                 # no transfer on that edge (#1002)
        self.assertTrue(dut.health.alarm)
        self.assertEqual(dut.cond_fifo.level, 0)
        self.assertEqual(dut.read(rm.STATUS) & rm.ST_COND_FIFO_VALID, 0)
        self.assertEqual(dut.observe()["out_valid"], 0)


# Issue #1003: the issue's reproduction streams. ALTERNATING clears the
# start-up window and queues one conditioned word; APT_PATTERN is one APT
# window (200 x 00001, then 24 zeros: 824 matches against a 0 reference) that
# trips APT on its last bit and never RCT.
ALTERNATING = [i & 1 for i in range(params.STARTUP_SAMPLES + params.COND_BLOCK_BITS)]
APT_PATTERN = [0, 0, 0, 0, 1] * 200 + [0] * 24


def trip_edge_stimulus(bits: list[int], mask: int) -> list[tuple]:
    """CTRL = EN | OUT_MODE, the bits one per cycle with ``out_ready`` low and
    the ALARM write riding the last bit, then an ALARM read and an idle cycle:
    the last three rows are the trip edge, the pin in the cycle after it and
    the registered ALARM read."""
    ctrl = rm.CTRL_EN | rm.CTRL_OUT_MODE
    cycles = [(0, 0, rm.CTRL, 1, 0, ctrl, 0)]
    cycles += [(bit, 1, 0, 0, 0, 0, 0) for bit in bits[:-1]]
    cycles += [(bits[-1], 1, rm.ALARM, 1, 0, mask, 0),
               (0, 0, rm.ALARM, 0, 1, 0, 0),
               (0, 0, 0, 0, 0, 0, 0)]
    return cycles


class TestAlarmClearOnTheTripEdge(unittest.TestCase):
    """Issue #1003: a flag raised on an edge survives a write-1-to-clear of
    that bit on the same edge; the clear still works on every other edge."""

    # (case, bits, mask written on the last bit, ALARM afterwards, START-UP
    #  DONE before the edge)
    CASES = (
        ("running RCT", ALTERNATING + [0] * params.C_RCT, rm.AL_RCT, rm.AL_RCT, 1),
        ("running APT", ALTERNATING[:params.STARTUP_SAMPLES] + APT_PATTERN,
         rm.AL_APT, rm.AL_APT, 1),
        ("start-up RCT", [0] * params.C_RCT, rm.AL_STARTUP,
         rm.AL_RCT | rm.AL_STARTUP, 0),
        ("start-up RCT, mask 0x5", [0] * params.C_RCT, rm.AL_RCT | rm.AL_STARTUP,
         rm.AL_RCT | rm.AL_STARTUP, 0),
    )

    def _traces(self, cycles):
        """The model trace, then the RTL trace (skipped without a simulator)."""
        yield "model", rtl_cosim.model_trace(cycles)
        if not IVERILOG:
            self.skipTest("iverilog/vvp required for the RTL trace")
        with tempfile.TemporaryDirectory() as td:
            trace, _ = rtl_cosim.rtl_trace(cycles, Path(td))
        yield "RTL", trace

    def alarm_write_readback(self, cycles: list[tuple], mask: int,
                             bit: int | None = None) -> int:
        """Append an ALARM write (riding a sampled ``bit`` if given), the read
        that follows and an idle cycle. Returns the row whose ``bus_rdata``
        carries the register; the row before it shows the pin after the write."""
        sampled = bit is not None
        cycles.append((bit if sampled else 0, int(sampled), rm.ALARM, 1, 0, mask, 0))
        cycles.append((0, 0, rm.ALARM, 0, 1, 0, 0))
        cycles.append((0, 0, 0, 0, 0, 0, 0))
        return len(cycles) - 1

    def test_reproduction_streams_match_the_issue(self):
        self.assertEqual(len(ALTERNATING), 1280)
        self.assertEqual(ALTERNATING[0], 0)
        self.assertEqual(len(APT_PATTERN), params.W_APT)
        self.assertEqual(APT_PATTERN.count(0), params.C_APT)
        self.assertLessEqual(max(len(run) for run in "".join(map(str, APT_PATTERN)).split("1")),
                             params.C_RCT - 1)

    def test_a_flag_raised_on_the_edge_survives_a_simultaneous_clear(self):
        for case, bits, mask, expected, done_before in self.CASES:
            cycles = trip_edge_stimulus(bits, mask)
            trip = len(cycles) - 3
            traces = []
            for implementation, trace in self._traces(cycles):
                with self.subTest(case=case, implementation=implementation):
                    traces.append(trace)
                    self.assertEqual(trace[trip].split()[3], "0")            # clear before the edge
                    self.assertEqual(trace[trip + 1].split()[3], "1")        # the pin, right after it
                    self.assertEqual(trace[trip].split()[5], str(done_before))
                    self.assertEqual(trace[trip + 1].split()[5], "0")        # start-up (re-)armed
                    self.assertEqual(trace[trip + 2].split()[0], f"{expected:08x}")
            self.assertEqual(traces[0], traces[1])

    def test_ready_receiver_on_a_trip_with_a_simultaneous_clear(self):
        # Exercise both fixes on one edge with a word waiting on each path.
        for test, mask in (("rct", rm.AL_RCT), ("apt", rm.AL_APT)):
            bits, trip_bit = TestHealthTripEdge.bits(test)
            for conditioned in (False, True):
                cycles = trip_edge_stimulus(bits + [trip_bit], mask)
                if not conditioned:
                    cycles[0] = (0, 0, rm.CTRL, 1, 0, rm.CTRL_EN, 0)
                trip = len(cycles) - 3
                cycles[trip] = (*cycles[trip][:-1], 1)
                for implementation, trace in self._traces(cycles):
                    with self.subTest(test=test, conditioned=conditioned, implementation=implementation):
                        self.assertEqual(trace[trip].split()[1], "0" if conditioned else "1")
                        self.assertEqual(received(trace, cycles), [] if conditioned else [0xAAAAAAAA])
                        self.assertEqual(trace[trip + 1].split()[3:5], ["1", "1"])
                        self.assertEqual(int(trace[trip + 2].split()[0], 16), mask)

    def test_startup_clear_respects_the_mask_on_a_previously_latched_apt(self):
        # A running APT trip leaves APT sticky and re-arms start-up. The next
        # RCT trip raises RCT and START-UP under the same-edge clear.
        bits = ALTERNATING[:params.STARTUP_SAMPLES] + APT_PATTERN
        for mask, expected in ((rm.AL_RCT | rm.AL_STARTUP, rm.AL_MASK),
                               (rm.AL_MASK, rm.AL_RCT | rm.AL_STARTUP)):
            cycles = trip_edge_stimulus(bits, rm.AL_APT)
            apt = len(cycles) - 1
            cycles.extend([(0, 1, 0, 0, 0, 0, 0)] * (params.C_RCT - 1))
            rct = self.alarm_write_readback(cycles, mask, bit=0)
            for implementation, trace in self._traces(cycles):
                with self.subTest(mask=mask, implementation=implementation):
                    self.assertEqual(int(trace[apt].split()[0], 16), rm.AL_APT)
                    self.assertEqual(int(trace[rct].split()[0], 16), expected)

    def test_a_clear_still_removes_flags_that_did_not_trip_on_that_edge(self):
        cycles = [(0, 0, rm.CTRL, 1, 0, rm.CTRL_EN | rm.CTRL_OUT_MODE, 0)]
        cycles += [(bit, 1, 0, 0, 0, 0, 0) for bit in ALTERNATING + [0] * (params.C_RCT - 1)]
        rct = self.alarm_write_readback(cycles, rm.AL_RCT, bit=0)          # the running RCT trip
        # the APT pattern during the re-armed start-up window: APT and
        # START-UP trip under a clear of all three bits
        cycles += [(bit, 1, 0, 0, 0, 0, 0) for bit in APT_PATTERN[:-1]]
        apt = self.alarm_write_readback(cycles, rm.AL_MASK, bit=APT_PATTERN[-1])
        startup = self.alarm_write_readback(cycles, rm.AL_STARTUP)
        cleared = self.alarm_write_readback(cycles, rm.AL_APT)
        traces = []
        for implementation, trace in self._traces(cycles):
            with self.subTest(implementation=implementation):
                traces.append(trace)
                rows = (rct, apt, startup, cleared)
                self.assertEqual([trace[r].split()[0] for r in rows],
                                 ["00000001", "00000006", "00000002", "00000000"])
                self.assertEqual([trace[r - 1].split()[3] for r in rows], ["1", "1", "1", "0"])
        self.assertEqual(traces[0], traces[1])

    def test_a_retrip_on_the_clear_edge_keeps_the_flag_that_was_already_set(self):
        # The rule is per edge: RCT fails again under a clear of its bit, so
        # the old bit is not erased either, and START-UP joins it.
        cycles = [(0, 0, rm.CTRL, 1, 0, rm.CTRL_EN | rm.CTRL_OUT_MODE, 0)]
        cycles += [(bit, 1, 0, 0, 0, 0, 0) for bit in ALTERNATING + [0] * (params.C_RCT - 1)]
        self.alarm_write_readback(cycles, rm.AL_RCT, bit=0)                # 0x1 stands
        cycles += [(0, 1, 0, 0, 0, 0, 0) for _ in range(params.C_RCT - 1)]
        retrip = self.alarm_write_readback(cycles, rm.AL_RCT, bit=0)
        traces = []
        for implementation, trace in self._traces(cycles):
            with self.subTest(implementation=implementation):
                traces.append(trace)
                self.assertEqual(trace[retrip - 1].split()[3], "1")
                self.assertEqual(trace[retrip].split()[0], f"{rm.AL_RCT | rm.AL_STARTUP:08x}")
        self.assertEqual(traces[0], traces[1])

    def test_a_passing_start_up_alone_leaves_the_conditioned_path_gated(self):
        cycles = [(0, 0, rm.CTRL, 1, 0, rm.CTRL_EN | rm.CTRL_OUT_MODE, 0)]
        cycles += [(bit, 1, 0, 0, 0, 0, 0) for bit in ALTERNATING + [0] * (params.C_RCT - 1)]
        kept = self.alarm_write_readback(cycles, rm.AL_RCT, bit=0)         # the flag survives
        # a fresh window passes with the receiver ready throughout
        window = len(cycles)
        cycles += [(i & 1, 1, 0, 0, 0, 0, 1) for i in range(params.STARTUP_SAMPLES)]
        passed = len(cycles)
        cycles.append((0, 0, rm.DATA, 0, 1, 0, 1))                        # START-UP done, still gated
        cycles.append((0, 0, rm.ALARM, 1, 0, rm.AL_RCT, 0))               # the acknowledgement
        acked = len(cycles)
        # the first bits after it are the first the conditioner absorbs
        block = [(i & 1) for i in range(params.COND_BLOCK_BITS)]
        cycles += [(bit, 1, 0, 0, 0, 0, 0) for bit in block]
        cycles.append((0, 0, 0, 0, 0, 0, 0))                              # the word is visible
        cycles.append((0, 0, rm.DATA, 0, 1, 0, 0))
        cycles.append((0, 0, 0, 0, 0, 0, 0))
        traces = []
        for implementation, trace in self._traces(cycles):
            with self.subTest(implementation=implementation):
                traces.append(trace)
                self.assertEqual(trace[kept].split()[0], f"{rm.AL_RCT:08x}")
                rows = trace[window:passed + 1]
                self.assertEqual({row.split()[4] for row in rows}, {"1"})  # gated throughout
                self.assertEqual({row.split()[1] for row in rows}, {"0"})  # nothing handed over
                self.assertEqual(trace[passed].split()[5], "1")            # the window passed
                self.assertEqual(trace[passed + 1].split()[0], "00000000")  # DATA still returns 0
                self.assertEqual(trace[acked].split()[3:6], ["0", "0", "1"])  # ungated by the clear
                self.assertEqual(trace[acked + len(block)].split()[1], "1")
                self.assertEqual(trace[-1].split()[0], f"{crc32_polynomial_remainder(block):08x}")
        self.assertEqual(traces[0], traces[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
