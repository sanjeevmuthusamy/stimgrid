# Changelog

## Unreleased

- `stimgrid check FILE --fix OUT` and `fix_text()` in Python: write a corrected copy of an Intan RHX,
  MC_Stimulus ASCII or PlexStim `variable` file, with each unbalanced pulse replaced by its nearest
  exactly balanced one. The checked file is never changed and an existing OUT is never overwritten.
  Only unbalanced pulses change; in MC_Stimulus and PlexStim files the rest after a fixed pulse is
  adjusted so the next pulse starts on time. Pulses that cannot be fixed are left as they were, with
  the reason, and the new file is checked again before it is reported.
- `--max-charge-change FRACTION` with `--fix`: a pulse whose fix would change its charge per phase by
  more than this (compared with the file) is left as it is, with the reason; other pulses are still
  fixed. `--use option-N` writes option N instead of the nearest balanced pulse.
- `stimgrid check` now lists options 1-3 after the balanced pulse, as `quick` does.
- Browser page: a **Check a file** tab. Choose an RHX, MC_Stimulus or PlexStim file, see the check and
  download the corrected copy; the file is read in the browser and not uploaded. The tab appears once
  the page loads a stimgrid version that has `fix_text`.
- Wording: the README, package description, CITATION.cff and Zenodo metadata now say stimgrid reports
  the pulse after rounding to the device's steps, rather than what is "actually delivered"; electrode
  and hardware effects are not modelled.
- README: the link to `examples/balance_distance.py` no longer runs into the punctuation after it,
  which some link readers took as part of the address.

## 0.7.0

- New command `stimgrid design` and function `design()`: give the charge per phase and the phase ratio
  (and optionally the first-phase width), and get exactly balanced pulses the device produces exactly,
  closest to the aim first. New findings SG701 (nothing fits) and SG702 (charge more than 5% off).
- `--plot FILE` on `quick`, `fit` and `design`, and `pulse_svg()` in Python: draw the pulse on the device
  over the plan as an SVG image, with no plotting library needed.
- A page to try stimgrid in the browser, with no install: https://sanjeevmuthusamy.github.io/stimgrid/.
  It runs the PyPI package with Pyodide, shows the fitted pulse, its drawing and the matching
  command line, and keeps the inputs in the link so a pulse can be shared. It has a "Design a pulse"
  tab for the new design command.
- New export format `plexstim-pat`: a Plexon PlexStim arbitrary waveform pattern file, in the documented
  "variable" format (amplitude in nA and duration in µs per segment). Written from the PlexStim user
  guide; not yet tested on a PlexStim.
- `stimgrid check` reads PlexStim `.pat` patterns too ("variable" and "fixed"): pulses are checked in
  whole nA and µs, a shaped waveform by its total net charge, and values PlexStim would not accept are
  flagged as SG405.
- The `plexon-plexstim` preset now has the software's 5 µs minimum interphase gap (`min_gap_us`), so a
  shorter gap gives SG107, as the PlexStim software would not accept it.

## 0.6.0

- New device presets: `blackrock-cerestim-r96` (microstimulator with `--range-ua 215`: 1 µA steps,
  30 nC per phase; macrostimulator with `--range-ua 10000`: 100 µA steps, 20 µC per phase) and
  `plexon-plexstim` (1 µA and 1 µs steps, up to 1 mA), each from the vendor's published manuals.
- New device preset `am-systems-4100` (1 µA and 1 µs steps, up to 100 mA, current mode), from the
  Model 4100 manual and A-M Systems engineering's confirmation of the 1 µs time step. It has been
  removed from the devices not included yet.
- Devices can have a minimum interphase gap (`min_gap_us`), 53 µs for the CereStim R96. New error SG107:
  the gap is shorter than the device's minimum; stimgrid fits the pulse with the minimum gap instead.
- README: a section on how far balancing moves a pulse, with typical distances from 2,000 random
  asymmetric pulses and why short phases move most. New script: `examples/balance_distance.py`,
  also included in the source package.
