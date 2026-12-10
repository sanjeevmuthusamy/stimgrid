"""Write a corrected copy of a stimulation file: each unbalanced pulse becomes its nearest balanced one.

Works on the three formats `check` reads. The original file is never changed. Only pulses that
check finds unbalanced are changed, and only when an exactly balanced pulse exists on the device
grid; everything else in the file stays as it was:

- Intan RHX: only the phase durations and amplitudes of the affected StimChannel entries are
  rewritten; the rest of the XML, the polarity and the train period stay as they are.
- MC_Stimulus ASCII and PlexStim "variable" patterns: the pulse's rows are replaced, keeping
  each phase's sign, and the zero-current rest after the pulse is shortened or lengthened by
  the same amount, so the next pulse starts when it did before.

A channel or pattern that cannot be fixed this way is left unchanged and listed with the reason.
The fixed text is checked again before it is returned.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .check import CheckError, CheckReport, check_text, detect
from .fit import Delivered, Pulse, fit
from .formats import PLEXSTIM_MAX_DURATION_US, _num

_EPS = 1e-9


@dataclass
class Change:
    """One pulse shape replaced in one channel."""

    channel: str
    count: int  # how many pulses in the channel had this shape
    before: Delivered  # what the file delivered
    after: Delivered  # the balanced pulse written instead

    def to_dict(self) -> dict:
        return {"channel": self.channel, "count": self.count, "before": self.before.as_pulse(),
                "after": self.after.as_pulse(), "before_net_charge_nc": self.before.net_charge_nc,
                "charge_change": self.after.charge_change}  # charge per phase versus the file, as in the text


@dataclass
class FixResult:
    text: str  # the corrected file (the original text when nothing changed)
    changes: List[Change] = field(default_factory=list)
    left: List[Tuple[str, str]] = field(default_factory=list)  # (channel, why it was not fixed)
    after: Optional[CheckReport] = None  # check of the corrected text

    @property
    def changed(self) -> bool:
        return bool(self.changes)

    def to_dict(self) -> dict:
        return {"changed": self.changed, "changes": [c.to_dict() for c in self.changes],
                "not_fixed": [{"channel": c, "reason": r} for c, r in self.left],
                "ok_after": self.after.ok if self.after is not None else None}


@dataclass
class _Choice:
    use: str = "balanced"  # "balanced" (the nearest) or "option-N" (the Nth other balanced pulse)
    max_change: Optional[float] = None  # largest accepted change in charge per phase, as a fraction
    max_imbalance: float = 0.0


def fix_text(text: str, kind: Optional[str] = None, report: Optional[CheckReport] = None, *,
             use: str = "balanced", max_charge_change: Optional[float] = None, **options) -> FixResult:
    """Corrected text for a file. options are check_text's (sample_rate_hz, step_ua, device, ...).

    use: "balanced" writes the nearest balanced pulse; "option-N" the Nth alternative check lists.
    max_charge_change: leave a pulse as it is when the fix would change its charge per phase (against
        the file) by more than this fraction, for example 0.05 for 5%.
    """
    if not (use == "balanced" or re.fullmatch(r"option-[1-9]\d*", use or "")):
        raise CheckError(f"use must be balanced or option-N (such as option-2), not {use!r}")
    if max_charge_change is not None and not (max_charge_change >= 0 and max_charge_change < float("inf")):
        raise CheckError("max_charge_change must be zero or a positive fraction, such as 0.05 for 5%")
    kind = kind or detect(text)
    options.pop("electrode", None)  # density does not change what is written
    report = report or check_text(text, kind, **options)
    choice = _Choice(use, max_charge_change, options.get("max_imbalance", 0.0))
    if kind == "intan-rhx":
        result = _fix_rhx(text, report, choice)
    elif kind == "mcs-ascii":
        result = _fix_mcs(text, report, choice)
    elif kind == "plexstim-pat":
        result = _fix_pat(text, report, choice)
    else:
        raise CheckError(f"unknown file kind {kind!r}")
    if result.changed:
        result.after = check_text(result.text, kind, **options)
    else:
        result.text = text
    return result


def _usable(report, choice: _Choice) -> Tuple[Optional[Delivered], str]:
    """The balanced pulse to write, or None and the reason there is none."""
    if any(i.severity == "error" and i.code not in ("SG201", "SG202") for i in report.issues):
        return None, "the pulse has errors that a balanced pulse does not fix"
    if choice.use == "balanced":
        b = report.balanced
    else:
        n = int(choice.use.split("-")[1])
        if n > len(report.alternatives):
            return None, f"{choice.use} was asked for, but check lists {len(report.alternatives)} other option(s)"
        b = report.alternatives[n - 1]
    if b is None or b.imbalance > choice.max_imbalance + _EPS:
        return None, "no exactly balanced pulse was found on the grid"
    if choice.max_change is not None and abs(b.charge_change) > choice.max_change + _EPS:
        return None, (f"the {'balanced pulse' if choice.use == 'balanced' else choice.use} would change charge per "
                      f"phase by {b.charge_change:+.1%}, more than the {choice.max_change:.1%} allowed")
    return b, ""


# --- Intan RHX -----------------------------------------------------------------------------------------------------

_TAG = re.compile(r"<StimChannel\b[^>]*>", re.IGNORECASE)
_ATTR = re.compile(r"""(\w+)(\s*=\s*)("[^"]*"|'[^']*')""")


