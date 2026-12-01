"""JSON project-file serialization for evacuation floor plans and settings."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any

from simulation import (
    Cell,
    ROOM_HEIGHT_FT,
    ROOM_WIDTH_FT,
    SimulationParameters,
    calculate_room_plan_from_cell_types,
    calculate_slower_speed_fraction_validation_error,
    validate_simulation_parameters,
    validate_room_plan,
)


PROJECT_FORMAT = "evac-desktop-project"
PROJECT_VERSION = 1
CELL_TYPES = {"wall", "exit", "obstacle", "region"}
SETTING_KEYS = {
    "crowd_size",
    "walking_speed_ft_s",
    "door_flow_people_min_ft",
    "exit_widths_ft",
    "slower_walker_percentage",
    "slower_speed_fraction",
    "placement_mode",
    "blocked_exit_ids",
}


def create_project_document(
    cell_types: dict[Cell, str],
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Build and validate the versioned JSON-ready document."""

    cells = [
        [cell.x, cell.y, kind]
        for cell, kind in sorted(cell_types.items(), key=lambda pair: (pair[0].y, pair[0].x))
        if kind != "empty"
    ]
    document = {
        "format": PROJECT_FORMAT,
        "version": PROJECT_VERSION,
        "room": {"width_ft": ROOM_WIDTH_FT, "height_ft": ROOM_HEIGHT_FT},
        "cells": cells,
        "settings": settings,
    }
    decode_project_document(document)
    return document


def decode_project_document(document: Any) -> tuple[dict[Cell, str], dict[str, Any]]:
    """Validate a complete project document and return safe app-ready values."""

    if not isinstance(document, dict):
        raise ValueError("The project file must contain a JSON object.")
    if document.get("format") != PROJECT_FORMAT:
        raise ValueError("This is not an evacuation simulator project file.")
    version = document.get("version")
    if isinstance(version, bool) or version != PROJECT_VERSION:
        raise ValueError("This project file version is unsupported.")
    if set(document) != {"format", "version", "room", "cells", "settings"}:
        raise ValueError("The project file has missing or unknown top-level data.")

    room = document["room"]
    if not isinstance(room, dict) or room != {
        "width_ft": ROOM_WIDTH_FT,
        "height_ft": ROOM_HEIGHT_FT,
    }:
        raise ValueError(
            f"This app supports project rooms of {ROOM_WIDTH_FT} ft by {ROOM_HEIGHT_FT} ft."
        )

    serialized_cells = document["cells"]
    if not isinstance(serialized_cells, list):
        raise ValueError("Project cell data must be a list.")
    cell_types = {
        Cell(x, y): "empty"
        for y in range(ROOM_HEIGHT_FT)
        for x in range(ROOM_WIDTH_FT)
    }
    for row_number, record in enumerate(serialized_cells, start=1):
        if not isinstance(record, list) or len(record) != 3:
            raise ValueError(f"Cell record {row_number} must contain x, y, and a cell type.")
        x, y, kind = record
        if (
            isinstance(x, bool)
            or not isinstance(x, int)
            or isinstance(y, bool)
            or not isinstance(y, int)
        ):
            raise ValueError(f"Cell record {row_number} coordinates must be integers.")
        if not (0 <= x < ROOM_WIDTH_FT and 0 <= y < ROOM_HEIGHT_FT):
            raise ValueError(f"Cell record {row_number} is outside the room.")
        if not isinstance(kind, str) or kind not in CELL_TYPES:
            raise ValueError(f"Cell record {row_number} has an unsupported cell type.")
        cell = Cell(x, y)
        if cell_types[cell] != "empty":
            raise ValueError(f"Cell ({x}, {y}) is listed more than once.")
        cell_types[cell] = kind

    settings = _validate_settings(document["settings"], cell_types)
    return cell_types, settings


