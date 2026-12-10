import json
import os
import random
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from stimgrid import fix_text  # noqa: E402
from stimgrid.check import check_text  # noqa: E402

RHX = ('<?xml version="1.0" encoding="UTF-8"?>\n<!-- lab settings -->\n'
       '<IntanRHX Version="3.5.2" Type="ControllerStimRecord" SampleRateHertz="30000" StimStepSizeMicroAmps="0.1">\n'
       '    <StimParameters>\n{channels}    </StimParameters>\n</IntanRHX>\n')
ASYM = ('Shape="Biphasic" Polarity="PositiveFirst" FirstPhaseDurationMicroseconds="117" '
        "SecondPhaseDurationMicroseconds='450' FirstPhaseAmplitudeMicroAmps=\"7.3\" "
        'SecondPhaseAmplitudeMicroAmps="1.9"')


def rhx(*channels):
    return RHX.format(channels="".join(f"        <StimChannel {c}/>\n" for c in channels))


def mcs(*channels):
    text = ("Multi Channel Systems MC_Stimulus II\nASCII import Version 1.10\n"
            f"channels: {len(channels)}\noutput mode: current\nformat: 4\n")
    for n, rows in enumerate(channels, 1):
        text += f"channel: {n}\nvalue\ttime\n" + "".join(f"{v}\t{t}\n" for v, t in rows)
    return text


def pat(*pairs):
    return "variable\n" + "".join(f"{na}\n{us}\n" for na, us in pairs)


def rows_of(text, channel="1"):
    out, current = [], None
    for ln in text.splitlines():
        if ln.startswith("channel:"):
            current = ln.split(":")[1].strip()
        elif current == channel and ln[:1] in "-0123456789":
            v, t = ln.split("\t")
            out.append((float(v), float(t)))
    return out


def run(*args):
    env = dict(os.environ, PYTHONPATH=SRC)
    return subprocess.run([sys.executable, "-m", "stimgrid", *args], capture_output=True, text=True, env=env)


class RhxFixTests(unittest.TestCase):
    def test_only_the_unbalanced_channel_changes(self):
        text = rhx(f'NativeChannelName="A-000" StimEnabled="True" {ASYM} PulseOrTrain="PulseTrain" '
                   'NumberOfStimPulses="100" PulseTrainPeriodMicroseconds="25000" TriggerSource="DigitalIn1"',
                   'NativeChannelName="A-001" StimEnabled="True" Shape="Biphasic" FirstPhaseDurationMicroseconds="100" '
                   'SecondPhaseDurationMicroseconds="100" FirstPhaseAmplitudeMicroAmps="5" '
                   'SecondPhaseAmplitudeMicroAmps="5"')
        result = fix_text(text)
        self.assertTrue(result.changed)
        self.assertTrue(result.after.ok)
        self.assertEqual([(c.channel, c.count) for c in result.changes], [("A-000", 100)])
        self.assertEqual(result.changes[0].after.as_pulse(), {"amplitude_ua": 7.2, "width_us": 100,
                                                             "second_amplitude_ua": 1.8, "second_width_us": 400})
        old, new = text.splitlines(), result.text.splitlines()
        self.assertEqual(len(old), len(new))
        changed = [(a, b) for a, b in zip(old, new) if a != b]
        self.assertEqual(len(changed), 1)  # comment, header, other channel and train settings untouched
        line = changed[0][1]
        for kept in ('Polarity="PositiveFirst"', 'PulseTrainPeriodMicroseconds="25000"', 'TriggerSource="DigitalIn1"',
                     "SecondPhaseDurationMicroseconds='400'"):  # the quote style is kept too
            self.assertIn(kept, line)
        self.assertIn('FirstPhaseAmplitudeMicroAmps="7.2"', line)

    def test_whole_sample_widths_are_written_in_full(self):
        text = rhx('NativeChannelName="A-000" StimEnabled="True" Shape="Biphasic" FirstPhaseDurationMicroseconds="150" '
                   'SecondPhaseDurationMicroseconds="600" FirstPhaseAmplitudeMicroAmps="7.3" '
                   'SecondPhaseAmplitudeMicroAmps="1.9"')
        result = fix_text(text)
        self.assertTrue(result.after.ok)
        widths = (result.changes[0].after.width_us, result.changes[0].after.second_width_us)
        for w in widths:
            self.assertAlmostEqual(w * 30000 / 1e6, round(w * 30000 / 1e6))  # whole samples

    def test_too_long_for_the_period_is_left(self):
        # 7.3 µA x 200 µs then 1.9 µA x 520 µs: 733.3 µs as delivered, 800 µs once balanced
        text = rhx('NativeChannelName="A-000" StimEnabled="True" Shape="Biphasic" FirstPhaseDurationMicroseconds="200" '
                   'SecondPhaseDurationMicroseconds="520" FirstPhaseAmplitudeMicroAmps="7.3" '
                   'SecondPhaseAmplitudeMicroAmps="1.9" PulseOrTrain="PulseTrain" NumberOfStimPulses="10" '
                   'PulseTrainPeriodMicroseconds="750"')
        before = check_text(text).checked[0].pulses[0].report
        self.assertLess(before.rounded.duration_us, 750)
        self.assertGreater(before.balanced.duration_us, 750)
        result = fix_text(text)
        self.assertFalse(result.changed)
        self.assertEqual(result.text, text)
        self.assertIn("longer than the train period", result.left[0][1])

    def test_balanced_file_is_not_changed(self):
        text = rhx('NativeChannelName="A-000" StimEnabled="True" Shape="Biphasic" FirstPhaseDurationMicroseconds="100" '
                   'SecondPhaseDurationMicroseconds="100" FirstPhaseAmplitudeMicroAmps="5" '
                   'SecondPhaseAmplitudeMicroAmps="5"')
        result = fix_text(text)
        self.assertFalse(result.changed)
        self.assertEqual(result.text, text)
        self.assertIsNone(result.after)


