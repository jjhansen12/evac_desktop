"""Headless simulation model and calculations for the evacuation simulator.

This module deliberately has no Tkinter or Matplotlib imports so the same
simulation functions can be used by a desktop UI or a headless validation run.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
import math
import random
from typing import Iterable


ROOM_WIDTH_FT = 60
ROOM_HEIGHT_FT = 40
SIMULATION_STEP_SECONDS = 0.25
MAX_SIMULATION_SECONDS = 600.0
LOCAL_DENSITY_RADIUS_CELLS = 4
MEDIUM_DENSITY_THRESHOLD = 25
HIGH_DENSITY_THRESHOLD = 45


@dataclass(frozen=True, order=True)
class Cell:
    """A 1-ft grid location."""

    x: int
    y: int


@dataclass(frozen=True)
class ExitSegment:
    """One contiguous door opening represented by boundary grid cells."""

    exit_id: str
    cells: tuple[Cell, ...]
    width_ft: float


@dataclass(frozen=True)
class RoomPlan:
    """Geometry and exits for a single-floor room."""

    width_ft: int
    height_ft: int
    walls: frozenset[Cell]
    obstacles: frozenset[Cell]
    exits: tuple[ExitSegment, ...]
    crowd_region: frozenset[Cell] = frozenset()


@dataclass(frozen=True)
class SimulationParameters:
    """Values that control one simulation run."""

    crowd_size: int = 500
    walking_speed_ft_s: float = 4.0
    door_flow_people_min_ft: float = 24.0
    exit_width_ft: float = 6.0
    exit_widths_ft: tuple[tuple[str, float], ...] = ()
    step_seconds: float = SIMULATION_STEP_SECONDS
    max_duration_seconds: float = MAX_SIMULATION_SECONDS


@dataclass
class SimulationAgent:
    """One simulated occupant."""

    agent_id: int
    cell: Cell
    move_credit_ft: float = 0.0
    queued_exit_id: str | None = None
    exited: bool = False
    exit_time_seconds: float | None = None


@dataclass
class SimulationState:
    """Mutable state advanced by one fixed simulation step at a time."""

    agents: list[SimulationAgent]
    route_distances: dict[Cell, int]
    next_cells: dict[Cell, Cell]
    exit_queues: dict[str, deque[int]]
    door_credits: dict[str, float]
    exited_by_exit: dict[str, int]
    simulation_time_seconds: float = 0.0
    exited_count: int = 0
    t50_seconds: float | None = None
    t90_seconds: float | None = None
    status: str = "running"


@dataclass(frozen=True)
class SimulationResult:
    """Summary returned by a headless run."""

    status: str
    simulation_time_seconds: float
    total_time_seconds: float | None
    t50_seconds: float | None
    t90_seconds: float | None
    exited_count: int
    remaining_count: int
    queued_count: int
    exited_by_exit: dict[str, int]
    seed: int


def calculate_perimeter_cells(width_ft: int, height_ft: int) -> frozenset[Cell]:
    """Return every grid cell on the room's perimeter."""

    cells = {
        Cell(x, 0) for x in range(width_ft)
    } | {
        Cell(x, height_ft - 1) for x in range(width_ft)
    } | {
        Cell(0, y) for y in range(height_ft)
    } | {
        Cell(width_ft - 1, y) for y in range(height_ft)
    }
    return frozenset(cells)


def calculate_exit_width_from_cells(cells: Iterable[Cell]) -> int:
    """Calculate a straight exit segment's width in 1-ft grid cells."""

    segment = tuple(cells)
    if not segment:
        return 0
    if len({cell.y for cell in segment}) == 1:
        return len({cell.x for cell in segment})
    if len({cell.x for cell in segment}) == 1:
        return len({cell.y for cell in segment})
    return 0


def calculate_exit_groups(exit_cells: Iterable[Cell]) -> tuple[tuple[Cell, ...], ...]:
    """Group cardinally connected exit cells into deterministically ordered exits."""

    remaining = set(exit_cells)
    groups: list[tuple[Cell, ...]] = []
    while remaining:
        first = min(remaining, key=lambda cell: (cell.y, cell.x))
        remaining.remove(first)
        pending = [first]
        group = {first}
        while pending:
            current = pending.pop()
            for neighbor in calculate_neighbor_cells(current):
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    group.add(neighbor)
                    pending.append(neighbor)
        groups.append(tuple(sorted(group, key=lambda cell: (cell.y, cell.x))))
    groups.sort(key=lambda group: (min(cell.y for cell in group), min(cell.x for cell in group)))
    return tuple(groups)


