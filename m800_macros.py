"""Editor de sequências de teclado para o Delux M800 3395 RGB."""

from gi.repository import Gtk

MACRO_SLOTS = {"RMB": 5, "Wheel": 9, "DPI": 13, "MOUSE4": 17, "MOUSE5": 21}
EVENT_LIMIT = 50
MAX_DELAY = 120
DELAY_STEP = 10


def validate_events(events):
    if not isinstance(events, (list, tuple)) or not 2 <= len(events) <= EVENT_LIMIT:
        raise ValueError("A macro precisa ter de 2 a 50 eventos.")
    held = set()
    validated = []
    for index, event in enumerate(events, 1):
        if not isinstance(event, (list, tuple)) or len(event) != 3:
            raise ValueError(f"Evento {index} inválido.")
        pressed, key, delay = event
        if type(pressed) is not bool or type(key) is not int or not (
            4 <= key <= 0x73 or 0xe0 <= key <= 0xe7
        ):
            raise ValueError(f"Tecla inválida no evento {index}.")
        if type(delay) is not int or not 0 <= delay <= MAX_DELAY or delay % DELAY_STEP:
            raise ValueError(f"Espera inválida no evento {index}.")
        if pressed == (key in held):
            raise ValueError(f"Pressione e solte a tecla em ordem no evento {index}.")
        if pressed:
            held.add(key)
        else:
            held.remove(key)
        validated.append((pressed, key, delay))
    if held:
        raise ValueError("Solte todas as teclas antes de terminar a macro.")
    return tuple(validated)


def macro_action(button):
    return f"Macro:{MACRO_SLOTS[button]}"


def macro_arguments(button, events):
    return ("macro", button, *(
        f"{'+' if pressed else '-'}{key}:{delay}" for pressed, key, delay in events
    ))


class MacroEditor(Gtk.Dialog):
    def __init__(self, parent, button, keys, events):
        super().__init__(title=f"Macro · {button}", transient_for=parent, modal=True)
        self.set_default_size(540, 410)
        self.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        self.add_button("Usar macro", Gtk.ResponseType.OK)
        self.keys = keys
        self.model = Gtk.ListStore(str, str, int, bool, int)

        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)

        self.table = Gtk.TreeView(model=self.model)
        for column, name in enumerate(("Evento", "Tecla", "Espera após o evento (ms)")):
            self.table.append_column(Gtk.TreeViewColumn(name, Gtk.CellRendererText(), text=column))
        self.selection = self.table.get_selection()

        scroll = Gtk.ScrolledWindow()
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(self.table)
        box.pack_start(scroll, True, True, 0)

        fields = Gtk.Box(spacing=8)
        self.kind = Gtk.ComboBoxText()
        self.kind.append("press", "Pressionar")
        self.kind.append("release", "Soltar")
        self.kind.set_active(0)
        fields.pack_start(self.kind, False, False, 0)

        self.key = Gtk.ComboBoxText()
        for usage, label in keys.items():
            self.key.append(str(usage), label)
        self.key.set_active(0)
        fields.pack_start(self.key, True, True, 0)

        self.delay = Gtk.SpinButton.new_with_range(0, MAX_DELAY, DELAY_STEP)
        self.delay.set_snap_to_ticks(True)
        self.delay.set_numeric(True)
        fields.pack_start(self.delay, False, False, 0)
        fields.pack_start(Gtk.Label(label="ms"), False, False, 0)
        box.pack_start(fields, False, False, 0)

        actions = Gtk.Box(spacing=8)
        for name, callback in (
            ("Adicionar", self.add_event), ("Atualizar", self.update_event),
            ("Remover", self.delete_event), ("Subir", self.move_event), ("Descer", self.move_event),
        ):
            action = Gtk.Button(label=name)
            if name in ("Subir", "Descer"):
                action.connect("clicked", callback, -1 if name == "Subir" else 1)
            else:
                action.connect("clicked", callback)
            actions.pack_start(action, False, False, 0)
        box.pack_start(actions, False, False, 0)

        self.message = Gtk.Label(label="Adicione eventos de pressionar e soltar.", xalign=0)
        self.message.set_line_wrap(True)
        box.pack_start(self.message, False, False, 0)
        for event in events:
            self.model.append(self.event_row(*event))
        self.selection.connect("changed", self.on_selection)

    def event_row(self, pressed, usage, delay):
        return ("Pressionar" if pressed else "Soltar", self.keys.get(usage, f"HID {usage:02X}"),
                delay, pressed, usage)

    def editor_row(self):
        self.delay.update()
        return self.event_row(self.kind.get_active_id() == "press", int(self.key.get_active_id()),
                              self.delay.get_value_as_int())

    def add_event(self, _button):
        if len(self.model) >= EVENT_LIMIT:
            self.message.set_text("A macro já tem 50 eventos.")
            return
        self.selection.select_iter(self.model.append(self.editor_row()))

    def update_event(self, _button):
        _, row = self.selection.get_selected()
        if row is not None:
            self.model[row] = self.editor_row()

    def delete_event(self, _button):
        _, row = self.selection.get_selected()
        if row is not None:
            self.model.remove(row)

    def move_event(self, _button, delta):
        _, row = self.selection.get_selected()
        if row is None:
            return
        index = self.model.get_path(row).get_indices()[0] + delta
        if 0 <= index < len(self.model):
            self.model.swap(row, self.model.get_iter(Gtk.TreePath.new_from_indices([index])))

    def on_selection(self, selection):
        _, row = selection.get_selected()
        if row is not None:
            _, _, delay, pressed, usage = self.model[row]
            self.kind.set_active_id("press" if pressed else "release")
            if not self.key.set_active_id(str(usage)):
                self.key.append(str(usage), f"HID {usage:02X}")
                self.key.set_active_id(str(usage))
            self.delay.set_value(delay)

    def edit(self):
        self.show_all()
        try:
            while self.run() == Gtk.ResponseType.OK:
                try:
                    return validate_events([(row[3], row[4], row[2]) for row in self.model])
                except ValueError as error:
                    self.message.set_text(str(error))
            return None
        finally:
            self.destroy()