def _validate_settings(raw_settings: Any, cell_types: dict[Cell, str]) -> dict[str, Any]:
    if not isinstance(raw_settings, dict) or set(raw_settings) != SETTING_KEYS:
        raise ValueError("Project settings are missing, invalid, or unsupported.")

    exit_widths = raw_settings["exit_widths_ft"]
    if not isinstance(exit_widths, dict):
        raise ValueError("Exit widths must be stored as an object.")
    numeric_exit_widths: dict[str, float] = {}
    for exit_id, width in exit_widths.items():
        if not isinstance(exit_id, str) or not _is_finite_number(width):
            raise ValueError("Project exit widths must have valid names and numbers.")
        numeric_exit_widths[exit_id] = float(width)

    blocked_ids = raw_settings["blocked_exit_ids"]
    if (
        not isinstance(blocked_ids, list)
        or any(not isinstance(exit_id, str) for exit_id in blocked_ids)
        or len(blocked_ids) != len(set(blocked_ids))
    ):
        raise ValueError("Blocked exit IDs must be a list of unique exit names.")

    placement_mode = raw_settings["placement_mode"]
    if not isinstance(placement_mode, str) or placement_mode not in {"whole", "region"}:
        raise ValueError("Crowd placement mode must be whole or region.")

    plan = calculate_room_plan_from_cell_types(
        ROOM_WIDTH_FT,
        ROOM_HEIGHT_FT,
        cell_types,
        numeric_exit_widths,
    )
    exit_ids = {exit_segment.exit_id for exit_segment in plan.exits}
    if set(numeric_exit_widths) != exit_ids:
        raise ValueError("Project exit widths do not match the exits in the floor plan.")
    geometry_errors = validate_room_plan(plan)
    if geometry_errors:
        raise ValueError(f"Project floor plan is invalid: {geometry_errors[0]}")
    if not set(blocked_ids) <= exit_ids:
        raise ValueError("Project settings refer to an exit that is not in the floor plan.")
    if exit_ids and len(set(blocked_ids)) >= len(exit_ids):
        raise ValueError("Project settings must leave at least one exit open.")

    try:
        parameters = SimulationParameters(
            crowd_size=_require_integer(raw_settings["crowd_size"], "Crowd size"),
            walking_speed_ft_s=_require_number(
                raw_settings["walking_speed_ft_s"], "Walking speed"
            ),
            door_flow_people_min_ft=_require_number(
                raw_settings["door_flow_people_min_ft"], "Maximum door flow"
            ),
            exit_width_ft=next(iter(numeric_exit_widths.values()), 6.0),
            exit_widths_ft=tuple(sorted(numeric_exit_widths.items())),
            slower_walker_percentage=_require_integer(
                raw_settings["slower_walker_percentage"], "Slower walker percentage"
            ),
            slower_speed_fraction=_require_number(
                raw_settings["slower_speed_fraction"], "Reduced speed fraction"
            ),
            blocked_exit_ids=tuple(sorted(blocked_ids)),
        )
    except (TypeError, ValueError) as error:
        raise ValueError(f"Project settings are invalid: {error}") from error

    parameter_errors = validate_simulation_parameters(parameters)
    fraction_error = calculate_slower_speed_fraction_validation_error(
        parameters.slower_speed_fraction
    )
    if fraction_error:
        parameter_errors.append(fraction_error)
    if parameter_errors:
        raise ValueError(f"Project settings are invalid: {parameter_errors[0]}")

    return {
        "crowd_size": parameters.crowd_size,
        "walking_speed_ft_s": parameters.walking_speed_ft_s,
        "door_flow_people_min_ft": parameters.door_flow_people_min_ft,
        "exit_widths_ft": numeric_exit_widths,
        "slower_walker_percentage": parameters.slower_walker_percentage,
        "slower_speed_fraction": parameters.slower_speed_fraction,
        "placement_mode": placement_mode,
        "blocked_exit_ids": tuple(sorted(blocked_ids)),
    }


def save_project_file(path: str | Path, document: dict[str, Any]) -> None:
    """Write a validated project document atomically as UTF-8 JSON."""

    decode_project_document(document)
    destination = Path(path)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=destination.parent, delete=False
        ) as temporary_file:
            json.dump(document, temporary_file, ensure_ascii=False, indent=2, allow_nan=False)
            temporary_file.write("\n")
            temporary_path = temporary_file.name
        os.replace(temporary_path, destination)
    except (OSError, TypeError, ValueError):
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
        raise


def load_project_file(path: str | Path) -> tuple[dict[Cell, str], dict[str, Any]]:
    """Read and validate a complete JSON project file without mutating the app."""

    try:
        with Path(path).open("r", encoding="utf-8") as project_file:
            document = json.load(project_file)
    except json.JSONDecodeError as error:
        raise ValueError("The selected file is not valid JSON.") from error
    except UnicodeDecodeError as error:
        raise ValueError("The selected file is not valid UTF-8 text.") from error
    return decode_project_document(document)


def _is_finite_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def _require_number(value: Any, label: str) -> float:
    if not _is_finite_number(value):
        raise ValueError(f"{label} must be a finite number.")
    return float(value)


def _require_integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer.")
    return value
