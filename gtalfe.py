import math
import random
import threading
import time
import json
from ctypes import c_long

import numpy as np
import sounddevice as sd
import sdl2
import sdl2.haptic as haptic

import tkinter as tk
from tkinter import ttk, messagebox


# ==========================
#  GLOBAL STATE
# ==========================

APP_TITLE = "GTALFE Rumble Control"

# Profiles: feel philosophy per profile
PROFILES = [
    {
        "name": "Comfort",
        "engine_w": 1.10,
        "load_w": 0.90,
        "road_w": 0.45,
        "feel_gain": 0.50,
        "ffb_strength": 0.42,
    },
    {
        "name": "Daily",
        "engine_w": 1.20,
        "load_w": 1.00,
        "road_w": 0.65,
        "feel_gain": 0.60,
        "ffb_strength": 0.48,
    },
    {
        "name": "Engine Focus",
        "engine_w": 1.45,
        "load_w": 1.20,
        "road_w": 0.45,
        "feel_gain": 0.70,
        "ffb_strength": 0.50,
    },
    {
        "name": "Road Texture",
        "engine_w": 1.00,
        "load_w": 1.00,
        "road_w": 1.10,
        "feel_gain": 0.65,
        "ffb_strength": 0.55,
    },
]

PROFILES_FILE = "profiles.json"

current_profile_index = 1  # start on Daily

# Audio / DSP config
QUIET_GATE = 0.02
ALPHA_FAST = 0.35
ALPHA_SLOW = 0.12
IMPACT_THRESH = 0.22
IMPACT_BOOST = 1.25
IMPACT_DECAY = 0.30

ENGINE_LFO_HZ = 26.0
LOAD_LFO_HZ = 52.0
ROAD_LFO_HZ = 93.0
SHIMMER_HZ = 135.0
LFO_JITTER = 0.04

HEAVY_DAMPER_STRENGTH = 0.99

# Runtime state
audio_device_index = None
haptic_device_index = None
audio_stream = None

wheel = None
damper_effect = None
damper_effect_id = None
rumble_effect = None
rumble_effect_id = None
rumble_mode = "none"  # "leftright" / "sine" / "constant"

# DSP envelopes
fast_env = 0.0
slow_env = 0.0
impact_env = 0.0

audio_bands = {"engine": 0.0, "load": 0.0, "road": 0.0, "mix": 0.0}
SR = 48000

# Haptics loop
RUNNING = True
EXIT = False
TEST_BUZZ_ACTIVE = False
TEST_BUZZ_END = 0.0
current_rumble_mag = 0

# NEW — FFB master toggle + F9 hold tracking
FFB_ENABLED = True
F9_HELD = {"down": False, "t0": 0.0}
FFB_HOLD_TIME = 3.0

# GUI objects (set later)
root = None
console_text_widget = None
rumble_mag_var = None
profile_label_var = None
engine_var = load_var = road_var = feel_var = strength_var = None
audio_combo = haptic_combo = None


# ==========================
#  UTIL & LOGGING
# ==========================

def gui_log(msg: str):
    print(msg)
    if console_text_widget is not None:
        console_text_widget.configure(state="normal")
        console_text_widget.insert("end", msg + "\n")
        console_text_widget.see("end")
        console_text_widget.configure(state="disabled")


def soft_pos(x: float, k: float = 2.2) -> float:
    x = max(0.0, float(x))
    return (x ** k) / (1.0 + x ** k)


def soft_lim(x: float, k: float = 2.0) -> float:
    return x / (1.0 + k * abs(x))


def band_rms(sig, sr, lo, hi):
    mono = sig.mean(axis=1).astype(np.float32)
    spec = np.fft.rfft(mono)
    mag = np.abs(spec)
    freqs = np.fft.rfftfreq(len(mono), 1 / sr)
    band = mag[(freqs >= lo) & (freqs <= hi)]
    return float(np.sqrt(np.mean(band ** 2))) if len(band) else 0.0


# ==========================
#  PROFILES
# ==========================

def get_profile():
    return PROFILES[current_profile_index]


