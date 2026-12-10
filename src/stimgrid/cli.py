"""Command line.

  stimgrid fit FILE|-     fit the pulse, or the whole protocol, in a request file (or stdin)
  stimgrid quick ...      fit a pulse given as flags
  stimgrid design ...     list exactly balanced pulses on the grid for a charge and phase ratio
  stimgrid check FILE     check an existing Intan RHX, MC_Stimulus or PlexStim pattern file
                          (--fix OUT also writes a corrected copy; the original is not changed)
  stimgrid devices        list the built-in device presets

fit, quick and check take --electrode-diameter-um (or --electrode-area-um2) to also
report charge density and the Shannon k value.

fit and quick take --export intan-rhx|mcs-ascii|plexstim-pat --out FILE to write the pulse in a
file the stimulator's software can load, and --plot FILE to draw it as an SVG image
(design takes --plot too).

Exit codes: 0 fitted with no errors (and no warnings with --strict), 1 errors
(or warnings with --strict), 2 bad input or usage, 3 internal error.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
from typing import List, Optional

from . import __version__
from .check import KINDS, CheckError, CheckReport, check_file, check_text
from .design import DesignReport, design
from .devices import PRESETS, Device, override, preset
from .electrode import Density, Electrode
from .formats import FORMATS, ExportError, export
from .fit import Delivered, FitReport, Pulse, Rates, fit
from .fix import FixResult, fix_text
from .loader import InputError, from_dict, read_json
from .plot import pulse_svg
from .protocol import USES, ProtocolReport, fit_protocol, is_protocol, protocol_from_dict

EXIT_OK, EXIT_ISSUES, EXIT_INPUT, EXIT_INTERNAL = 0, 1, 2, 3
NOTE = "Values are what the device grid allows; check them on your own hardware. Research use only."


def _f(x: Optional[float], digits: int = 6) -> str:
    return "-" if x is None else f"{x:.{digits}g}"


def _row(label: str, d: Delivered, ref: str = "plan") -> str:
    second = f"{_f(d.second_amplitude_ua)} µA x {_f(d.second_width_us)} µs" if d.biphasic else "(monophasic)"
    return (f"  {label:<9} {_f(d.amplitude_ua)} µA x {_f(d.width_us)} µs | gap {_f(d.gap_us)} µs | {second}\n"
            f"  {'':<9} charge {_f(d.first_charge_nc, 5)} nC ({d.charge_change:+.2%} vs {ref}), "
            f"net {_f(d.net_charge_nc, 4)} nC, imbalance {d.imbalance:.4%}")


def _density(d: Optional[Density]) -> List[str]:
    if d is None:
        return []
    return [f"  electrode {_f(d.area_um2)} µm²: {_f(d.charge_nc, 4)} nC per phase, "
            f"{_f(d.density_uc_cm2, 4)} µC/cm², Shannon k {d.shannon_k:.3f} "
            f"(limit {d.k_limit:g} allows {_f(d.max_charge_nc, 4)} nC)"]


def render(report: FitReport) -> str:
    t = report.target
    second = (f"{_f(t['second_amplitude_ua'] or t['amplitude_ua'])} µA x {_f(t['second_width_us'] or t['width_us'])} µs"
              if t["biphasic"] else "(monophasic)")
    dev = report.device
    amp = "continuous" if dev["amplitude_step_ua"] is None else f"{_f(dev['amplitude_step_ua'])} µA steps"
    lines = [
        f"device: {dev['name']}: {_f(dev['time_step_us'])} µs time steps, {amp}"
        + (f", max {_f(dev['max_amplitude_ua'])} µA" if dev["max_amplitude_ua"] else ""),
        f"  plan      {_f(t['amplitude_ua'])} µA x {_f(t['width_us'])} µs | gap {_f(t['gap_us'])} µs | {second}",
        _row("rounded", report.rounded),
    ]
    if report.balanced is not None:
        lines.append(_row("balanced", report.balanced))
        for i, alt in enumerate(report.alternatives, 1):
            lines.append(_row(f"option {i}", alt))
    for r in report.rates:
        lines.append(f"  rate      {r.name} {_f(r.target_hz)} Hz -> {_f(r.delivered_hz)} Hz "
                     f"({r.period_ticks} steps per period, {r.change:+.3%})")
    lines += _density(report.density)
    lines.append("")
    for i in report.issues:
        lines.append(f"{i.severity.upper():<7} {i.code} {i.message}")
    if report.issues:
        lines.append("")
    lines.append(f"best pulse: {json.dumps(report.best.as_pulse())}")
    lines.append(f"result: {'OK' if report.ok else 'ERROR'}")
    lines.append(NOTE)
    return "\n".join(lines)


def _device_line(dev: dict) -> str:
    amp = "continuous" if dev["amplitude_step_ua"] is None else f"{_f(dev['amplitude_step_ua'])} µA steps"
    return (f"device: {dev['name']}: {_f(dev['time_step_us'])} µs time steps, {amp}"
            + (f", max {_f(dev['max_amplitude_ua'])} µA" if dev["max_amplitude_ua"] else ""))


def render_design(report: DesignReport) -> str:
    t = report.target
    shape = ("symmetric" if t["ratio"] == 1 else
             f"second phase {_f(t['ratio'])}x longer and {_f(t['ratio'])}x weaker")
    width = f", first phase {_f(t['width_us'])} µs" if t["width_us"] is not None else ""
    lines = [_device_line(report.device), f"  aim       {_f(t['charge_nc'])} nC per phase, {shape}{width}"]
    for i, o in enumerate(report.options, 1):
        d = o.pulse
        lines.append(f"  {i:<9} {_f(d.amplitude_ua)} µA x {_f(d.width_us)} µs | gap {_f(d.gap_us)} µs | "
                     f"{_f(d.second_amplitude_ua)} µA x {_f(d.second_width_us)} µs")
        lines.append(f"  {'':<9} charge {_f(d.first_charge_nc, 5)} nC ({d.charge_change:+.2%} vs aim), "
                     f"ratio {_f(o.ratio, 5)} ({o.ratio_change:+.2%}), net {_f(d.net_charge_nc, 4)} nC")
    lines.append("")
    for i in report.issues:
        lines.append(f"{i.severity.upper():<7} {i.code} {i.message}")
    if report.issues:
        lines.append("")
    if report.best is not None:
        if t["width_us"] is None:
            lines.append("Among equally close pulses the shorter comes first; give --width-us to choose the width.")
        lines.append(f"best pulse: {json.dumps(report.best.pulse.as_pulse())}")
    lines.append(f"result: {'OK' if report.ok else 'ERROR'}")
    lines.append(NOTE)
    return "\n".join(lines)


def _emit_design(report: DesignReport, fmt: str, strict: bool) -> int:
    if fmt == "json":
        data = report.to_dict()
        data.update({"tool": "stimgrid", "tool_version": __version__, "note": NOTE})
        print(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))
    elif fmt == "pulse":
        print(json.dumps(report.best.pulse.as_pulse() if report.best else None))
    else:
        print(render_design(report))
    failed = (not report.ok) or (strict and any(i.severity == "warning" for i in report.issues))
    return EXIT_ISSUES if failed else EXIT_OK


def _write_plot(path: str, svg: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print(f"stimgrid: drew the pulse in {path}", file=sys.stderr)


def _has_warnings(report: FitReport) -> bool:
    return any(i.severity == "warning" for i in report.issues)


def _emit(report: FitReport, fmt: str, strict: bool) -> int:
    if fmt == "json":
        data = report.to_dict()
        data.update({"tool": "stimgrid", "tool_version": __version__, "note": NOTE})
        print(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))
    elif fmt == "pulse":
        print(json.dumps(report.best.as_pulse()))
    else:
        print(render(report))
    failed = (not report.ok) or (strict and _has_warnings(report))
    return EXIT_ISSUES if failed else EXIT_OK


def _export(report: FitReport, device: Device, args: argparse.Namespace) -> int:
    if not args.out:
        raise InputError("--export needs --out FILE (or --out - to print it)")
    if not report.ok:
        print(render(report))
        print("stimgrid: nothing exported: the fit has errors", file=sys.stderr)
        return EXIT_ISSUES
    channels = [c for c in args.channels.split(",") if c.strip()] if args.channels else None
    text = export(report, device, args.export, use=args.use or "best", pulses=args.pulses, channels=channels,
                  negative_first=args.first_phase == "negative")
    if args.out == "-":
        sys.stdout.write(text)
        failed = args.strict and _has_warnings(report)
        return EXIT_ISSUES if failed else EXIT_OK
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    code = _emit(report, args.format, args.strict)
    print(f"stimgrid: wrote {args.export} file {args.out}", file=sys.stderr)
    return code


def _seconds(us: float) -> str:
    s = us / 1e6
    if s < 60:
        return f"{s:.6g} s"
    m, rest = divmod(s, 60)
    return f"{int(m)} min {rest:.6g} s" if m < 60 else f"{int(m // 60)} h {int(m % 60)} min {rest:.6g} s"


def _describe(step) -> str:
    if step.pulse is None:
        return f"rest {_seconds(step.rest_s * 1e6)}"
    n = f"{step.pulses:,} pulse{'s' if step.pulses != 1 else ''}"
    if step.kind == "train":
        text = n + (f" at {_f(step.frequency_hz)} Hz" if step.frequency_hz else "")
    else:
        text = f"{step.bursts:,} burst{'s' if step.bursts != 1 else ''} of {n}"
        if step.intra_burst_hz:
            text += f" at {_f(step.intra_burst_hz)} Hz"
        if step.burst_rate_hz:
            text += f", {_f(step.burst_rate_hz)} bursts/s"
    if step.channels:
        text += f" on channel{'s' if len(step.channels) > 1 else ''} {', '.join(step.channels)}"
    return text


def _ramp_lines(s) -> List[str]:
    ramp = s.step.ramp
    if ramp is None:
        return []
    limit = s.report.max_imbalance
    ways = ([f"up over {ramp.up_pulses:,} pulses"] if ramp.up_pulses else []) + \
           ([f"down over {ramp.down_pulses:,} pulses"] if ramp.down_pulses else [])
    off = sum(1 for r in s.ramp if not r.balanced(limit))
    lines = [f"  ramp      from {_f(ramp.start_fraction * 100)}%, {' and '.join(ways)}: {len(s.ramp)} level(s), "
             + (f"{off} NOT balanced" if off else "all balanced")]
    shown = s.ramp if len(s.ramp) <= 12 else s.ramp[:6] + [None] + s.ramp[-3:]
    for r in shown:
        if r is None:
            lines.append(f"    ... {len(s.ramp) - 9} more (--format json lists every level)")
            continue
        d = r.used
        second = f" | {_f(d.second_amplitude_ua)} µA x {_f(d.second_width_us)} µs" if d.biphasic else ""
        lines.append(f"    {_f(r.fraction * 100) + '%':>7}  {_f(d.amplitude_ua)} µA x {_f(d.width_us)} µs{second}, "
                     f"net {_f(d.net_charge_nc, 4)} nC{'' if r.balanced(limit) else ' (NOT balanced)'}")
    return lines


def _change(planned: float, delivered: float) -> str:
    return f"{(delivered - planned) / planned:+.3%}" if planned else "+0.000%"


def render_protocol(report: ProtocolReport) -> str:
    dev = report.device
    amp = "continuous" if dev["amplitude_step_ua"] is None else f"{_f(dev['amplitude_step_ua'])} µA steps"
    runs = f", run {report.repeat:,} times" if report.repeat > 1 else ""
    lines = [f"device: {dev['name']}: {_f(dev['time_step_us'])} µs time steps, {amp}",
             f"protocol: {len(report.steps)} step(s){runs}, using the {report.use} pulse of each step", ""]
    for n, s in enumerate(report.steps, 1):
        name = f" {s.step.name}" if s.step.name else ""
        lines.append(f"step {n}{name}: {_describe(s.step)}")
        if s.report is None:
            continue
        t = s.report.target
        second = (f"{_f(t['second_amplitude_ua'] or t['amplitude_ua'])} µA x "
                  f"{_f(t['second_width_us'] or t['width_us'])} µs" if t["biphasic"] else "(monophasic)")
        lines.append(f"  plan      {_f(t['amplitude_ua'])} µA x {_f(t['width_us'])} µs | gap {_f(t['gap_us'])} µs "
                     f"| {second}")
        lines.append(_row("using", s.used))
        lines += _ramp_lines(s)
        for r in s.report.rates:
            lines.append(f"  rate      {r.name} {_f(r.target_hz)} Hz -> {_f(r.delivered_hz)} Hz ({r.change:+.3%})")
        lines.append(f"  time      {_seconds(s.planned_us)} planned, {_seconds(s.delivered_us)} delivered "
                     f"({_change(s.planned_us, s.delivered_us)})")
        lines.append(f"  charge    {_f(s.phase_charge_nc / 1e3, 4)} µC per phase over {s.count:,} pulses, "
                     f"net {_f(s.net_charge_nc, 4)} nC ({'balanced' if s.balanced else 'NOT balanced'})")
        lines += _density(s.report.density)
        for i in s.all_issues:
            lines.append(f"  {i.severity.upper():<7} {i.code} {i.message}")
    lines += ["", f"time: {_seconds(report.planned_us)} planned, {_seconds(report.delivered_us)} delivered "
                  f"({_change(report.planned_us, report.delivered_us)})"]
    if not report.channels():
        lines.append(f"all steps: {report.pulses:,} pulses, {_f(report.phase_charge_nc / 1e3, 4)} µC per phase, "
                     f"net {_f(report.net_charge_nc, 4)} nC ({'balanced' if report.balanced else 'NOT balanced'})")
    for c in report.channels():
        label = f"channel {c.channel}" if c.channel.isdigit() else (c.channel or "steps with no channel")
        lines.append(f"{label}: {c.pulses:,} pulses, {_f(c.phase_charge_nc / 1e3, 4)} µC per phase, "
                     f"net {_f(c.net_charge_nc, 4)} nC ({'balanced' if c.balanced else 'NOT balanced'})")
    lines += [f"result: {'OK' if report.ok else 'NOT OK'}", NOTE]
    return "\n".join(lines)


def _emit_protocol(report: ProtocolReport, fmt: str, strict: bool) -> int:
    if fmt == "pulse":
        raise InputError("--format pulse is for one pulse; a protocol has one per step (use --format json)")
    if fmt == "json":
        data = report.to_dict()
        data.update({"tool": "stimgrid", "tool_version": __version__, "note": NOTE})
        print(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        print(render_protocol(report))
    warnings = any(i.severity == "warning" for s in report.steps for i in s.all_issues)
    return EXIT_ISSUES if (not report.ok or (strict and warnings)) else EXIT_OK


def render_check(report: CheckReport, path: str) -> str:
    lines = [f"file: {path}: {report.description}"]
    for ch in report.channels:
        if ch.status != "checked":
            lines.append(f"{'channel ' if ch.channel.isdigit() else ''}{ch.channel}: {ch.status}: {ch.note}")
            continue
        lines.append(f"{'channel ' if ch.channel.isdigit() else ''}{ch.channel}:"
                     + (f" {ch.note}" if ch.note else ""))
        for p in ch.pulses:
            t = p.report.target
            second = (f"{_f(t['second_amplitude_ua'])} µA x {_f(t['second_width_us'])} µs" if t["biphasic"]
                      else "(monophasic)")
            times = f"{p.count} pulse{'s' if p.count != 1 else ''}"
            if p.period_us:
                times += f" every {_f(p.period_us)} µs"
            first = f"{_f(t['amplitude_ua'])} µA x {_f(t['width_us'])} µs"
            lines.append(f"  in file   {first} | gap {_f(t['gap_us'])} µs | {second}  ({times})")
            lines.append(_row("delivered", p.report.rounded, "file"))
            if not p.balanced and p.report.balanced is not None:
                lines.append(_row("balanced", p.report.balanced, "file"))
                for n, alt in enumerate(p.report.alternatives, 1):
                    lines.append(_row(f"option {n}", alt, "file"))
            lines += _density(p.report.density)
            for i in p.report.issues:
                if i.code != "SG201":
                    lines.append(f"  {i.severity.upper():<7} {i.code} {i.message}")
        lines.append(f"  net charge over the whole channel: {_f(ch.net_charge_nc, 4)} nC "
                     f"({'balanced' if ch.balanced else 'NOT balanced'})")
        for i in ch.issues:
            lines.append(f"  {i.severity.upper():<7} {i.code} {i.message}")
    counts = {s: sum(c.status == s for c in report.channels) for s in ("checked", "off", "skipped")}
    lines += ["", f"summary: {len(report.channels)} channel(s): {counts['checked']} checked "
                  f"({len(report.unbalanced)} not balanced), {counts['off']} off, {counts['skipped']} skipped",
              f"result: {'OK' if report.ok else 'NOT OK'}", NOTE]
    return "\n".join(lines)


def render_fix(result: FixResult, out: str) -> str:
    if not result.changed:
        lines = ["", "fix: nothing was changed, so no file was written"]
    else:
        lines = ["", f"fix: wrote {out} (the original file is unchanged)"]
        for c in result.changes:
            label = f"{'channel ' if c.channel.isdigit() else ''}{c.channel}"
            lines.append(f"  {label}: {c.count} pulse{'s' if c.count != 1 else ''} changed")
            lines.append(_row("was", c.before, "file"))
            lines.append(_row("now", c.after, "file"))
    for channel, why in result.left:
        lines.append(f"  not fixed: {'channel ' if channel.isdigit() else ''}{channel}: {why}")
    if result.after is not None:
        a = result.after
        lines.append(f"  check of {out}: {len(a.checked)} channel(s) checked, {len(a.unbalanced)} not balanced; "
                     f"result: {'OK' if a.ok else 'NOT OK'}")
    if result.changed:
        lines.append("  A fixed pulse can carry more or less charge per phase than the file did (see 'vs file'). "
                     "Load the new file in the stimulator's software and check its values before you use it.")
    return "\n".join(lines)


def _warnings(report: CheckReport) -> bool:
    return any(i.severity == "warning" for c in report.channels
               for i in c.issues + [j for p in c.pulses for j in p.report.issues if j.code != "SG201"])


def _emit_check(report: CheckReport, path: str, fmt: str, strict: bool, fixed: Optional[FixResult] = None,
                out: Optional[str] = None) -> int:
    if fmt == "json":
        data = report.to_dict()
        data.update({"tool": "stimgrid", "tool_version": __version__, "file": path, "note": NOTE})
        if fixed is not None:
            data["fix"] = dict(fixed.to_dict(), file=out if fixed.changed else None)
        print(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        text = render_check(report, path)
        if fixed is not None:
            text = text.replace("\n" + NOTE, "") + render_fix(fixed, out) + "\n" + NOTE
        print(text)
    final = fixed.after if fixed is not None and fixed.after is not None else report
    return EXIT_ISSUES if (not final.ok or (strict and _warnings(final))) else EXIT_OK


def _run_check(args: argparse.Namespace) -> int:
    options = dict(sample_rate_hz=args.sample_rate_hz, step_ua=args.step_ua, device=args.device,
                   range_ua=args.range_ua, max_imbalance=args.max_imbalance, electrode=_electrode(args))
    if not args.fix:
        if args.max_charge_change is not None or args.use != "balanced":
            raise CheckError("--max-charge-change and --use work with --fix")
        return _emit_check(check_file(args.file, args.kind, **options), args.file, args.format, args.strict)
    if os.path.exists(args.fix):
        if os.path.exists(args.file) and os.path.samefile(args.fix, args.file):
            raise CheckError("--fix must name a new file; stimgrid never changes the file it checks")
        raise CheckError(f"{args.fix} already exists; give --fix a new file name")
    with open(args.file, encoding="utf-8-sig") as fh:
        text = fh.read()
    report = check_text(text, args.kind, **options)
    result = fix_text(text, args.kind, report=report, use=args.use, max_charge_change=args.max_charge_change,
                      **options)
    if result.changed:
        with open(args.fix, "x", encoding="utf-8", newline="") as fh:  # "x": never overwrite
            fh.write(result.text)
    return _emit_check(report, args.file, args.format, args.strict, result, args.fix)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stimgrid", description="Fit stimulation pulses to what a stimulator can "
                                     "actually produce, and find the nearest exactly charge-balanced pulse.")
    parser.add_argument("--version", action="version", version=f"stimgrid {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def electrode(p: argparse.ArgumentParser) -> None:
        g = p.add_argument_group("electrode (charge density and Shannon k)")
        g.add_argument("--electrode-area-um2", type=float, help="geometric area of the electrode")
        g.add_argument("--electrode-diameter-um", type=float, help="or the diameter of a disc electrode")
        g.add_argument("--k-limit", type=float, help="warn above this Shannon k (default 1.75)")

    def output(p: argparse.ArgumentParser) -> None:
        p.add_argument("--format", choices=("text", "json", "pulse"), default="text",
                       help="pulse prints only the best pulse as JSON")
        p.add_argument("--strict", action="store_true", help="treat warnings as failures (exit code 1)")
        p.add_argument("--plot", metavar="FILE", help="also draw the best pulse and the plan as an SVG image")
        e = p.add_argument_group("export")
        e.add_argument("--export", choices=FORMATS, help="write the pulse for the stimulator's own software")
        e.add_argument("--out", help="file to write ('-' prints it instead of the report)")
        e.add_argument("--use", help="best (default), rounded, balanced or option-N; for a protocol, best or rounded")
        e.add_argument("--channels", help="comma-separated: RHX names such as A-000,A-001, or MCS numbers such as 1,2")
        e.add_argument("--pulses", type=int, default=1, help="pulses in the train (needs a rate when above 1)")
        e.add_argument("--first-phase", choices=("negative", "positive"), default="negative",
                       help="sign of the first phase (default negative)")

    p_fit = sub.add_parser("fit", help="fit the pulse in a request file ('-' reads stdin)")
    p_fit.add_argument("file")
    electrode(p_fit)
    output(p_fit)

    def device_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("--device", choices=sorted(PRESETS), help="start from a preset")
        p.add_argument("--step-ua", type=float, help="intan-rhs2116: current step size")
        p.add_argument("--sample-rate-hz", type=float, help="intan-rhs2116, tdt-iz2: sampling rate")
        p.add_argument("--range-ua", type=float,
                       help="mcs-stg4000, mcs-stg5, tdt-iz2, blackrock-cerestim-r96: current range (max µA)")
        p.add_argument("--time-step-us", type=float)
        p.add_argument("--amplitude-step-ua", type=float)
        p.add_argument("--max-amplitude-ua", type=float)
        p.add_argument("--max-charge-per-phase-nc", type=float)

    q = sub.add_parser("quick", help="fit a pulse given as flags")
    device_flags(q)
    q.add_argument("--amplitude-ua", type=float, required=True)
    q.add_argument("--width-us", type=float, required=True)
    q.add_argument("--second-amplitude-ua", type=float)
    q.add_argument("--second-width-us", type=float)
    q.add_argument("--gap-us", type=float, default=0.0)
    q.add_argument("--monophasic", action="store_true")
    q.add_argument("--frequency-hz", type=float)
    q.add_argument("--intra-burst-hz", type=float)
    q.add_argument("--burst-rate-hz", type=float)
    q.add_argument("--max-imbalance", type=float, default=0.0)
    q.add_argument("--keep-first", action="store_true", help="balance with the second phase only")
    electrode(q)
    output(q)

    d = sub.add_parser("design", help="list exactly balanced pulses on the device's grid for a charge and ratio")
    device_flags(d)
    d.add_argument("--charge-nc", type=float, required=True, help="charge per phase")
    d.add_argument("--ratio", type=float, default=1.0,
                   help="second phase this many times longer and weaker than the first (default 1, symmetric)")
    d.add_argument("--width-us", type=float, help="first-phase width to keep (default: search all widths)")
    d.add_argument("--gap-us", type=float, default=0.0)
    d.add_argument("--count", type=int, default=5, help="how many pulses to list (default 5, at most 50)")
    d.add_argument("--format", choices=("text", "json", "pulse"), default="text",
                   help="pulse prints only the first pulse as JSON, ready for stimgrid fit or quick")
    d.add_argument("--strict", action="store_true", help="treat warnings as failures (exit code 1)")
    d.add_argument("--plot", metavar="FILE", help="also draw the first pulse as an SVG image")

    c = sub.add_parser("check", help="check an existing Intan RHX, MC_Stimulus ASCII or PlexStim .pat file")
    c.add_argument("file")
    c.add_argument("--kind", choices=KINDS, help="the file type (detected from the file by default)")
    c.add_argument("--sample-rate-hz", type=float, help="Intan RHX: when the file does not give it")
    c.add_argument("--step-ua", type=float, help="Intan RHX: when the file does not give it")
    c.add_argument("--device", choices=("mcs-stg4000", "mcs-stg5"),
                   help="MC_Stimulus: the stimulator (default: STG4000 for II files, STG5 for III)")
    c.add_argument("--range-ua", type=float, help="MC_Stimulus: the stimulator's current range (max µA)")
    c.add_argument("--max-imbalance", type=float, default=0.0)
    c.add_argument("--format", choices=("text", "json"), default="text")
    c.add_argument("--strict", action="store_true", help="treat warnings as failures (exit code 1)")
    c.add_argument("--fix", metavar="OUT", help="also write a copy with each unbalanced pulse replaced by its "
                                                "nearest balanced one (OUT must not exist yet)")
    c.add_argument("--max-charge-change", type=float, metavar="FRACTION",
                   help="with --fix: leave a pulse as it is if fixing it would change its charge per phase by more "
                        "than this, for example 0.05 for 5%%")
    c.add_argument("--use", default="balanced", metavar="balanced|option-N",
                   help="with --fix: write the nearest balanced pulse (default) or the option N that check lists")
    electrode(c)

    sub.add_parser("devices", help="list the built-in device presets")
    return parser


def _quick_device(args: argparse.Namespace) -> Device:
    changes = dict(time_step_us=args.time_step_us, amplitude_step_ua=args.amplitude_step_ua,
                   max_amplitude_ua=args.max_amplitude_ua, max_charge_per_phase_nc=args.max_charge_per_phase_nc)
    if args.device:
        given = (("step_ua", args.step_ua), ("sample_rate_hz", args.sample_rate_hz), ("range_ua", args.range_ua))
        options = {k: v for k, v in given if v is not None}
        accepted = inspect.signature(PRESETS[args.device]).parameters
        wrong = [k for k in options if k not in accepted]
        if wrong:
            flags = ", ".join("--" + k.replace("_", "-") for k in wrong)
            raise ValueError(f"{flags} does not apply to {args.device}")
        return override(preset(args.device, **options), **changes)
    if args.time_step_us is None:
        raise ValueError("give --device or at least --time-step-us")
    return Device(name="command line", **{k: v for k, v in changes.items() if v is not None})


def _electrode(args: argparse.Namespace, given: Optional[Electrode] = None) -> Optional[Electrode]:
    """The electrode from the flags; for fit, flags replace the request file's electrode."""
    area, diameter, k = args.electrode_area_um2, args.electrode_diameter_um, args.k_limit
    if area is None and diameter is None:
        if k is None:
            return given
        if given is None:
            raise InputError("--k-limit needs --electrode-area-um2 or --electrode-diameter-um")
        area, diameter = given.area_um2, given.diameter_um
    options = {"area_um2": area, "diameter_um": diameter}
    if k is not None:
        options["k_limit"] = k
    elif given is not None:
        options["k_limit"] = given.k_limit
    try:
        return Electrode(**options)
    except ValueError as exc:
        raise InputError(str(exc)) from None


