# Stadium Evacuation Simulator

## Overview
This is a Python desktop 2D educational evacuation simulator. Users can draw a
1-ft-grid room with walls, exits, obstacles, and crowd regions, configure
crowd and exit parameters, place a crowd, and run a simulation. The app
animates people moving around the plan, slowing in congested areas, queuing at
doors, and exiting at a calculated throughput. It reports evacuation time,
t50/t90, remaining occupants, exit status, and a live chart. It is an
educational approximation rather than a code-compliance tool.

## Platform
- Language: Python 3.
- User interface: Tkinter, using Tk widgets and a `tk.Canvas` for the floor
  plan and crowd animation.
- Numerical arrays and calculations: NumPy.
- Plotting: Matplotlib, embedded in the Tkinter window.
- Launch the application from the project directory with `python app.py`.
- The application opens its desktop window with the built-in example plan
  loaded.

## Purpose
A desktop app where a user draws a floor plan with walls, exits, and obstacles
(such as rows of seats), fills it with a crowd, and watches the crowd
evacuate. It reports how long the evacuation takes. It is for students and
engineers checking whether exit layouts are adequate.

This is an educational approximation of evacuation behavior, not a fire,
life-safety, or building-code analysis tool. It does not establish that a
room, exit layout, or occupant load complies with any code or standard.

## Scope
- The app edits a 2D grid-based floor plan in a Tkinter desktop window.
- Each grid square represents 1 ft.
- The floor plan uses separate visual layers for walls, exits, obstacles, and
  crowd regions.
- Invalid drawing conflicts are prevented.
- Crowd placement is randomized afresh for each run.
- A built-in example plan may be loaded. Custom floor-plan saving and loading
  are out of scope.

## Inputs

### Simulation Parameters
- Crowd size: Tkinter scale, 100 to 2,000 people, step 50, default 500.
- Walking speed: Tkinter scale, 2 to 6 ft/s, step 0.5, default 4.
- Maximum door flow: validated numeric input, 10 to 40 people/min/ft of exit width,
  default 24. This value applies to every exit.
- Exit width: validated numeric input per exit, 3 to 20 ft, default 6.

Numeric values must be finite, within range, and aligned with the stated
step. Invalid values must be rejected or corrected with a visible field-level
message; the app must not silently coerce them.
Tkinter controls display units and labels beside each value.

### Floor-Plan Editor
- A toolbar provides Wall, Exit, Obstacle, Crowd Region, and Erase tools.
- Drawing uses mouse input on a Tkinter `Canvas` with a 1-ft grid.
- Drawing on a conflicting cell is prevented; the existing valid geometry
  remains unchanged.
- Erase removes the content in the corresponding grid cell or segment.
- Undo and redo are not required.

Exits are open segments in a room wall. An exit must be on a valid room
boundary, have an open room-side route, and occupy a contiguous segment at
least 3 ft and no more than 20 ft wide.

### Crowd Placement
- A Tkinter dropdown provides "Random in whole room" and
  "Random in drawn region."
- Whole-room placement chooses open, traversable cells that are not walls,
  obstacles, exits, or occupied cells.
- Drawn-region placement chooses only open, traversable cells inside the drawn
  crowd region.
- People do not overlap; no placement cell may contain more than one person.
- If the selected room or region cannot contain the requested crowd, Start is
  blocked and the app states "Not enough open space to place [N] people."
- Random placement creates a fresh placement whenever a run starts.

### Controls and Validation
- Start is enabled only when parameters are valid, at least one valid exit
  exists, every crowd placement is possible, and every occupant has a route to
  an exit.
- Pause freezes the simulation clock, crowd positions, and door throughput.
  The Pause control changes to Resume while paused.
- Resume continues from the paused state.
- Reset restores the initial pre-run state of the current floor plan and
  parameters, clears live results, and does not regenerate random placement
  until the next Start.
- Load Example replaces the current plan and parameters with the built-in
  example after confirmation when a run or edit is active.
- Field errors appear beside the affected Tkinter controls. Plan errors appear
  beside the floor-plan canvas or Start button.
- Missing exits, blocked exits, unreachable people, invalid crowd placement,
  and insufficient open space are distinct errors.

## Calculations
Variables:
- `N`: crowd size, in people.
- `v`: base walking speed, in ft/s.
- `F`: maximum door flow, in people/min/ft.
- `W`: exit width, in ft.
- `W_i`: width of exit `i`, in ft.
- `C_i`: maximum capacity of exit `i`, in people/min.
- `E(t)`: cumulative people who have passed through an exit by simulation
  time `t`, in people.
