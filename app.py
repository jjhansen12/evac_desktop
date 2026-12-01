"""Minimal Tkinter shell for the stage-one evacuation simulator."""

from __future__ import annotations

from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import ttk

from simulation import (
    SimulationParameters,
    SimulationResult,
    calculate_formatted_duration,
    create_example_plan,
    run_simulation,
    validate_simulation_parameters,
)


class EvacuationApp:
    """Minimal desktop interface for running the headless simulation engine."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Stadium Evacuation Simulator")
        self.root.geometry("800x500")
        self.root.minsize(700, 440)
        self.plan = create_example_plan()
        self.worker_messages: Queue[tuple[str, object]] = Queue()
        self.poll_callback_id: str | None = None

        self.crowd_size_var = tk.IntVar(value=500)
        self.walking_speed_var = tk.DoubleVar(value=4.0)
        self.door_flow_var = tk.StringVar(value="24")
        self.exit_width_var = tk.StringVar(value="6")
        self.crowd_size_label_var = tk.StringVar(value="500 people")
        self.walking_speed_label_var = tk.StringVar(value="4.0 ft/s")
        self.status_var = tk.StringVar(value="Example plan loaded")
        self.total_time_var = tk.StringVar(value="—")
        self.t50_var = tk.StringVar(value="—")
        self.t90_var = tk.StringVar(value="—")
        self.remaining_var = tk.StringVar(value="500 people")
        self.exit_summary_var = tk.StringVar(value="Not started")
        self.seed_var = tk.StringVar(value="—")

        self._build_window()
        self.root.protocol("WM_DELETE_WINDOW", self._close_window)

    def _build_window(self) -> None:
        """Create the stage-one controls and summary view."""

        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.columnconfigure(1, weight=1)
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

        controls = ttk.LabelFrame(outer, text="Simulation inputs", padding=14)
        controls.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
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
        )
        self._add_numeric_control(
            controls,
            row=3,
            label="Exit width",
            variable=self.exit_width_var,
            minimum=3,
            maximum=20,
            increment=1,
            unit="ft",
        )

        ttk.Separator(controls).grid(row=4, column=0, sticky="ew", pady=14)
        ttk.Label(
            controls,
            text="Example plan: 60 × 40 ft room, one 6 ft exit, seat blocks.",
            wraplength=320,
            foreground="#475467",
        ).grid(row=5, column=0, sticky="w", pady=(0, 12))

        button_row = ttk.Frame(controls)
        button_row.grid(row=6, column=0, sticky="ew")
        for column in range(3):
            button_row.columnconfigure(column, weight=1)
        self.start_button = ttk.Button(button_row, text="Start", command=self._start_run)
        self.start_button.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.reset_button = ttk.Button(button_row, text="Reset", command=self._reset_results)
        self.reset_button.grid(row=0, column=1, sticky="ew", padx=5)
        self.load_button = ttk.Button(button_row, text="Load Example", command=self._load_example)
        self.load_button.grid(row=0, column=2, sticky="ew", padx=(5, 0))

        results = ttk.LabelFrame(outer, text="Run summary", padding=14)
        results.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        results.columnconfigure(1, weight=1)
        ttk.Label(results, text="Plan").grid(row=0, column=0, sticky="w", pady=5)
        ttk.Label(
            results,
            text="60 × 40 ft · 1 exit",
        ).grid(row=0, column=1, sticky="e", pady=5)
        self._add_result_row(results, 1, "Status", self.status_var)
        self._add_result_row(results, 2, "Total evacuation time", self.total_time_var)
        self._add_result_row(results, 3, "t50", self.t50_var)
        self._add_result_row(results, 4, "t90", self.t90_var)
        self._add_result_row(results, 5, "People remaining", self.remaining_var)
        self._add_result_row(results, 6, "Exit service", self.exit_summary_var)
        self._add_result_row(results, 7, "Placement seed", self.seed_var)

        ttk.Label(
            results,
            text="This first stage runs the simulation and shows final metrics. "
            "The floor-plan canvas, live animation, and plot come in later stages.",
            wraplength=330,
            foreground="#667085",
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(22, 0))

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
        bounds = ttk.Frame(field)
        bounds.grid(row=2, column=0, sticky="ew")
        ttk.Label(bounds, text=f"{minimum:g} {unit}", foreground="#667085").pack(side="left")
        ttk.Label(bounds, text=f"{maximum:g} {unit}", foreground="#667085").pack(side="right")

    @staticmethod
    def _update_scale_label(value: str, label: tk.StringVar, unit: str) -> None:
        """Format the displayed value for a scale control."""

        number = float(value)
        if unit == "ft/s":
            label.set(f"{number:.1f} {unit}")
        else:
            label.set(f"{int(round(number)):,} {unit}")

    @staticmethod
    def _add_numeric_control(
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        variable: tk.StringVar,
        minimum: int,
        maximum: int,
        increment: int,
        unit: str,
    ) -> None:
        """Add a labeled numeric spinbox with a unit."""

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

    @staticmethod
    def _add_result_row(
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        value: tk.StringVar,
    ) -> None:
        """Add a labeled value to the run summary."""

        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=5, padx=(0, 16))
        ttk.Label(parent, textvariable=value, font=("TkDefaultFont", 10, "bold")).grid(
            row=row,
            column=1,
            sticky="e",
            pady=5,
        )

    def _read_parameters(self) -> tuple[SimulationParameters | None, list[str]]:
        """Read UI values and return a validated parameter object."""

        try:
            parameters = SimulationParameters(
                crowd_size=int(self.crowd_size_var.get()),
                walking_speed_ft_s=float(self.walking_speed_var.get()),
                door_flow_people_min_ft=float(self.door_flow_var.get()),
                exit_width_ft=float(self.exit_width_var.get()),
            )
        except (TypeError, ValueError):
            return None, ["Enter valid numeric values for all simulation inputs."]
        return parameters, validate_simulation_parameters(parameters)

    def _start_run(self) -> None:
        """Validate settings and start a headless simulation worker."""

        parameters, errors = self._read_parameters()
        if errors or parameters is None:
            self.status_var.set(errors[0] if errors else "Invalid simulation inputs")
            return

        self._reset_result_values()
        self.status_var.set(f"Running {parameters.crowd_size:,} people…")
        self.start_button.configure(state="disabled")
        self.reset_button.configure(state="disabled")
        self.load_button.configure(state="disabled")
        worker = threading.Thread(
            target=self._run_simulation_worker,
            args=(parameters,),
            name="evacuation-simulation",
            daemon=True,
        )
        worker.start()
        self._poll_worker_messages()

    def _run_simulation_worker(self, parameters: SimulationParameters) -> None:
        """Run calculations away from Tk's event thread and queue the result."""

        try:
            result = run_simulation(self.plan, parameters)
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
            self.status_var.set(str(payload))
        self.start_button.configure(state="normal")
        self.reset_button.configure(state="normal")
        self.load_button.configure(state="normal")

    def _show_result(self, result: SimulationResult) -> None:
        """Render a completed or incomplete simulation summary."""

        self.status_var.set("Evacuation complete" if result.status == "complete" else "Evacuation did not complete")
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

    def _reset_result_values(self) -> None:
        """Clear metrics while preserving the current input values."""

        self.total_time_var.set("—")
        self.t50_var.set("—")
        self.t90_var.set("—")
        self.remaining_var.set(f"{self.crowd_size_var.get():,} people")
        self.exit_summary_var.set("Not started")
        self.seed_var.set("—")

    def _reset_results(self) -> None:
        """Restore the pre-run summary for the current example plan."""

        self._reset_result_values()
        self.status_var.set("Example plan loaded")

    def _load_example(self) -> None:
        """Reload the built-in example and its default parameter values."""

        self.plan = create_example_plan()
        self.crowd_size_var.set(500)
        self.walking_speed_var.set(4.0)
        self.door_flow_var.set("24")
        self.exit_width_var.set("6")
        self.crowd_size_label_var.set("500 people")
        self.walking_speed_label_var.set("4.0 ft/s")
        self._reset_results()

    def _close_window(self) -> None:
        """Cancel pending UI polling and close the window."""

        if self.poll_callback_id is not None:
            self.root.after_cancel(self.poll_callback_id)
            self.poll_callback_id = None
        self.root.destroy()


def main() -> None:
    """Create and run the Tkinter application."""

    root = tk.Tk()
    EvacuationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
