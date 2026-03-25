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
from tkinter import ttk, messagebox, simpledialog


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
        "engine_roughness": 0.2,
        "road_grit": 0.2,
        "impact_gain": 0.8,
        "quiet_gate": 0.02,
    },
    {
        "name": "Daily",
        "engine_w": 1.20,
        "load_w": 1.00,
        "road_w": 0.65,
        "feel_gain": 0.60,
        "ffb_strength": 0.48,
        "engine_roughness": 0.3,
        "road_grit": 0.4,
        "impact_gain": 1.0,
        "quiet_gate": 0.02,
    },
    {
        "name": "Engine Focus",
        "engine_w": 1.45,
        "load_w": 1.20,
        "road_w": 0.45,
        "feel_gain": 0.70,
        "ffb_strength": 0.50,
        "engine_roughness": 0.5,
        "road_grit": 0.2,
        "impact_gain": 1.2,
        "quiet_gate": 0.02,
    },
    {
        "name": "Road Texture",
        "engine_w": 1.00,
        "load_w": 1.00,
        "road_w": 1.10,
        "feel_gain": 0.65,
        "ffb_strength": 0.55,
        "engine_roughness": 0.2,
        "road_grit": 0.8,
        "impact_gain": 1.4,
        "quiet_gate": 0.02,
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
rumble_mode = "none"  # "leftright" / "sine" / "constant" / "none"

# DSP envelopes
fast_env = 0.0
slow_env = 0.0
impact_env = 0.0

audio_bands = {"engine": 0.0, "load": 0.0, "road": 0.0, "mix": 0.0}
SR = 48000

# Haptics loop
RUNNING = True
EXIT = False
current_rumble_mag = 0

FFB_ENABLED = True  # global on/off

# GUI objects
root = None
console_text_widget = None
rumble_mag_var = None
profile_label_var = None
engine_var = load_var = road_var = feel_var = strength_var = None
engine_rough_var = road_grit_var = impact_gain_var = quiet_gate_var = None
audio_combo = haptic_combo = None
profile_frame = None
profile_buttons = []

RUNNING_STATE = {"running": True}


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


def rebuild_profile_buttons():
    global profile_buttons
    if profile_frame is None:
        return
    for btn in profile_buttons:
        btn.destroy()
    profile_buttons = []
    for i, p in enumerate(PROFILES):
        btn = ttk.Button(
            profile_frame,
            text=p["name"],
            command=lambda idx=i: change_profile(idx),
            width=18,
        )
        btn.pack(fill="x", padx=3, pady=2)
        profile_buttons.append(btn)


def load_profiles():
    global PROFILES, current_profile_index
    try:
        with open(PROFILES_FILE, "r") as f:
            data = json.load(f)
        if isinstance(data, list) and data:
            PROFILES[:] = data
            current_profile_index = min(current_profile_index, len(PROFILES) - 1)
            gui_log("📂 Loaded profiles.json")
            rebuild_profile_buttons()
    except FileNotFoundError:
        gui_log("ℹ️ No profiles.json, using built-in profiles")
    except Exception as e:
        gui_log(f"⚠️ Failed to load profiles.json: {e}")


def save_profiles():
    try:
        with open(PROFILES_FILE, "w") as f:
            json.dump(PROFILES, f, indent=2)
        gui_log("💾 Profiles saved")
    except Exception as e:
        gui_log(f"⚠️ Failed to save profiles: {e}")


def apply_sliders_to_profile():
    p = get_profile()
    p["engine_w"] = float(engine_var.get())
    p["load_w"] = float(load_var.get())
    p["road_w"] = float(road_var.get())
    p["feel_gain"] = float(feel_var.get())
    p["ffb_strength"] = float(strength_var.get())
    p["engine_roughness"] = float(engine_rough_var.get())
    p["road_grit"] = float(road_grit_var.get())
    p["impact_gain"] = float(impact_gain_var.get())
    p["quiet_gate"] = float(quiet_gate_var.get())


def set_sliders_from_profile():
    p = get_profile()
    engine_var.set(p.get("engine_w", 1.0))
    load_var.set(p.get("load_w", 1.0))
    road_var.set(p.get("road_w", 1.0))
    feel_var.set(p.get("feel_gain", 0.5))
    strength_var.set(p.get("ffb_strength", 0.5))
    engine_rough_var.set(p.get("engine_roughness", 0.0))
    road_grit_var.set(p.get("road_grit", 0.0))
    impact_gain_var.set(p.get("impact_gain", 1.0))
    quiet_gate_var.set(p.get("quiet_gate", QUIET_GATE))


def profile_from_sliders(name: str):
    return {
        "name": name,
        "engine_w": float(engine_var.get()),
        "load_w": float(load_var.get()),
        "road_w": float(road_var.get()),
        "feel_gain": float(feel_var.get()),
        "ffb_strength": float(strength_var.get()),
        "engine_roughness": float(engine_rough_var.get()),
        "road_grit": float(road_grit_var.get()),
        "impact_gain": float(impact_gain_var.get()),
        "quiet_gate": float(quiet_gate_var.get()),
    }


def add_profile():
    apply_sliders_to_profile()
    name = simpledialog.askstring(APP_TITLE, "New profile name:")
    if not name:
        return
    PROFILES.append(profile_from_sliders(name))
    global current_profile_index
    current_profile_index = len(PROFILES) - 1
    rebuild_profile_buttons()
    change_profile(current_profile_index)
    save_profiles()
    gui_log(f"➕ Added profile '{name}'")


def rename_profile():
    p = get_profile()
    name = simpledialog.askstring(APP_TITLE, "Rename profile:", initialvalue=p["name"])
    if not name:
        return
    p["name"] = name
    rebuild_profile_buttons()
    save_profiles()
    gui_log(f"✏️ Renamed profile to '{name}'")


def delete_profile():
    global current_profile_index
    if len(PROFILES) <= 1:
        messagebox.showinfo(APP_TITLE, "You must keep at least one profile.")
        return
    p = get_profile()
    if not messagebox.askyesno(APP_TITLE, f"Delete profile '{p['name']}'?"):
        return
    del PROFILES[current_profile_index]
    current_profile_index = max(0, current_profile_index - 1)
    rebuild_profile_buttons()
    change_profile(current_profile_index)
    save_profiles()
    gui_log(f"🗑 Deleted profile '{p['name']}'")


def reload_profiles_from_disk():
    load_profiles()
    global current_profile_index
    current_profile_index = min(current_profile_index, len(PROFILES) - 1)
    change_profile(current_profile_index)
    gui_log("🔄 Reloaded profiles from disk")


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
    damper_effect = None
    rumble_effect = None
    damper_effect_id = None
    rumble_effect_id = None


def init_haptics(index: int):
    global wheel, damper_effect, damper_effect_id, rumble_effect, rumble_effect_id, rumble_mode

    clear_haptics()

    try:
        wheel = haptic.SDL_HapticOpen(index)
        name = (haptic.SDL_HapticName(index) or b"").decode(errors="ignore")
        gui_log(f"🛞 Opened haptic device: {name} (index {index})")

        caps = haptic.SDL_HapticQuery(wheel)
        gui_log(f"   Caps bitmask: {caps}")
        haptic.SDL_HapticSetGain(wheel, 100)

        # ----- Heavy Damper -----
        damper_effect = haptic.SDL_HapticEffect()
        damper_effect.type = haptic.SDL_HAPTIC_DAMPER
        damper_effect.condition.direction = haptic.SDL_HapticDirection(
            haptic.SDL_HAPTIC_CARTESIAN, (c_long * 3)(0, 0, 0)
        )
        damper_effect.condition.length = 0xFFFFFFFF

        sat = int(32767 * HEAVY_DAMPER_STRENGTH)
        coef = int(20000 * HEAVY_DAMPER_STRENGTH)

        # axis 0
        damper_effect.condition.right_sat[0] = sat
        damper_effect.condition.left_sat[0] = sat
        damper_effect.condition.right_coeff[0] = coef
        damper_effect.condition.left_coeff[0] = coef
        damper_effect.condition.deadband[0] = 0
        damper_effect.condition.center[0] = 0

        damper_effect_id = haptic.SDL_HapticNewEffect(wheel, damper_effect)
        haptic.SDL_HapticRunEffect(wheel, damper_effect_id, 1)
        gui_log("🧱 Heavy damper active")

        # ----- Rumble Effect -----
        rumble_effect = haptic.SDL_HapticEffect()

        if caps & haptic.SDL_HAPTIC_LEFTRIGHT:
            rumble_mode = "leftright"
            rumble_effect.type = haptic.SDL_HAPTIC_LEFTRIGHT
            rumble_effect.leftright.length = 0xFFFFFFFF
            rumble_effect.leftright.large_magnitude = 0
            rumble_effect.leftright.small_magnitude = 0
            gui_log("🔊 Using LEFTRIGHT rumble")

        elif caps & haptic.SDL_HAPTIC_SINE:
            rumble_mode = "sine"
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
            rumble_effect.type = haptic.SDL_HAPTIC_CONSTANT
            rumble_effect.constant.direction = haptic.SDL_HapticDirection(
                haptic.SDL_HAPTIC_CARTESIAN, (c_long * 3)(0, 0, 0)
            )
            rumble_effect.constant.length = 0xFFFFFFFF
            rumble_effect.constant.level = 0
            rumble_effect.constant.attack_length = 0
            rumble_effect.constant.attack_level = 0
            rumble_effect.constant.fade_length = 0
            rumble_effect.constant.fade_level = 0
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


def send_rumble(level: float):
    global current_rumble_mag, rumble_effect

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
#  HAPTICS LOOP
# ==========================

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
        gate = p.get("quiet_gate", QUIET_GATE)

        if audio_bands["mix"] < gate:
            impact_env = max(impact_env - dt / IMPACT_DECAY, 0.0)
            send_rumble(0.0)
            time.sleep(1 / 240.0)
            continue

        engine_phase = step(engine_phase, ENGINE_LFO_HZ, dt)
        load_phase = step(load_phase, LOAD_LFO_HZ, dt)
        road_phase = step(road_phase, ROAD_LFO_HZ, dt)
        shimmer_phase = step(shimmer_phase, SHIMMER_HZ, dt)

        engine_layer = math.sin(engine_phase) * audio_bands["engine"] * 0.65
        rough = random.uniform(-1.0, 1.0) * audio_bands["engine"] * p.get("engine_roughness", 0.0) * 0.2
        engine_layer += rough

        load_layer = math.sin(load_phase) * audio_bands["load"] * 0.55

        road_layer = math.sin(road_phase) * audio_bands["road"] * 0.35
        grit = random.uniform(-1.0, 1.0) * audio_bands["road"] * p.get("road_grit", 0.0) * 0.3

        shimmer_layer = math.sin(shimmer_phase) * audio_bands["road"] * 0.15

        vib = engine_layer + load_layer + road_layer + shimmer_layer + grit

        impact_env = max(impact_env - dt / IMPACT_DECAY, 0.0)
        vib *= 1.0 + (impact_env * 0.45 * p.get("impact_gain", 1.0))

        vib *= p["feel_gain"]
        vib = soft_lim(vib)

        send_rumble(vib)
        time.sleep(1 / 240.0)


# ==========================
#  GUI + CONTROLS
# ==========================

def test_buzz():
    if wheel is None:
        messagebox.showwarning(APP_TITLE, "No haptic device initialized.")
        return
    gui_log("⚡ Test buzz")
    send_rumble(1.0)
    time.sleep(0.5)
    send_rumble(0.0)


def toggle_running():
    RUNNING_STATE["running"] = not RUNNING_STATE["running"]
    if RUNNING_STATE["running"]:
        gui_log("▶ Rumble running")
    else:
        gui_log("⏸ Rumble paused")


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

    gui_log("🔁 Device list refreshed")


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


def update_rumble_mag_label():
    if rumble_mag_var is not None:
        rumble_mag_var.set(str(current_rumble_mag))
    if root is not None:
        root.after(100, update_rumble_mag_label)


def build_gui():
    global root, console_text_widget, rumble_mag_var, profile_label_var
    global engine_var, load_var, road_var, feel_var, strength_var
    global engine_rough_var, road_grit_var, impact_gain_var, quiet_gate_var
    global audio_combo, haptic_combo, profile_frame

    root = tk.Tk()
    root.title(APP_TITLE)

    root.columnconfigure(0, weight=0)
    root.columnconfigure(1, weight=1)
    root.rowconfigure(4, weight=1)

    # Profiles
    profile_frame = ttk.LabelFrame(root, text="Profiles")
    profile_frame.grid(row=0, column=0, rowspan=2, padx=5, pady=5, sticky="ns")

    profile_label_var = tk.StringVar(value="Profile:")
    ttk.Label(root, textvariable=profile_label_var).grid(row=0, column=1, sticky="w", padx=5, pady=2)

    load_profiles()
    rebuild_profile_buttons()

    ttk.Separator(profile_frame).pack(fill="x", pady=4)
    ttk.Button(profile_frame, text="Add", command=add_profile).pack(fill="x", pady=1)
    ttk.Button(profile_frame, text="Rename", command=rename_profile).pack(fill="x", pady=1)
    ttk.Button(profile_frame, text="Delete", command=delete_profile).pack(fill="x", pady=1)
    ttk.Button(profile_frame, text="Reload", command=reload_profiles_from_disk).pack(fill="x", pady=4)

    # Sliders
    slider_frame = ttk.LabelFrame(root, text="Profile Tuning")
    slider_frame.grid(row=1, column=1, padx=5, pady=5, sticky="ew")
    slider_frame.columnconfigure(1, weight=1)

    engine_var = tk.DoubleVar()
    load_var = tk.DoubleVar()
    road_var = tk.DoubleVar()
    feel_var = tk.DoubleVar()
    strength_var = tk.DoubleVar()
    engine_rough_var = tk.DoubleVar()
    road_grit_var = tk.DoubleVar()
    impact_gain_var = tk.DoubleVar()
    quiet_gate_var = tk.DoubleVar()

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
    add_slider(5, "Engine roughness", engine_rough_var, 0.0, 1.0)
    add_slider(6, "Road grit", road_grit_var, 0.0, 1.0)
    add_slider(7, "Impact gain", impact_gain_var, 0.5, 2.0)
    add_slider(8, "Quiet gate", quiet_gate_var, 0.0, 0.1)

    ttk.Button(slider_frame, text="Save Profiles", command=save_profiles).grid(
        row=9, column=0, columnspan=2, pady=4
    )

    # Devices
    device_frame = ttk.LabelFrame(root, text="Devices")
    device_frame.grid(row=2, column=0, columnspan=2, padx=5, pady=5, sticky="ew")
    device_frame.columnconfigure(1, weight=1)

    ttk.Label(device_frame, text="Audio Input:").grid(row=0, column=0, sticky="w")
    audio_combo = ttk.Combobox(device_frame, state="readonly")
    audio_combo.grid(row=0, column=1, sticky="ew", padx=4)

    ttk.Label(device_frame, text="Haptic Device:").grid(row=1, column=0, sticky="w")
    haptic_combo = ttk.Combobox(device_frame, state="readonly")
    haptic_combo.grid(row=1, column=1, sticky="ew", padx=4)

    ttk.Button(device_frame, text="Refresh", command=refresh_devices_in_gui).grid(row=0, column=2, padx=3)
    ttk.Button(device_frame, text="Apply", command=apply_devices).grid(row=1, column=2, padx=3)

    # Controls
    ctrl_frame = ttk.LabelFrame(root, text="Controls")
    ctrl_frame.grid(row=3, column=0, padx=5, pady=5, sticky="nw")

    ttk.Button(ctrl_frame, text="Test Buzz", command=test_buzz).grid(row=0, column=0, sticky="ew", pady=2, padx=2)
    ttk.Button(ctrl_frame, text="Pause / Resume", command=toggle_running).grid(
        row=1, column=0, sticky="ew", pady=2, padx=2
    )

    # Rumble magnitude
    rumble_frame = ttk.LabelFrame(root, text="Rumble Magnitude")
    rumble_frame.grid(row=3, column=1, padx=5, pady=5, sticky="nw")
    rumble_mag_var = tk.StringVar(value="0")
    ttk.Label(rumble_frame, textvariable=rumble_mag_var, font=("Consolas", 12)).pack(padx=5, pady=5)

    # Console
    console_frame = ttk.LabelFrame(root, text="Console Output")
    console_frame.grid(row=4, column=0, columnspan=2, padx=5, pady=5, sticky="nsew")
    console_frame.rowconfigure(0, weight=1)
    console_frame.columnconfigure(0, weight=1)
    text = tk.Text(console_frame, height=10, wrap="word", state="disabled")
    text.grid(row=0, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(console_frame, command=text.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    text["yscrollcommand"] = scroll.set

    global console_text_widget
    console_text_widget = text

    refresh_devices_in_gui()
    set_sliders_from_profile()
    change_profile(current_profile_index)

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