class McsFixTests(unittest.TestCase):
    def test_pulse_grows_and_the_rest_shrinks(self):
        text = mcs([(-7.3, 120), (1.9, 460), (0, 7120)] * 3, [(-10, 100), (10, 100), (0, 1000)])
        result = fix_text(text)
        self.assertTrue(result.after.ok)
        self.assertEqual([(c.channel, c.count) for c in result.changes], [("1", 3)])
        self.assertEqual(rows_of(result.text), [(-7.2, 120), (1.8, 480), (0, 7100)] * 3)
        self.assertEqual(rows_of(result.text, "2"), rows_of(text, "2"))
        self.assertEqual(sum(t for _, t in rows_of(result.text)), sum(t for _, t in rows_of(text)))

    def test_pulse_shrinks_and_the_rest_grows(self):
        text = mcs([(-5.5, 120), (1.9, 380), (0, 1500)] * 2)
        result = fix_text(text)
        self.assertTrue(result.after.ok)
        self.assertEqual(rows_of(result.text), [(-5.4, 120), (1.8, 360), (0, 1520)] * 2)

    def test_last_pulse_without_rest_and_a_gap(self):
        text = mcs([(-5.5, 120), (0, 40), (1.9, 380)])
        result = fix_text(text)
        self.assertTrue(result.after.ok)
        rows = rows_of(result.text)
        self.assertEqual(rows[1], (0, 40))  # the gap is kept
        self.assertEqual(sum(t for _, t in rows), 120 + 40 + result.changes[0].after.second_width_us)

    def test_pulses_back_to_back_cannot_grow(self):
        text = mcs([(-7.3, 120), (1.9, 460), (-7.3, 120), (1.9, 460)])
        result = fix_text(text)
        self.assertFalse(result.changed)
        self.assertEqual(result.text, text)
        self.assertIn("longer than the time before the next pulse", result.left[0][1])

    def test_positive_first_and_monophasic_rows_are_kept(self):
        text = mcs([(7.3, 120), (-1.9, 460), (0, 1000), (5, 100), (0, 1000)])
        result = fix_text(text)
        rows = rows_of(result.text)
        self.assertGreater(rows[0][0], 0)
        self.assertLess(rows[1][0], 0)
        self.assertIn((5.0, 100.0), rows)

    def test_header_and_comments_outside_rows_are_kept(self):
        text = mcs([(-7.3, 120), (1.9, 460), (0, 7120)]).replace("format: 4\n", "format: 4\n# made by hand\n")
        result = fix_text(text)
        self.assertIn("# made by hand", result.text)
        self.assertTrue(result.text.startswith("Multi Channel Systems MC_Stimulus II\nASCII import Version 1.10\n"))


