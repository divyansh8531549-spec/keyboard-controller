"""
key2pad - keyboard -> virtual Xbox 360 controller (Windows desktop app)

Run from source:  python key2pad_app.py     (as Administrator)
Build the .exe:   double-click build.bat
"""
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import keyboard

APPDIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "key2pad")
PROFDIR = os.path.join(APPDIR, "profiles")
LASTFILE = os.path.join(APPDIR, "last.txt")
os.makedirs(PROFDIR, exist_ok=True)

# numpad keys are detected by scan code, so NumLock on/off both work
KEYPAD = {82: "kp0", 79: "kp1", 80: "kp2", 81: "kp3", 75: "kp4", 76: "kp5", 77: "kp6",
          71: "kp7", 72: "kp8", 73: "kp9", 83: "kp.", 78: "kp+", 74: "kp-", 55: "kp*"}

INPUTS = [
    ("TOGGLE", "Toggle controller mode ON/OFF"),
    ("LS_UP", "Left stick up"), ("LS_DOWN", "Left stick down"),
    ("LS_LEFT", "Left stick left"), ("LS_RIGHT", "Left stick right"),
    ("RS_UP", "Right stick up"), ("RS_DOWN", "Right stick down"),
    ("RS_LEFT", "Right stick left"), ("RS_RIGHT", "Right stick right"),
    ("A", "Button A"), ("B", "Button B"), ("X", "Button X"), ("Y", "Button Y"),
    ("LB", "Left bumper (LB)"), ("RB", "Right bumper (RB)"),
    ("LT", "Left trigger (LT)"), ("RT", "Right trigger (RT)"),
    ("L3", "Left stick click (L3)"), ("R3", "Right stick click (R3)"),
    ("START", "Start"), ("BACK", "Back"),
    ("DU", "D-pad up"), ("DD", "D-pad down"), ("DL", "D-pad left"), ("DR", "D-pad right"),
]
LABELS = dict(INPUTS)

DEFAULT = {
    "TOGGLE": "f12",
    "LS_UP": "w", "LS_DOWN": "s", "LS_LEFT": "a", "LS_RIGHT": "d",
    "RS_UP": "kp8", "RS_DOWN": "kp2", "RS_LEFT": "kp4", "RS_RIGHT": "kp6",
    "A": "j", "B": "k", "X": "u", "Y": "i",
    "LB": "q", "RB": "e", "LT": "z", "RT": "c", "L3": "r", "R3": "t",
    "START": "enter", "BACK": "backspace",
    "DU": "up", "DD": "down", "DL": "left", "DR": "right",
}
DEFAULT_RAMP = 10.0


def key_id(e):
    if e.is_keypad and e.scan_code in KEYPAD:
        return KEYPAD[e.scan_code]
    return e.name


def disp(k):
    if not k:
        return "(not set)"
    if k.startswith("kp") and len(k) == 3:
        return "Numpad " + k[2]
    return k.upper() if len(k) == 1 else k.title()