def _run_protocol(data, args: argparse.Namespace) -> int:
    if args.export:
        raise InputError("--export writes one pulse; fit a single step's pulse to export it")
    if args.plot:
        raise InputError("--plot draws one pulse; fit a single step's pulse to draw it")
    protocol, device, options = protocol_from_dict(data)
    options["electrode"] = _electrode(args, options.get("electrode"))
    if args.use is not None:
        if args.use not in USES:
            raise InputError(f"--use for a protocol must be {' or '.join(USES)}")
        options["use"] = args.use
    try:
        report = fit_protocol(protocol, device, **options)
    except ValueError as exc:
        raise InputError(str(exc)) from None
    return _emit_protocol(report, args.format, args.strict)


def main(argv: Optional[List[str]] = None) -> int:
    args = _parser().parse_args(argv)  # usage errors exit with 2
    try:
        if args.command == "devices":
            for name in sorted(PRESETS):
                d = preset(name)
                amp = "continuous amplitude" if d.continuous_amplitude else f"{d.amplitude_step_ua:g} µA steps"
                print(f"{name}: {d.time_step_us:.6g} µs time steps, {amp}\n  source: {d.source}")
                if d.note:
                    print(f"  note: {d.note}")
            return EXIT_OK
        if args.command == "design":
            try:
                report = design(_quick_device(args), args.charge_nc, ratio=args.ratio, width_us=args.width_us,
                                gap_us=args.gap_us, count=args.count)
            except ValueError as exc:
                raise InputError(str(exc)) from None
            if args.plot and report.best is not None:
                title = f"stimgrid design: {report.device['name']}"
                _write_plot(args.plot, pulse_svg(report.best.pulse, title=title))
            return _emit_design(report, args.format, args.strict)
        if args.command == "check":
            return _run_check(args)
        if args.command == "fit":
            data = read_json(args.file)
            if is_protocol(data):
                return _run_protocol(data, args)
            pulse, device, rates, options = from_dict(data)
            options["electrode"] = _electrode(args, options.get("electrode"))
        else:
            try:
                device = _quick_device(args)
                pulse = Pulse(args.amplitude_ua, args.width_us, biphasic=not args.monophasic,
                              second_amplitude_ua=args.second_amplitude_ua, second_width_us=args.second_width_us,
                              gap_us=args.gap_us)
                rates = Rates(args.frequency_hz, args.intra_burst_hz, args.burst_rate_hz)
            except ValueError as exc:
                raise InputError(str(exc)) from None
            options = {"max_imbalance": args.max_imbalance, "keep_first": args.keep_first,
                       "electrode": _electrode(args)}
        try:
            report = fit(pulse, device, rates, **options)
        except ValueError as exc:
            raise InputError(str(exc)) from None
        if args.plot:
            _write_plot(args.plot, pulse_svg(report.best, plan=report.target,
                                             title=f"stimgrid: {report.device['name']}"))
        if args.export:
            return _export(report, device, args)
        return _emit(report, args.format, args.strict)
    except (InputError, ExportError, CheckError, OSError, UnicodeDecodeError) as exc:
        print(f"stimgrid: {exc}", file=sys.stderr)
        return EXIT_INPUT
    except Exception as exc:  # noqa: BLE001 - report, don't crash with a traceback
        print(f"stimgrid: internal error: {exc!r}", file=sys.stderr)
        return EXIT_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