- README: Ripple and Digitimer DS8R added to the devices not included yet, with what is missing.
- GitHub Actions updated to their current versions; README badges for Python versions and the licence.

## 0.5.0

- Amplitude ramps in protocols: a train step's `ramp` scales both phases from a fraction of the full
  pulse up over its first pulses and back down over its last. Each ramp level is fitted to the device on
  its own and counted in the step's and channel's charge totals, since rounding a smaller amplitude can
  unbalance a pulse that balances at full amplitude. New error SG602: a ramp level's pulse is longer than
  one period. Example: `examples/intan_ramp_protocol.json`.
- New note SG204: when simple rounding leaves a pulse unbalanced, stimgrid says which second-phase
  amplitude exact balance would need at the rounded widths, and why the device can't give it (between
  two current steps, below one step, or above the maximum).
- `--strict` now fails only on errors and warnings, not on notes.
- README: how to fit a continuous-amplitude device to its real resolution, and a link to the
  project website (also in the package details).

## 0.4.1

- Contact: a README section, a contact email in the package and citation details, GitHub Discussions
  for questions, and an "Ask a question" link when opening an issue.
- A GitHub issue form for reporting bugs.
- Packaging: the licence is now given in the current standard form (`license = "MIT"`), which removes
  the build warnings; the source package now includes the example files the tests use.
- Python 3.10 or newer is now required. Python 3.9 reached its end of life in October 2025 and was not
  being tested.

## 0.4.0

- New `stimgrid check FILE`: reads an Intan RHX stimulation-settings file or an MC_Stimulus ASCII file
  and reports, per channel, the delivered pulse, its charge balance, the net charge over the whole
  channel and the nearest balanced pulse. It also flags values RHX or MC_Stimulus would not accept.
  Exit code 1 when a channel is not balanced. New findings SG401 to SG404.
- Charge density: with `--electrode-diameter-um` or `--electrode-area-um2` (or `"electrode"` in a
  request file), `fit`, `quick` and `check` report the charge density of the larger phase and its
  Shannon k value, and warn (SG501) above `--k-limit` (default 1.75). From Python: `Electrode` and
  `fit(..., electrode=...)`.
- Whole protocols: a request file with a `protocol` list of steps (single pulses, trains, bursts and
  rests, with optional channels and `repeat`) runs with `stimgrid fit`. It reports each step's
  delivered time and charge, and the totals per channel, using the balanced pulse (`--use best`) or the
  simply rounded one (`--use rounded`). New finding SG601 for a burst longer than its period. From
  Python: `load_protocol`, `fit_protocol`, `Protocol` and `Step`.
- A GitHub issue form for requesting a new device preset, linked from the README.
- README: a trademark and no-affiliation note.

## 0.3.0

- Export: `--export intan-rhx` writes an Intan RHX stimulation-settings file, and `--export mcs-ascii`
  writes an MC_Stimulus II / III ASCII import file for MCS STG4000 and STG5. Options `--out`, `--use`,
  `--channels`, `--pulses` and `--first-phase`; `stimgrid.export()` from Python.
- The Intan preset note and the README describe the comparison with Intan RHX's source code.
- Checked: an exported `intan-rhx` file loads in the Intan RHX 3.5.2 demo with the exact exported values.

## 0.2.0

- New device presets: `mcs-stg4000` (1.6 mA and 16 mA versions), `mcs-stg5` (three ranges) and
  `tdt-iz2` (IZ2, IZ2H, IZ2M, IZ2MH), each citing its published source.
- New preset option `range_ua` (`--range-ua`).
- A setting that does not apply to the chosen device is now a clear error.
- A balanced pulse on a continuous-amplitude device now reports a net charge of exactly 0.
- README: quick start, how to read the output, a table of command options, and the devices that are not
  supported yet with what their vendors leave unpublished.

## 0.1.0

- First version: round a pulse to a device's current and timing steps, find exactly charge-balanced
  pulses, check rates, presets for the Intan RHS2116 and Cortical Labs CL.