def load_profiles():
    global PROFILES, current_profile_index
    try:
        with open(PROFILES_FILE, "r") as f:
            data = json.load(f)
        if isinstance(data, list) and data:
            PROFILES[:] = data
            current_profile_index = min(current_profile_index, len(PROFILES) - 1)
            gui_log("📂 Loaded profiles from profiles.json")
    except FileNotFoundError:
        gui_log("ℹ️ No profiles.json, using built-in profiles")
    except Exception as e:
        gui_log(f"⚠️ Failed to load profiles.json: {e}")


def save_profiles():
    try:
        with open(PROFILES_FILE, "w") as f:
            json.dump(PROFILES, f, indent=2)
        gui_log("💾 Saved profiles to profiles.json")
    except Exception as e:
        gui_log(f"⚠️ Failed to save profiles: {e}")


def apply_sliders_to_profile():
    p = get_profile()
    p["engine_w"] = float(engine_var.get())
    p["load_w"] = float(load_var.get())
    p["road_w"] = float(road_var.get())
    p["feel_gain"] = float(feel_var.get())
    p["ffb_strength"] = float(strength_var.get())


def set_sliders_from_profile():
    p = get_profile()
    engine_var.set(p["engine_w"])
    load_var.set(p["load_w"])
    road_var.set(p["road_w"])
    feel_var.set(p["feel_gain"])
    strength_var.set(p["ffb_strength"])


def change_profile(index: int):
    global current_profile_index
    current_profile_index = index
    set_sliders_from_profile()
    p = get_profile()
    profile_label_var.set(f"Profile: {p['name']}")
    gui_log(f"🎚️ Active profile: {p['name']}")


# ==========================
#  AUDIO CALLBACK
# ==========================

def audio_callback(indata, frames, time_info, status):
    global fast_env, slow_env, impact_env, audio_bands
    p = get_profile()

    e = band_rms(indata, SR, 20, 45)
    l = band_rms(indata, SR, 45, 90)
    r = band_rms(indata, SR, 90, 160)

    level = e * p["engine_w"] + l * p["load_w"] + r * p["road_w"]
    level = min(level, 1.0)

    fast_env = (1 - ALPHA_FAST) * fast_env + ALPHA_FAST * level
    slow_env = (1 - ALPHA_SLOW) * slow_env + ALPHA_SLOW * fast_env

    if fast_env > IMPACT_THRESH:
        impact_env = max(impact_env, (fast_env - IMPACT_THRESH) * IMPACT_BOOST)

    audio_bands["engine"] = soft_pos(e * 1.4)
    audio_bands["load"] = soft_pos(l * 1.2)
    audio_bands["road"] = soft_pos(r * 1.0)
    audio_bands["mix"] = slow_env


# ==========================
#  HAPTICS
# ==========================

def clear_haptics():
    global damper_effect_id, rumble_effect_id, damper_effect, rumble_effect, wheel
    try:
        if wheel is not None:
            if rumble_effect_id is not None:
                haptic.SDL_HapticDestroyEffect(wheel, rumble_effect_id)
            if damper_effect_id is not None:
                haptic.SDL_HapticDestroyEffect(wheel, damper_effect_id)
            haptic.SDL_HapticClose(wheel)
    except Exception:
        pass
    wheel = None
    damper_effect = rumble_effect = None
    damper_effect_id = rumble_effect_id = None