class PatFixTests(unittest.TestCase):
    def test_variable_pattern(self):
        text = pat((-7300, 117), (0, 10), (1900, 450), (0, 24423), (-7300, 117), (0, 10), (1900, 450))
        result = fix_text(text)
        self.assertTrue(result.after.ok)
        self.assertEqual(result.changes[0].count, 2)
        lines = result.text.splitlines()
        self.assertEqual(lines[0], "variable")
        self.assertEqual(len(lines), len(text.splitlines()))

    def test_fixed_and_shaped_patterns_are_left(self):
        fixed = "fixed\n100\n-7300\n1900\n1900\n1900\n1900\n"
        result = fix_text(fixed)
        self.assertFalse(result.changed)
        self.assertIn("'fixed' pattern", result.left[0][1])
        shaped = pat((-7300, 50), (-3000, 50), (1900, 450))
        result = fix_text(shaped)
        self.assertFalse(result.changed)
        self.assertIn("shaped waveform", result.left[0][1])

    def test_long_rest_is_split(self):
        text = pat((-7300, 117), (1900, 450), (0, 65535), (0, 65535), (-7300, 117), (1900, 450))
        result = fix_text(text)
        self.assertTrue(result.after.ok)
        self.assertTrue(all(int(x) <= 65535 for x in result.text.splitlines()[2::2]))


INTAN_TRAIN = rhx(f'NativeChannelName="A-000" StimEnabled="True" {ASYM} PulseOrTrain="PulseTrain" '
                  'NumberOfStimPulses="100" PulseTrainPeriodMicroseconds="25000"')


class ChoiceTests(unittest.TestCase):
    def test_charge_limit_leaves_the_pulse(self):
        result = fix_text(INTAN_TRAIN, max_charge_change=0.05)  # the balanced pulse is -15.7%
        self.assertFalse(result.changed)
        self.assertEqual(result.text, INTAN_TRAIN)
        self.assertIn("-15.7%, more than the 5.0% allowed", result.left[0][1])
        self.assertTrue(fix_text(INTAN_TRAIN, max_charge_change=0.16).changed)

    def test_option_n(self):
        before = check_text(INTAN_TRAIN).checked[0].pulses[0].report
        result = fix_text(INTAN_TRAIN, use="option-1")
        self.assertTrue(result.after.ok)
        self.assertEqual(result.changes[0].after.as_pulse(), before.alternatives[0].as_pulse())
        self.assertIn("SecondPhaseDurationMicroseconds='533.333333'", result.text)
        result = fix_text(INTAN_TRAIN, use="option-9")
        self.assertFalse(result.changed)
        self.assertIn("option-9 was asked for", result.left[0][1])

    def test_limit_applies_per_pulse_in_a_channel(self):
        # the first shape fixes with a small change; the second needs a large one and stays as it is
        text = mcs([(-7.3, 120), (1.9, 460), (0, 7120), (-1.4, 60), (0.2, 140), (0, 7000)])
        result = fix_text(text, max_charge_change=0.02)  # 7.3 µA: -1.4%; 1.4 µA: -14.3%
        self.assertEqual(len(result.changes), 1)
        self.assertEqual(rows_of(result.text)[:3], [(-7.2, 120), (1.8, 480), (0, 7100)])
        self.assertEqual(rows_of(result.text)[3:5], [(-1.4, 60), (0.2, 140)])
        self.assertIn("is left as it is", result.left[0][1])
        self.assertFalse(result.after.ok)  # the file is still not fully balanced, and says so

    def test_bad_choices(self):
        for kwargs in ({"use": "best"}, {"use": "option-0"}, {"max_charge_change": -0.1},
                       {"max_charge_change": float("nan")}):
            with self.assertRaises(Exception):
                fix_text(INTAN_TRAIN, **kwargs)