def calculate_cell_types_from_plan(plan: RoomPlan) -> dict[Cell, str]:
    """Convert model geometry into editable wall/exit/obstacle/region cell types."""

    cell_types = {Cell(x, y): "empty" for y in range(plan.height_ft) for x in range(plan.width_ft)}
    for cell in plan.walls:
        cell_types[cell] = "wall"
    for cell in plan.obstacles:
        cell_types[cell] = "obstacle"
    for exit_segment in plan.exits:
        for cell in exit_segment.cells:
            cell_types[cell] = "exit"
    for cell in plan.crowd_region:
        if cell_types.get(cell) == "empty":
            cell_types[cell] = "region"
    return cell_types


def calculate_room_plan_from_cell_types(
    width_ft: int,
    height_ft: int,
    cell_types: dict[Cell, str],
    exit_widths_ft: dict[str, float] | None = None,
) -> RoomPlan:
    """Build a simulation plan from the editor's typed grid cells."""

    walls = frozenset(cell for cell, kind in cell_types.items() if kind == "wall")
    obstacles = frozenset(cell for cell, kind in cell_types.items() if kind == "obstacle")
    crowd_region = frozenset(cell for cell, kind in cell_types.items() if kind == "region")
    exit_groups = calculate_exit_groups(
        cell for cell, kind in cell_types.items() if kind == "exit"
    )
    width_overrides = exit_widths_ft or {}
    exits = tuple(
        ExitSegment(
            f"Exit {index + 1}",
            group,
            float(width_overrides.get(f"Exit {index + 1}", calculate_exit_width_from_cells(group))),
        )
        for index, group in enumerate(exit_groups)
    )
    return RoomPlan(width_ft, height_ft, walls, obstacles, exits, crowd_region)


def calculate_next_cell_type(
    current_type: str,
    active_tool: str,
    cell: Cell,
    width_ft: int,
    height_ft: int,
) -> str | None:
    """Return an allowed editor cell type, or None when the edit conflicts."""

    tool_types = {
        "Wall": "wall",
        "Exit": "exit",
        "Obstacle": "obstacle",
        "Crowd Region": "region",
    }
    if active_tool == "Erase":
        return "empty" if current_type != "empty" else None
    next_type = tool_types.get(active_tool)
    if next_type is None:
        return None
    is_boundary = (
        cell.x == 0 or cell.y == 0
        or cell.x == width_ft - 1 or cell.y == height_ft - 1
    )
    if next_type == "exit" and not is_boundary:
        return None
    if next_type == "wall" and current_type == "exit":
        return None
    if current_type == next_type:
        return None
    if next_type == "exit":
        return next_type if current_type in {"empty", "wall"} else None
    return next_type if current_type == "empty" else None