class Engine:
    """Keyboard hook + virtual gamepad update loop."""

    def __init__(self, ui_queue):
        import vgamepad as vg
        self.vg = vg
        B = vg.XUSB_BUTTON
        self.buttons = {
            "A": B.XUSB_GAMEPAD_A, "B": B.XUSB_GAMEPAD_B, "X": B.XUSB_GAMEPAD_X, "Y": B.XUSB_GAMEPAD_Y,
            "LB": B.XUSB_GAMEPAD_LEFT_SHOULDER, "RB": B.XUSB_GAMEPAD_RIGHT_SHOULDER,
            "L3": B.XUSB_GAMEPAD_LEFT_THUMB, "R3": B.XUSB_GAMEPAD_RIGHT_THUMB,
            "START": B.XUSB_GAMEPAD_START, "BACK": B.XUSB_GAMEPAD_BACK,
            "DU": B.XUSB_GAMEPAD_DPAD_UP, "DD": B.XUSB_GAMEPAD_DPAD_DOWN,
            "DL": B.XUSB_GAMEPAD_DPAD_LEFT, "DR": B.XUSB_GAMEPAD_DPAD_RIGHT,
        }
        self.pad = vg.VX360Gamepad()
        self.q = ui_queue
        self.mapping = dict(DEFAULT)
        self.ramp = DEFAULT_RAMP
        self.held, self.passed, self.swallowed = set(), set(), set()
        self.lock = threading.Lock()
        self.active = False
        self.running = True
        self.capture = False
        keyboard.hook(self.on_key, suppress=True)
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def set_active(self, value):
        self.active = value
        if not value:
            with self.lock:
                self.held.clear()
        self.q.put(("active", value))

    def on_key(self, e):
        """Return True = pass key to Windows, False = block it."""
        k = key_id(e)
        down = e.event_type == "down"

        if self.capture:                      # remap mode: grab the next key press
            if down:
                self.capture = False
                self.swallowed.add(k)
                self.q.put(("captured", k))
            return False
        if not down and k in self.swallowed:
            self.swallowed.discard(k)
            return False

        if k == self.mapping.get("TOGGLE"):
            if down:
                self.set_active(not self.active)
            return False

        if not down and k in self.passed:     # key pressed while OFF is released normally
            self.passed.discard(k)
            return True
        if not self.active:
            if down:
                self.passed.add(k)
            return True

        with self.lock:
            if down:
                self.held.add(k)
            else:
                self.held.discard(k)
        return False                          # everything else is blocked while ON

    def pressed(self, name, h):
        k = self.mapping.get(name)
        return 1 if (k and k in h) else 0

    def axis(self, prefix, h):
        x = self.pressed(prefix + "_RIGHT", h) - self.pressed(prefix + "_LEFT", h)
        y = self.pressed(prefix + "_UP", h) - self.pressed(prefix + "_DOWN", h)
        n = (x * x + y * y) ** 0.5
        return (x / n, y / n) if n > 1 else (float(x), float(y))

    @staticmethod
    def approach(cur, tgt, step):
        d = tgt - cur
        if abs(d) <= step:
            return tgt
        return cur + (step if d > 0 else -step)

    def loop(self):
        lx = ly = rx = ry = 0.0
        last = time.time()
        while self.running:
            now = time.time()
            dt, last = now - last, now
            with self.lock:
                h = set(self.held)
            tl, tr = self.axis("LS", h), self.axis("RS", h)
            s = self.ramp * dt
            lx, ly = self.approach(lx, tl[0], s), self.approach(ly, tl[1], s)
            rx, ry = self.approach(rx, tr[0], s), self.approach(ry, tr[1], s)
            self.pad.left_joystick_float(x_value_float=lx, y_value_float=ly)
            self.pad.right_joystick_float(x_value_float=rx, y_value_float=ry)
            for name, b in self.buttons.items():
                if self.pressed(name, h):
                    self.pad.press_button(button=b)
                else:
                    self.pad.release_button(button=b)
            self.pad.left_trigger_float(value_float=float(self.pressed("LT", h)))
            self.pad.right_trigger_float(value_float=float(self.pressed("RT", h)))
            self.pad.update()
            time.sleep(0.008)  # ~125 Hz

    def shutdown(self):
        self.running = False
        try:
            keyboard.unhook_all()
            self.thread.join(timeout=1)
            self.pad.reset()
            self.pad.update()
        except Exception:
            pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("key2pad - Keyboard to Controller")
        self.geometry("580x760")
        self.minsize(540, 660)
        self.q = queue.Queue()
        try:
            self.eng = Engine(self.q)
        except Exception as ex:
            messagebox.showerror(
                "key2pad",
                "Could not create the virtual controller.\n\n"
                "Install the ViGEmBus driver (github.com/nefarius/ViGEmBus/releases), "
                "restart the PC and try again.\n\nDetails: %s" % ex)
            self.destroy()
            sys.exit(1)
        self.target = None
        self.cap_token = 0
        self.build_ui()
        self.refresh_profiles()
        self.load_last()
        self.refresh_status()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(30, self.poll)

    # ---------- UI ----------
    def build_ui(self):
        top = ttk.Frame(self, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        self.status = tk.Label(top, font=("Segoe UI", 15, "bold"), fg="white", pady=10)
        self.status.pack(fill="x")
        self.btn = ttk.Button(top, command=lambda: self.eng.set_active(not self.eng.active))
        self.btn.pack(fill="x", pady=(6, 0), ipady=4)
        try:
            admin = bool(__import__("ctypes").windll.shell32.IsUserAnAdmin())
        except Exception:
            admin = True
        if not admin:
            tk.Label(top, fg="#b45309", wraplength=520, justify="left",
                     text="Not running as administrator: keys may not be blocked inside admin apps. "
                          "Right-click and choose 'Run as administrator'.").pack(fill="x", pady=(6, 0))

        mid = ttk.Frame(self, padding=(12, 8, 12, 0))
        mid.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(mid, columns=("input", "key"), show="headings", selectmode="browse", height=16)
        self.tree.heading("input", text="Controller input")
        self.tree.heading("key", text="Keyboard key")
        self.tree.column("input", width=300)
        self.tree.column("key", width=160)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for iid, label in INPUTS:
            self.tree.insert("", "end", iid=iid, values=(label, disp(self.eng.mapping.get(iid))))
        self.tree.bind("<Double-1>", lambda e: self.remap())

        row = ttk.Frame(self, padding=(12, 8, 12, 0))
        row.pack(fill="x")
        ttk.Button(row, text="Remap selected", command=self.remap).pack(side="left")
        ttk.Button(row, text="Clear", command=self.clear).pack(side="left", padx=6)
        ttk.Button(row, text="Reset to defaults", command=self.reset).pack(side="left")
        self.hint = tk.StringVar(value="Select a row and click Remap (or double-click), then press the key you want.")
        ttk.Label(self, textvariable=self.hint, wraplength=540, padding=(12, 6, 12, 0)).pack(fill="x")

        sm = ttk.LabelFrame(self, text="Stick smoothness", padding=8)
        sm.pack(fill="x", padx=12, pady=(10, 0))
        self.ramp_lbl = ttk.Label(sm, text="")
        self.ramp_lbl.pack(anchor="w")
        self.scale = ttk.Scale(sm, from_=3, to=30, command=self.on_ramp)
        self.scale.set(DEFAULT_RAMP)
        self.scale.pack(fill="x")
        ttk.Label(sm, text="Lower = gentler stick movement, higher = snappier.").pack(anchor="w")

        pf = ttk.LabelFrame(self, text="Profiles (one per game)", padding=8)
        pf.pack(fill="x", padx=12, pady=10)
        self.combo = ttk.Combobox(pf, state="readonly", width=24)
        self.combo.pack(side="left")
        self.combo.bind("<<ComboboxSelected>>", lambda e: self.load_profile(self.combo.get()))
        ttk.Button(pf, text="Save as...", command=self.save_profile).pack(side="left", padx=6)
        ttk.Button(pf, text="Delete", command=self.delete_profile).pack(side="left")

    def refresh_status(self):
        t = disp(self.eng.mapping.get("TOGGLE"))
        if self.eng.active:
            self.status.config(text="CONTROLLER MODE: ON (other keys blocked)", bg="#16a34a")
            self.btn.config(text="Turn OFF  (%s)" % t)
        else:
            self.status.config(text="CONTROLLER MODE: OFF (normal keyboard)", bg="#6b7280")
            self.btn.config(text="Turn ON  (%s)" % t)

    def refresh_table(self):
        for iid, _ in INPUTS:
            self.tree.set(iid, "key", disp(self.eng.mapping.get(iid)))
        self.refresh_status()

    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "active":
                    self.refresh_status()
                elif kind == "captured":
                    self.on_captured(val)
        except queue.Empty:
            pass
        self.after(30, self.poll)

    # ---------- remap ----------
    def remap(self):
        sel = self.tree.selection()
        if not sel:
            self.hint.set("Select a row first.")
            return
        self.target = sel[0]
        self.cap_token += 1
        token = self.cap_token
        self.eng.capture = True
        self.hint.set("Press the key for: %s   (waiting 8 seconds...)" % LABELS[self.target])
        self.after(8000, lambda: self.cancel_capture(token))

    def cancel_capture(self, token):
        if token == self.cap_token and self.target:
            self.eng.capture = False
            self.target = None
            self.hint.set("Remap cancelled.")

    def on_captured(self, k):
        target, self.target = self.target, None
        self.cap_token += 1
        if not target:
            return
        m = self.eng.mapping
        if target != "TOGGLE" and k == m.get("TOGGLE"):
            self.hint.set("That key is the ON/OFF toggle. Pick another key.")
            return
        for other, v in m.items():            # a key can only do one thing
            if v == k and other != target:
                m[other] = None
        m[target] = k
        self.refresh_table()
        self.hint.set("%s -> %s" % (LABELS[target], disp(k)))

    def clear(self):
        sel = self.tree.selection()
        if sel and sel[0] != "TOGGLE":
            self.eng.mapping[sel[0]] = None
            self.refresh_table()

    def reset(self):
        self.eng.mapping = dict(DEFAULT)
        self.scale.set(DEFAULT_RAMP)
        self.refresh_table()
        self.hint.set("Defaults restored.")

    def on_ramp(self, v):
        self.eng.ramp = float(v)
        self.ramp_lbl.config(text="Speed: %.0f" % float(v))

    # ---------- profiles ----------
    def refresh_profiles(self):
        names = sorted(f[:-5] for f in os.listdir(PROFDIR) if f.endswith(".json"))
        self.combo["values"] = names

    def save_profile(self):
        name = simpledialog.askstring("Save profile", "Profile name (e.g. the game's name):", parent=self)
        if not name:
            return
        name = re.sub(r"[^A-Za-z0-9 _-]", "", name).strip()
        if not name:
            return
        with open(os.path.join(PROFDIR, name + ".json"), "w", encoding="utf-8") as f:
            json.dump({"mapping": self.eng.mapping, "ramp": self.eng.ramp}, f, indent=2)
        with open(LASTFILE, "w", encoding="utf-8") as f:
            f.write(name)
        self.refresh_profiles()
        self.combo.set(name)
        self.hint.set("Profile saved: " + name)

    def load_profile(self, name):
        try:
            with open(os.path.join(PROFDIR, name + ".json"), encoding="utf-8") as f:
                data = json.load(f)
            self.eng.mapping = {**DEFAULT, **data.get("mapping", {})}
            ramp = float(data.get("ramp", DEFAULT_RAMP))
            self.scale.set(ramp)
            self.eng.ramp = ramp
            self.combo.set(name)
            self.refresh_table()
            with open(LASTFILE, "w", encoding="utf-8") as f:
                f.write(name)
            self.hint.set("Profile loaded: " + name)
        except Exception as ex:
            messagebox.showerror("key2pad", "Could not load profile: %s" % ex)

    def load_last(self):
        try:
            with open(LASTFILE, encoding="utf-8") as f:
                name = f.read().strip()
            if name and os.path.exists(os.path.join(PROFDIR, name + ".json")):
                self.load_profile(name)
        except OSError:
            pass

    def delete_profile(self):
        name = self.combo.get()
        if name and messagebox.askyesno("key2pad", "Delete profile '%s'?" % name):
            try:
                os.remove(os.path.join(PROFDIR, name + ".json"))
            except OSError:
                pass
            self.combo.set("")
            self.refresh_profiles()

    def on_close(self):
        self.eng.shutdown()
        self.destroy()


if __name__ == "__main__":
    try:
        __import__("ctypes").windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    App().mainloop()
