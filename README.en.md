# Delux M800 3395 RGB on Linux

[Documentação em português](README.md)

A Linux command-line driver and GTK 3 control panel for the **Delux M800 3395 RGB** running the original **Ver11.02** firmware. Configure DPI stages and their colors, polling rate, lift-off distance (LOD), Motion Sync, Angle Snap, Ripple Control, rear RGB lighting, debounce, sleep timers, and button assignments. Battery status is shown when the mouse reports it.

## Compatibility

- **USB cable (`1d57:fa7d`)** is the recommended connection for programming macros and applying full profiles.
- **2.4 GHz receiver (`1d57:fa60`)** supports reading the mouse settings. The driver verifies the mouse model because the receiver ID is shared. Writes over the receiver were intermittent in testing. The tested receiver (revision `01.14`) uses a 1 ms USB polling interval, so the panel offers 125, 250, 500, and 1000 Hz.
- Bluetooth configuration is pending. The CLI retains the original backend for `248a:5b2e` and `248a:5b2f`.

## Installation

Download and extract the [latest release](https://github.com/FabioThierry/delux-m800-3395-rgb/releases/latest) or clone the repository.

Install the dependencies for your distribution.

```sh
# Arch Linux / CachyOS
sudo pacman -S --needed base-devel libusb python-gobject gtk3

# Debian / Ubuntu
sudo apt install build-essential pkg-config libusb-1.0-0-dev python3-gi gir1.2-gtk-3.0
```

From the project directory, build the CLI and install the udev rule.

```sh
make
sudo install -m 0644 70-m800pro-drv.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Reconnect the mouse cable or USB receiver. From your graphical session, run the panel as your regular user.

```sh
python3 m800_gui.py
```

## Using the control panel

The panel currently uses Portuguese labels. Click **Aplicar Alterações** (Apply Changes) to write your edits or **Atualizar** (Refresh) to read the current settings. The **Botões** (Buttons) tab enables editing after the driver reads the current button map. The panel protects the primary left-click assignment and preserves unrecognized actions.

- **Perfis** (Profiles) imports and exports JSON profiles. An imported profile is shown for review before you apply it.
- **Carregar padrões de fábrica** (Load Factory Defaults) fills the supported controls with the Delux MS_14 profile defaults. Click **Aplicar Alterações** to write them.
- **Botões → Atalho…** (Buttons → Shortcut…) assigns a key with Ctrl, Shift, Alt, or Super. The active keyboard layout determines how the system interprets the HID key code.
- **Botões → Macro…** (Buttons → Macro…) edits keyboard sequences over USB. Add press and release events and set a delay after each event. Each button press runs the sequence once. The editor supports up to 50 events, with delays from 0 to 120 ms in 10 ms increments. Export the profile to save the sequence for later editing.

## Screenshots

The screenshots show the GTK panel with sample settings.

![DPI, polling rate, and sensor settings](docs/screenshots/dpi.png)

<details>
<summary>Lighting, buttons, and advanced settings</summary>

![RGB effects, color, brightness, and speed](docs/screenshots/rgb.png)

![Button mapping and shortcuts](docs/screenshots/botoes.png)

![Timers, debounce, Angle Snap, and Ripple Control](docs/screenshots/avancado.png)

</details>

![Macro editor with four keyboard events](docs/screenshots/macros.png)

## Command-line examples

```sh
./m800pro-drv --m800-rgb get-config
./m800pro-drv --m800-rgb get-bindings
./m800pro-drv --m800-rgb charge
./m800pro-drv --m800-rgb set dpi 400 800 1200 1600 3200 0
./m800pro-drv --m800-rgb set poll 1000
./m800pro-drv --m800-rgb set light 1 6 6 ff0000
./m800pro-drv --m800-rgb set light-timeout 2
./m800pro-drv --m800-rgb set angle-snap on
./m800pro-drv --m800-rgb set ripple-control on
./m800pro-drv --m800-rgb bind MOUSE4 Backward
# Programs A and B on a side button, with delays in milliseconds.
./m800pro-drv --m800-rgb macro MOUSE4 +4:40 -4:100 +5:60 -5:0
```

- `set dpi` and `set dpi-colors` accept five to eight values. The panel shows six stages. Set a stage to `0` to disable it. Positive DPI values range from 50 to 26000 in steps of 50.
- `set light` accepts modes 0–11, brightness 1–8, speed 4–8, and an `RRGGBB` color. Omit an optional argument or pass `-` to keep its current value. Mode `0` turns off the lighting.
- `set motion-sync on|off` controls Motion Sync. The Xenta backend also accepts `motion-wakeup` as an alias.
- `list-buttons` and `list-keys` show the names accepted by `bind`. `get-bindings` returns `null` for actions the CLI cannot decode.
- Wake the mouse before reading or applying settings. If the driver cannot access the mouse, check its USB ID with `lsusb` and verify the udev rule is installed.

## Reference firmware and license

The reference package is `M800 3395 流光版本Ver11.02 Upgrade 20240702.rar`. Its updater identifies itself as M800 3395 Ver11.02. Resource BIN 129 contains the USB descriptor for `1d57:fa7d` with version `11.02` and the HID configuration descriptor observed on Linux.

The project configures the mouse over HID. The source code is distributed under the [original project's license](LICENSE).
