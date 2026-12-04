#!/usr/bin/env python3
"""
Painel Linux para o Delux M800 3395 RGB
"""

import os
import re
from pathlib import Path
import json
import subprocess
import threading
import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk, Gio, GLib
from m800_macros import MACRO_SLOTS, MacroEditor, macro_action, macro_arguments, validate_events

DRIVER_BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "m800pro-drv")

LIGHT_MODES = [
    (0, "Desligado (Off)"),
    (1, "Estático (Static)"),
    (2, "Respiração (Breathing)"),
    (3, "Neon (Ciclo RGB)"),
    (4, "Respiração Colorida"),
    (5, "Cor Fixa Alternativa"),
    (6, "Respiração Mista"),
    (7, "Onda Arco-íris (Rainbow Wave)"),
    (8, "Relâmpago (Lightning)"),
    (9, "Misto Estático"),
    (10, "Letreiro 1 (Marquee)"),
    (11, "Letreiro 2 (Marquee 2)")
]

BUTTON_ACTIONS = [
    ("Backward", "Voltar (Backward / Mouse 4)"),
    ("Forward", "Avançar (Forward / Mouse 5)"),
    ("LeftClick", "Clique Esquerdo"),
    ("RightClick", "Clique Direito"),
    ("MiddleClick", "Clique da Roda (Meio)"),
    ("DPILoop", "Ciclar DPI"),
    ("DPI+", "DPI Aumentar"),
    ("DPI-", "DPI Diminuir"),
    ("DoubleClick", "Clique duplo"),
    ("Media/PlayPause", "Multimídia: Play/Pause"),
    ("Media/Next-Track", "Multimídia: Próxima Faixa"),
    ("Media/Prev-Track", "Multimídia: Faixa Anterior"),
    ("Media/Mute", "Multimídia: Mudo"),
    ("Media/Volume+", "Volume +"),
    ("Media/Volume-", "Volume -"),
    ("Disable", "Desativar"),
]

SHORTCUT_KEYS = {
    **{4 + i: chr(65 + i) for i in range(26)},
    **{0x1e + i: key for i, key in enumerate("1234567890")},
    **{0x3a + i: f"F{i + 1}" for i in range(12)},
    0x28: "Enter", 0x29: "Esc", 0x2a: "Backspace", 0x2b: "Tab", 0x2c: "Espaço",
    0x4c: "Delete", 0x4f: "→", 0x50: "←", 0x51: "↓", 0x52: "↑",
}
MODIFIERS = [(1, "Ctrl"), (2, "Shift"), (4, "Alt"), (8, "Super")]
MACRO_KEYS = {
    **SHORTCUT_KEYS,
    **{0x68 + i: f"F{i + 13}" for i in range(12)},
    0xe0: "Ctrl", 0xe1: "Shift", 0xe2: "Alt", 0xe3: "Super",
}
PROFILE_FORMAT = "delux-m800-3395-rgb/1"

# Defaults loaded by the official MS_14 reset handler (DELUX.exe, 0x44e310).
FACTORY_CONFIG = {
    "poll": 1000, "lod": 1, "motion_wakeup": True, "ripple_control": True, "angle_snap": False,
    "dpis": [400, 800, 1200, 1600, 3200, 5000],
    "dpi_colors": ["ff0000", "00ff00", "0000ff", "ff00ff", "ffff00", "ffffff"],
    "light_mode": 7, "brightness": 8, "speed": 6, "light_color": "0000ff",
    "debounce": 3, "powerdown": 10, "light_timeout": 2,
}
FACTORY_BINDINGS = {
    "LMB": "LeftClick", "RMB": "RightClick", "Wheel": "MiddleClick",
    "DPI": "DPILoop", "MOUSE4": "Forward", "MOUSE5": "Backward",
}


def valid_shortcut(action):
    return bool(re.fullmatch(r"Shortcut:[0-9a-f]{4}", action)) and 4 <= int(action[-2:], 16) <= 0x73