- `R(t)`: remaining people at time `t`, in people.
- `v_eff`: walking speed after local crowd-density adjustment, in ft/s.
- `f`: slower-walker speed factor, from 0.25 to 1.00.
- `P`: percentage of the crowd assigned slower walking speed, from 0 to 100.
- `B`: set of blocked exit IDs excluded from route and capacity calculations.
- `Delta-t`: fixed simulation update interval.

Each person chooses the shortest reachable route to the nearest exit.
Deterministic tie-breaking applies to equal routes. Obstacles and walls are
excluded from routes.

- Door capacity for exit `i`: `C_i = F x W_i`, in people/min.
- Door capacity per second: `C_i / 60 = F x W_i / 60`, in people/s.
- For multiple exits, total capacity is `sum(C_i)`.
- For a blocked exit, `C_i = 0` and the exit is excluded from nearest-exit
  routes and aggregate capacity.
- Remaining people: `R(t) = N - E(t)`.
- t50: first time at least 50% of `N` has exited.
- t90: first time at least 90% of `N` has exited.
- Total evacuation time: first time `R(t) = 0`.
- Door-limited lower bound for one exit: `N / (F x W)` minutes.

### Movement and Congestion
People move toward their selected exit at `v_eff`. The initial `v_eff` is `v`.
At each fixed `Delta-t` update, the app measures local crowd density around
each person and applies a stepped speed factor:

- Low density: `v_eff = speed_factor x v`
- Medium density: `v_eff = 0.5 x speed_factor x v`
- High density: `v_eff = 0.25 x speed_factor x v`

For normal walkers, `speed_factor = 1`. For slower walkers,
`speed_factor = f`, where `f` is the user-selected reduced-speed fraction.
Thus, a slower walker moves at `f x v` before congestion and at
`f x 0.5 x v` or `f x 0.25 x v` under the existing congestion levels.

The local density thresholds and measurement radius must be documented in the
finished app. People may move through open grid cells but may not pass through
walls or obstacles.

People slow before a door and stop or queue when door arrivals exceed capacity.
The number passing through exit `i` during a simulation interval cannot exceed
`C_i x Delta-t / 60`. A queue forms at each exit in arrival order. When capacity
is available, queued people exit first. A person counts as exited immediately
after crossing the exit threshold and is removed from the room.

Unreachable occupants are not silently ignored. If a run reveals occupants
with no route to an exit, the app reports a warning and the remaining count;
it must not report a normal completed evacuation.

A run stops at a defined maximum simulation duration. If it reaches that
duration before the crowd clears, it reports that evacuation did not complete.

## Outputs
- Total evacuation time in seconds and minutes.
- t50 and t90 in seconds and minutes, shown prominently.
- People remaining, updated live.
- Exit status, including number served and whether a queue is present.
- Live animation on the Tkinter canvas with people shown as dots and queuing
  at exits.
- An embedded Matplotlib plot of people remaining versus simulation time. The
  x-axis uses seconds and the y-axis uses people.
- Run summary showing room dimensions, crowd size, walking speed, exit count
  and widths, door-flow setting, and completion status.

## Look and feel
Clean and professional desktop window. Simulation controls are in a panel on
the left. The floor plan and animation appear on a Tkinter canvas on the right,
with results and the embedded Matplotlib plot below it. The window can be
resized while keeping controls, plan, results, and plot readable. The app opens
with an example room already loaded. The window provides standard desktop
keyboard focus, mouse interaction, and close behavior.

## Validation
Validation cases use deterministic crowd placement with a recorded seed unless
the case explicitly tests randomness. Capacity-only references check the
hand calculations independently of travel and congestion. Full simulation
results may exceed door-limited references because people need time to travel.

### Case 1: Single-exit hand calculation and full simulation
- 60 ft x 40 ft rectangle with complete perimeter walls.
- One exit 6 ft wide, represented by six contiguous 1-ft wall segments,
  centered on one 60-ft wall.
- No interior walls or obstacles.
- 500 people placed in open, non-overlapping cells.
- Walking speed `v = 4 ft/s`.
- Door flow `F = 24 people/minute/ft`.

Hand reference:
- Door capacity = `24 x 6 = 144 people/min`.
- Door-limited total = `500 / 144 x 60 = 208.33 s`.
- Door-limited t50 = `250 / 144 x 60 = 104.17 s`.
- Door-limited t90 = `450 / 144 x 60 = 187.50 s`.

Reference and tolerance:
- Capacity-only calculations must match the hand references within `1e-9`
  people/min and `0.01 s` for times.
- Full simulation total time must be between `208.3 s` and `230.0 s`. The lower
  bound allows `0.03 s` rounding tolerance from 208.33 s; the upper bound allows
  up to `21.67 s` for travel and congestion.