def _fix_rhx(text: str, report: CheckReport, choice: _Choice) -> FixResult:
    result = FixResult(text)
    tags = list(_TAG.finditer(text))
    if len(tags) != len(report.channels):
        raise CheckError("could not match the StimChannel entries in the file to the checked channels")
    out, pos = [], 0
    for m, ch in zip(tags, report.channels):
        tag = m.group(0)
        if ch.status == "checked" and not ch.balanced:
            new_tag, why, b = _rhx_tag(tag, ch, choice)
            if why:
                result.left.append((ch.channel, why))
            else:
                tag = new_tag
                p = ch.pulses[0]
                result.changes.append(Change(ch.channel, p.count, p.report.rounded, b))
        out += [text[pos:m.start()], tag]
        pos = m.end()
    out.append(text[pos:])
    result.text = "".join(out)
    return result


def _rhx_tag(tag: str, ch, choice: _Choice) -> Tuple[str, str, Optional[Delivered]]:
    if any(i.severity == "error" for i in ch.issues) or len(ch.pulses) != 1:
        return tag, "the channel has errors that a balanced pulse does not fix", None
    p = ch.pulses[0]
    b, why = _usable(p.report, choice)
    if b is None:
        return tag, why, None
    if p.period_us is not None and b.duration_us > p.period_us + _EPS:
        return tag, (f"the balanced pulse ({b.duration_us:.6g} µs) would be longer than the train period "
                     f"({p.period_us:g} µs)"), None
    values = {"firstphasedurationmicroseconds": b.width_us, "secondphasedurationmicroseconds": b.second_width_us,
              "firstphaseamplitudemicroamps": b.amplitude_ua, "secondphaseamplitudemicroamps": b.second_amplitude_ua}

    def swap(m: re.Match) -> str:
        key = m.group(1).lower()
        if key not in values:
            return m.group(0)
        quote = m.group(3)[0]
        return f"{m.group(1)}{m.group(2)}{quote}{_num(values[key])}{quote}"

    return _ATTR.sub(swap, tag), "", b


# --- rows of (µA, µs): MC_Stimulus and PlexStim --------------------------------------------------------------------

def _fix_rows(name: str, rows: List[Tuple[float, float]], device, choice: _Choice, result: FixResult,
              cache: Dict) -> Optional[List[Tuple[float, float]]]:
    """New rows for one channel, or None when nothing changed (or it cannot be fixed; see result.left)."""
    tokens: List[list] = []  # ["z", µs] or ["p", µA, µs]
    for v, t in rows:
        if v == 0:
            if tokens and tokens[-1][0] == "z":
                tokens[-1][1] += t
            else:
                tokens.append(["z", t])
        elif tokens and tokens[-1][0] == "p" and tokens[-1][1] == v:
            tokens[-1][2] += t
        else:
            tokens.append(["p", v, t])

    out: List[list] = []
    counts: Dict[Tuple, int] = {}
    swaps: Dict[Tuple, Delivered] = {}
    shift = 0.0  # how much later (+) the rest of the channel would start; taken out of the next rest
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok[0] == "z":
            t = tok[1] - shift
            if t < -_EPS:
                result.left.append((name, "a balanced pulse is longer than the time before the next pulse"))
                return None
            shift = 0.0
            if t > _EPS:
                out.append(["z", t])
            i += 1
            continue
        if shift > _EPS:  # the previous pulse grew, but the next one follows straight on
            result.left.append((name, "a balanced pulse is longer than the time before the next pulse"))
            return None
        gap = 0.0
        j = i + 1
        if j < len(tokens) and tokens[j][0] == "z" and j + 1 < len(tokens) and tokens[j + 1][0] == "p" \
                and (tokens[j + 1][1] > 0) != (tok[1] > 0):
            gap, j = tokens[j][1], j + 1
        if j < len(tokens) and tokens[j][0] == "p" and (tokens[j][1] > 0) != (tok[1] > 0) and (gap or j == i + 1):
            v1, t1, v2, t2 = tok[1], tok[2], tokens[j][1], tokens[j][2]
            key = ((v1, t1), gap, (v2, t2))
            if key not in cache:
                cache[key] = fit(Pulse(abs(v1), t1, second_amplitude_ua=abs(v2), second_width_us=t2, gap_us=gap),
                                 device, max_imbalance=choice.max_imbalance)
            rep = cache[key]
            b = None
            if rep.rounded.imbalance > choice.max_imbalance + _EPS:
                b, why = _usable(rep, choice)
                note = (name, f"{abs(v1):g} µA x {t1:g} µs then {abs(v2):g} µA x {t2:g} µs is left as it is: {why}")
                if b is None and note not in result.left:  # this pulse stays; the others can still be fixed
                    result.left.append(note)
            if b is None:
                out += [["p", v1, t1]] + ([["z", gap]] if gap else []) + [["p", v2, t2]]
            else:
                s1, s2 = (1 if v1 > 0 else -1), (1 if v2 > 0 else -1)
                out += [["p", s1 * b.amplitude_ua, b.width_us]] + ([["z", b.gap_us]] if b.gap_ticks else []) \
                    + [["p", s2 * b.second_amplitude_ua, b.second_width_us]]
                shift = (b.width_us + b.gap_us + b.second_width_us) - (t1 + gap + t2)
                if shift < -_EPS:  # the pulse got shorter: give the time back to the rest after it
                    nxt = tokens[j + 1] if j + 1 < len(tokens) else None
                    if nxt is not None and nxt[0] == "z":
                        nxt[1] -= shift
                    elif nxt is not None:
                        out.append(["z", -shift])
                    shift = 0.0
                counts[key] = counts.get(key, 0) + 1
                swaps[key] = b
            i = j + 1
            continue
        out.append(list(tok))  # a monophasic phase: left as it is
        i += 1
    if not counts:
        return None
    for key, n in counts.items():
        result.changes.append(Change(name, n, cache[key].rounded, swaps[key]))
    return [(0.0, t[1]) if t[0] == "z" else (t[1], t[2]) for t in out]


