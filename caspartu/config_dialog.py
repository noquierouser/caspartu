"""Settings dialog: all of the app's preferences in one place."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from . import settings
from .i18n import tr

RESTART_HINT = tr(" (applies after restart)")


def _note(text: str, indent: int = 24) -> QLabel:
    """Help text under an option: smaller, but in the normal colour so that it stays readable."""
    label = QLabel(text)
    label.setWordWrap(True)
    font = label.font()
    font.setPointSizeF(font.pointSizeF() * 0.9)
    label.setFont(font)
    label.setContentsMargins(indent, 0, 0, 4)
    # Without this the layout gives it a single line of height and clips the text.
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return label


def _locale(name: str) -> QLocale:
    return QLocale(name.replace("-", "_"))


def language_labels(names: list[str]) -> dict[str, str]:
    """Readable, distinct labels for dictionary names: 'es_CL' → 'Español (Chile)'.

    Qt only has regional names for a few variants ('español de México') and plain
    'español' for the rest, which would make most entries look the same. So each label is
    the plain language name plus the territory, both in the dictionary's own language.
    """
    plain: dict[str, str] = {}
    for name in names:
        locale = _locale(name)
        native = locale.nativeLanguageName()
        code = locale.name().split("_")[0]
        # The shortest name among a language's variants is the one without a region in it.
        if native and (code not in plain or len(native) < len(plain[code])):
            plain[code] = native
    labels = {}
    for name in names:
        locale = _locale(name)
        language = plain.get(locale.name().split("_")[0], "")
        if not language:
            labels[name] = name
            continue
        language = language[:1].upper() + language[1:]
        territory = locale.nativeTerritoryName()
        labels[name] = f"{language} ({territory})" if territory and territory not in language else language
    return labels


class SettingsDialog(QDialog):
    """Shows the current state and returns what the user chose in `values()`."""

    def __init__(self, state: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Settings"))
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # --- Downloads: what changes most often, first ---
        downloads = QGroupBox(tr("Downloads"), self)
        form = QVBoxLayout(downloads)
        self._default_dir = str(state.get("default_download_dir", ""))
        self._download_dir = str(state.get("download_dir", ""))
        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel(tr("Save to:"), downloads))
        self.folder = QLabel(downloads)
        self.folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.folder.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        folder_row.addWidget(self.folder, 1)
        choose = QPushButton(tr("Change…"), downloads)
        choose.clicked.connect(self._choose_folder)
        self.reset_folder = QPushButton(tr("Reset"), downloads)
        self.reset_folder.setToolTip(tr("Go back to the system downloads folder"))
        self.reset_folder.clicked.connect(lambda: self._set_folder(""))
        folder_row.addWidget(choose)
        folder_row.addWidget(self.reset_folder)
        form.addLayout(folder_row)
        self.ask_location = QCheckBox(tr("Ask where to save each file"), downloads)
        self.ask_location.setChecked(bool(state.get("ask_download_location")))
        form.addWidget(self.ask_location)
        self._set_folder(self._download_dir)
        layout.addWidget(downloads)

        # --- Appearance ---
        look = QGroupBox(tr("Appearance"), self)
        form = QVBoxLayout(look)
        zoom_row = QHBoxLayout()
        zoom_row.addWidget(QLabel(tr("Interface scale:"), look))
        self.zoom = QComboBox(look)
        for step in settings.ZOOM_STEPS:
            self.zoom.addItem(tr("{percent}%").format(percent=round(step * 100)), step)
        self.zoom.setCurrentIndex(max(0, self.zoom.findData(settings.nearest_zoom(state.get("zoom_factor", 1.0)))))
        zoom_row.addWidget(self.zoom)
        zoom_row.addStretch(1)
        form.addLayout(zoom_row)
        self.official_icon = QCheckBox(tr("Use the official Canva icon"), look)
        self.official_icon.setChecked(bool(state.get("official_icon")))
        self.official_icon.setEnabled(state.get("icon_available", True))
        form.addWidget(self.official_icon)
        form.addWidget(
            _note(tr("It is downloaded from canva.com and used only in your account on this computer. Caspartú ships its own icon."))
        )
        self.theme_border = QCheckBox(tr("Use the system theme's border and shadow") + RESTART_HINT, look)
        self.theme_border.setChecked(bool(state.get("theme_border")))
        self.theme_border.setVisible(bool(state.get("border_available")))
        form.addWidget(self.theme_border)
        layout.addWidget(look)

        # --- Spelling ---
        spelling = QGroupBox(tr("Spelling"), self)
        form = QVBoxLayout(spelling)
        dictionaries = list(state.get("dictionaries") or [])
        self.spellcheck = QCheckBox(tr("Check spelling as you type"), spelling)
        self.spellcheck.setChecked(bool(state.get("spellcheck")) and bool(dictionaries))
        self.spellcheck.setEnabled(bool(dictionaries))
        form.addWidget(self.spellcheck)
        chosen = set(state.get("spellcheck_languages") or [])
        labels = language_labels(dictionaries)
        system = QLocale.system().name().split("_")[0]

        def order(name: str):
            # Selected first, then the variants of the system language, then the rest by name.
            same_language = _locale(name).name().split("_")[0] == system
            return (name not in chosen, not same_language, labels[name].casefold())

        self.language_filter = QLineEdit(spelling)
        self.language_filter.setPlaceholderText(tr("Filter languages…"))
        self.language_filter.setClearButtonEnabled(True)
        self.language_filter.textChanged.connect(self._filter_languages)
        # With only a handful of dictionaries the filter is just clutter.
        self.language_filter.setVisible(len(dictionaries) > 8)
        form.addWidget(self.language_filter)
        self.languages = QListWidget(spelling)
        self.languages.setFixedHeight(132 if len(dictionaries) > 4 else 80)
        for name in sorted(dictionaries, key=order):
            item = QListWidgetItem(labels[name], self.languages)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if name in chosen else Qt.CheckState.Unchecked)
        self.languages.setVisible(bool(dictionaries))
        for widget in (self.languages, self.language_filter):
            widget.setEnabled(self.spellcheck.isChecked())
            self.spellcheck.toggled.connect(widget.setEnabled)
        form.addWidget(self.languages)
        if not dictionaries:
            form.addWidget(_note(tr("No dictionaries are installed. Add them with the system's hunspell packages."), 0))
        elif not any(name.replace("-", "_").split("_")[0] == system for name in dictionaries):
            form.addWidget(
                _note(
                    tr(
                        "No dictionary is installed for the system language ({language}); add it with its hunspell package."
                    ).format(language=system),
                    0,
                )
            )
        layout.addWidget(spelling)

        # --- Advanced ---
        advanced = QGroupBox(tr("Advanced"), self)
        form = QVBoxLayout(advanced)
        self.discard = QCheckBox(tr("Free the memory of tabs that have not been used for a while"), advanced)
        self.discard.setChecked(bool(state.get("discard_inactive_tabs", True)))
        form.addWidget(self.discard)
        self.hardware = QCheckBox(tr("Use hardware acceleration") + RESTART_HINT, advanced)
        self.hardware.setChecked(not state.get("disable_hardware_acceleration"))
        form.addWidget(self.hardware)
        form.addWidget(_note(tr("Turn it off if the window looks blank, flickers or shows graphical glitches.")))
        layout.addWidget(advanced)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("OK"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _filter_languages(self, text: str) -> None:
        wanted = text.strip().casefold()
        for row in range(self.languages.count()):
            item = self.languages.item(row)
            haystack = f"{item.text()} {item.data(Qt.ItemDataRole.UserRole)}".casefold()
            item.setHidden(bool(wanted) and wanted not in haystack)

    def _set_folder(self, folder: str) -> None:
        self._download_dir = folder
        shown = folder or self._default_dir
        self.folder.setText(shown)
        self.folder.setToolTip(shown)
        self.reset_folder.setEnabled(bool(folder))

    def _choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, tr("Downloads folder"), self._download_dir or self._default_dir)
        if chosen and Path(chosen).is_absolute():
            self._set_folder(chosen)

    def values(self) -> dict:
        languages = [
            self.languages.item(row).data(Qt.ItemDataRole.UserRole)
            for row in range(self.languages.count())
            if self.languages.item(row).checkState() == Qt.CheckState.Checked
        ]
        return {
            "official_icon": self.official_icon.isChecked(),
            "theme_border": self.theme_border.isChecked(),
            "zoom_factor": self.zoom.currentData(),
            "download_dir": self._download_dir,
            "ask_download_location": self.ask_location.isChecked(),
            "spellcheck": self.spellcheck.isChecked(),
            "spellcheck_languages": languages,
            "disable_hardware_acceleration": not self.hardware.isChecked(),
            "discard_inactive_tabs": self.discard.isChecked(),
        }