class RandomFixTests(unittest.TestCase):
    def test_fixed_files_always_check_as_balanced(self):
        rng = random.Random(7)
        for _ in range(150):
            pulses = []
            for _ in range(rng.randint(1, 4)):
                a1, a2 = rng.randint(10, 400) / 10, rng.randint(5, 100) / 10
                w1, w2 = 20 * rng.randint(2, 15), 20 * rng.randint(5, 40)
                gap = rng.choice([0, 0, 20, 60])
                rows = [(-a1, w1)] + ([(0, gap)] if gap else []) + [(a2, w2), (0, 20 * rng.randint(50, 400))]
                pulses += rows
            text = mcs(pulses)
            result = fix_text(text)
            if result.changed:
                self.assertTrue(result.after.ok or result.left, text)
                self.assertEqual(sum(t for _, t in rows_of(result.text)), sum(t for _, t in rows_of(text)))
            else:
                self.assertTrue(check_text(text).ok or result.left, text)


class FixCliTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.src = os.path.join(self.dir.name, "stim.txt")
        with open(self.src, "w") as fh:
            fh.write(mcs([(-7.3, 120), (1.9, 460), (0, 7120)] * 2))
        with open(self.src) as fh:
            self.original = fh.read()

    def test_writes_a_new_file_and_keeps_the_original(self):
        out = os.path.join(self.dir.name, "fixed.txt")
        r = run("check", self.src, "--fix", out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("fix: wrote", r.stdout)
        self.assertIn("result: OK", r.stdout)
        with open(self.src) as fh:
            self.assertEqual(fh.read(), self.original)
        self.assertEqual(run("check", out).returncode, 0)

    def test_choice_flags(self):
        out = os.path.join(self.dir.name, "fixed.txt")
        r = run("check", self.src, "--fix", out, "--max-charge-change", "0.001")
        self.assertEqual(r.returncode, 1)  # nothing fixed, the original is still unbalanced
        self.assertIn("more than the 0.1% allowed", r.stdout)
        self.assertFalse(os.path.exists(out))
        r = run("check", self.src, "--use", "option-1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("work with --fix", r.stderr)
        r = run("check", self.src, "--fix", out, "--use", "option-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("option 1", run("check", self.src).stdout)  # check lists the options --use picks from

    def test_refuses_to_overwrite(self):
        r = run("check", self.src, "--fix", self.src)
        self.assertEqual(r.returncode, 2)
        self.assertIn("never changes the file it checks", r.stderr)
        other = os.path.join(self.dir.name, "taken.txt")
        with open(other, "w") as fh:
            fh.write("keep me")
        r = run("check", self.src, "--fix", other)
        self.assertEqual(r.returncode, 2)
        with open(other) as fh:
            self.assertEqual(fh.read(), "keep me")

    def test_json_and_nothing_to_fix(self):
        out = os.path.join(self.dir.name, "fixed.txt")
        r = run("check", self.src, "--fix", out, "--format", "json")
        data = json.loads(r.stdout)
        self.assertFalse(data["ok"])  # the original
        self.assertTrue(data["fix"]["changed"])
        self.assertTrue(data["fix"]["ok_after"])
        self.assertEqual(data["fix"]["file"], out)
        again = os.path.join(self.dir.name, "again.txt")
        r = run("check", out, "--fix", again)
        self.assertEqual(r.returncode, 0)
        self.assertIn("nothing was changed", r.stdout)
        self.assertFalse(os.path.exists(again))


if __name__ == "__main__":
    unittest.main()
