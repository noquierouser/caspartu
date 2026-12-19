"""Diálogo de configuración: todas las preferencias de la app en un solo lugar."""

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
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from . import settings

RESTART_HINT = " (se aplica al reiniciar)"


def _note(text: str, indent: int = 24) -> QLabel:
    """Texto de ayuda bajo una opción: más pequeño, pero con el color normal para que se lea."""
    label = QLabel(text)
    label.setWordWrap(True)
    font = label.font()
    font.setPointSizeF(font.pointSizeF() * 0.9)
    label.setFont(font)
    label.setContentsMargins(indent, 0, 0, 4)
    # Sin esto el diseño le da una sola línea de alto y corta el texto.
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return label


def language_label(name: str) -> str:
    """«es-ES» → «Español de España», en el idioma propio de cada diccionario."""
    language = QLocale(name.replace("-", "_")).nativeLanguageName()
    return f"{language[:1].upper()}{language[1:]}" if language else name


class SettingsDialog(QDialog):
    """Muestra el estado actual y devuelve en `values()` lo que eligió el usuario."""

    def __init__(self, state: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configuración")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # --- Descargas: lo que más se cambia, primero ---
        downloads = QGroupBox("Descargas", self)
        form = QVBoxLayout(downloads)
        self._default_dir = str(state.get("default_download_dir", ""))
        self._download_dir = str(state.get("download_dir", ""))
        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel("Guardar en:", downloads))
        self.folder = QLabel(downloads)
        self.folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.folder.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        folder_row.addWidget(self.folder, 1)
        choose = QPushButton("Cambiar…", downloads)
        choose.clicked.connect(self._choose_folder)
        self.reset_folder = QPushButton("Restablecer", downloads)
        self.reset_folder.setToolTip("Volver a la carpeta de descargas del sistema")
        self.reset_folder.clicked.connect(lambda: self._set_folder(""))
        folder_row.addWidget(choose)
        folder_row.addWidget(self.reset_folder)
        form.addLayout(folder_row)
        self.ask_location = QCheckBox("Preguntar dónde guardar cada archivo", downloads)
        self.ask_location.setChecked(bool(state.get("ask_download_location")))
        form.addWidget(self.ask_location)
        self._set_folder(self._download_dir)
        layout.addWidget(downloads)

        # --- Apariencia ---
        look = QGroupBox("Apariencia", self)
        form = QVBoxLayout(look)
        zoom_row = QHBoxLayout()
        zoom_row.addWidget(QLabel("Escala de interfaz:", look))
        self.zoom = QComboBox(look)
        for step in settings.ZOOM_STEPS:
            self.zoom.addItem(f"{round(step * 100)} %", step)
        self.zoom.setCurrentIndex(max(0, self.zoom.findData(settings.nearest_zoom(state.get("zoom_factor", 1.0)))))
        zoom_row.addWidget(self.zoom)
        zoom_row.addStretch(1)
        form.addLayout(zoom_row)
        self.official_icon = QCheckBox("Usar el icono oficial de Canva", look)
        self.official_icon.setChecked(bool(state.get("official_icon")))
        self.official_icon.setEnabled(state.get("icon_available", True))
        form.addWidget(self.official_icon)
        form.addWidget(
            _note("Se descarga desde canva.com y se usa solo en tu cuenta de este equipo. Caspartú trae un icono propio.")
        )
        self.theme_border = QCheckBox("Usar el borde y la sombra del tema del sistema" + RESTART_HINT, look)
        self.theme_border.setChecked(bool(state.get("theme_border")))
        self.theme_border.setVisible(bool(state.get("border_available")))
        form.addWidget(self.theme_border)
        layout.addWidget(look)

        # --- Ortografía ---
        spelling = QGroupBox("Ortografía", self)
        form = QVBoxLayout(spelling)
        dictionaries = list(state.get("dictionaries") or [])
        self.spellcheck = QCheckBox("Revisar la ortografía al escribir", spelling)
        self.spellcheck.setChecked(bool(state.get("spellcheck")) and bool(dictionaries))
        self.spellcheck.setEnabled(bool(dictionaries))
        form.addWidget(self.spellcheck)
        self.languages = QListWidget(spelling)
        self.languages.setMaximumHeight(96)
        chosen = set(state.get("spellcheck_languages") or [])
        for name in dictionaries:
            item = QListWidgetItem(language_label(name), self.languages)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if name in chosen else Qt.CheckState.Unchecked)
        self.languages.setVisible(bool(dictionaries))
        self.languages.setEnabled(self.spellcheck.isChecked())
        self.spellcheck.toggled.connect(self.languages.setEnabled)
        form.addWidget(self.languages)
        system = QLocale.system().name().split("_")[0]
        if not dictionaries:
            form.addWidget(_note("No hay diccionarios instalados. Se añaden con los paquetes hunspell del sistema.", 0))
        elif not any(name.replace("-", "_").split("_")[0] == system for name in dictionaries):
            form.addWidget(
                _note(f"No hay diccionario instalado para el idioma del sistema ({system}); se añade con su paquete hunspell.", 0)
            )
        layout.addWidget(spelling)

        # --- Avanzado ---
        advanced = QGroupBox("Avanzado", self)
        form = QVBoxLayout(advanced)
        self.discard = QCheckBox("Liberar la memoria de las pestañas que llevan tiempo sin usarse", advanced)
        self.discard.setChecked(bool(state.get("discard_inactive_tabs", True)))
        form.addWidget(self.discard)
        self.hardware = QCheckBox("Usar aceleración por hardware" + RESTART_HINT, advanced)
        self.hardware.setChecked(not state.get("disable_hardware_acceleration"))
        form.addWidget(self.hardware)
        form.addWidget(_note("Desactívala si la ventana se ve en blanco, parpadea o muestra defectos gráficos."))
        layout.addWidget(advanced)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Aceptar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _set_folder(self, folder: str) -> None:
        self._download_dir = folder
        shown = folder or self._default_dir
        self.folder.setText(shown)
        self.folder.setToolTip(shown)
        self.reset_folder.setEnabled(bool(folder))

    def _choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Carpeta de descargas", self._download_dir or self._default_dir)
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
