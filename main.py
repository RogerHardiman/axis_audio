from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import sounddevice as sd

from axis_audio import TwoWayAudio, normalize_camera_url


class AxisAudioApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Axis Two-Way Audio")
        self.root.resizable(False, False)
        self.audio: TwoWayAudio | None = None
        self.device_ids: dict[str, int | None] = {"System default": None}

        frame = ttk.Frame(root, padding=16)
        frame.grid(sticky="nsew")
        frame.columnconfigure(1, weight=1)

        self.camera_var = tk.StringVar()
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.input_var = tk.StringVar(value="System default")
        self.output_var = tk.StringVar(value="System default")
        self.echo_var = tk.BooleanVar(value=False)
        self.noise_var = tk.BooleanVar(value=False)
        self.delay_var = tk.IntVar(value=80)
        self.status_var = tk.StringVar(value="Enter the Axis camera address and credentials.")

        self._entry(frame, "Camera address", self.camera_var, 0)
        self._entry(frame, "Username", self.username_var, 1)
        self._entry(frame, "Password", self.password_var, 2, show="*")

        self._device_dropdown(frame, "Microphone", self.input_var, 3, input_device=True)
        self._device_dropdown(frame, "Speakers", self.output_var, 4, input_device=False)

        options = ttk.LabelFrame(frame, text="Audio processing", padding=(10, 6))
        options.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(12, 8))
        ttk.Checkbutton(
            options,
            text="Echo cancellation (adaptive; tune delay for your setup)",
            variable=self.echo_var,
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(options, text="Echo delay (ms)").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Spinbox(
            options,
            from_=0,
            to=250,
            increment=10,
            width=7,
            textvariable=self.delay_var,
        ).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        ttk.Checkbutton(
            options,
            text="Noise suppression (adaptive noise gate)",
            variable=self.noise_var,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        controls = ttk.Frame(frame)
        controls.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(4, 8))
        self.start_button = ttk.Button(controls, text="Start two-way audio", command=self.start_audio)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(controls, text="Stop", command=self.stop_audio, state="disabled")
        self.stop_button.pack(side="left", padx=(8, 0))
        ttk.Label(frame, textvariable=self.status_var, wraplength=420).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )

        self.root.protocol("WM_DELETE_WINDOW", self.close)

    @staticmethod
    def _entry(frame: ttk.Frame, label: str, variable: tk.StringVar, row: int, show: str | None = None):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=4)
        entry = ttk.Entry(frame, textvariable=variable, width=42, show=show or "")
        entry.grid(row=row, column=1, sticky="ew", padx=(12, 0), pady=4)

    def _device_dropdown(
        self,
        frame: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        row: int,
        input_device: bool,
    ) -> None:
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=4)
        names = ["System default"]
        try:
            for index, device in enumerate(sd.query_devices()):
                available = device["max_input_channels"] if input_device else device["max_output_channels"]
                if available:
                    name = f"{index}: {device['name']}"
                    self.device_ids[name] = index
                    names.append(name)
        except sd.PortAudioError as error:
            self.status_var.set(f"Could not enumerate audio devices: {error}")
        ttk.Combobox(
            frame,
            textvariable=variable,
            values=names,
            state="readonly",
            width=39,
        ).grid(row=row, column=1, sticky="ew", padx=(12, 0), pady=4)

    def start_audio(self) -> None:
        if self.audio is not None:
            return
        try:
            camera_url = normalize_camera_url(self.camera_var.get())
            if not self.username_var.get():
                raise ValueError("Enter the camera username.")
            if not self.password_var.get():
                raise ValueError("Enter the camera password.")
            delay = int(self.delay_var.get())
            if not 0 <= delay <= 250:
                raise ValueError("Echo delay must be between 0 and 250 ms.")

            self.audio = TwoWayAudio(
                camera_url=camera_url,
                username=self.username_var.get(),
                password=self.password_var.get(),
                input_device=self.device_ids[self.input_var.get()],
                output_device=self.device_ids[self.output_var.get()],
                echo_cancel=self.echo_var.get(),
                noise_suppression=self.noise_var.get(),
                echo_delay_ms=delay,
                on_status=self._set_status_from_worker,
            )
            self.audio.start()
        except (ValueError, KeyError, sd.PortAudioError) as error:
            self.audio = None
            messagebox.showerror("Could not start audio", str(error), parent=self.root)
            return

        self.status_var.set("Connecting to camera audio…")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")

    def stop_audio(self) -> None:
        if self.audio is not None:
            self.audio.stop()
            self.audio = None
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self.status_var.set("Audio stopped.")

    def _set_status_from_worker(self, message: str) -> None:
        self.root.after(0, self.status_var.set, message)

    def close(self) -> None:
        self.stop_audio()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    AxisAudioApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