def _fix_mcs(text: str, report: CheckReport, choice: _Choice) -> FixResult:
    result = FixResult(text)
    lines = text.splitlines()
    blocks: Dict[str, List[int]] = {}  # channel -> line numbers of its data rows
    current = None
    for n, ln in enumerate(lines):
        body = ln.split("#", 1)[0].strip()
        if not body:
            continue
        if ":" in body and body.split(":", 1)[0].strip().lower() == "channel":
            current = body.split(":", 1)[1].strip()
            blocks[current] = []
        elif current is not None and _row(body):
            blocks[current].append(n)
    replace: Dict[int, Optional[str]] = {}
    cache: Dict = {}
    for ch in report.channels:
        if ch.status != "checked" or ch.balanced:
            continue
        if any(i.severity == "error" for i in ch.issues):
            result.left.append((ch.channel, "the channel has errors that a balanced pulse does not fix"))
            continue
        numbers = blocks.get(ch.channel, [])
        rows = [_row(lines[n].split("#", 1)[0].strip()) for n in numbers]
        new = _fix_rows(ch.channel, rows, report.device, choice, result, cache)
        if new is None:
            continue
        for n in numbers:
            replace[n] = None
        replace[numbers[0]] = "\n".join(f"{_num(v)}\t{int(round(t))}" for v, t in new)
    if replace:
        out = [replace[n] if n in replace else ln for n, ln in enumerate(lines)]
        result.text = "\n".join(x for x in out if x is not None) + "\n"
    return result


def _fix_pat(text: str, report: CheckReport, choice: _Choice) -> FixResult:
    result = FixResult(text)
    ch = report.channels[0]
    if ch.status != "checked" or ch.balanced:
        return result
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if lines[0].lower() != "variable":
        result.left.append((ch.channel, "a 'fixed' pattern gives every value the same duration, so its widths "
                                        "cannot change; export the pulse with --export plexstim-pat instead"))
        return result
    if ch.total_charge_nc is not None:
        result.left.append((ch.channel, "the pattern is a shaped waveform, not rectangular pulses"))
        return result
    if any(i.severity == "error" for i in ch.issues):
        result.left.append((ch.channel, "the pattern has values PlexStim would not accept (SG405)"))
        return result
    values = [float(x) for x in lines[1:]]
    rows = [(na / 1000, us) for na, us in zip(values[0::2], values[1::2])]
    new = _fix_rows(ch.channel, rows, report.device, choice, result, {})
    if new is None:
        return result
    out = ["variable"]
    for ua, us in new:
        left = int(round(us))
        while left > 0:  # a duration line holds at most 65535 µs
            part = min(left, PLEXSTIM_MAX_DURATION_US)
            out += [str(int(round(ua * 1000))), str(part)]
            left -= part
    result.text = "\n".join(out) + "\n"
    return result


def _row(line: str) -> Optional[Tuple[float, float]]:
    parts = line.replace(",", " ").split()
    if len(parts) != 2:
        return None
    try:
        return float(parts[0]), float(parts[1])
    except ValueError:
        return None


__all__ = ["Change", "FixResult", "fix_text"]
