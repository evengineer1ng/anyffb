# GTALFE — Audio-Driven FFB Rumble for Sim Racing Wheels

Adds force feedback rumble to belt-drive and gear-drive racing wheels (G29, G923, T300, etc.) in games that don't natively support them, by extracting frequency bands from the game's audio output and driving SDL2 haptic effects in real time.

**Supported games:** GTA V · Watch Dogs 2 · Cyberpunk 2077 · anything with engine/road noise in the audio

---

## How It Works

The script listens to your game audio through a VoiceMeeter virtual input device and runs a real-time FFT on the stereo stream. Three frequency bands are extracted:

| Band | Range | Mapped to |
|------|-------|-----------|
| Engine | 20–45 Hz | Low rumble weight |
| Load | 45–90 Hz | Mid rumble weight |
| Road texture | 90–160 Hz | High-frequency grit |

These drive SDL2 haptic effects (LEFTRIGHT, SINE, or CONSTANT — whichever your wheel supports) plus a heavy DAMPER effect for weight simulation.

No LFE channel or special game settings are needed — standard stereo game audio is enough.

---

## Requirements

- Python 3.10+
- A Logitech, Thrustmaster, or Fanatec belt/gear drive wheel (see compatibility)
- **Logitech G HUB** (required for G29/G923 SDL2 haptic exposure — install and leave running)
- **VoiceMeeter Banana** — used to route game audio so the script can read it as an input device

---

## Installation

### 1. Install VoiceMeeter Banana

Download from [vb-audio.com/Voicemeeter/banana.htm](https://vb-audio.com/Voicemeeter/banana.htm) and install it. Reboot if prompted.

### 2. Route your game audio through VoiceMeeter

In Windows Sound settings, set your **default playback device** to `VoiceMeeter Input (VB-Audio VoiceMeeter VAIO)`. Game audio will now flow through VoiceMeeter.

In VoiceMeeter Banana, route that input to your real speakers/headphones so you still hear the game:
- Hardware Output A1 → your actual speakers or headset

### 3. Install Python dependencies

```
pip install -r requirements.txt
```

This installs `numpy`, `sounddevice`, `pysdl2`, and `pysdl2-dll` (the SDL2 DLL bundled for Python).

### 4. Install Logitech G HUB (G29/G923 only)

Download from the Logitech website and leave it running in the background. Without G HUB, SDL2 cannot open haptics on Logitech wheels.

---

## Running

```
python anyffb.py
```

The GUI will open. On first launch:

1. **Audio Input** — select `VoiceMeeter Output (VB-Audio VoiceMeeter VAIO)` from the dropdown (this is the monitor/output side that the script reads as an input)
2. **Haptic Device** — select your wheel
3. Click **Apply**
4. Click **Test Buzz** to confirm the wheel responds
5. Select a **Profile** and click **Start** (or just let it run — it starts automatically after Apply)

Use **Pause / Resume** to temporarily disable rumble without closing the app.

---

## Profiles

Profiles are stored in `profiles.json` and loaded at startup. Four defaults are included:

| Profile | Feel |
|---------|------|
| **Comfort** | Smooth, muted — good for cruising |
| **Daily** | Balanced engine + road feel |
| **Engine Focus** | Emphasises engine RPM vibration |
| **Road Texture** | Emphasises surface roughness and grit |

### Tuning sliders

| Slider | What it does |
|--------|-------------|
| Engine weight | Amplifies 20–45 Hz band contribution |
| Load weight | Amplifies 45–90 Hz band contribution |
| Road weight | Amplifies 90–160 Hz band contribution |
| Feel gain | Master gain on the combined signal before clamping |
| FFB strength | Scales the final haptic effect intensity sent to the wheel |
| Engine roughness | Adds harmonic noise layered on the engine band |
| Road grit | Adds high-frequency noise layered on the road band |
| Impact gain | Multiplier for transient spike events (bumps, collisions) |
| Quiet gate | Minimum signal threshold — signals below this are silenced |

Click **Save Profiles** to write your changes to `profiles.json`. You can also edit the JSON file directly and click **Reload**.

---

## Wheel Compatibility

| Wheel | Rumble | Damper | Notes |
|-------|--------|--------|-------|
| Logitech G29 | ✅ | ✅ | Requires G HUB running |
| Logitech G923 | ✅ | ✅ | Requires G HUB running |
| Logitech G27 | ✅ | ✅ | Requires G HUB running |
| Thrustmaster T300RS | ✅ | ⚠️ | Damper may be silent; rumble works |
| Thrustmaster T150 | ✅ | ⚠️ | Same as T300 |
| Thrustmaster TX | ✅ | ⚠️ | Same as T300 |
| Fanatec CSL Elite | ✅ | ⚠️ | Tested via SDL2 haptic; damper varies by firmware |
| Fanatec ClubSport | ✅ | ⚠️ | Same as CSL Elite |
| Direct Drive (Moza, Simucube, Fanatec DD) | ❌ | ❌ | Not supported — SDL2 haptic oscillation is wrong for torque-based FFB |

---

## Troubleshooting

**Wheel not showing in Haptic Device dropdown**
- G29/G923: make sure Logitech G HUB is installed and running
- Try clicking Refresh
- Some wheels need to be connected before the script starts

**No audio devices showing / VoiceMeeter not in list**
- Make sure VoiceMeeter Banana is installed and running (check system tray)
- The script only lists input-capable devices — VoiceMeeter Output (VAIO) appears as an input when VoiceMeeter is active

**Wheel buzzes constantly or feels wrong**
- Lower FFB strength and Feel gain sliders
- Try the Comfort profile as a baseline
- Make sure game audio is actually playing and routed through VoiceMeeter

**No rumble at all**
- Click Test Buzz — if nothing happens, the haptic device isn't opening correctly
- Check the Console Output panel for error messages

---

## Files

```
anyffb.py        Main script (this is the one to run)
gtalfe.py        Older simplified version (fewer profile params)
profiles.json    User-tunable profiles, loaded at startup
requirements.txt Python dependencies
```