def validate_profile(profile):
    if not isinstance(profile, dict) or profile.get("format") != PROFILE_FORMAT:
        raise ValueError("Formato de perfil desconhecido")
    config, bindings = profile["config"], profile["bindings"]
    for name, (low, high) in {
        "lod": (1, 2), "light_mode": (0, 11), "brightness": (1, 8),
        "speed": (4, 8), "debounce": (1, 25), "powerdown": (1, 60),
        "light_timeout": (1, 60),
    }.items():
        if type(config[name]) is not int or not low <= config[name] <= high:
            raise ValueError(f"Valor fora do intervalo em {name}")
    if config["poll"] is not None and (
        type(config["poll"]) is not int or config["poll"] not in (125, 250, 500, 1000)
    ):
        raise ValueError("Taxa de consulta inválida")
    for name in ("motion_wakeup", "ripple_control", "angle_snap"):
        if type(config[name]) is not bool:
            raise ValueError(f"Valor inválido em {name}")
    dpis, colors = config["dpis"], config["dpi_colors"]
    if len(dpis) != 6 or not any(dpis) or any(
        type(value) is not int or not 0 <= value <= 26000 or value % 50 for value in dpis
    ):
        raise ValueError("Níveis de DPI inválidos")
    if len(colors) != 6 or any(
        not re.fullmatch(r"[0-9a-fA-F]{6}", value) for value in [*colors, config["light_color"]]
    ):
        raise ValueError("Cores inválidas")
    if not isinstance(bindings, dict) or set(bindings) - {"LMB", "RMB", "Wheel", "DPI", "MOUSE4", "MOUSE5"}:
        raise ValueError("Mapa de botões inválido")
    actions = dict(BUTTON_ACTIONS)
    macros = profile.get("macros", {})
    if not isinstance(macros, dict) or set(macros) - MACRO_SLOTS.keys():
        raise ValueError("Botão de macro inválido")
    macros = {button: validate_events(events) for button, events in macros.items()}
    for button, action in bindings.items():
        if button in macros and action == macro_action(button):
            continue
        if action is not None and action not in actions and not valid_shortcut(action):
            raise ValueError("Ação de botão inválida")
    if any(bindings.get(button) != macro_action(button) for button in macros):
        raise ValueError("Macro sem ação correspondente no perfil")
    return config, bindings, macros


