"""Tkinter editor and run-summary window for the evacuation simulator."""

from __future__ import annotations

from dataclasses import replace
from queue import Empty, Queue
import math
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure

from simulation import (
    Cell,
    ROOM_HEIGHT_FT,
    ROOM_WIDTH_FT,
    SimulationParameters,
    SimulationResult,
    SimulationState,
    advance_simulation_step,
    calculate_average_exit_time,
    calculate_cell_from_canvas_coordinates,
    calculate_cell_types_from_plan,
    calculate_chart_view,
    calculate_exit_width_sweep_values,
    calculate_formatted_duration,
    calculate_next_cell_type,
    calculate_number_validation_error,
    calculate_open_placement_cells,
    calculate_random_placement,
    calculate_room_plan_from_cell_types,
    calculate_slower_walker_settings,
    calculate_slower_speed_fraction_validation_error,
    create_example_plan,
    initialize_simulation_state,
    recalculate_routes_after_exit_change,
    run_simulation,
    run_exit_width_sweep,
    validate_simulation_parameters,
    validate_room_plan,
    validate_simulation_setup,
    validate_simulation_start,
)
from project_io import create_project_document, load_project_file, save_project_file


class EvacuationApp:
    """Desktop interface for editing a plan and placing a crowd."""

    CELL_SIZE_PX = 10
    DRAWING_TOOLS = ("Wall", "Exit", "Obstacle", "Crowd Region", "Erase")

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Stadium Evacuation Simulator")
        self.root.geometry("1300x1020")
        self.root.minsize(1180, 900)
        self.current_project_path: str | None = None
        self.plan = create_example_plan()
        self.cell_types = calculate_cell_types_from_plan(self.plan)
        self.active_tool = "Wall"
        self.last_drawn_cell: Cell | None = None
        self.preview_placement: tuple[Cell, ...] = ()
        self.is_running = False
        self.has_plan_edits = False
        self.is_paused = False
        self.is_comparing = False
        self.is_sweeping = False
        self.blocked_exit_ids: set[str] = set()
        self.simulation_state: SimulationState | None = None
        self.simulation_parameters: SimulationParameters | None = None
        self.step_callback_id: str | None = None
        self.animation_callback_id: str | None = None
        self.comparison_poll_id: str | None = None
        self.sweep_poll_id: str | None = None
        self.animation_from_positions: dict[int, tuple[float, float]] = {}
        self.animation_to_positions: dict[int, tuple[float, float]] = {}
        self.animation_started_at = 0.0
        self.animation_duration_seconds = 0.0
        self.paused_animation_fraction = 0.0
        self.agent_dot_items: dict[int, int] = {}
        self.compare_worker_messages: Queue[tuple[str, object]] = Queue()
        self.sweep_worker_messages: Queue[tuple[str, object]] = Queue()
        self.last_result: SimulationResult | None = None
        self.exit_width_vars: dict[str, tk.StringVar] = {}
        self.exit_width_error_vars: dict[str, tk.StringVar] = {}
        self.exit_width_defaults: dict[str, float] = {}
        self.exit_width_widgets: dict[str, tuple[ttk.Spinbox, ttk.Label]] = {}
        self.exit_group_signature: tuple[tuple[str, tuple[Cell, ...]], ...] | None = None
        self.input_widgets: list[tk.Widget] = []
        self.cell_items: dict[Cell, int] = {}
        self.plan_refresh_callback_id: str | None = None

        self.crowd_size_var = tk.IntVar(value=500)
        self.walking_speed_var = tk.DoubleVar(value=4.0)
        self.door_flow_var = tk.StringVar(value="24")
        self.slower_percentage_var = tk.IntVar(value=0)
        self.slower_fraction_var = tk.StringVar(value="1.00")
        self.crowd_placement_var = tk.StringVar(value="Random in whole room")
        self.crowd_size_label_var = tk.StringVar(value="500 people")
        self.walking_speed_label_var = tk.StringVar(value="4.0 ft/s")
        self.slower_percentage_label_var = tk.StringVar(value="0%")
        self.plan_status_var = tk.StringVar(value="Example plan loaded")
        self.run_status_var = tk.StringVar(value="Not started")
        self.door_flow_error_var = tk.StringVar(value="")
        self.slower_fraction_error_var = tk.StringVar(value="")
        self.total_time_var = tk.StringVar(value="—")
        self.t50_var = tk.StringVar(value="—")
        self.t90_var = tk.StringVar(value="—")
        self.remaining_var = tk.StringVar(value="500 people")
        self.exit_summary_var = tk.StringVar(value="Not started")
        self.seed_var = tk.StringVar(value="—")
        self.walker_average_var = tk.StringVar(value="Normal: — · Slower: —")
        self.walker_count_var = tk.StringVar(value="Slower walkers: 0% at 1.00×")
        self.sweep_exit_var = tk.StringVar(value="")
        self.sweep_min_var = tk.StringVar(value="3")
        self.sweep_max_var = tk.StringVar(value="20")
        self.sweep_step_var = tk.StringVar(value="1")
        self.sweep_status_var = tk.StringVar(value="")

        self._build_file_menu()
        self._build_window()
        self._sync_exit_width_controls()
        self._draw_canvas()
        self._refresh_plan_status()
        self.root.protocol("WM_DELETE_WINDOW", self._close_window)

    def _build_file_menu(self) -> None:
        """Create the project's Save and Open menu commands."""

        menu_bar = tk.Menu(self.root)
        file_menu = tk.Menu(menu_bar, tearoff=False)
        file_menu.add_command(label="Save", command=self._save_project)
        file_menu.add_command(label="Open…", command=self._open_project)
        menu_bar.add_cascade(label="File", menu=file_menu)
        self.root.configure(menu=menu_bar)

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
        self._add_scale_control(
            controls,
            row=2,
            label="Slower walkers",
            variable=self.slower_percentage_var,
            value_label=self.slower_percentage_label_var,
            minimum=0,
            maximum=100,
            resolution=1,
            unit="%",
        )
        self._add_fraction_control(controls, row=3)
        self._add_numeric_control(
            controls,
            row=4,
            label="Maximum door flow",
            variable=self.door_flow_var,
            minimum=10,
            maximum=40,
            increment=1,
            unit="people/min/ft",
            error_var=self.door_flow_error_var,
        )
        self.exit_width_frame = ttk.LabelFrame(controls, text="Exit widths", padding=8)
        self.exit_width_frame.grid(row=5, column=0, sticky="ew", pady=(6, 8))

        placement_frame = ttk.Frame(controls)
        placement_frame.grid(row=6, column=0, sticky="ew", pady=(0, 8))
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

        ttk.Separator(controls).grid(row=7, column=0, sticky="ew", pady=8)
        ttk.Label(
            controls,
            text="Crowd preview uses the selected placement mode. Start creates a fresh placement.",
            wraplength=295,
            foreground="#475467",
        ).grid(row=8, column=0, sticky="w", pady=(0, 8))

        button_row = ttk.Frame(controls)
        button_row.grid(row=9, column=0, sticky="ew")
        for column in range(2):
            button_row.columnconfigure(column, weight=1)
        self.start_button = ttk.Button(button_row, text="Start", command=self._start_run)
        self.start_button.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.pause_button = ttk.Button(
            button_row,
            text="Pause",
            command=self._toggle_pause,
            state="disabled",
        )
        self.pause_button.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        self.reset_button = ttk.Button(button_row, text="Reset", command=self._reset_results)
        self.reset_button.grid(row=1, column=0, sticky="ew", padx=(0, 5), pady=(6, 0))
        self.load_button = ttk.Button(button_row, text="Load Example", command=self._load_example)
        self.load_button.grid(row=1, column=1, sticky="ew", padx=(5, 0), pady=(6, 0))
        self.compare_button = ttk.Button(
            controls,
            text="Compare open vs. blocked exits",
            command=self._start_comparison,
            state="disabled",
        )
        self.compare_button.grid(row=10, column=0, sticky="ew", pady=(8, 0))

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
        self._add_legend_item(legend, "#e6a23c", "Slower walkers")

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
        ttk.Label(results, textvariable=self.walker_average_var, foreground="#475467").grid(
            row=4, column=0, columnspan=4, sticky="w", padx=8, pady=(4, 0)
        )
        ttk.Label(results, textvariable=self.walker_count_var, foreground="#475467").grid(
            row=5, column=0, columnspan=4, sticky="w", padx=8, pady=(3, 0)
        )

        plot_frame = ttk.LabelFrame(work_area, text="People remaining", padding=4)
        self.plot_frame = plot_frame
        plot_frame.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        self.figure = Figure(figsize=(7.2, 2.0), dpi=90, tight_layout=True)
        self.chart_axes = self.figure.add_subplot(111)
        self.chart_axes.set_xlabel("Simulation time (seconds)")
        self.chart_axes.set_ylabel("People")
        self.chart_axes.grid(True, alpha=0.25)
        self.chart_line, = self.chart_axes.plot([], [], color="#3157d5", linewidth=2)
        self.chart_canvas = FigureCanvasTkAgg(self.figure, master=plot_frame)
        self.chart_canvas.get_tk_widget().pack(fill="x", expand=True)
        self.chart_toolbar = NavigationToolbar2Tk(
            self.chart_canvas, plot_frame, pack_toolbar=False
        )
        self.chart_toolbar.update()
        self.chart_toolbar.pack(fill="x")

        comparison_frame = ttk.LabelFrame(work_area, text="Exit comparison", padding=5)
        comparison_frame.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        comparison_columns = (
            "scenario", "open", "blocked", "total", "t50", "t90", "remaining", "status"
        )
        self.comparison_table = ttk.Treeview(
            comparison_frame,
            columns=comparison_columns,
            show="headings",
            height=2,
        )
        headings = {
            "scenario": "Scenario",
            "open": "Open",
            "blocked": "Blocked",
            "total": "Total",
            "t50": "t50",
            "t90": "t90",
            "remaining": "Remaining",
            "status": "Status",
        }
        for column, title in headings.items():
            self.comparison_table.heading(column, text=title)
            self.comparison_table.column(column, width=78, minwidth=58, stretch=True, anchor="center")
        self.comparison_table.pack(fill="x", expand=True)

        sweep_frame = ttk.LabelFrame(controls, text="Exit-width sweep", padding=8)
        sweep_frame.grid(row=11, column=0, sticky="ew", pady=(8, 0))
        sweep_frame.columnconfigure(1, weight=1)
        ttk.Label(sweep_frame, text="Exit").grid(row=0, column=0, sticky="w")
        self.sweep_exit_menu = ttk.Combobox(
            sweep_frame, textvariable=self.sweep_exit_var, state="readonly", width=12
        )
        self.sweep_exit_menu.grid(row=0, column=1, columnspan=3, sticky="ew", padx=(4, 0))
        self.sweep_exit_menu.bind("<<ComboboxSelected>>", self._on_sweep_input_event)
        ttk.Label(sweep_frame, text="Min / max / step (ft)").grid(
            row=1, column=0, sticky="w", pady=(5, 0)
        )
        sweep_fields = (
            (self.sweep_min_var, 3, 20),
            (self.sweep_max_var, 3, 20),
            (self.sweep_step_var, 1, 17),
        )
        for column, (variable, minimum, maximum) in enumerate(sweep_fields, start=1):
            spinbox = ttk.Spinbox(
                sweep_frame,
                textvariable=variable,
                from_=minimum,
                to=maximum,
                increment=1,
                width=5,
            )
            spinbox.grid(row=1, column=column, sticky="ew", padx=(4, 0), pady=(5, 0))
            spinbox.bind("<KeyRelease>", self._on_sweep_input_event)
            spinbox.bind("<FocusOut>", self._on_sweep_input_event)
            self.input_widgets.append(spinbox)
        ttk.Label(
            sweep_frame,
            textvariable=self.sweep_status_var,
            foreground="#c84a42",
            wraplength=280,
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.sweep_button = ttk.Button(
            sweep_frame, text="Run sweep", command=self._start_parameter_sweep,
            state="disabled",
        )
        self.sweep_button.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(6, 0))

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

    def _add_fraction_control(self, parent: ttk.LabelFrame, row: int) -> None:
        """Add the reduced-speed fraction input and its field error."""

        field = ttk.Frame(parent)
        field.grid(row=row, column=0, sticky="ew", pady=5)
        field.columnconfigure(1, weight=1)
        ttk.Label(field, text="Reduced speed fraction").grid(row=0, column=0, sticky="w")
        spinbox = ttk.Spinbox(
            field,
            textvariable=self.slower_fraction_var,
            from_=0.25,
            to=1.0,
            increment=0.10,
            width=8,
            format="%.2f",
        )
        spinbox.grid(row=0, column=1, sticky="e", padx=(8, 4))
        ttk.Label(field, text="× speed", foreground="#667085").grid(row=0, column=2, sticky="w")
        ttk.Label(
            field,
            textvariable=self.slower_fraction_error_var,
            foreground="#c84a42",
        ).grid(row=1, column=0, columnspan=3, sticky="w")
        for sequence in ("<KeyRelease>", "<FocusOut>", "<<Increment>>", "<<Decrement>>"):
            spinbox.bind(sequence, self._on_input_event)
        self.input_widgets.append(spinbox)
        self.slower_fraction_spinbox = spinbox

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
        self._sync_sweep_exit_menu(geometry_plan)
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

    def _sync_sweep_exit_menu(self, geometry_plan) -> None:
        """Keep the sweep selector aligned with the plan's current exits."""

        exit_ids = tuple(exit_segment.exit_id for exit_segment in geometry_plan.exits)
        self.sweep_exit_menu.configure(values=exit_ids)
        if self.sweep_exit_var.get() not in exit_ids:
            self.sweep_exit_var.set(exit_ids[0] if exit_ids else "")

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

        slower_fraction_error = calculate_slower_speed_fraction_validation_error(
            self.slower_fraction_var.get()
        )
        self.slower_fraction_error_var.set(slower_fraction_error or "")
        try:
            slower_fraction = float(self.slower_fraction_var.get())
        except (TypeError, ValueError):
            slower_fraction = 1.0
        if slower_fraction_error:
            errors.append(slower_fraction_error)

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
                slower_walker_percentage=int(self.slower_percentage_var.get()),
                slower_speed_fraction=slower_fraction,
                blocked_exit_ids=tuple(sorted(self.blocked_exit_ids)),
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
        comparison_errors = (
            validate_simulation_setup(
                plan,
                replace(parameters, blocked_exit_ids=()),
                placement_mode,
            )
            if parameters is not None and self.blocked_exit_ids
            else ["No exits selected for comparison."]
        )
        try:
            calculate_exit_width_sweep_values(
                self.sweep_min_var.get(),
                self.sweep_max_var.get(),
                self.sweep_step_var.get(),
            )
            sweep_input_error = ""
        except ValueError as error:
            sweep_input_error = str(error)
        error = (
            parameter_errors[0] if parameter_errors
            else plan_errors[0] if plan_errors
            else setup_errors[0] if setup_errors
            else ""
        )

        self.plan = plan
        self._draw_crowd_preview()
        self._draw_exit_labels()
        if not self.is_sweeping:
            self.sweep_status_var.set(sweep_input_error)
        self.sweep_button.configure(
            state=(
                "normal"
                if not self.is_running
                and not self.is_comparing
                and not self.is_sweeping
                and not error
                and not sweep_input_error
                and self.sweep_exit_var.get() in {segment.exit_id for segment in plan.exits}
                and self.sweep_exit_var.get() not in self.blocked_exit_ids
                else "disabled"
            )
        )
        self.compare_button.configure(
            state=(
                "normal"
                if not self.is_running
                and not self.is_comparing
                and not self.is_sweeping
                and self.blocked_exit_ids
                and not comparison_errors
                else "disabled"
            )
        )
        if self.is_running or self.is_comparing or self.is_sweeping:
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

    def _on_sweep_input_event(self, _event: object = None) -> None:
        """Validate the editable sweep range and refresh its button state."""

        if self.is_running or self.is_comparing or self.is_sweeping:
            return
        try:
            calculate_exit_width_sweep_values(
                self.sweep_min_var.get(), self.sweep_max_var.get(), self.sweep_step_var.get()
            )
            self.sweep_status_var.set("")
        except ValueError as error:
            self.sweep_status_var.set(str(error))
        self._schedule_plan_refresh()

    def _start_parameter_sweep(self) -> None:
        """Start independent width runs on one shared seeded crowd placement."""

        if self.is_running or self.is_comparing or self.is_sweeping:
            return
        parameters, errors = self._read_parameters()
        if errors or parameters is None:
            self.sweep_status_var.set(errors[0] if errors else "Simulation settings are invalid.")
            return
        exit_id = self.sweep_exit_var.get()
        try:
            widths = calculate_exit_width_sweep_values(
                self.sweep_min_var.get(), self.sweep_max_var.get(), self.sweep_step_var.get()
            )
            if exit_id in self.blocked_exit_ids:
                raise ValueError("Unblock the selected exit before sweeping its width.")
            plan = self._build_room_plan()
            placement_mode = self._selected_placement_mode()
            placement, seed = calculate_random_placement(
                plan, parameters.crowd_size, placement_mode=placement_mode
            )
            start_errors = validate_simulation_start(
                plan, parameters, placement, placement_mode
            )
            if start_errors:
                raise ValueError(start_errors[0])
        except ValueError as error:
            self.sweep_status_var.set(str(error))
            return

        self.plan = plan
        self.is_sweeping = True
        self.sweep_button.configure(state="disabled")
        self.sweep_status_var.set(f"Running {len(widths)} widths with seed {seed}…")
        self.run_status_var.set("Running exit-width sweep…")
        self._set_interaction_enabled(False)
        worker = threading.Thread(
            target=self._parameter_sweep_worker,
            args=(plan, parameters, exit_id, widths, seed, placement_mode, placement),
            name="exit-width-sweep",
            daemon=True,
        )
        worker.start()
        self._poll_sweep_messages()

    def _parameter_sweep_worker(
        self,
        plan,
        parameters: SimulationParameters,
        exit_id: str,
        widths: tuple[float, ...],
        seed: int,
        placement_mode: str,
        placement: tuple[Cell, ...],
    ) -> None:
        try:
            results = run_exit_width_sweep(
                plan,
                parameters,
                exit_id,
                widths[0],
                widths[-1],
                widths[1] - widths[0] if len(widths) > 1 else 1,
                seed,
                placement_mode,
                placement,
            )
            self.sweep_worker_messages.put(("result", (exit_id, seed, results)))
        except Exception as error:
            self.sweep_worker_messages.put(("error", str(error)))

    def _poll_sweep_messages(self) -> None:
        try:
            message_type, payload = self.sweep_worker_messages.get_nowait()
        except Empty:
            self.sweep_poll_id = self.root.after(60, self._poll_sweep_messages)
            return
        self.sweep_poll_id = None
        self.is_sweeping = False
        if message_type == "result":
            exit_id, seed, results = payload
            self._show_sweep_results(exit_id, seed, results)
        else:
            self.sweep_status_var.set(f"Sweep failed: {payload}")
            self.run_status_var.set("Exit-width sweep failed")
        self._set_interaction_enabled(True)
        self._schedule_plan_refresh()

    def _show_sweep_results(self, exit_id: str, seed: int, results) -> None:
        """Plot completed sweep times and summarize any incomplete runs."""

        comparison_line = getattr(self, "comparison_chart_line", None)
        if comparison_line is not None:
            comparison_line.remove()
            self.comparison_chart_line = None
        widths = [width for width, _result in results]
        times = [
            result.total_time_seconds if result.total_time_seconds is not None else math.nan
            for _width, result in results
        ]
        self.chart_line.set_color("#7a3e9d")
        self.chart_line.set_marker("o")
        self.chart_line.set_data(widths, times)
        self.chart_axes.set_xlabel("Exit width (ft)")
        self.chart_axes.set_ylabel("Total evacuation time (seconds)")
        self.plot_frame.configure(text=f"Evacuation time vs. {exit_id}")
        self.chart_axes.relim()
        self.chart_axes.set_autoscalex_on(True)
        self.chart_axes.set_autoscaley_on(True)
        self.chart_axes.autoscale_view()
        self.chart_canvas.draw_idle()
        complete_count = sum(result.status == "complete" for _width, result in results)
        self.run_status_var.set(
            f"Sweep complete · {complete_count}/{len(results)} simulations completed"
        )
        incomplete_widths = [
            f"{width:g} ft" for width, result in results if result.status != "complete"
        ]
        if incomplete_widths:
            summary = "No evacuation time for incomplete widths: " + ", ".join(incomplete_widths)
        else:
            summary = f"Sweep complete for {exit_id} · seed {seed}"
        self.sweep_status_var.set(summary)

    def _on_input_event(self, _event: object = None) -> None:
        """Invalidate stale results and recheck input/placement readiness."""

        if self.is_running or self.is_comparing or self.is_sweeping:
            return
        self.preview_placement = ()
        self._clear_run_results()
        self._clear_agent_dots()
        self._draw_crowd_preview()
        self._schedule_plan_refresh()

    def _set_active_tool(self, selected_tool: str) -> None:
        """Select an editor tool and update its pressed appearance."""

        if self.is_running or self.is_comparing or self.is_sweeping:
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
            blocked = exit_segment.exit_id in self.blocked_exit_ids
            label_id = self.canvas.create_text(
                center_x * self.CELL_SIZE_PX,
                center_y * self.CELL_SIZE_PX,
                text=("CLOSED · " if blocked else "") + f"{exit_segment.exit_id.upper()} · {exit_segment.width_ft:g} ft",
                fill="#b42318" if blocked else "#176b55",
                font=("TkDefaultFont", 8, "bold"),
                tags=("exit-label", f"exit:{exit_segment.exit_id}"),
            )
            self.canvas.tag_bind(
                label_id,
                "<Button-1>",
                lambda _event, exit_id=exit_segment.exit_id: self._on_exit_label_click(exit_id),
            )

    def _on_exit_label_click(self, exit_id: str) -> str:
        """Toggle an exit label without letting the editor tool draw underneath."""

        self._toggle_blocked_exit(exit_id)
        return "break"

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
        if kind == "exit":
            exit_id = next(
                (segment.exit_id for segment in self.plan.exits if cell in segment.cells),
                None,
            )
            if exit_id in self.blocked_exit_ids:
                fill, stipple = "#fda29b", "gray25"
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

        if self.is_running or self.is_comparing or self.is_sweeping:
            return
        self.last_drawn_cell = None
        self._apply_tool_at_canvas_position(event.x, event.y)

    def _on_canvas_motion(self, event: tk.Event) -> None:
        """Continue a drawing stroke as the pointer crosses grid cells."""

        if self.is_running or self.is_comparing or self.is_sweeping:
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
        self.blocked_exit_ids.clear()
        self.preview_placement = ()
        self._clear_agent_dots()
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
        self.walker_average_var.set("Normal: — · Slower: —")
        self.walker_count_var.set(
            f"Slower walkers: {self.slower_percentage_var.get()}% at "
            f"{self.slower_fraction_var.get()}×"
        )
        self.chart_line.set_data([], [])
        self.chart_line.set_color("#3157d5")
        self.chart_line.set_marker("")
        comparison_line = getattr(self, "comparison_chart_line", None)
        if comparison_line is not None:
            comparison_line.remove()
            self.comparison_chart_line = None
        self.chart_axes.set_xlim(0, 230)
        self.chart_axes.set_ylim(0, max(1, self.crowd_size_var.get()))
        self.chart_axes.set_xlabel("Simulation time (seconds)")
        self.chart_axes.set_ylabel("People")
        self.plot_frame.configure(text="People remaining")
        self.chart_canvas.draw_idle()
        self.comparison_table.delete(*self.comparison_table.get_children())

    def _start_run(self) -> None:
        """Create a fresh placement and start fixed-step simulation in Tk's event loop."""

        if self.is_running or self.is_comparing or self.is_sweeping:
            return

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
        self._clear_agent_dots()
        self._clear_run_results()
        self.run_status_var.set(f"Running {parameters.crowd_size:,} people…")
        self.simulation_parameters = parameters
        self.simulation_state = initialize_simulation_state(plan, placement, parameters)
        self.last_result = None
        self._render_agent_dots()
        self.is_running = True
        self.is_paused = False
        self.pause_button.configure(text="Pause", state="normal")
        self._set_interaction_enabled(False)
        self.seed_var.set(f"Seed: {seed}")
        self._live_seed = seed
        self._update_live_outputs()
        self._schedule_simulation_step()

    def _set_interaction_enabled(self, enabled: bool) -> None:
        """Disable plan/input edits during a run while keeping reset available."""

        for widget in self.input_widgets:
            widget.configure(state="normal" if enabled else "disabled")
        self.placement_menu.configure(state="readonly" if enabled else "disabled")
        self.sweep_exit_menu.configure(state="readonly" if enabled else "disabled")
        for button in self.tool_buttons.values():
            button.configure(state="normal" if enabled else "disabled")
        self.start_button.configure(state="normal" if enabled else "disabled")
        self.reset_button.configure(
            state="disabled" if self.is_comparing or self.is_sweeping else "normal"
        )
        self.load_button.configure(state="normal" if enabled else "disabled")
        self.sweep_button.configure(state="normal" if enabled else "disabled")
        if not enabled:
            self.compare_button.configure(state="disabled")

    def _schedule_simulation_step(self) -> None:
        if self.is_running and not self.is_paused:
            interval_ms = max(1, round(self.simulation_parameters.step_seconds * 1000))
            self.step_callback_id = self.root.after(interval_ms, self._advance_live_step)

    def _advance_live_step(self) -> None:
        self.step_callback_id = None
        if not self.is_running or self.is_paused:
            return
        state = self.simulation_state
        parameters = self.simulation_parameters
        if state is None or parameters is None:
            return
        before = {agent.agent_id: self._cell_center(agent.cell) for agent in state.agents}
        advance_simulation_step(state, self.plan, parameters)
        self.animation_from_positions = before
        self.animation_to_positions = {
            agent.agent_id: self._cell_center(agent.cell)
            for agent in state.agents
            if not agent.exited
        }
        self._render_agent_dots()
        self._update_live_outputs()
        if state.status != "running":
            self.is_running = False
            self._cancel_animation_callback()
            self._show_result(self.last_result)
            self.pause_button.configure(text="Pause", state="disabled")
            self._set_interaction_enabled(True)
            self._schedule_plan_refresh()
            return
        self.animation_started_at = time.perf_counter()
        self.animation_duration_seconds = parameters.step_seconds
        self._schedule_animation_frame()
        self._schedule_simulation_step()

    def _schedule_animation_frame(self) -> None:
        if self.is_running and not self.is_paused:
            self.animation_callback_id = self.root.after(40, self._animate_agent_dots)

    def _animate_agent_dots(self) -> None:
        self.animation_callback_id = None
        if not self.is_running or self.is_paused:
            return
        elapsed = time.perf_counter() - self.animation_started_at
        fraction = min(1.0, elapsed / max(self.animation_duration_seconds, 1e-9))
        for agent_id, target in self.animation_to_positions.items():
            item = self.agent_dot_items.get(agent_id)
            if item is None:
                continue
            start = self.animation_from_positions.get(agent_id, target)
            x = start[0] + (target[0] - start[0]) * fraction
            y = start[1] + (target[1] - start[1]) * fraction
            radius = 2.8
            self.canvas.coords(item, x - radius, y - radius, x + radius, y + radius)
        if fraction < 1:
            self._schedule_animation_frame()

    def _cell_center(self, cell: Cell) -> tuple[float, float]:
        return (
            (cell.x + 0.5) * self.CELL_SIZE_PX,
            (cell.y + 0.5) * self.CELL_SIZE_PX,
        )

    def _render_agent_dots(self) -> None:
        state = self.simulation_state
        if state is None:
            return
        self.canvas.delete("crowd-preview")
        visible_ids = {agent.agent_id for agent in state.agents if not agent.exited}
        for agent_id in set(self.agent_dot_items) - visible_ids:
            self.canvas.delete(self.agent_dot_items.pop(agent_id))
        radius = 2.8
        for agent in state.agents:
            if agent.exited:
                continue
            center_x, center_y = self._cell_center(agent.cell)
            color = "#e6a23c" if agent.slower_walker else "#3157d5"
            outline = "#8a5a00" if agent.slower_walker else ""
            item = self.agent_dot_items.get(agent.agent_id)
            if item is None:
                self.agent_dot_items[agent.agent_id] = self.canvas.create_oval(
                    center_x - radius, center_y - radius,
                    center_x + radius, center_y + radius,
                    fill=color,
                    outline=outline,
                    width=0.5 if agent.slower_walker else 0,
                    tags=("agent-dot",),
                )
            else:
                self.canvas.itemconfigure(
                    item, fill=color, outline=outline,
                    width=0.5 if agent.slower_walker else 0,
                )

    def _clear_agent_dots(self) -> None:
        for item in self.agent_dot_items.values():
            self.canvas.delete(item)
        self.agent_dot_items.clear()

    def _toggle_pause(self) -> None:
        if not self.is_running:
            return
        self.is_paused = not self.is_paused
        if self.is_paused:
            self._cancel_simulation_step_callback()
            self._cancel_animation_callback()
            self.pause_button.configure(text="Resume")
            self.run_status_var.set("Paused")
            self._snap_agent_dots_to_state()
        else:
            self.pause_button.configure(text="Pause")
            self._update_live_outputs()
            self._schedule_simulation_step()

    def _snap_agent_dots_to_state(self) -> None:
        state = self.simulation_state
        if state is None:
            return
        for agent in state.agents:
            if agent.exited or agent.agent_id not in self.agent_dot_items:
                continue
            x, y = self._cell_center(agent.cell)
            radius = 2.8
            self.canvas.coords(
                self.agent_dot_items[agent.agent_id], x-radius, y-radius, x+radius, y+radius
            )

    def _cancel_simulation_step_callback(self) -> None:
        if self.step_callback_id is not None:
            self.root.after_cancel(self.step_callback_id)
            self.step_callback_id = None

    def _cancel_animation_callback(self) -> None:
        if self.animation_callback_id is not None:
            self.root.after_cancel(self.animation_callback_id)
            self.animation_callback_id = None

    def _update_live_outputs(self) -> None:
        state = self.simulation_state
        if state is None:
            return
        result = calculate_simulation_result(state, self._live_seed)
        self.last_result = result
        if state.status == "running":
            self.run_status_var.set("Running" if not self.is_paused else "Paused")
        self.total_time_var.set(calculate_formatted_duration(result.total_time_seconds))
        self.t50_var.set(calculate_formatted_duration(result.t50_seconds))
        self.t90_var.set(calculate_formatted_duration(result.t90_seconds))
        self.remaining_var.set(f"{result.remaining_count:,} people")
        served = ", ".join(
            f"{exit_id}: {count:,}" for exit_id, count in sorted(result.exited_by_exit.items())
        )
        self.exit_summary_var.set(f"{served} served · {result.queued_count} queued")
        self.walker_average_var.set(
            "Normal average exit: "
            + calculate_formatted_duration(result.normal_average_exit_seconds)
            + " · Slower average exit: "
            + calculate_formatted_duration(result.slower_average_exit_seconds)
        )
        _normal_total, slower_total = calculate_slower_walker_settings(
            len(state.agents),
            int(self.slower_percentage_var.get()),
            float(self.slower_fraction_var.get()),
        )
        self.walker_count_var.set(
            f"Slower walkers: {slower_total:,} ({self.slower_percentage_var.get()}%) at "
            f"{float(self.slower_fraction_var.get()):.2f}× · "
            f"normal remaining {result.normal_remaining_count:,} · "
            f"slower remaining {result.slower_remaining_count:,}"
        )
        self._update_chart(result.chart_samples, len(state.agents), state.simulation_time_seconds)

    def _update_chart(
        self,
        samples: tuple[tuple[float, int], ...],
        total_people: int,
        current_time: float,
        comparison_samples: tuple[tuple[float, int], ...] | None = None,
    ) -> None:
        primary_times = [sample[0] for sample in samples]
        primary_remaining = [sample[1] for sample in samples]
        self.chart_line.set_color("#3157d5")
        self.chart_line.set_marker("")
        self.chart_line.set_data(primary_times, primary_remaining)
        comparison_line = getattr(self, "comparison_chart_line", None)
        if comparison_line is not None:
            comparison_line.remove()
            self.comparison_chart_line = None
        if comparison_samples is not None:
            self.comparison_chart_line, = self.chart_axes.plot(
                [sample[0] for sample in comparison_samples],
                [sample[1] for sample in comparison_samples],
                color="#e6a23c", linewidth=2, linestyle="--",
            )
        x_max, y_max = calculate_chart_view(total_people, current_time)
        self.chart_axes.set_xlim(0, x_max)
        self.chart_axes.set_ylim(0, y_max)
        self.chart_axes.set_xlabel("Simulation time (seconds)")
        self.chart_axes.set_ylabel("People")
        self.plot_frame.configure(text="People remaining")
        self.chart_canvas.draw_idle()

    def _toggle_blocked_exit(self, exit_id: str) -> None:
        if self.is_comparing or self.is_sweeping:
            return
        exit_ids = {segment.exit_id for segment in self.plan.exits}
        if exit_id not in exit_ids:
            return
        if exit_id in self.blocked_exit_ids:
            self.blocked_exit_ids.remove(exit_id)
        elif len(self.blocked_exit_ids) >= len(exit_ids) - 1:
            self.run_status_var.set("At least one exit must remain open")
            return
        else:
            self.blocked_exit_ids.add(exit_id)
        if self.is_running and self.simulation_state is not None and self.simulation_parameters:
            self.simulation_parameters = replace(
                self.simulation_parameters,
                blocked_exit_ids=tuple(sorted(self.blocked_exit_ids)),
            )
            recalculate_routes_after_exit_change(
                self.simulation_state, self.plan, self.blocked_exit_ids
            )
            self._render_agent_dots()
            self._snap_agent_dots_to_state()
            self._update_live_outputs()
        else:
            self._clear_run_results()
        self._draw_canvas_cells()
        self._draw_exit_labels()
        self._schedule_plan_refresh()

    def _draw_canvas_cells(self) -> None:
        for cell in self.cell_items:
            self._draw_cell(cell)

    def _start_comparison(self) -> None:
        if self.is_running or self.is_sweeping or self.is_comparing or not self.blocked_exit_ids:
            return
        parameters, errors = self._read_parameters()
        if errors or parameters is None:
            self.plan_status_var.set(errors[0] if errors else "Invalid simulation inputs")
            return
        plan = self._build_room_plan()
        try:
            placement, seed = calculate_random_placement(
                plan, parameters.crowd_size, placement_mode=self._selected_placement_mode()
            )
        except ValueError as error:
            self.plan_status_var.set(str(error))
            return
        self.is_comparing = True
        self.compare_button.configure(state="disabled")
        self._set_interaction_enabled(False)
        self.run_status_var.set("Comparing scenarios…")
        self.comparison_table.delete(*self.comparison_table.get_children())
        all_open = replace(parameters, blocked_exit_ids=())
        current_blocked = replace(parameters, blocked_exit_ids=tuple(sorted(self.blocked_exit_ids)))
        thread = threading.Thread(
            target=self._comparison_worker,
            args=(
                plan, all_open, current_blocked, placement, seed,
                self._selected_placement_mode(),
            ),
            name="evacuation-comparison",
            daemon=True,
        )
        thread.start()
        self._poll_comparison_messages()

    def _comparison_worker(
        self, plan, all_open, blocked, placement, seed: int, placement_mode: str
    ) -> None:
        try:
            open_result = run_simulation(
                plan, all_open, seed, placement_mode, placement, allow_unreachable=True
            )
            blocked_result = run_simulation(
                plan, blocked, seed, placement_mode, placement, allow_unreachable=True
            )
            self.compare_worker_messages.put(("result", (open_result, blocked_result)))
        except Exception as error:
            self.compare_worker_messages.put(("error", str(error)))

    def _poll_comparison_messages(self) -> None:
        try:
            message_type, payload = self.compare_worker_messages.get_nowait()
        except Empty:
            self.comparison_poll_id = self.root.after(60, self._poll_comparison_messages)
            return
        self.comparison_poll_id = None
        self.is_comparing = False
        if message_type == "result":
            open_result, blocked_result = payload
            self._show_comparison(open_result, blocked_result)
            self.last_result = open_result
            self._show_result(open_result)
        else:
            self.run_status_var.set(f"Comparison error: {payload}")
        self._set_interaction_enabled(True)
        self._schedule_plan_refresh()

    def _show_comparison(self, open_result: SimulationResult, blocked_result: SimulationResult) -> None:
        self.comparison_table.delete(*self.comparison_table.get_children())
        blocked_count = len(self.blocked_exit_ids)
        for label, result, blocked_exits in (
            ("All exits open", open_result, 0),
            ("Selected blocked", blocked_result, blocked_count),
        ):
            self.comparison_table.insert(
                "", "end", values=(
                    label,
                    len(self.plan.exits) - blocked_exits,
                    blocked_exits,
                    calculate_formatted_duration(result.total_time_seconds),
                    calculate_formatted_duration(result.t50_seconds),
                    calculate_formatted_duration(result.t90_seconds),
                    result.remaining_count,
                    result.status,
                )
            )
        self._update_chart(
            open_result.chart_samples,
            self.crowd_size_var.get(),
            max(open_result.simulation_time_seconds, blocked_result.simulation_time_seconds),
            blocked_result.chart_samples,
        )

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
        self.walker_average_var.set(
            "Normal average exit: "
            + calculate_formatted_duration(result.normal_average_exit_seconds)
            + " · Slower average exit: "
            + calculate_formatted_duration(result.slower_average_exit_seconds)
        )
        _normal_total, slower_total = calculate_slower_walker_settings(
            self.crowd_size_var.get(),
            int(self.slower_percentage_var.get()),
            float(self.slower_fraction_var.get()),
        )
        self.walker_count_var.set(
            f"Slower walkers: {slower_total:,} ({self.slower_percentage_var.get()}%) at "
            f"{float(self.slower_fraction_var.get()):.2f}× · "
            f"normal remaining {result.normal_remaining_count:,} · "
            f"slower remaining {result.slower_remaining_count:,}"
        )

    def _reset_results(self) -> None:
        """Stop the active run and clear output without changing the plan."""

        if self.is_comparing or self.is_sweeping:
            return
        self._cancel_simulation_step_callback()
        self._cancel_animation_callback()
        self.is_running = False
        self.is_paused = False
        self.simulation_state = None
        self.simulation_parameters = None
        self.last_result = None
        self._clear_agent_dots()
        self._set_interaction_enabled(True)
        self.pause_button.configure(text="Pause", state="disabled")
        self.preview_placement = ()
        self._draw_crowd_preview()
        self._clear_run_results()
        self._schedule_plan_refresh()

    def _load_example(self) -> None:
        """Reload the built-in example and default simulation inputs."""

        if self.is_running or self.is_comparing or self.is_sweeping:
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
        self.blocked_exit_ids.clear()
        self.exit_width_vars = {}
        self.exit_width_defaults = {}
        self.preview_placement = ()
        self.crowd_size_var.set(500)
        self.walking_speed_var.set(4.0)
        self.door_flow_var.set("24")
        self.slower_percentage_var.set(0)
        self.slower_fraction_var.set("1.00")
        self.crowd_size_label_var.set("500 people")
        self.walking_speed_label_var.set("4.0 ft/s")
        self.slower_percentage_label_var.set("0%")
        self._sync_exit_width_controls()
        self._clear_agent_dots()
        self._draw_canvas()
        self._clear_run_results()
        self.current_project_path = None
        self.root.title("Stadium Evacuation Simulator")
        self._schedule_plan_refresh()

    def _save_project(self) -> None:
        """Save the current floor plan and validated input settings as JSON."""

        if self.is_running or self.is_comparing or self.is_sweeping:
            messagebox.showerror(
                "Cannot save project",
                "Stop or finish the current operation before saving.",
                parent=self.root,
            )
            return

        parameters, errors = self._read_parameters()
        if errors or parameters is None:
            detail = errors[0] if errors else "Simulation settings are invalid."
            messagebox.showerror("Cannot save project", detail, parent=self.root)
            return

        settings = {
            "crowd_size": parameters.crowd_size,
            "walking_speed_ft_s": parameters.walking_speed_ft_s,
            "door_flow_people_min_ft": parameters.door_flow_people_min_ft,
            "exit_widths_ft": dict(parameters.exit_widths_ft),
            "slower_walker_percentage": parameters.slower_walker_percentage,
            "slower_speed_fraction": parameters.slower_speed_fraction,
            "placement_mode": self._selected_placement_mode(),
            "blocked_exit_ids": sorted(self.blocked_exit_ids),
        }
        try:
            document = create_project_document(self.cell_types, settings)
        except (TypeError, ValueError) as error:
            messagebox.showerror("Cannot save project", str(error), parent=self.root)
            return

        destination = self.current_project_path
        if destination is None:
            destination = filedialog.asksaveasfilename(
                parent=self.root,
                title="Save evacuation project",
                defaultextension=".json",
                filetypes=(("JSON project", "*.json"), ("All files", "*")),
            )
        if not destination:
            return
        try:
            save_project_file(destination, document)
        except (OSError, TypeError, ValueError) as error:
            messagebox.showerror(
                "Cannot save project",
                f"The project could not be saved:\n{error}",
                parent=self.root,
            )
            return

        self.current_project_path = destination
        self.root.title(f"Stadium Evacuation Simulator — {destination.rsplit('/', 1)[-1]}")
        self.plan_status_var.set("Project saved")

    def _open_project(self) -> None:
        """Open a project only after its entire JSON document validates."""

        if self.is_running or self.is_comparing or self.is_sweeping:
            messagebox.showerror(
                "Cannot open project",
                "Stop or finish the current operation before opening a project.",
                parent=self.root,
            )
            return
        source = filedialog.askopenfilename(
            parent=self.root,
            title="Open evacuation project",
            filetypes=(("JSON project", "*.json"), ("All files", "*")),
        )
        if not source:
            return
        try:
            cell_types, settings = load_project_file(source)
        except (OSError, TypeError, ValueError) as error:
            messagebox.showerror(
                "Cannot open project",
                f"The selected file could not be opened. The current floor plan and settings were left unchanged.\n\n{error}",
                parent=self.root,
            )
            return

        self._apply_loaded_project(cell_types, settings, source)

    def _apply_loaded_project(
        self,
        cell_types: dict[Cell, str],
        settings: dict[str, object],
        source: str,
    ) -> None:
        """Apply already validated project data to the editor as one operation."""

        if self.plan_refresh_callback_id is not None:
            self.root.after_cancel(self.plan_refresh_callback_id)
            self.plan_refresh_callback_id = None

        self._clear_agent_dots()
        self.cell_types = cell_types
        self.blocked_exit_ids = set(settings["blocked_exit_ids"])
        self.exit_group_signature = None
        self._sync_exit_width_controls()
        for exit_id, width in settings["exit_widths_ft"].items():
            self.exit_width_vars[exit_id].set(f"{width:g}")

        self.crowd_size_var.set(settings["crowd_size"])
        self.walking_speed_var.set(settings["walking_speed_ft_s"])
        self.door_flow_var.set(f"{settings['door_flow_people_min_ft']:g}")
        self.slower_percentage_var.set(settings["slower_walker_percentage"])
        self.slower_fraction_var.set(f"{settings['slower_speed_fraction']:.2f}")
        self.crowd_placement_var.set(
            "Random in drawn region"
            if settings["placement_mode"] == "region"
            else "Random in whole room"
        )
        self.crowd_size_label_var.set(f"{settings['crowd_size']:,} people")
        self.walking_speed_label_var.set(f"{settings['walking_speed_ft_s']:.1f} ft/s")
        self.slower_percentage_label_var.set(f"{settings['slower_walker_percentage']}%")

        self.plan = self._build_room_plan()
        self.has_plan_edits = False
        self.preview_placement = ()
        self.simulation_state = None
        self.simulation_parameters = None
        self.last_result = None
        self._clear_run_results()
        self._draw_canvas()
        self.current_project_path = source
        self.root.title(f"Stadium Evacuation Simulator — {source.rsplit('/', 1)[-1]}")
        self._refresh_plan_status()

    def _close_window(self) -> None:
        """Cancel pending UI polling and close the window."""

        self._cancel_simulation_step_callback()
        self._cancel_animation_callback()
        if self.comparison_poll_id is not None:
            self.root.after_cancel(self.comparison_poll_id)
            self.comparison_poll_id = None
        if self.sweep_poll_id is not None:
            self.root.after_cancel(self.sweep_poll_id)
            self.sweep_poll_id = None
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