def calculate_cell_from_canvas_coordinates(
    canvas_x: float,
    canvas_y: float,
    cell_size_px: int,
    width_ft: int,
    height_ft: int,
) -> Cell | None:
    """Map canvas pixel coordinates to an in-bounds 1-ft grid cell."""

    if cell_size_px <= 0 or canvas_x < 0 or canvas_y < 0:
        return None
    cell = Cell(int(canvas_x // cell_size_px), int(canvas_y // cell_size_px))
    if cell.x >= width_ft or cell.y >= height_ft:
        return None
    return cell


def create_example_plan() -> RoomPlan:
    """Create the reference HTML example: 60x40 room, door, and seat blocks."""

    width_ft = ROOM_WIDTH_FT
    height_ft = ROOM_HEIGHT_FT
    exit_cells = tuple(Cell(x, height_ft - 1) for x in range(27, 33))
    obstacles = {
        Cell(x, y)
        for x in range(5, 15)
        for y in range(6, 16)
    } | {
        Cell(x, y)
        for x in range(5, 15)
        for y in range(17, 27)
    }
    walls = calculate_perimeter_cells(width_ft, height_ft) - set(exit_cells)
    exit_segment = ExitSegment("Exit 1", exit_cells, 6.0)
    return RoomPlan(width_ft, height_ft, frozenset(walls), frozenset(obstacles), (exit_segment,))


def create_validation_plan() -> RoomPlan:
    """Create the clear-room geometry used by the single-exit hand case."""

    width_ft = ROOM_WIDTH_FT
    height_ft = ROOM_HEIGHT_FT
    exit_cells = tuple(Cell(x, height_ft - 1) for x in range(27, 33))
    walls = calculate_perimeter_cells(width_ft, height_ft) - set(exit_cells)
    exit_segment = ExitSegment("Exit 1", exit_cells, 6.0)
    return RoomPlan(width_ft, height_ft, frozenset(walls), frozenset(), (exit_segment,))


def calculate_number_validation_error(
    value: object,
    minimum: float,
    maximum: float,
    step: float,
    label: str,
) -> str | None:
    """Return a field error when a numeric value is nonfinite, out of range, or off-step."""

    try:
        number = float(value)
    except (TypeError, ValueError):
        return f"{label} must be a number."
    if not math.isfinite(number):
        return f"{label} must be a finite number."
    if number < minimum or number > maximum:
        return f"{label} must be from {minimum:g} to {maximum:g}."
    if step <= 0:
        return "Validation step must be positive."
    step_count = (number - minimum) / step
    if not math.isclose(step_count, round(step_count), rel_tol=0.0, abs_tol=1e-8):
        return f"{label} must use increments of {step:g}."
    return None


def validate_simulation_parameters(parameters: SimulationParameters) -> list[str]:
    """Validate all user-editable simulation parameters."""

    errors: list[str] = []
    parameter_rules = (
        (parameters.crowd_size, 100, 2000, 50, "Crowd size"),
        (parameters.walking_speed_ft_s, 2, 6, 0.5, "Walking speed"),
        (parameters.door_flow_people_min_ft, 10, 40, 1, "Maximum door flow"),
        (parameters.exit_width_ft, 3, 20, 1, "Exit width"),
    )
    for value, minimum, maximum, step, label in parameter_rules:
        error = calculate_number_validation_error(value, minimum, maximum, step, label)
        if error:
            errors.append(error)
    for exit_id, exit_width in parameters.exit_widths_ft:
        error = calculate_number_validation_error(
            exit_width,
            3,
            20,
            1,
            f"{exit_id} width",
        )
        if error:
            errors.append(error)
    if not math.isfinite(parameters.step_seconds) or parameters.step_seconds <= 0:
        errors.append("Simulation step must be a positive finite number.")
    if not math.isfinite(parameters.max_duration_seconds) or parameters.max_duration_seconds <= 0:
        errors.append("Maximum duration must be a positive finite number.")
    if parameters.step_seconds > 0 and parameters.max_duration_seconds > 0:
        step_count = parameters.max_duration_seconds / parameters.step_seconds
        if not math.isclose(step_count, round(step_count), rel_tol=0.0, abs_tol=1e-8):
            errors.append("Maximum duration must align with the simulation step.")
    return errors


def validate_room_plan(plan: RoomPlan) -> list[str]:
    """Validate room bounds, geometry conflicts, and exit segments."""

    errors: list[str] = []
    if plan.width_ft < 3 or plan.height_ft < 3:
        return ["Room dimensions must be at least 3 ft by 3 ft."]
    all_cells = {
        Cell(x, y)
        for y in range(plan.height_ft)
        for x in range(plan.width_ft)
    }
    if not plan.walls <= all_cells or not plan.obstacles <= all_cells:
        errors.append("Room geometry contains cells outside the room.")
    if plan.walls & plan.obstacles:
        errors.append("Walls and obstacles cannot occupy the same cell.")
    if not plan.exits:
        errors.append("Add at least one exit.")

    perimeter_cells = calculate_perimeter_cells(plan.width_ft, plan.height_ft)
    seen_exit_cells: set[Cell] = set()
    for exit_segment in plan.exits:
        cells = exit_segment.cells
        if not cells:
            errors.append(f"{exit_segment.exit_id} has no cells.")
            continue
        if len(set(cells)) != len(cells):
            errors.append(f"{exit_segment.exit_id} contains duplicate cells.")
        if seen_exit_cells.intersection(cells):
            errors.append("Exit segments cannot overlap.")
        seen_exit_cells.update(cells)
        if any(cell not in all_cells for cell in cells):
            errors.append(f"{exit_segment.exit_id} is outside the room.")
            continue
        if any(cell not in perimeter_cells for cell in cells):
            errors.append(f"{exit_segment.exit_id} must be on the room boundary.")
        if any(cell in plan.walls or cell in plan.obstacles for cell in cells):
            errors.append(f"{exit_segment.exit_id} is blocked by a wall or obstacle.")
        segment_width = calculate_exit_width_from_cells(cells)
        if segment_width < 3 or segment_width > 20:
            errors.append(f"{exit_segment.exit_id} must be a straight 3 to 20 ft segment.")
        ordered = sorted(cells)
        if len({cell.x for cell in ordered}) == 1:
            contiguous = all(b.y - a.y == 1 for a, b in zip(ordered, ordered[1:]))
        elif len({cell.y for cell in ordered}) == 1:
            contiguous = all(b.x - a.x == 1 for a, b in zip(ordered, ordered[1:]))
        else:
            contiguous = False
        if not contiguous:
            errors.append(f"{exit_segment.exit_id} must be contiguous.")
        interior_neighbors = {
            Cell(cell.x, 1) if cell.y == 0 else
            Cell(cell.x, plan.height_ft - 2) if cell.y == plan.height_ft - 1 else
            Cell(1, cell.y) if cell.x == 0 else
            Cell(plan.width_ft - 2, cell.y)
            for cell in cells
        }
        if not any(
            neighbor in all_cells
            and neighbor not in plan.walls
            and neighbor not in plan.obstacles
            for neighbor in interior_neighbors
        ):
            errors.append(f"{exit_segment.exit_id} has no open room-side route.")

    if plan.obstacles & seen_exit_cells:
        errors.append("Exits and obstacles cannot occupy the same cell.")
    return errors


def calculate_open_placement_cells(
    plan: RoomPlan,
    placement_mode: str = "whole",
) -> tuple[Cell, ...]:
    """Return row-major open cells for whole-room or drawn-region placement."""

    exit_cells = {cell for exit_segment in plan.exits for cell in exit_segment.cells}
    return tuple(
        Cell(x, y)
        for y in range(plan.height_ft)
        for x in range(plan.width_ft)
        if Cell(x, y) not in plan.walls
        and Cell(x, y) not in plan.obstacles
        and Cell(x, y) not in exit_cells
        and (placement_mode == "whole" or Cell(x, y) in plan.crowd_region)
    )


def calculate_random_placement(
    plan: RoomPlan,
    crowd_size: int,
    seed: int | None = None,
    placement_mode: str = "whole",
) -> tuple[tuple[Cell, ...], int]:
    """Choose a fresh, nonoverlapping crowd placement and return it with its seed."""

    available_cells = calculate_open_placement_cells(plan, placement_mode)
    if placement_mode == "region" and not plan.crowd_region:
        raise ValueError("Draw a crowd region with open space first.")
    if len(available_cells) < crowd_size:
        raise ValueError(f"Not enough open space to place {crowd_size} people.")
    seed_used = random.SystemRandom().getrandbits(64) if seed is None else seed
    generator = random.Random(seed_used)
    return tuple(generator.sample(available_cells, crowd_size)), seed_used


def calculate_traversable_cells(plan: RoomPlan) -> frozenset[Cell]:
    """Return cells occupants may walk through, including exit cells."""

    exit_cells = {cell for exit_segment in plan.exits for cell in exit_segment.cells}
    return frozenset(
        Cell(x, y)
        for y in range(plan.height_ft)
        for x in range(plan.width_ft)
        if (Cell(x, y) not in plan.walls or Cell(x, y) in exit_cells)
        and Cell(x, y) not in plan.obstacles
    )


def calculate_route_map(plan: RoomPlan) -> tuple[dict[Cell, int], dict[Cell, Cell]]:
    """Calculate shortest distances and deterministic next steps to a nearest exit."""

    traversable = calculate_traversable_cells(plan)
    ordered_exits = sorted(plan.exits, key=lambda exit_segment: exit_segment.exit_id)
    frontier: deque[Cell] = deque()
    distances: dict[Cell, int] = {}
    next_cells: dict[Cell, Cell] = {}
    for exit_segment in ordered_exits:
        for cell in sorted(exit_segment.cells, key=lambda item: (item.y, item.x)):
            if cell in traversable and cell not in distances:
                distances[cell] = 0
                frontier.append(cell)

    while frontier:
        current = frontier.popleft()
        for neighbor in calculate_neighbor_cells(current):
            if neighbor not in traversable or neighbor in distances:
                continue
            distances[neighbor] = distances[current] + 1
            next_cells[neighbor] = current
            frontier.append(neighbor)
    return distances, next_cells


def calculate_neighbor_cells(cell: Cell) -> tuple[Cell, Cell, Cell, Cell]:
    """Return four neighboring cells in deterministic left, right, up, down order."""

    return (
        Cell(cell.x - 1, cell.y),
        Cell(cell.x + 1, cell.y),
        Cell(cell.x, cell.y - 1),
        Cell(cell.x, cell.y + 1),
    )


def validate_simulation_start(
    plan: RoomPlan,
    parameters: SimulationParameters,
    placement: Iterable[Cell],
    placement_mode: str = "whole",
) -> list[str]:
    """Check that a proposed run has valid settings, geometry, space, and routes."""

    errors = validate_simulation_parameters(parameters) + validate_room_plan(plan)
    placement_cells = tuple(placement)
    if len(placement_cells) != parameters.crowd_size:
        errors.append(f"Placement must contain exactly {parameters.crowd_size} people.")
    if len(set(placement_cells)) != len(placement_cells):
        errors.append("People cannot occupy the same cell.")
    if placement_mode not in {"whole", "region"}:
        errors.append("Choose a valid crowd placement mode.")
    if placement_mode == "region" and not plan.crowd_region:
        errors.append("Draw a crowd region with open space first.")
    available_cells = set(calculate_open_placement_cells(plan, placement_mode))
    if any(cell not in available_cells for cell in placement_cells):
        errors.append("People must be placed in open, traversable room cells.")
    if len(available_cells) < parameters.crowd_size:
        errors.append(f"Not enough open space to place {parameters.crowd_size} people.")

    if not errors:
        route_distances, _ = calculate_route_map(plan)
        unreachable_count = sum(cell not in route_distances for cell in placement_cells)
        if unreachable_count:
            errors.append(f"{unreachable_count} people cannot reach an open exit.")
    return errors


def validate_simulation_setup(
    plan: RoomPlan,
    parameters: SimulationParameters,
    placement_mode: str = "whole",
) -> list[str]:
    """Check whether a fresh placement can be made and every candidate can reach an exit."""

    errors = validate_simulation_parameters(parameters) + validate_room_plan(plan)
    if placement_mode not in {"whole", "region"}:
        errors.append("Choose a valid crowd placement mode.")
    if placement_mode == "region" and not plan.crowd_region:
        errors.append("Draw a crowd region with open space first.")
    candidate_cells = calculate_open_placement_cells(plan, placement_mode)
    if len(candidate_cells) < parameters.crowd_size:
        errors.append(f"Not enough open space to place {parameters.crowd_size} people.")
    if not errors:
        route_distances, _ = calculate_route_map(plan)
        unreachable_count = sum(cell not in route_distances for cell in candidate_cells)
        if unreachable_count:
            errors.append(f"{unreachable_count} open cells have no route to an exit.")
    return errors


def calculate_density_offsets(radius_cells: int) -> tuple[tuple[int, int], ...]:
    """Return Manhattan-radius offsets used for local crowd-density counts."""

    return tuple(
        (dx, dy)
        for dy in range(-radius_cells, radius_cells + 1)
        for dx in range(-radius_cells, radius_cells + 1)
        if abs(dx) + abs(dy) <= radius_cells
    )


def calculate_local_density_counts(agents: Iterable[SimulationAgent]) -> dict[int, int]:
    """Count active occupants within four Manhattan grid cells of each agent."""

    active_agents = tuple(agent for agent in agents if not agent.exited)
    occupants_per_cell = Counter(agent.cell for agent in active_agents)
    offsets = calculate_density_offsets(LOCAL_DENSITY_RADIUS_CELLS)
    return {
        agent.agent_id: sum(
            occupants_per_cell.get(Cell(agent.cell.x + dx, agent.cell.y + dy), 0)
            for dx, dy in offsets
        )
        for agent in active_agents
    }


def calculate_effective_walking_speed(
    base_speed_ft_s: float,
    nearby_count: int,
) -> float:
    """Apply the reference model's stepped local-density speed adjustment."""

    if nearby_count >= HIGH_DENSITY_THRESHOLD:
        return base_speed_ft_s * 0.25
    if nearby_count >= MEDIUM_DENSITY_THRESHOLD:
        return base_speed_ft_s * 0.5
    return base_speed_ft_s


def calculate_movement_step_count(
    effective_speed_ft_s: float,
    elapsed_step_seconds: float,
    existing_credit_ft: float,
) -> tuple[int, float]:
    """Convert speed and elapsed time into whole-cell movement plus fractional credit."""

    next_credit_ft = existing_credit_ft + effective_speed_ft_s * elapsed_step_seconds
    step_count = math.floor(next_credit_ft + 1e-12)
    return step_count, next_credit_ft - step_count


def calculate_door_capacity_people_per_second(
    door_flow_people_min_ft: float,
    exit_width_ft: float,
) -> float:
    """Convert per-foot door flow and exit width to people per second."""

    return door_flow_people_min_ft * exit_width_ft / 60.0


def calculate_exit_width_for_parameters(
    parameters: SimulationParameters,
    exit_segment: ExitSegment,
) -> float:
    """Get an exit's validated user width, falling back to the run default."""

    return dict(parameters.exit_widths_ft).get(exit_segment.exit_id, parameters.exit_width_ft)


def calculate_door_service_allowance(
    door_flow_people_min_ft: float,
    exit_width_ft: float,
    elapsed_step_seconds: float,
    existing_credit_people: float,
) -> tuple[int, float]:
    """Calculate whole people available this step while carrying fractional capacity."""

    accumulated_credit = existing_credit_people + calculate_door_capacity_people_per_second(
        door_flow_people_min_ft,
        exit_width_ft,
    ) * elapsed_step_seconds
    allowance = math.floor(accumulated_credit + 1e-12)
    remainder = accumulated_credit - allowance
    return allowance, remainder


def calculate_remaining_people(total_people: int, exited_people: int) -> int:
    """Calculate the number still in the room."""

    return max(0, total_people - exited_people)


def calculate_milestone_count(total_people: int, fraction: float) -> int:
    """Calculate the first integer exit count that reaches a crowd fraction."""

    return min(total_people, math.ceil(total_people * fraction))


def calculate_run_status(
    remaining_people: int,
    elapsed_seconds: float,
    max_duration_seconds: float,
) -> str:
    """Return running, complete, or incomplete for the current run state."""

    if remaining_people == 0:
        return "complete"
    if elapsed_seconds >= max_duration_seconds:
        return "incomplete"
    return "running"


def initialize_simulation_state(
    plan: RoomPlan,
    placement: Iterable[Cell],
) -> SimulationState:
    """Create agent, route, queue, and throughput-credit state for a run."""

    route_distances, next_cells = calculate_route_map(plan)
    agents = [SimulationAgent(agent_id, cell) for agent_id, cell in enumerate(placement)]
    return SimulationState(
        agents=agents,
        route_distances=route_distances,
        next_cells=next_cells,
        exit_queues={exit_segment.exit_id: deque() for exit_segment in plan.exits},
        door_credits={exit_segment.exit_id: 0.0 for exit_segment in plan.exits},
        exited_by_exit={exit_segment.exit_id: 0 for exit_segment in plan.exits},
    )


def calculate_agent_exit_lookup(plan: RoomPlan) -> dict[Cell, str]:
    """Map each exit cell to its stable exit ID."""

    return {
        cell: exit_segment.exit_id
        for exit_segment in plan.exits
        for cell in exit_segment.cells
    }


def calculate_queue_length(state: SimulationState) -> int:
    """Count occupants waiting at all exits."""

    return sum(len(queue) for queue in state.exit_queues.values())


def advance_simulation_step(
    state: SimulationState,
    plan: RoomPlan,
    parameters: SimulationParameters,
) -> SimulationState:
    """Advance all active agents, exit queues, metrics, and simulation time once."""

    if state.status != "running":
        return state

    door_allowances: dict[str, int] = {}
    for exit_segment in plan.exits:
        allowance, credit = calculate_door_service_allowance(
            parameters.door_flow_people_min_ft,
            calculate_exit_width_for_parameters(parameters, exit_segment),
            parameters.step_seconds,
            state.door_credits[exit_segment.exit_id],
        )
        door_allowances[exit_segment.exit_id] = allowance
        state.door_credits[exit_segment.exit_id] = credit

    local_density = calculate_local_density_counts(state.agents)
    exit_lookup = calculate_agent_exit_lookup(plan)
    new_arrivals: dict[str, list[int]] = {exit_segment.exit_id: [] for exit_segment in plan.exits}

    for agent in state.agents:
        if agent.exited or agent.queued_exit_id is not None:
            continue
        effective_speed = calculate_effective_walking_speed(
            parameters.walking_speed_ft_s,
            local_density.get(agent.agent_id, 0),
        )
        movement_count, agent.move_credit_ft = calculate_movement_step_count(
            effective_speed,
            parameters.step_seconds,
            agent.move_credit_ft,
        )
        for _ in range(movement_count):
            next_cell = state.next_cells.get(agent.cell)
            if next_cell is None:
                break
            agent.cell = next_cell
            exit_id = exit_lookup.get(agent.cell)
            if exit_id is not None:
                agent.queued_exit_id = exit_id
                new_arrivals[exit_id].append(agent.agent_id)
                break

    for exit_segment in plan.exits:
        exit_id = exit_segment.exit_id
        queue = state.exit_queues[exit_id]
        queue.extend(new_arrivals[exit_id])
        for _ in range(min(door_allowances[exit_id], len(queue))):
            agent_id = queue.popleft()
            agent = state.agents[agent_id]
            agent.exited = True
            agent.queued_exit_id = None
            state.exited_by_exit[exit_id] += 1
            state.exited_count += 1

    state.simulation_time_seconds += parameters.step_seconds
    t50_count = calculate_milestone_count(len(state.agents), 0.50)
    t90_count = calculate_milestone_count(len(state.agents), 0.90)
    if state.t50_seconds is None and state.exited_count >= t50_count:
        state.t50_seconds = state.simulation_time_seconds
    if state.t90_seconds is None and state.exited_count >= t90_count:
        state.t90_seconds = state.simulation_time_seconds
    remaining = calculate_remaining_people(len(state.agents), state.exited_count)
    state.status = calculate_run_status(
        remaining,
        state.simulation_time_seconds,
        parameters.max_duration_seconds,
    )
    return state


def calculate_simulation_result(state: SimulationState, seed: int) -> SimulationResult:
    """Build a display-ready immutable summary from the final model state."""

    total_people = len(state.agents)
    remaining = calculate_remaining_people(total_people, state.exited_count)
    total_time = state.simulation_time_seconds if state.status == "complete" else None
    return SimulationResult(
        status=state.status,
        simulation_time_seconds=state.simulation_time_seconds,
        total_time_seconds=total_time,
        t50_seconds=state.t50_seconds,
        t90_seconds=state.t90_seconds,
        exited_count=state.exited_count,
        remaining_count=remaining,
        queued_count=calculate_queue_length(state),
        exited_by_exit=dict(state.exited_by_exit),
        seed=seed,
    )


def run_simulation(
    plan: RoomPlan,
    parameters: SimulationParameters,
    seed: int | None = None,
    placement_mode: str = "whole",
) -> SimulationResult:
    """Run a complete headless simulation and return its final summary."""

    errors = validate_simulation_parameters(parameters) + validate_room_plan(plan)
    if errors:
        raise ValueError("\n".join(errors))

    placement, seed_used = calculate_random_placement(
        plan,
        parameters.crowd_size,
        seed,
        placement_mode,
    )
    start_errors = validate_simulation_start(plan, parameters, placement, placement_mode)
    if start_errors:
        raise ValueError("\n".join(start_errors))

    state = initialize_simulation_state(plan, placement)
    max_step_count = math.ceil(
        parameters.max_duration_seconds / parameters.step_seconds - 1e-12
    )
    for _ in range(max_step_count):
        advance_simulation_step(state, plan, parameters)
        if state.status != "running":
            break
    return calculate_simulation_result(state, seed_used)


def calculate_formatted_duration(seconds: float | None) -> str:
    """Format seconds as a compact seconds and minutes string."""

    if seconds is None:
        return "—"
    whole_seconds = max(0, int(round(seconds)))
    minutes, remaining_seconds = divmod(whole_seconds, 60)
    return f"{seconds:.1f} s ({minutes} min {remaining_seconds:02d} s)"


def calculate_door_limited_time_seconds(
    crowd_size: int,
    door_flow_people_min_ft: float,
    exit_width_ft: float,
    evacuated_fraction: float = 1.0,
) -> float:
    """Calculate a door-only lower-bound time for a crowd fraction."""

    capacity_people_per_minute = door_flow_people_min_ft * exit_width_ft
    people_to_serve = crowd_size * evacuated_fraction
    return people_to_serve / capacity_people_per_minute * 60.0