def init_haptics(index: int):
    global wheel, damper_effect, damper_effect_id, rumble_effect, rumble_effect_id, rumble_mode

    clear_haptics()

    try:
        wheel = haptic.SDL_HapticOpen(index)
        name = haptic.SDL_HapticName(index).decode(errors="ignore")
        gui_log(f"🛞 Opened haptic device: {name} (index {index})")

        caps = haptic.SDL_HapticQuery(wheel)
        gui_log(f"   Caps bitmask: {caps}")

        haptic.SDL_HapticSetGain(wheel, 100)

        # Damper effect (heavy drag)
        damper_effect = haptic.SDL_HapticEffect()
        damper_effect.type = haptic.SDL_HAPTIC_DAMPER
        damper_effect.condition.direction = haptic.SDL_HapticDirection(
            haptic.SDL_HAPTIC_CARTESIAN, (c_long * 3)(0, 0, 0)
        )
        damper_effect.condition.length = 0xFFFFFFFF

        sat = int(32767 * HEAVY_DAMPER_STRENGTH)
        coef = int(20000 * HEAVY_DAMPER_STRENGTH)
        damper_effect.condition.right_sat[0] = sat
        damper_effect.condition.left_sat[0] = sat
        damper_effect.condition.right_coeff[0] = coef
        damper_effect.condition.left_coeff[0] = coef
        damper_effect.condition.deadband[0] = 0
        damper_effect.condition.center[0] = 0

        damper_effect_id = haptic.SDL_HapticNewEffect(wheel, damper_effect)
        haptic.SDL_HapticRunEffect(wheel, damper_effect_id, 1)
        gui_log("🧱 Heavy damper active")

        # Choose rumble mode
        if caps & haptic.SDL_HAPTIC_LEFTRIGHT:
            rumble_mode = "leftright"
            rumble_effect = haptic.SDL_HapticEffect()
            rumble_effect.type = haptic.SDL_HAPTIC_LEFTRIGHT
            rumble_effect.leftright.length = 0xFFFFFFFF
            rumble_effect.leftright.large_magnitude = 0
            rumble_effect.leftright.small_magnitude = 0
            gui_log("🔊 Using LEFTRIGHT rumble")
        elif caps & haptic.SDL_HAPTIC_SINE:
            rumble_mode = "sine"
            rumble_effect = haptic.SDL_HapticEffect()
            rumble_effect.type = haptic.SDL_HAPTIC_SINE
            rumble_effect.periodic.direction = haptic.SDL_HapticDirection(
                haptic.SDL_HAPTIC_CARTESIAN, (c_long * 3)(0, 0, 0)
            )
            rumble_effect.periodic.length = 0xFFFFFFFF
            rumble_effect.periodic.period = 8
            rumble_effect.periodic.magnitude = 0
            rumble_effect.periodic.offset = 0
            rumble_effect.periodic.phase = 0
            gui_log("🔊 Using PERIODIC SINE rumble")
        elif caps & haptic.SDL_HAPTIC_CONSTANT:
            rumble_mode = "constant"
            rumble_effect = haptic.SDL_HapticEffect()
            rumble_effect.type = haptic.SDL_HAPTIC_CONSTANT
            rumble_effect.constant.direction = haptic.SDL_HapticDirection(
                haptic.SDL_HAPTIC_CARTESIAN, (c_long * 3)(0, 0, 0)
            )
            rumble_effect.constant.length = 0xFFFFFFFF
            rumble_effect.constant.level = 0
            gui_log("🔊 Using CONSTANT rumble (fallback)")
        else:
            rumble_mode = "none"
            gui_log("⚠️ No compatible rumble mode found on this device")
            return

        rumble_effect_id = haptic.SDL_HapticNewEffect(wheel, rumble_effect)
        haptic.SDL_HapticRunEffect(wheel, rumble_effect_id, 1)

    except Exception as e:
        gui_log(f"❌ Failed to init haptics: {e}")
        clear_haptics()


# ==========================
#  FFB MASTER TOGGLE
# ==========================

def toggle_ffb():
    global FFB_ENABLED
    FFB_ENABLED = not FFB_ENABLED
    if not FFB_ENABLED:
        send_rumble(0.0)
        gui_log("🛑 FFB disabled (F9 hold)")
    else:
        gui_log("🟢 FFB enabled (F9 hold)")


# ==========================
#  RUMBLE SEND
# ==========================

def send_rumble(level: float):
    global current_rumble_mag

    # NEW — disable output when FFB disabled
    if not FFB_ENABLED:
        level = 0.0

    if wheel is None or rumble_effect is None or rumble_effect_id is None:
        return

    p = get_profile()

    level = max(-1.0, min(1.0, level))
    mag = int(abs(level) * 32767 * p["ffb_strength"])
    current_rumble_mag = mag

    try:
        if rumble_mode == "leftright":
            rumble_effect.leftright.large_magnitude = mag
            rumble_effect.leftright.small_magnitude = mag // 2
        elif rumble_mode == "sine":
            rumble_effect.periodic.magnitude = mag
        elif rumble_mode == "constant":
            rumble_effect.constant.level = int(level * 32767 * p["ffb_strength"])
        else:
            return

        haptic.SDL_HapticUpdateEffect(wheel, rumble_effect_id, rumble_effect)
    except Exception as e:
        gui_log(f"⚠️ send_rumble error: {e}")