class MouseControlApp(Gtk.Window):
    def __init__(self):
        super().__init__(title="Delux M800 3395 RGB")
        self.saved = None
        self.bindings_available = False
        self.wired = False
        self.macro_drafts = {}
        self.pending_macros = set()
        self.set_default_size(620, 680)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_border_width(12)

        self.apply_dark_theme()

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(main_box)

        # Header box with battery and status
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        lbl_title = Gtk.Label()
        lbl_title.set_markup("<b><big>Delux M800 3395 RGB</big></b>")
        lbl_title.set_xalign(0)
        self.lbl_status = Gtk.Label(label="Carregando status...")
        self.lbl_status.set_xalign(0)
        title_box.pack_start(lbl_title, False, False, 0)
        title_box.pack_start(self.lbl_status, False, False, 0)
        header.pack_start(title_box, True, True, 0)

        self.lbl_battery = Gtk.Label(label="Bateria: --%")
        self.btn_refresh = Gtk.Button(label="Atualizar")
        self.btn_refresh.connect("clicked", self.on_refresh_clicked)
        header.pack_end(self.btn_refresh, False, False, 0)
        header.pack_end(self.lbl_battery, False, False, 10)
        self.profile_button = Gtk.MenuButton(label="Perfis")
        profile_menu = Gtk.Menu()
        for title, callback in [("Importar perfil…", self.on_profile_import),
                                ("Exportar perfil…", self.on_profile_export),
                                ("Carregar padrões de fábrica", self.on_factory_defaults)]:
            item = Gtk.MenuItem(label=title)
            item.connect("activate", callback)
            profile_menu.append(item)
        profile_menu.show_all()
        self.profile_button.set_popup(profile_menu)
        header.pack_end(self.profile_button, False, False, 0)
        main_box.pack_start(header, False, False, 0)

        main_box.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 2)

        # Notebook (tabs)
        self.notebook = Gtk.Notebook()
        main_box.pack_start(self.notebook, True, True, 0)

        self.build_dpi_tab()
        self.build_light_tab()
        self.build_buttons_tab()
        self.build_performance_tab()

        # Bottom Action Bar
        bottom_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.lbl_info = Gtk.Label(label="", xalign=0)
        self.lbl_info.set_line_wrap(True)
        self.lbl_info.set_max_width_chars(55)
        bottom_box.pack_start(self.lbl_info, True, True, 0)

        self.btn_apply = Gtk.Button(label="Aplicar Alterações")
        self.btn_apply.get_style_context().add_class("suggested-action")
        self.btn_apply.connect("clicked", self.on_apply_clicked)
        bottom_box.pack_end(self.btn_apply, False, False, 0)

        main_box.pack_start(bottom_box, False, False, 5)

        self.load_data_async()

    def apply_dark_theme(self):
        css = """
        window { background-color: #1e1e24; color: #f0f0f0; }
        notebook { background-color: #24242d; border-radius: 8px; }
        tab { padding: 6px 12px; font-weight: bold; }
        button { border-radius: 6px; padding: 6px 14px; }
        .suggested-action { background-color: #3f68e0; color: white; font-weight: bold; }
        scale { margin: 4px 0; }
        """
        provider = Gtk.CssProvider()
        provider.load_from_data(css.encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def build_dpi_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)

        lbl = Gtk.Label()
        lbl.set_markup("<b>Níveis de DPI</b>")
        lbl.set_xalign(0)
        box.pack_start(lbl, False, False, 0)

        self.dpi_spins = []
        self.dpi_colors = []

        for i in range(6):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            st_lbl = Gtk.Label(label=f"Nível {i+1}:")
            st_lbl.set_width_chars(8)
            st_lbl.set_xalign(0)

            spin = Gtk.SpinButton.new_with_range(0, 26000, 50)
            spin.set_snap_to_ticks(True)
            spin.set_digits(0)
            spin.set_width_chars(8)
            self.dpi_spins.append(spin)

            cbtn = Gtk.ColorButton()
            self.dpi_colors.append(cbtn)

            row.pack_start(st_lbl, False, False, 0)
            row.pack_start(spin, False, False, 0)
            row.pack_start(Gtk.Label(label="DPI"), False, False, 0)
            row.pack_start(cbtn, False, False, 10)
            box.pack_start(row, False, False, 0)

        box.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 5)

        self.active_dpi = Gtk.Label(xalign=0)
        box.pack_start(self.active_dpi, False, False, 0)

        # Polling Rate
        row_poll = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row_poll.pack_start(Gtk.Label(label="Taxa de consulta"), False, False, 0)
        self.combo_poll = Gtk.ComboBoxText()
        for hz in [125, 250, 500, 1000]:
            self.combo_poll.append(str(hz), f"{hz} Hz")
        self.combo_poll.set_active_id("1000")
        row_poll.pack_start(self.combo_poll, False, False, 0)
        box.pack_start(row_poll, False, False, 0)

        # LOD
        row_lod = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row_lod.pack_start(Gtk.Label(label="Distância de Elevação (LOD):"), False, False, 0)
        self.combo_lod = Gtk.ComboBoxText()
        self.combo_lod.append("1", "1 mm (Baixo)")
        self.combo_lod.append("2", "2 mm (Alto)")
        self.combo_lod.set_active_id("1")
        row_lod.pack_start(self.combo_lod, False, False, 0)
        box.pack_start(row_lod, False, False, 0)

        # Motion Wakeup
        row_motion = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row_motion.pack_start(Gtk.Label(label="Motion Sync"), False, False, 0)
        self.switch_motion = Gtk.Switch()
        row_motion.pack_start(self.switch_motion, False, False, 0)
        box.pack_start(row_motion, False, False, 0)

        self.notebook.append_page(box, Gtk.Label(label="DPI & Sensor"))

    def build_light_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)

        lbl = Gtk.Label()
        lbl.set_markup("<b>Efeitos de Iluminação RGB:</b>")
        lbl.set_xalign(0)
        box.pack_start(lbl, False, False, 0)

        # Light Mode
        row_mode = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row_mode.pack_start(Gtk.Label(label="Modo de Luz:"), False, False, 0)
        self.combo_light = Gtk.ComboBoxText()
        for mid, name in LIGHT_MODES:
            self.combo_light.append(str(mid), name)
        self.combo_light.set_active_id("1")
        row_mode.pack_start(self.combo_light, False, False, 0)
        box.pack_start(row_mode, False, False, 0)

        # Color
        row_col = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row_col.pack_start(Gtk.Label(label="Cor Principal:"), False, False, 0)
        self.color_light = Gtk.ColorButton()
        row_col.pack_start(self.color_light, False, False, 0)
        box.pack_start(row_col, False, False, 0)

        # Brightness
        box.pack_start(Gtk.Label(label="Brilho (1 - 8):", xalign=0), False, False, 0)
        self.scale_bright = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 8, 1)
        self.scale_bright.set_value(8)
        self.scale_bright.set_digits(0)
        box.pack_start(self.scale_bright, False, False, 0)

        # Speed
        box.pack_start(Gtk.Label(label="Velocidade do Efeito (4 - 8):", xalign=0), False, False, 0)
        self.scale_speed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 4, 8, 1)
        self.scale_speed.set_value(6)
        self.scale_speed.set_digits(0)
        box.pack_start(self.scale_speed, False, False, 0)

        self.notebook.append_page(box, Gtk.Label(label="Iluminação (LEDs)"))

    def build_buttons_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)

        lbl = Gtk.Label()
        lbl.set_markup("<b>Mapeamento dos Botões Físicos:</b>")
        lbl.set_xalign(0)
        box.pack_start(lbl, False, False, 0)

        self.btn_combos = {}
        self.shortcut_buttons = {}
        self.macro_buttons = {}
        for btn_id, btn_label in [
            ("LMB", "Botão Esquerdo:"),
            ("RMB", "Botão Direito:"),
            ("Wheel", "Clique do Meio:"),
            ("DPI", "Botão DPI"),
            ("MOUSE4", "Botão lateral 4"),
            ("MOUSE5", "Botão lateral 5")
        ]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            lbl_btn = Gtk.Label(label=btn_label)
            lbl_btn.set_width_chars(25)
            lbl_btn.set_xalign(0)
            row.pack_start(lbl_btn, False, False, 0)

            combo = Gtk.ComboBoxText()
            combo.append("keep", "Manter ação atual")
            for action_code, action_name in BUTTON_ACTIONS:
                if btn_id != "LMB" or action_code == "LeftClick":
                    combo.append(action_code, action_name)
            combo.set_active_id("keep")
            self.btn_combos[btn_id] = combo
            row.pack_start(combo, True, True, 0)
            if btn_id != "LMB":
                shortcut = Gtk.Button(label="Atalho…")
                shortcut.connect("clicked", self.on_shortcut, btn_id)
                row.pack_start(shortcut, False, False, 0)
                self.shortcut_buttons[btn_id] = shortcut
                macro = Gtk.Button(label="Macro…")
                macro.connect("clicked", self.on_macro, btn_id)
                row.pack_start(macro, False, False, 0)
                self.macro_buttons[btn_id] = macro
            box.pack_start(row, False, False, 0)

        self.notebook.append_page(box, Gtk.Label(label="Botões"))

    def build_performance_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)

        lbl = Gtk.Label()
        lbl.set_markup("<b>Ajustes de Tempo e Energia:</b>")
        lbl.set_xalign(0)
        box.pack_start(lbl, False, False, 0)

        # Debounce
        box.pack_start(Gtk.Label(label="Debounce dos switches (1–25 ms)", xalign=0), False, False, 0)
        self.scale_debounce = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 25, 1)
        self.scale_debounce.set_value(3)
        self.scale_debounce.set_digits(0)
        box.pack_start(self.scale_debounce, False, False, 0)

        # Powerdown
        box.pack_start(Gtk.Label(label="Tempo até o modo de sono (1–60 min)", xalign=0), False, False, 0)
        self.scale_sleep = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 60, 1)
        self.scale_sleep.set_value(5)
        self.scale_sleep.set_digits(0)
        box.pack_start(self.scale_sleep, False, False, 0)

        box.pack_start(Gtk.Label(label="Apagar RGB após inatividade (1–60 min)", xalign=0), False, False, 0)
        self.scale_light_timeout = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 60, 1)
        self.scale_light_timeout.set_digits(0)
        box.pack_start(self.scale_light_timeout, False, False, 0)

        self.check_angle = Gtk.CheckButton(label="Angle Snap")
        self.check_ripple = Gtk.CheckButton(label="Ripple Control")
        box.pack_start(self.check_angle, False, False, 0)
        box.pack_start(self.check_ripple, False, False, 0)

        self.notebook.append_page(box, Gtk.Label(label="Avançado"))

    @staticmethod
    def run_driver(*args, timeout=15):
        result = subprocess.run(
            [DRIVER_BIN, "--m800-rgb", *args],
            capture_output=True, text=True, timeout=timeout,
        )
        if result.returncode:
            detail = result.stderr.strip().splitlines()
            raise RuntimeError(detail[0] if detail else "Falha ao executar o driver")
        return result.stdout.strip()

    def set_busy(self, busy):
        enabled = not busy and self.saved is not None
        self.btn_refresh.set_sensitive(not busy)
        self.btn_apply.set_sensitive(enabled)
        self.notebook.set_sensitive(enabled)
        self.profile_button.set_sensitive(enabled)
        for button, combo in self.btn_combos.items():
            combo.set_sensitive(self.bindings_available and button != "LMB")
        for shortcut in self.shortcut_buttons.values():
            shortcut.set_sensitive(self.bindings_available)
        for macro in self.macro_buttons.values():
            macro.set_sensitive(self.bindings_available and self.wired)
            macro.set_tooltip_text(None if self.wired else "Conecte o mouse por cabo para editar a macro.")

    def load_data_async(self):
        self.saved = None
        self.set_busy(True)
        self.lbl_status.set_text("Lendo configurações do mouse…")
        threading.Thread(target=self._worker_load, daemon=True).start()

    def _worker_load(self):
        try:
            cfg = json.loads(self.run_driver("get-config"))
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            GLib.idle_add(self._load_failed, str(error))
            return

        try:
            bindings = json.loads(self.run_driver("get-bindings"))
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
            bindings = None

        try:
            battery = self.run_driver("charge", timeout=8)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            battery = "indisponível"

        GLib.idle_add(self._update_ui_from_config, cfg, bindings, battery)

    def _load_failed(self, error):
        self.lbl_status.set_text(error)
        self.lbl_battery.set_text("Bateria: —")
        self.set_busy(False)

    def _update_ui_from_config(self, cfg, bindings, battery):
        self.wired = cfg["usb_id"] == "1d57:fa7d"
        connection = "Cabo USB" if self.wired else "2,4 GHz"
        self.lbl_status.set_text(f"{connection} · {cfg['usb_id']}")
        self.lbl_battery.set_text(f"Bateria: {battery}")
        self.set_config_controls(cfg)
        active = cfg["active_dpi_stage"]
        self.active_dpi.set_text(f"Nível ativo: {active}   ·   0 DPI desativa o nível")

        self.bindings_available = bindings is not None
        for button in self.btn_combos:
            self.select_action(button, (bindings or {}).get(button))
        buttons_page = self.notebook.get_nth_page(2)
        self.notebook.set_tab_label_text(
            buttons_page, "Botões" if self.bindings_available else "Botões (indisponível)"
        )

        self.saved = self.snapshot()
        self.set_busy(False)

    def set_config_controls(self, cfg):
        if cfg["poll"] is not None:
            if not self.combo_poll.set_active_id(str(cfg["poll"])):
                self.combo_poll.set_active(-1)
        self.combo_lod.set_active_id(str(cfg["lod"]))
        self.switch_motion.set_active(cfg["motion_wakeup"])

        for spin, color, dpi, color_hex in zip(
            self.dpi_spins, self.dpi_colors, cfg["dpis"], cfg["dpi_colors"]
        ):
            spin.set_value(dpi)
            color.set_rgba(self.hex_to_rgba(color_hex))

        if not self.combo_light.set_active_id(str(cfg["light_mode"])):
            self.combo_light.set_active(-1)
        self.scale_bright.set_value(cfg["brightness"])
        self.scale_speed.set_value(cfg["speed"])
        self.color_light.set_rgba(self.hex_to_rgba(cfg["light_color"]))
        self.scale_debounce.set_value(cfg["debounce"])
        self.scale_sleep.set_value(cfg["powerdown"])
        self.scale_light_timeout.set_value(cfg["light_timeout"])
        self.check_angle.set_active(cfg["angle_snap"])
        self.check_ripple.set_active(cfg["ripple_control"])


    def select_action(self, button, action):
        combo = self.btn_combos[button]
        if button in MACRO_SLOTS and action and re.fullmatch(r"Macro:[0-9]{1,3}", action):
            if combo.set_active_id(action):
                return
            combo.append(action, "Macro de teclado")
        if button != "LMB" and action and valid_shortcut(action):
            if combo.set_active_id(action):
                return
            mask, key = int(action[9:11], 16), int(action[11:13], 16)
            modifiers = [name for flag, name in MODIFIERS if mask & flag]
            label = "+".join([*modifiers, SHORTCUT_KEYS.get(key, f"Tecla HID {key:02X}")])
            combo.append(action, label if not mask & 0xf0 else f"Atalho {mask:02X}:{key:02X}")
        if not action or not combo.set_active_id(action):
            combo.set_active_id("keep")

    def on_macro(self, _widget, button):
        editor = MacroEditor(self, button, MACRO_KEYS, self.macro_drafts.get(button, ()))
        events = editor.edit()
        if events is not None:
            self.macro_drafts[button] = events
            self.pending_macros.add(button)
            self.select_action(button, macro_action(button))
            self.lbl_info.set_text("Macro preparada. Use Aplicar Alterações para gravar.")

    def on_shortcut(self, widget, button):
        dialog = Gtk.Dialog(title="Atalho de teclado", transient_for=self, modal=True)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Selecionar", Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        previous = self.btn_combos[button].get_active_id()
        mask = int(previous[9:11], 16) if previous and valid_shortcut(previous) else 0
        checks = []
        for flag, name in MODIFIERS:
            check = Gtk.CheckButton(label=name)
            check.set_active(bool(mask & flag))
            box.pack_start(check, False, False, 0)
            checks.append((flag, check))
        keys = Gtk.ComboBoxText()
        for usage, label in SHORTCUT_KEYS.items():
            keys.append(str(usage), label)
        keys.set_active(0)
        if previous and valid_shortcut(previous):
            keys.set_active_id(str(int(previous[-2:], 16)))
        box.pack_start(keys, False, False, 0)
        dialog.show_all()
        if dialog.run() == Gtk.ResponseType.OK:
            mask = sum(flag for flag, check in checks if check.get_active())
            key = int(keys.get_active_id())
            self.select_action(button, f"Shortcut:{mask:02x}{key:02x}")
        dialog.destroy()

    def choose_profile(self, save):
        action = Gtk.FileChooserAction.SAVE if save else Gtk.FileChooserAction.OPEN
        title = "Exportar perfil" if save else "Importar perfil"
        dialog = Gtk.FileChooserDialog(title=title, transient_for=self, action=action)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Salvar" if save else "Abrir", Gtk.ResponseType.OK)
        if save:
            dialog.set_do_overwrite_confirmation(True)
            dialog.set_current_name("m800-perfil.json")
        selected = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
        dialog.destroy()
        return Path(selected) if selected else None

    def on_profile_import(self, _item):
        path = self.choose_profile(False)
        if path is None:
            return
        try:
            if path.stat().st_size > 64 * 1024:
                raise ValueError("O arquivo excede 64 KiB")
            cfg, bindings, macros = validate_profile(json.loads(path.read_text(encoding="utf-8")))
            if macros and (not self.wired or not self.bindings_available):
                raise ValueError("Conecte o mouse por cabo e atualize o mapa para importar as macros.")
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.lbl_info.set_text(f"Perfil inválido: {error}")
            return
        self.set_config_controls(cfg)
        self.macro_drafts.update(macros)
        self.pending_macros.update(macros)
        if self.bindings_available:
            for button, action in bindings.items():
                if button != "LMB" and action is not None:
                    self.select_action(button, action)
        self.lbl_info.set_text("Perfil carregado. Use Aplicar Alterações para gravar.")

    def on_factory_defaults(self, _item):
        self.set_config_controls(FACTORY_CONFIG)
        if self.bindings_available:
            for button, action in FACTORY_BINDINGS.items():
                self.select_action(button, action)
        self.lbl_info.set_text("Padrões carregados no painel. Use Aplicar Alterações para gravar.")

    def on_profile_export(self, _item):
        path = self.choose_profile(True)
        if path is None:
            return
        values = self.snapshot()
        mode, brightness, speed, color = values["light"]
        try:
            profile = {
                "format": PROFILE_FORMAT,
                "config": {
                    "poll": int(values["poll"][0]) if values["poll"][0] else None,
                    "lod": int(values["LOD"][0]),
                    "motion_wakeup": values["motion-sync"][0] == "on",
                    "ripple_control": values["ripple-control"][0] == "on",
                    "angle_snap": values["angle-snap"][0] == "on",
                    "light_timeout": int(values["light-timeout"][0]),
                    "powerdown": int(values["powerdown-time"][0]),
                    "debounce": int(values["debounce-time"][0]),
                    "dpis": list(map(int, values["dpi"])), "dpi_colors": list(values["dpi-colors"]),
                    "light_mode": int(mode), "brightness": int(brightness),
                    "speed": int(speed), "light_color": color,
                },
                "bindings": {},
                "macros": {},
            }
            for button, action in values["bindings"].items():
                if action and action.startswith("Macro:"):
                    events = self.macro_drafts.get(button)
                    if events is not None and action == macro_action(button):
                        profile["macros"][button] = events
                    else:
                        action = None
                profile["bindings"][button] = action if action != "keep" else None
            validate_profile(profile)
            payload = json.dumps(profile, ensure_ascii=False, indent=2) + "\n"
            Gio.File.new_for_path(os.fspath(path)).replace_contents(
                payload.encode("utf-8"), None, False, Gio.FileCreateFlags.REPLACE_DESTINATION, None
            )
        except (OSError, ValueError, TypeError, GLib.Error) as error:
            self.lbl_info.set_text(f"Falha ao exportar o perfil: {error}")
            return
        self.lbl_info.set_text("Perfil exportado.")

    def on_refresh_clicked(self, btn):
        self.lbl_info.set_text("")
        self.load_data_async()

    def snapshot(self):
        return {
            "poll": (self.combo_poll.get_active_id(),),
            "dpi": tuple(str(int(spin.get_value())) for spin in self.dpi_spins),
            "dpi-colors": tuple(self.rgba_to_hex(button.get_rgba()) for button in self.dpi_colors),
            "LOD": (self.combo_lod.get_active_id(),),
            "motion-sync": ("on" if self.switch_motion.get_active() else "off",),
            "ripple-control": ("on" if self.check_ripple.get_active() else "off",),
            "angle-snap": ("on" if self.check_angle.get_active() else "off",),
            "light-timeout": (str(int(self.scale_light_timeout.get_value())),),
            "light": (
                self.combo_light.get_active_id(),
                str(int(self.scale_bright.get_value())),
                str(int(self.scale_speed.get_value())),
                self.rgba_to_hex(self.color_light.get_rgba()),
            ),
            "debounce-time": (str(int(self.scale_debounce.get_value())),),
            "powerdown-time": (str(int(self.scale_sleep.get_value())),),
            "bindings": {button: combo.get_active_id() for button, combo in self.btn_combos.items()},
        }

    def on_apply_clicked(self, btn):
        if self.saved is None:
            return
        current = self.snapshot()
        bindings = current.pop("bindings")
        self.pending_macros.intersection_update(
            button for button in MACRO_SLOTS if bindings[button] == macro_action(button)
        )
        if current["dpi"] != self.saved["dpi"] and not any(map(int, current["dpi"])):
            self.lbl_info.set_text("Mantenha pelo menos um nível de DPI ativo.")
            return

        commands = []
        for name, values in current.items():
            previous = self.saved[name]
            if values == previous:
                continue
            if values[0] is None:
                self.lbl_info.set_text("Selecione um valor reconhecido para aplicar.")
                return
            if name == "light":
                values = (values[0], *(
                    "-" if value == before else value
                    for value, before in zip(values[1:], previous[1:])
                ))
            commands.append(("set", name, *values))
        if self.bindings_available:
            for button, action in bindings.items():
                if button == "LMB" or action in (None, "keep"):
                    continue
                changed = action != self.saved["bindings"][button]
                if action.startswith("Macro:"):
                    if not changed and button not in self.pending_macros:
                        continue
                    events = self.macro_drafts.get(button)
                    if not self.wired or not events or action != macro_action(button):
                        self.lbl_info.set_text("Conecte por cabo e abra Macro… para preparar a sequência.")
                        return
                    commands.append(macro_arguments(button, events))
                elif changed:
                    commands.append(("bind", button, action))
        if not commands:
            self.lbl_info.set_text("Nenhuma alteração para aplicar.")
            return

        self.lbl_info.set_text("Gravando alterações…")
        self.set_busy(True)
        threading.Thread(target=self._worker_apply, args=(commands,), daemon=True).start()

    def _worker_apply(self, commands):
        applied_macros = []
        try:
            for args in commands:
                self.run_driver(*args)
                if args[0] == "macro":
                    applied_macros.append(args[1])
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            message = f"Falha em {' '.join(args[:2])}: {error}"
        else:
            message = "Alterações enviadas ao mouse."
        GLib.idle_add(self._on_apply_done, message, applied_macros)

    def _on_apply_done(self, message, applied_macros):
        self.pending_macros.difference_update(applied_macros)
        self.lbl_info.set_text(message)
        self.load_data_async()

    @staticmethod
    def hex_to_rgba(hex_str):
        rgba = Gdk.RGBA()
        if len(hex_str) == 6:
            r = int(hex_str[0:2], 16) / 255.0
            g = int(hex_str[2:4], 16) / 255.0
            b = int(hex_str[4:6], 16) / 255.0
            rgba.red = r
            rgba.green = g
            rgba.blue = b
            rgba.alpha = 1.0
        return rgba

    @staticmethod
    def rgba_to_hex(rgba):
        r = round(rgba.red * 255)
        g = round(rgba.green * 255)
        b = round(rgba.blue * 255)
        return f"{r:02x}{g:02x}{b:02x}"

def main():
    app = MouseControlApp()
    app.connect("destroy", Gtk.main_quit)
    app.show_all()
    Gtk.main()

if __name__ == "__main__":
    main()