- Full simulation t50 and t90 must not occur more than one `Delta-t` step
  (`0.25 s`) before their door-limited references. The crowd must clear with
  `0` people remaining and a Complete status.

### Case 2: Two exits, then one blocked exit
- Room: 60 ft x 40 ft with no interior walls or obstacles.
- Place two 6-ft exits on opposite 60-ft walls.
- Crowd: 500 people, walking speed 4 ft/s, door flow 24 people/min/ft.
- Use the same seeded crowd placement for both scenarios.

Hand references:
- All exits open: capacity `288 people/min`; total lower bound `104.17 s`,
  t50 lower bound `52.08 s`, and t90 lower bound `93.75 s`.
- One exit blocked: capacity `144 people/min`; total lower bound `208.33 s`,
  t50 lower bound `104.17 s`, and t90 lower bound `187.50 s`.

Reference and tolerance:
- Capacity-only calculations must match within `1e-9` people/min and each
  door-limited time within `0.01 s`.
- Full simulation total and milestone times must not be below their applicable
  lower bounds by more than one `Delta-t` step (`0.25 s`).
- Both scenarios must complete with `0` people remaining, and the all-open
  total time must be less than the one-exit-open total time.

### Case 3: Simulation property checks
- Run the single-exit case and the two-exit case at every simulation step.

References and tolerances:
- Conservation: `exited + remaining = N`, within `0` people because both
  values are integer counts.
- Bounds: `0 <= exited <= N` and `0 <= remaining <= N`, with `0` people
  tolerance.
- Monotonicity: cumulative exited count never decreases and remaining count
  never increases, with `0` people tolerance.
- Throughput: cumulative people served by exit `i` at time `t` must be no
  greater than `(F x W_i / 60) x t`, within `1e-9` people for floating-point
  arithmetic.

### Case 4: Slower-walker paired run
- Use the same room, parameters, and seeded placement for both runs.
- Run A: 0% slower walkers, speed fraction 1.00.
- Run B: 100% slower walkers, speed fraction 0.75.

Reference and tolerance:
- Run B total time must be greater than Run A total time. Compare reported
  times at the simulation resolution of `Delta-t = 0.25 s`.
- At 0% slower walkers and fraction 1.00, behavior must match the normal-walker
  run within `0.25 s` for reported times and exactly for counts/status.

## Validation results
Record actual results after running the validation cases. Leave actual values
blank until they have been measured.

| Validation case / metric | Expected/reference | Actual | Tolerance |
|---|---:|---:|---:|

## Out of scope
- Stairs and multiple floors.
- Fire, smoke, or panic behavior.
- 3D view.
- Per-exit door-flow settings.
- Building-code and life-safety compliance determinations.
- Agent-level collision avoidance or individual person-to-person spacing.
- Scenario comparison, sensitivity analysis, and PDF/CSV reporting.

## Features
### Save and Open
- Add a File menu with Save and Open commands.
- Save the floor plan and its settings to a JSON file, including room geometry,
  exit widths, crowd regions, placement mode, and simulation input values.
- Open a previously saved JSON file and restore its floor plan and settings.
- If the selected file is missing, unreadable, malformed, or contains invalid
  or unsupported data, show a clear error message and leave the current floor
  plan and settings unchanged.
- Validate the complete file before applying any of its contents so a failed
  open cannot leave the app in a partially loaded state.

### Parameter sweep
- Let the user select an exit and choose a minimum width, maximum width, and
  step for an exit-width sweep. Use valid widths from 3 to 20 ft in 1-ft steps.
- Run one simulation for each width in the selected range, keeping the floor
  plan, initial crowd placement, other exit widths, and simulation settings
  fixed so the sweep isolates the selected exit width.
- Plot total evacuation time against the selected exit width in an embedded
  Matplotlib plot, with exit width in feet on the x-axis and evacuation time
  in seconds on the y-axis.
- Include the Matplotlib navigation toolbar so the user can pan, zoom, and
  reset the plot view.

### Slower walkers
- Add a Slower walkers slider to the Simulation Inputs card, with a range of
  0 to 100 percent, 1-percentage-point steps, and a default of 0%.
- Add a Reduced speed fraction number box beside or below it, with a range of
  0.25 to 1.00, 0.10 steps, and a default of 1.00.
- Calculate the slower-walker count as `ceil(P x N / 100)`.
- Assign that count in deterministic visual/array placement order; slower status
  is fixed for the run.
- Show normal walkers as the existing blue dots and slower walkers as amber
  dots with a thin dark border. Add matching entries to the canvas legend.
- Add slower-walker percentage, fraction, and count to the run summary.
- Show remaining normal and slower counts live in the people-remaining result.
- Show average exit time for normal walkers and slower walkers after or during
  a run.