# ==========================
#  TEST BUZZ
# ==========================

def test_buzz():
    if wheel is None:
        messagebox.showwarning(APP_TITLE, "No haptic device initialized.")
        return

    gui_log("⚡ Test buzz")
    original_state = RUNNING_STATE["running"]
    RUNNING_STATE["running"] = False
    send_rumble(1.0)
    time.sleep(1.0)
    send_rumble(0.0)
    RUNNING_STATE["running"] = original_state


# ==========================
#  AUDIO INIT
# ==========================

def clear_audio():
    global audio_stream
    try:
        if audio_stream is not None:
            audio_stream.close()
    except Exception:
        pass
    audio_stream = None


def init_audio(device_index: int):
    global audio_stream, SR
    clear_audio()
    try:
        info = sd.query_devices(device_index)
        SR = int(info["default_samplerate"])
        audio_stream = sd.InputStream(
            device=device_index,
            channels=2,
            callback=audio_callback,
            samplerate=SR,
        )
        audio_stream.start()
        gui_log(f"🎧 Audio input: {info['name']} @ {SR} Hz")
    except Exception as e:
        gui_log(f"❌ Failed to init audio: {e}")
        clear_audio()


# ==========================
#  HAPTIC LOOP THREAD
# ==========================

RUNNING_STATE = {"running": True}

def haptics_loop():
    global impact_env, current_rumble_mag

    engine_phase = 0.0
    load_phase = 0.0
    road_phase = 0.0
    shimmer_phase = 0.0

    def step(ph, hz, dt):
        j = 1.0 + random.uniform(-LFO_JITTER, LFO_JITTER)
        return (ph + 2 * math.pi * hz * j * dt) % (2 * math.pi)

    last = time.perf_counter()
    while not EXIT:
        now = time.perf_counter()
        dt = now - last
        last = now

        if not RUNNING_STATE["running"] or wheel is None:
            impact_env = max(impact_env - dt / IMPACT_DECAY, 0.0)
            send_rumble(0.0)
            time.sleep(1 / 240.0)
            continue

        p = get_profile()

        if audio_bands["mix"] < QUIET_GATE:
            impact_env = max(impact_env - dt / IMPACT_DECAY, 0.0)
            send_rumble(0.0)
            time.sleep(1 / 240.0)
            continue

        engine_phase = step(engine_phase, ENGINE_LFO_HZ, dt)
        load_phase = step(load_phase, LOAD_LFO_HZ, dt)
        road_phase = step(road_phase, ROAD_LFO_HZ, dt)
        shimmer_phase = step(shimmer_phase, SHIMMER_HZ, dt)

        engine_layer = math.sin(engine_phase) * audio_bands["engine"] * 0.65
        load_layer = math.sin(load_phase) * audio_bands["load"] * 0.55
        road_layer = math.sin(road_phase) * audio_bands["road"] * 0.35
        shimmer_layer = math.sin(shimmer_phase) * audio_bands["road"] * 0.15

        vib = engine_layer + load_layer + road_layer + shimmer_layer

        impact_env = max(impact_env - dt / IMPACT_DECAY, 0.0)
        vib *= 1.0 + (impact_env * 0.45)
        vib *= p["feel_gain"]
        vib = soft_lim(vib)

        send_rumble(vib)
        time.sleep(1 / 240.0)


# ==========================
#  GUI + F9 HOLD LOGIC
# ==========================

def bump_strength(event=None):
    p = get_profile()
    val = float(p["ffb_strength"])
    new_val = round(val * 1.10, 3)
    if new_val >= 1.0:
        new_val = 0.10
    p["ffb_strength"] = new_val
    strength_var.set(new_val)
    save_profiles()
    gui_log(f"🔺 Strength set to {int(new_val * 100)}% for profile '{p['name']}'")


