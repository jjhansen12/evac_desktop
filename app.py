"""Tkinter editor and run-summary window for the evacuation simulator."""

from __future__ import annotations

from queue import Empty, Queue
import math
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from simulation import (
    Cell,
    ROOM_HEIGHT_FT,
    ROOM_WIDTH_FT,
    SimulationParameters,
    SimulationResult,
    calculate_cell_from_canvas_coordinates,
    calculate_cell_types_from_plan,
    calculate_formatted_duration,
    calculate_next_cell_type,
    calculate_number_validation_error,
    calculate_open_placement_cells,
    calculate_random_placement,
    calculate_room_plan_from_cell_types,
    create_example_plan,
    run_simulation,
    validate_simulation_parameters,
    validate_room_plan,
    validate_simulation_setup,
    validate_simulation_start,
)


class EvacuationApp:
    """Desktop interface for editing a plan and placing a crowd."""

    CELL_SIZE_PX = 10
    DRAWING_TOOLS = ("Wall", "Exit", "Obstacle", "Crowd Region", "Erase")

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Stadium Evacuation Simulator")
        self.root.geometry("1180x800")
        self.root.minsize(1080, 720)
        self.plan = create_example_plan()
        self.cell_types = calculate_cell_types_from_plan(self.plan)
        self.active_tool = "Wall"
        self.last_drawn_cell: Cell | None = None
        self.preview_placement: tuple[Cell, ...] = ()
        self.is_running = False
        self.has_plan_edits = False
        self.exit_width_vars: dict[str, tk.StringVar] = {}
        self.exit_width_error_vars: dict[str, tk.StringVar] = {}
        self.exit_width_defaults: dict[str, float] = {}
        self.exit_width_widgets: dict[str, tuple[ttk.Spinbox, ttk.Label]] = {}
        self.exit_group_signature: tuple[tuple[str, tuple[Cell, ...]], ...] | None = None
        self.input_widgets: list[tk.Widget] = []
        self.cell_items: dict[Cell, int] = {}
        self.plan_refresh_callback_id: str | None = None
        self.worker_messages: Queue[tuple[str, object]] = Queue()
        self.poll_callback_id: str | None = None

        self.crowd_size_var = tk.IntVar(value=500)
        self.walking_speed_var = tk.DoubleVar(value=4.0)
        self.door_flow_var = tk.StringVar(value="24")
        self.crowd_placement_var = tk.StringVar(value="Random in whole room")
        self.crowd_size_label_var = tk.StringVar(value="500 people")
        self.walking_speed_label_var = tk.StringVar(value="4.0 ft/s")
        self.plan_status_var = tk.StringVar(value="Example plan loaded")
        self.run_status_var = tk.StringVar(value="Not started")
        self.door_flow_error_var = tk.StringVar(value="")
        self.total_time_var = tk.StringVar(value="—")
        self.t50_var = tk.StringVar(value="—")
        self.t90_var = tk.StringVar(value="—")
        self.remaining_var = tk.StringVar(value="500 people")
        self.exit_summary_var = tk.StringVar(value="Not started")
        self.seed_var = tk.StringVar(value="—")

        self._build_window()
        self._sync_exit_width_controls()
        self._draw_canvas()
        self._refresh_plan_status()
        self.root.protocol("WM_DELETE_WINDOW", self._close_window)

    def _build_window(self) -> None:
        """Create the input panel, editor canvas, and run summary."""

        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=0, minsize=330)
        outer.columnconfigure(1, weight=1, minsize=650)
        outer.rowconfigure(1, weight=1)

        heading = ttk.Frame(outer)
        heading.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        heading.columnconfigure(0, weight=1)
        ttk.Label(
            heading,
            text="Stadium Evacuation Simulator",
            font=("TkDefaultFont", 16, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            heading,
            text="Python desktop preview",
            foreground="#667085",
        ).grid(row=0, column=1, sticky="e")

        controls = ttk.LabelFrame(outer, text="Simulation inputs", padding=12)
        controls.grid(row=1, column=0, sticky="new", padx=(0, 8))
        controls.columnconfigure(0, weight=1)

        self._add_scale_control(
            controls,
            row=0,
            label="Crowd size",
            variable=self.crowd_size_var,
            value_label=self.crowd_size_label_var,
            minimum=100,
            maximum=2000,
            resolution=50,
            unit="people",
        )
        self._add_scale_control(
            controls,
            row=1,
            label="Walking speed",
            variable=self.walking_speed_var,
            value_label=self.walking_speed_label_var,
            minimum=2,
            maximum=6,
            resolution=0.5,
            unit="ft/s",
        )
        self._add_numeric_control(
            controls,
            row=2,
            label="Maximum door flow",
            variable=self.door_flow_var,
            minimum=10,
            maximum=40,
            increment=1,
            unit="people/min/ft",
            error_var=self.door_flow_error_var,
        )
        self.exit_width_frame = ttk.LabelFrame(controls, text="Exit widths", padding=8)
        self.exit_width_frame.grid(row=4, column=0, sticky="ew", pady=(6, 8))

        placement_frame = ttk.Frame(controls)
        placement_frame.grid(row=5, column=0, sticky="ew", pady=(0, 8))
        placement_frame.columnconfigure(0, weight=1)
        ttk.Label(placement_frame, text="Crowd placement").grid(row=0, column=0, sticky="w")
        self.placement_menu = ttk.Combobox(
            placement_frame,
            textvariable=self.crowd_placement_var,
            values=("Random in whole room", "Random in drawn region"),
            state="readonly",
        )
        self.placement_menu.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.placement_menu.bind("<<ComboboxSelected>>", self._on_input_event)

        ttk.Separator(controls).grid(row=6, column=0, sticky="ew", pady=8)
        ttk.Label(
            controls,
            text="Crowd preview uses the selected placement mode. Start creates a fresh placement.",
            wraplength=295,
            foreground="#475467",
        ).grid(row=7, column=0, sticky="w", pady=(0, 8))

        button_row = ttk.Frame(controls)
        button_row.grid(row=8, column=0, sticky="ew")
        for column in range(3):
            button_row.columnconfigure(column, weight=1)
        self.start_button = ttk.Button(button_row, text="Start", command=self._start_run)
        self.start_button.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.reset_button = ttk.Button(button_row, text="Reset", command=self._reset_results)
        self.reset_button.grid(row=0, column=1, sticky="ew", padx=5)
        self.load_button = ttk.Button(button_row, text="Load Example", command=self._load_example)
        self.load_button.grid(row=0, column=2, sticky="ew", padx=(5, 0))

        work_area = ttk.Frame(outer)
        work_area.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        work_area.columnconfigure(0, weight=1)
        work_area.rowconfigure(2, weight=1)

        toolbar = ttk.Frame(work_area)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(toolbar, text="Floor-plan tools").pack(side="left", padx=(0, 8))
        self.tool_buttons: dict[str, tk.Button] = {}
        for tool in self.DRAWING_TOOLS:
            button = tk.Button(
                toolbar,
                text=tool,
                relief="sunken" if tool == self.active_tool else "raised",
                padx=8,
                pady=3,
                command=lambda selected_tool=tool: self._set_active_tool(selected_tool),
            )
            button.pack(side="left", padx=2)
            self.tool_buttons[tool] = button

        plan_bar = ttk.Frame(work_area)
        plan_bar.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        plan_bar.columnconfigure(1, weight=1)
        ttk.Label(plan_bar, text="60 ft × 40 ft · 1 grid square = 1 ft").grid(
            row=0, column=0, sticky="w", padx=(0, 12)
        )
        self.plan_status_label = ttk.Label(
            plan_bar,
            textvariable=self.plan_status_var,
            foreground="#16866d",
            anchor="e",
        )
        self.plan_status_label.grid(row=0, column=1, sticky="ew")

        canvas_frame = ttk.Frame(work_area)
        canvas_frame.grid(row=2, column=0, sticky="nsew")
        canvas_frame.columnconfigure(0, weight=1)
        canvas_frame.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(
            canvas_frame,
            width=ROOM_WIDTH_FT * self.CELL_SIZE_PX,
            height=ROOM_HEIGHT_FT * self.CELL_SIZE_PX,
            background="white",
            highlightthickness=1,
            highlightbackground="#cbd5e1",
            cursor="crosshair",
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.bind("<Button-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)

        legend = ttk.Frame(work_area)
        legend.grid(row=3, column=0, sticky="ew", pady=(6, 8))
        self._add_legend_item(legend, "#3d4658", "Wall")
        self._add_legend_item(legend, "#38a87a", "Exit")
        self._add_legend_item(legend, "#9aa4b2", "Obstacle")
        self._add_legend_item(legend, "#dce6ff", "Crowd region")
        self._add_legend_item(legend, "#3157d5", "People")

        results = ttk.LabelFrame(work_area, text="Run summary", padding=9)
        results.grid(row=4, column=0, sticky="ew")
        for column in range(4):
            results.columnconfigure(column, weight=1)
        self._add_compact_result(results, 0, 0, "Status", self.run_status_var)
        self._add_compact_result(results, 0, 2, "Total time", self.total_time_var)
        self._add_compact_result(results, 1, 0, "t50", self.t50_var)
        self._add_compact_result(results, 1, 2, "t90", self.t90_var)
        self._add_compact_result(results, 2, 0, "Remaining", self.remaining_var)
        self._add_compact_result(results, 2, 2, "Exit service", self.exit_summary_var)
        ttk.Label(results, textvariable=self.seed_var, foreground="#667085").grid(
            row=3, column=0, columnspan=4, sticky="e", padx=8, pady=(5, 0)
        )

    def _add_scale_control(
        self,
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        variable: tk.Variable,
        value_label: tk.StringVar,
        minimum: float,
        maximum: float,
        resolution: float,
        unit: str,
    ) -> None:
        """Add a labeled stepped scale and its current value."""

        field = ttk.Frame(parent)
        field.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        field.columnconfigure(0, weight=1)
        label_row = ttk.Frame(field)
        label_row.grid(row=0, column=0, sticky="ew")
        label_row.columnconfigure(0, weight=1)
        ttk.Label(label_row, text=label).grid(row=0, column=0, sticky="w")
        ttk.Label(label_row, textvariable=value_label, foreground="#3157d5").grid(
            row=0, column=1, sticky="e"
        )
        scale = tk.Scale(
            field,
            from_=minimum,
            to=maximum,
            resolution=resolution,
            orient="horizontal",
            showvalue=False,
            variable=variable,
            highlightthickness=0,
            command=lambda value: self._update_scale_label(value, value_label, unit),
        )
        scale.grid(row=1, column=0, sticky="ew")
        self.input_widgets.append(scale)
        bounds = ttk.Frame(field)
        bounds.grid(row=2, column=0, sticky="ew")
        ttk.Label(bounds, text=f"{minimum:g} {unit}", foreground="#667085").pack(side="left")
        ttk.Label(bounds, text=f"{maximum:g} {unit}", foreground="#667085").pack(side="right")

    def _update_scale_label(self, value: str, label: tk.StringVar, unit: str) -> None:
        """Format a scale value and schedule input validation."""

        number = float(value)
        if unit == "ft/s":
            label.set(f"{number:.1f} {unit}")
        else:
            label.set(f"{int(round(number)):,} {unit}")
        self._on_input_event()

    def _add_numeric_control(
        self,
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        variable: tk.StringVar,
        minimum: int,
        maximum: int,
        increment: int,
        unit: str,
        error_var: tk.StringVar,
    ) -> ttk.Spinbox:
        """Add a labeled numeric spinbox, unit, and field-level error."""

        field = ttk.Frame(parent)
        field.grid(row=row, column=0, sticky="ew", pady=6)
        field.columnconfigure(1, weight=1)
        ttk.Label(field, text=label).grid(row=0, column=0, sticky="w")
        spinbox = ttk.Spinbox(
            field,
            textvariable=variable,
            from_=minimum,
            to=maximum,
            increment=increment,
            width=8,
        )
        spinbox.grid(row=0, column=1, sticky="e", padx=(8, 4))
        ttk.Label(field, text=unit, foreground="#667085").grid(row=0, column=2, sticky="w")
        error = ttk.Label(field, textvariable=error_var, foreground="#c84a42", wraplength=260)
        error.grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 0))
        spinbox.bind("<KeyRelease>", self._on_input_event)
        spinbox.bind("<FocusOut>", self._on_input_event)
        spinbox.bind("<<Increment>>", self._on_input_event)
        spinbox.bind("<<Decrement>>", self._on_input_event)
        self.input_widgets.append(spinbox)
        return spinbox

    @staticmethod
    def _add_compact_result(
        parent: ttk.LabelFrame,
        row: int,
        column: int,
        label: str,
        value: tk.StringVar,
    ) -> None:
        """Add a compact labeled value pair to the results panel."""

        ttk.Label(parent, text=label, foreground="#667085").grid(
            row=row,
            column=column,
            sticky="w",
            pady=3,
            padx=(8, 4),
        )
        ttk.Label(parent, textvariable=value, font=("TkDefaultFont", 10, "bold")).grid(
            row=row,
            column=column + 1,
            sticky="w",
            pady=3,
            padx=(0, 8),
        )

    @staticmethod
    def _add_legend_item(parent: ttk.Frame, color: str, label: str) -> None:
        """Add a color swatch and label to the canvas legend."""

        item = ttk.Frame(parent)
        item.pack(side="left", padx=(0, 14))
        swatch = tk.Canvas(item, width=12, height=12, highlightthickness=0)
        swatch.pack(side="left", padx=(0, 4))
        swatch.create_rectangle(1, 1, 11, 11, fill=color, outline=color)
        ttk.Label(item, text=label, foreground="#475467").pack(side="left")

    def _sync_exit_width_controls(self) -> None:
        """Keep one validated width input for each current contiguous exit."""

        geometry_plan = calculate_room_plan_from_cell_types(
            ROOM_WIDTH_FT,
            ROOM_HEIGHT_FT,
            self.cell_types,
        )
        signature = tuple((exit.exit_id, exit.cells) for exit in geometry_plan.exits)
        if signature == self.exit_group_signature:
            return
        self.exit_group_signature = signature
        for spinbox, _error_label in self.exit_width_widgets.values():
            if spinbox in self.input_widgets:
                self.input_widgets.remove(spinbox)

        previous_vars = self.exit_width_vars
        previous_defaults = self.exit_width_defaults
        self.exit_width_vars = {}
        self.exit_width_error_vars = {}
        self.exit_width_defaults = {}
        self.exit_width_widgets = {}
        for child in self.exit_width_frame.winfo_children():
            child.destroy()

        if not geometry_plan.exits:
            ttk.Label(
                self.exit_width_frame,
                text="Draw a valid exit on the room boundary.",
                foreground="#667085",
                wraplength=260,
            ).grid(row=0, column=0, sticky="w")
            return

        for row, exit_segment in enumerate(geometry_plan.exits):
            exit_id = exit_segment.exit_id
            geometric_width = exit_segment.width_ft
            default_value = geometric_width
            variable = previous_vars.get(exit_id, tk.StringVar(value=f"{geometric_width:g}"))
            if exit_id in previous_defaults and exit_id in previous_vars:
                try:
                    prior_value = float(previous_vars[exit_id].get())
                except ValueError:
                    prior_value = math.nan
                if math.isclose(prior_value, previous_defaults[exit_id], abs_tol=1e-8):
                    variable.set(f"{geometric_width:g}")

            error_var = tk.StringVar(value="")
            self.exit_width_vars[exit_id] = variable
            self.exit_width_error_vars[exit_id] = error_var
            self.exit_width_defaults[exit_id] = default_value

            row_frame = ttk.Frame(self.exit_width_frame)
            row_frame.grid(row=row, column=0, sticky="ew", pady=2)
            row_frame.columnconfigure(1, weight=1)
            ttk.Label(row_frame, text=f"{exit_id} width").grid(row=0, column=0, sticky="w")
            spinbox = ttk.Spinbox(
                row_frame,
                textvariable=variable,
                from_=3,
                to=20,
                increment=1,
                width=7,
            )
            spinbox.grid(row=0, column=1, sticky="e", padx=(6, 4))
            ttk.Label(row_frame, text="ft", foreground="#667085").grid(row=0, column=2, sticky="w")
            error_label = ttk.Label(row_frame, textvariable=error_var, foreground="#c84a42")
            error_label.grid(row=1, column=0, columnspan=3, sticky="w")
            spinbox.bind("<KeyRelease>", self._on_input_event)
            spinbox.bind("<FocusOut>", self._on_input_event)
            spinbox.bind("<<Increment>>", self._on_input_event)
            spinbox.bind("<<Decrement>>", self._on_input_event)
            self.exit_width_widgets[exit_id] = (spinbox, error_label)
            self.input_widgets.append(spinbox)

    def _build_room_plan(self):
        """Convert the edited cell grid and valid exit widths into a room plan."""

        exit_widths: dict[str, float] = {}
        for exit_id, variable in self.exit_width_vars.items():
            try:
                exit_widths[exit_id] = float(variable.get())
            except (TypeError, ValueError):
                continue
        return calculate_room_plan_from_cell_types(
            ROOM_WIDTH_FT,
            ROOM_HEIGHT_FT,
            self.cell_types,
            exit_widths,
        )

    def _read_parameters(self) -> tuple[SimulationParameters | None, list[str]]:
        """Read UI values and return a validated parameter object."""

        errors: list[str] = []
        door_error = calculate_number_validation_error(
            self.door_flow_var.get(), 10, 40, 1, "Maximum door flow"
        )
        self.door_flow_error_var.set(door_error or "")
        try:
            door_flow = float(self.door_flow_var.get())
        except (TypeError, ValueError):
            door_flow = 24.0
        if door_error:
            errors.append(door_error)

        exit_widths: list[tuple[str, float]] = []
        for exit_id, variable in self.exit_width_vars.items():
            error = calculate_number_validation_error(
                variable.get(), 3, 20, 1, f"{exit_id} width"
            )
            self.exit_width_error_vars[exit_id].set(error or "")
            try:
                width = float(variable.get())
            except (TypeError, ValueError):
                width = 6.0
            exit_widths.append((exit_id, width))
            if error:
                errors.append(error)

        try:
            parameters = SimulationParameters(
                crowd_size=int(self.crowd_size_var.get()),
                walking_speed_ft_s=float(self.walking_speed_var.get()),
                door_flow_people_min_ft=door_flow,
                exit_width_ft=exit_widths[0][1] if exit_widths else 6.0,
                exit_widths_ft=tuple(exit_widths),
            )
        except (TypeError, ValueError):
            return None, errors + ["Enter valid numeric values for all simulation inputs."]
        errors.extend(validate_simulation_parameters(parameters))
        return parameters, errors

    def _schedule_plan_refresh(self, _event: object = None) -> None:
        """Debounce plan validation and crowd-preview rendering during edits."""

        if self.plan_refresh_callback_id is not None:
            self.root.after_cancel(self.plan_refresh_callback_id)
        self.plan_refresh_callback_id = self.root.after(90, self._refresh_plan_status)

    def _refresh_plan_status(self) -> None:
        """Refresh geometry/input errors, Start availability, and preview dots."""

        self.plan_refresh_callback_id = None
        self._sync_exit_width_controls()
        parameters, parameter_errors = self._read_parameters()
        plan = self._build_room_plan()
        plan_errors = validate_room_plan(plan)
        placement_mode = self._selected_placement_mode()
        setup_errors = (
            validate_simulation_setup(plan, parameters, placement_mode)
            if parameters is not None
            else []
        )
        error = (
            parameter_errors[0] if parameter_errors
            else plan_errors[0] if plan_errors
            else setup_errors[0] if setup_errors
            else ""
        )

        self.plan = plan
        self._draw_crowd_preview()
        self._draw_exit_labels()
        if self.is_running:
            self.start_button.configure(state="disabled")
        elif error:
            self.plan_status_var.set(error)
            self.plan_status_label.configure(foreground="#c84a42")
            self.start_button.configure(state="disabled")
        else:
            available_count = len(calculate_open_placement_cells(plan, placement_mode))
            self.plan_status_var.set(f"Plan valid · {available_count:,} open cells")
            self.plan_status_label.configure(foreground="#16866d")
            self.start_button.configure(state="normal")

    def _selected_placement_mode(self) -> str:
        """Translate the dropdown label to the simulation placement mode."""

        return "region" if self.crowd_placement_var.get() == "Random in drawn region" else "whole"

    def _on_input_event(self, _event: object = None) -> None:
        """Invalidate stale results and recheck input/placement readiness."""

        if self.is_running:
            return
        self.preview_placement = ()
        self._clear_run_results()
        self._draw_crowd_preview()
        self._schedule_plan_refresh()

    def _set_active_tool(self, selected_tool: str) -> None:
        """Select an editor tool and update its pressed appearance."""

        if self.is_running:
            return
        self.active_tool = selected_tool
        for tool, button in self.tool_buttons.items():
            button.configure(relief="sunken" if tool == selected_tool else "raised")

    def _draw_canvas(self) -> None:
        """Draw the room's editable 1-ft cell grid."""

        self.canvas.delete("all")
        self.cell_items.clear()
        for y in range(ROOM_HEIGHT_FT):
            for x in range(ROOM_WIDTH_FT):
                cell = Cell(x, y)
                x1 = x * self.CELL_SIZE_PX
                y1 = y * self.CELL_SIZE_PX
                item = self.canvas.create_rectangle(
                    x1,
                    y1,
                    x1 + self.CELL_SIZE_PX,
                    y1 + self.CELL_SIZE_PX,
                    outline="#dfe5ee",
                    width=1,
                    fill="white",
                )
                self.cell_items[cell] = item
                self._draw_cell(cell)
        self._draw_crowd_preview()
        self._draw_exit_labels()

    def _draw_exit_labels(self) -> None:
        """Draw a width label just inside the room beside each exit opening."""

        self.canvas.delete("exit-label")
        for exit_segment in self.plan.exits:
            if not exit_segment.cells:
                continue
            center_x = sum(cell.x + 0.5 for cell in exit_segment.cells) / len(exit_segment.cells)
            center_y = sum(cell.y + 0.5 for cell in exit_segment.cells) / len(exit_segment.cells)
            if all(cell.y == 0 for cell in exit_segment.cells):
                center_y = 1.5
            elif all(cell.y == ROOM_HEIGHT_FT - 1 for cell in exit_segment.cells):
                center_y = ROOM_HEIGHT_FT - 1.5
            elif all(cell.x == 0 for cell in exit_segment.cells):
                center_x = 1.5
            elif all(cell.x == ROOM_WIDTH_FT - 1 for cell in exit_segment.cells):
                center_x = ROOM_WIDTH_FT - 1.5
            self.canvas.create_text(
                center_x * self.CELL_SIZE_PX,
                center_y * self.CELL_SIZE_PX,
                text=f"{exit_segment.exit_id.upper()} · {exit_segment.width_ft:g} ft",
                fill="#176b55",
                font=("TkDefaultFont", 8, "bold"),
                tags=("exit-label",),
            )

    def _draw_cell(self, cell: Cell) -> None:
        """Apply the visual style for one editor cell."""

        item = self.cell_items.get(cell)
        if item is None:
            return
        kind = self.cell_types.get(cell, "empty")
        styles = {
            "empty": ("white", ""),
            "wall": ("#3d4658", ""),
            "exit": ("#38a87a", ""),
            "obstacle": ("#9aa4b2", ""),
            "region": ("#dce6ff", "gray25"),
        }
        fill, stipple = styles.get(kind, styles["empty"])
        self.canvas.itemconfigure(item, fill=fill, stipple=stipple)

    def _draw_crowd_preview(self) -> None:
        """Draw the current placement as static dots, not animated agents."""

        if not hasattr(self, "canvas"):
            return
        self.canvas.delete("crowd-preview")
        radius = 2.8
        for cell in self.preview_placement:
            center_x = (cell.x + 0.5) * self.CELL_SIZE_PX
            center_y = (cell.y + 0.5) * self.CELL_SIZE_PX
            self.canvas.create_oval(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                fill="#3157d5",
                outline="",
                tags=("crowd-preview",),
            )

    def _on_canvas_press(self, event: tk.Event) -> None:
        """Apply the selected drawing tool to the clicked cell."""

        if self.is_running:
            return
        self.last_drawn_cell = None
        self._apply_tool_at_canvas_position(event.x, event.y)

    def _on_canvas_motion(self, event: tk.Event) -> None:
        """Continue a drawing stroke as the pointer crosses grid cells."""

        if self.is_running:
            return
        self._apply_tool_at_canvas_position(event.x, event.y)

    def _on_canvas_release(self, _event: tk.Event) -> None:
        """End the current drawing stroke."""

        self.last_drawn_cell = None

    def _apply_tool_at_canvas_position(self, canvas_x: float, canvas_y: float) -> None:
        """Map a pointer position to a cell and apply a conflict-safe edit."""

        cell = calculate_cell_from_canvas_coordinates(
            canvas_x,
            canvas_y,
            self.CELL_SIZE_PX,
            ROOM_WIDTH_FT,
            ROOM_HEIGHT_FT,
        )
        if cell is None or cell == self.last_drawn_cell:
            return
        self.last_drawn_cell = cell
        current_type = self.cell_types.get(cell, "empty")
        next_type = calculate_next_cell_type(
            current_type,
            self.active_tool,
            cell,
            ROOM_WIDTH_FT,
            ROOM_HEIGHT_FT,
        )
        if next_type is None:
            return
        self.cell_types[cell] = next_type
        self.has_plan_edits = True
        self.preview_placement = ()
        self._draw_cell(cell)
        self._draw_crowd_preview()
        self._clear_run_results()
        self._schedule_plan_refresh()

    def _clear_run_results(self) -> None:
        """Clear metrics made stale by editing geometry or input values."""

        self.total_time_var.set("—")
        self.t50_var.set("—")
        self.t90_var.set("—")
        self.remaining_var.set(f"{self.crowd_size_var.get():,} people")
        self.exit_summary_var.set("Not started")
        self.seed_var.set("—")
        self.run_status_var.set("Not started")

    def _start_run(self) -> None:
        """Create a fresh placement, validate it, and start a simulation worker."""

        parameters, errors = self._read_parameters()
        if errors or parameters is None:
            self.plan_status_var.set(errors[0] if errors else "Invalid simulation inputs")
            return

        plan = self._build_room_plan()
        placement_mode = self._selected_placement_mode()
        try:
            placement, seed = calculate_random_placement(
                plan,
                parameters.crowd_size,
                placement_mode=placement_mode,
            )
        except ValueError as placement_error:
            self.plan_status_var.set(str(placement_error))
            self.plan_status_label.configure(foreground="#c84a42")
            self.start_button.configure(state="disabled")
            return
        start_errors = validate_simulation_start(plan, parameters, placement, placement_mode)
        if start_errors:
            self.plan_status_var.set(start_errors[0])
            self.plan_status_label.configure(foreground="#c84a42")
            self.start_button.configure(state="disabled")
            return

        self.plan = plan
        self.preview_placement = placement
        self._draw_crowd_preview()
        self._clear_run_results()
        self.run_status_var.set(f"Running {parameters.crowd_size:,} people…")
        self.is_running = True
        self._set_interaction_enabled(False)
        worker = threading.Thread(
            target=self._run_simulation_worker,
            args=(plan, parameters, seed, placement_mode),
            name="evacuation-simulation",
            daemon=True,
        )
        worker.start()
        self._poll_worker_messages()

    def _set_interaction_enabled(self, enabled: bool) -> None:
        """Disable editing and input widgets while a run uses a plan snapshot."""

        for widget in self.input_widgets:
            widget.configure(state="normal" if enabled else "disabled")
        self.placement_menu.configure(state="readonly" if enabled else "disabled")
        for button in self.tool_buttons.values():
            button.configure(state="normal" if enabled else "disabled")
        self.start_button.configure(state="normal" if enabled else "disabled")
        self.reset_button.configure(state="normal" if enabled else "disabled")
        self.load_button.configure(state="normal" if enabled else "disabled")

    def _run_simulation_worker(
        self,
        plan,
        parameters: SimulationParameters,
        seed: int,
        placement_mode: str,
    ) -> None:
        """Run calculations away from Tk's event thread and queue the result."""

        try:
            result = run_simulation(plan, parameters, seed, placement_mode)
            self.worker_messages.put(("result", result))
        except (ValueError, ArithmeticError) as error:
            self.worker_messages.put(("error", str(error)))
        except Exception as error:  # Keep an unexpected engine error visible in the window.
            self.worker_messages.put(("error", f"Simulation error: {error}"))

    def _poll_worker_messages(self) -> None:
        """Poll for completed work from the Tk main thread."""

        try:
            message_type, payload = self.worker_messages.get_nowait()
        except Empty:
            self.poll_callback_id = self.root.after(50, self._poll_worker_messages)
            return

        self.poll_callback_id = None
        if message_type == "result" and isinstance(payload, SimulationResult):
            self._show_result(payload)
        else:
            self.run_status_var.set(str(payload))
        self.is_running = False
        self._set_interaction_enabled(True)
        self._schedule_plan_refresh()

    def _show_result(self, result: SimulationResult) -> None:
        """Render a completed or incomplete simulation summary."""

        self.run_status_var.set(
            "Evacuation complete" if result.status == "complete" else "Evacuation did not complete"
        )
        self.total_time_var.set(calculate_formatted_duration(result.total_time_seconds))
        self.t50_var.set(calculate_formatted_duration(result.t50_seconds))
        self.t90_var.set(calculate_formatted_duration(result.t90_seconds))
        self.remaining_var.set(f"{result.remaining_count:,} people")
        served = ", ".join(
            f"{exit_id}: {count:,}"
            for exit_id, count in sorted(result.exited_by_exit.items())
        )
        self.exit_summary_var.set(f"{served} served · {result.queued_count} queued")
        self.seed_var.set(str(result.seed))

    def _reset_results(self) -> None:
        """Clear run output and remove the crowd preview without changing the plan."""

        if self.is_running:
            return
        self.preview_placement = ()
        self._draw_crowd_preview()
        self._clear_run_results()
        self._schedule_plan_refresh()

    def _load_example(self) -> None:
        """Reload the built-in example and default simulation inputs."""

        if self.is_running:
            return
        if self.has_plan_edits and not messagebox.askyesno(
            "Load example plan",
            "Replace the current floor plan and inputs with the built-in example?",
            parent=self.root,
        ):
            return
        self.plan = create_example_plan()
        self.cell_types = calculate_cell_types_from_plan(self.plan)
        self.has_plan_edits = False
        self.exit_group_signature = None
        self.exit_width_vars = {}
        self.exit_width_defaults = {}
        self.preview_placement = ()
        self.crowd_size_var.set(500)
        self.walking_speed_var.set(4.0)
        self.door_flow_var.set("24")
        self.crowd_size_label_var.set("500 people")
        self.walking_speed_label_var.set("4.0 ft/s")
        self._sync_exit_width_controls()
        self._draw_canvas()
        self._clear_run_results()
        self._schedule_plan_refresh()

    def _close_window(self) -> None:
        """Cancel pending UI polling and close the window."""

        if self.poll_callback_id is not None:
            self.root.after_cancel(self.poll_callback_id)
            self.poll_callback_id = None
        if self.plan_refresh_callback_id is not None:
            self.root.after_cancel(self.plan_refresh_callback_id)
            self.plan_refresh_callback_id = None
        self.root.destroy()


def main() -> None:
    """Create and run the Tkinter application."""

    root = tk.Tk()
    EvacuationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