- Door flow remains unchanged: each exit still uses `C_i = F x W_i` and never
  receives a separate slower-walker reduction.
- 0% slower walkers or a speed fraction of 1.00 must make behavior identical to
  the existing model.

The defaults are 0% slower walkers and a fraction of 1.00, so this feature must
not change the single-exit validation case. Use the reference and tolerance in
Validation Case 1.

A hand-verification test should use identical seeded placement for two runs:
- Run A: 0% slower, fraction 1.00.
- Run B: 100% slower, fraction 0.75.
Run B should take longer than Run A. Use the reference and tolerance in
Validation Case 4.

### Blocked exits
- Each contiguous exit is assigned a stable exit ID.
- Clicking an exit label toggles that exit between open and `CLOSED`.
- A blocked exit has a red hatch overlay and cannot receive people or capacity.
- The last open exit cannot be blocked.
- Recompute routes after an exit is blocked. People reroute to the nearest
  reachable open exit using existing deterministic tie-breaking.
- If a block makes occupants unreachable, identify them, stop them at their
  last valid position, include them in remaining people, and report an
  incomplete status.
- Add a Compare button in the left controls card.
- Compare runs two isolated scenarios using the exact same placed crowd:
  all exits open and the selected exits blocked.
- Both scenarios use the same parameters, slower-walker assignments, and fixed
  0.25-second simulation step.
- The blocked exits remain blocked after Compare.
- The all-open result replaces the live primary results after Compare.
- Show a comparison table with scenario, open exits, blocked exits, total time,
  t50, t90, remaining people, and status.

The default blocked-exit state is no blocked exits, preserving all existing
single-exit validation values.

The blocked-exit hand test and its references are specified in Validation
Case 2.

## Build stages

### 1. Desktop window and component mockup
Build a static, polished desktop Tkinter window before adding behavior.
Include the parameter card, toolbar, grid canvas, control buttons, total/t50/t90
cards, crowd count, and chart placeholders. Show the built-in 60-ft x 40-ft
example as static sample content.

Check:
- All controls and result regions are visible and clearly labeled.
- The layout remains usable at the specified minimum window size and when resized.
- Units appear beside numerical controls and results.
- Walls, exits, obstacles, crowd regions, and people have distinct styles.

### 2. Floor-plan editor
Build the interactive 1-ft-grid editor with Wall, Exit, Obstacle, Crowd Region,
and Erase tools. Support grid drawing and erasing, prevent conflicting
overlap, place exits as contiguous segments on room boundaries, and load the
built-in example plan.

Check:
- Canvas drawing and erasing have predictable grid snapping.
- Exit segments remain on valid boundaries and are 3 to 20 ft wide.
- Conflicting edits are prevented without clearing existing geometry.
- The 60-ft x 40-ft example loads correctly.
- No-exit and invalid-exit states block Start with specific messages.

### 3. Crowd placement and input validation
Build the crowd size, walking speed, door flow, and per-exit width controls.
Add range, step, finite-number, and field-level validation; support
whole-room and drawn-region random placement; and prevent overlapping people,
invalid placement, and unreachable routes.

Check:
- Boundary, step, and nonnumeric values are rejected or visibly corrected.
- 500 people can be placed in open cells for the example room.
- Too-large crowds or unusable regions show a clear failure message.
- People never start on walls, obstacles, exits, or one another.
- Invalid plans disable Start and preserve the last valid plan/results.
- Reset and Load Example return to coherent states.

### 4. Simulation engine
Build fixed `Delta-t` updates, shortest reachable routes to the nearest exit,
deterministic equal-route tie-breaking, stepped local-density walking speed,
per-exit queueing and hard throughput using `F x W_i / 60`, remaining-crowd
metrics, t50/t90, run controls, maximum-duration stopping, and unreachable-
occupant reporting.

Check:
- One-exit capacity is 144 people/min for the validation case.
- Total result is at least 208.3 s and no more than 230 s.
- Door service never exceeds capacity in a simulation interval.
- t50 and t90 include their travel/congestion additions.
- Pause freezes positions, clock, and throughput; Resume continues.
- Reset clears stale chart/results and restores the pre-run state.
- Stalled or unreachable runs stop and explain why.

### 5. Outputs and final verification
Connect live animation, remaining-crowd count, total time in seconds and
minutes, t50/t90 cards, exit status and queue counts, the remaining-people
plot, the run summary, the resizable desktop layout, and the educational-use
disclaimer.

Check:
- Every displayed result uses consistent units.
- The chart stops advancing after Pause or Reset.
- Incomplete and completed runs are visually distinct.
- The validation example passes and its recorded values are filled in.
- The desktop window remains readable at its minimum size and when resized.
- No out-of-scope feature appears as a core capability.