def on_f9_press(event=None):
    if F9_HELD["down"]:
        return
    F9_HELD["down"] = True
    F9_HELD["t0"] = time.perf_counter()

    def check_hold():
        if not F9_HELD["down"]:
            return
        if time.perf_counter() - F9_HELD["t0"] >= FFB_HOLD_TIME:
            toggle_ffb()
        else:
            root.after(100, check_hold)

    root.after(100, check_hold)


def on_f9_release(event=None):
    was_down = F9_HELD["down"]
    F9_HELD["down"] = False
    if was_down and (time.perf_counter() - F9_HELD["t0"] < FFB_HOLD_TIME):
        bump_strength()


def toggle_running():
    RUNNING_STATE["running"] = not RUNNING_STATE["running"]
    if RUNNING_STATE["running"]:
        gui_log("▶ Rumble running")
    else:
        gui_log("⏸ Rumble paused")


def update_rumble_mag_label():
    if rumble_mag_var is not None:
        rumble_mag_var.set(str(current_rumble_mag))
    root.after(100, update_rumble_mag_label)


def refresh_devices_in_gui():
    devices = sd.query_devices()
    input_names = []
    input_indices = []
    for i, d in enumerate(devices):
        if d["max_input_channels"] > 0:
            input_names.append(f"{i}: {d['name']}")
            input_indices.append(i)
    audio_combo["values"] = input_names
    audio_combo._indices = input_indices

    h_names = []
    h_indices = []
    num_haptics = haptic.SDL_NumHaptics()
    for i in range(num_haptics):
        nm = (haptic.SDL_HapticName(i) or b"").decode(errors="ignore")
        h_names.append(f"{i}: {nm}")
        h_indices.append(i)
    haptic_combo["values"] = h_names
    haptic_combo._indices = h_indices

    if input_names:
        audio_combo.current(0)
    if h_names:
        haptic_combo.current(0)

    gui_log("🔁 Device lists refreshed")


def apply_devices():
    global audio_device_index, haptic_device_index
    apply_sliders_to_profile()
    save_profiles()

    if hasattr(audio_combo, "_indices") and audio_combo.current() >= 0:
        audio_device_index = audio_combo._indices[audio_combo.current()]
        init_audio(audio_device_index)

    if hasattr(haptic_combo, "_indices") and haptic_combo.current() >= 0:
        haptic_device_index = haptic_combo._indices[haptic_combo.current()]
        init_haptics(haptic_device_index)


def build_gui():
    global root, console_text_widget, rumble_mag_var, profile_label_var
    global engine_var, load_var, road_var, feel_var, strength_var
    global audio_combo, haptic_combo

    root = tk.Tk()
    root.title(APP_TITLE)


    gui_log("⌨️ F9 tap = +10% strength • Hold 3s = toggle FFB on/off")

    root.columnconfigure(0, weight=0)
    root.columnconfigure(1, weight=1)
    root.rowconfigure(3, weight=1)

    profile_frame = ttk.LabelFrame(root, text="Profiles")
    profile_frame.grid(row=0, column=0, rowspan=2, padx=5, pady=5, sticky="ns")

    profile_label_var = tk.StringVar(value="Profile:")
    current_profile_label = ttk.Label(root, textvariable=profile_label_var)
    current_profile_label.grid(row=0, column=1, sticky="w", padx=5, pady=2)

    for i, p in enumerate(PROFILES):
        btn = ttk.Button(
            profile_frame,
            text=p["name"],
            command=lambda idx=i: change_profile(idx),
            width=18,
        )
        btn.pack(fill="x", padx=3, pady=2)

    slider_frame = ttk.LabelFrame(root, text="Profile Tuning")
    slider_frame.grid(row=1, column=1, padx=5, pady=5, sticky="ew")
    slider_frame.columnconfigure(1, weight=1)

    engine_var = tk.DoubleVar()
    load_var = tk.DoubleVar()
    road_var = tk.DoubleVar()
    feel_var = tk.DoubleVar()
    strength_var = tk.DoubleVar()

    def add_slider(row, text, var, frm, to):
        ttk.Label(slider_frame, text=text).grid(row=row, column=0, sticky="w")
        s = ttk.Scale(slider_frame, from_=frm, to=to, variable=var, orient="horizontal")
        s.grid(row=row, column=1, sticky="ew", padx=4)
        return s

    add_slider(0, "Engine weight", engine_var, 0.5, 2.0)
    add_slider(1, "Load weight", load_var, 0.5, 2.0)
    add_slider(2, "Road weight", road_var, 0.5, 2.0)
    add_slider(3, "Feel gain", feel_var, 0.1, 1.0)
    add_slider(4, "FFB strength", strength_var, 0.1, 1.0)

    ttk.Button(slider_frame, text="Save Profiles", command=save_profiles).grid(
        row=5, column=0, columnspan=2, pady=4
    )

    device_frame = ttk.LabelFrame(root, text="Devices")
    device_frame.grid(row=2, column=0, columnspan=2, padx=5, pady=5, sticky="ew")
    device_frame.columnconfigure(1, weight=1)

    ttk.Label(device_frame, text="Audio Input:").grid(row=0, column=0, sticky="w")
    audio_combo = ttk.Combobox(device_frame, state="readonly")
    audio_combo.grid(row=0, column=1, sticky="ew", padx=4)

    ttk.Label(device_frame, text="Haptic Device:").grid(row=1, column=0, sticky="w")
    haptic_combo = ttk.Combobox(device_frame, state="readonly")
    haptic_combo.grid(row=1, column=1, sticky="ew", padx=4)

    ttk.Button(device_frame, text="Refresh", command=refresh_devices_in_gui).grid(
        row=0, column=2, padx=3
    )
    ttk.Button(device_frame, text="Apply Devices", command=apply_devices).grid(
        row=1, column=2, padx=3
    )

    ctrl_frame = ttk.Frame(root)
    ctrl_frame.grid(row=3, column=0, padx=5, pady=5, sticky="nw")

    ttk.Button(ctrl_frame, text="Test Buzz", command=test_buzz).grid(
        row=0, column=0, sticky="ew", pady=2
    )
    ttk.Button(ctrl_frame, text="Pause / Resume", command=toggle_running).grid(
        row=1, column=0, sticky="ew", pady=2
    )

    rumble_mag_label = ttk.LabelFrame(root, text="Rumble Magnitude")
    rumble_mag_label.grid(row=3, column=1, padx=5, pady=5, sticky="nw")
    rumble_mag_var = tk.StringVar(value="0")
    ttk.Label(rumble_mag_label, textvariable=rumble_mag_var, font=("Consolas", 12)).pack(
        padx=5, pady=5
    )

    console_frame = ttk.LabelFrame(root, text="Console Output")
    console_frame.grid(row=4, column=0, columnspan=2, padx=5, pady=5, sticky="nsew")
    root.rowconfigure(4, weight=1)
    console_frame.rowconfigure(0, weight=1)
    console_frame.columnconfigure(0, weight=1)

    text = tk.Text(console_frame, height=12, wrap="word", state="disabled")
    text.grid(row=0, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(console_frame, command=text.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    text["yscrollcommand"] = scroll.set

    global console_text_widget
    console_text_widget = text

    load_profiles()
    change_profile(current_profile_index)

    refresh_devices_in_gui()

    root.after(100, update_rumble_mag_label)

    return root


# ==========================
#  MAIN
# ==========================

def main():
    global EXIT
    if sdl2.SDL_Init(sdl2.SDL_INIT_HAPTIC) != 0:
        raise RuntimeError("SDL init failed")

    gui = build_gui()

    t = threading.Thread(target=haptics_loop, daemon=True)
    t.start()

    def on_close():
        nonlocal gui
        global EXIT
        EXIT = True
        clear_audio()
        clear_haptics()
        sdl2.SDL_Quit()
        gui.destroy()

    gui.protocol("WM_DELETE_WINDOW", on_close)
    gui_log("✅ GTALFE GUI started")
    gui.mainloop()


if __name__ == "__main__":
    main()
