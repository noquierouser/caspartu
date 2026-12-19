"""Diálogo de configuración: reúne las preferencias que antes solo estaban en el menú."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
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


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setEnabled(False)  # texto atenuado, como una nota
    # Sin esto el diseño le da una sola línea de alto y corta el texto.
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.MinimumExpanding)
    return label


class SettingsDialog(QDialog):
    """Muestra el estado actual y devuelve en `values()` lo que eligió el usuario."""

    def __init__(self, state: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configuración")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)

        # --- Apariencia ---
        look = QGroupBox("Apariencia", self)
        form = QVBoxLayout(look)
        self.official_icon = QCheckBox("Usar el icono oficial de Canva", look)
        self.official_icon.setChecked(bool(state.get("official_icon")))
        self.official_icon.setEnabled(state.get("icon_available", True))
        form.addWidget(self.official_icon)
        form.addWidget(
            _note(
                "Caspartú no es una app oficial y trae un icono propio. Si lo activas, el icono de Canva "
                "se descarga desde canva.com y se usa solo en tu cuenta de este equipo."
            )
        )
        self.theme_border = QCheckBox("Usar el borde y la sombra del tema del sistema", look)
        self.theme_border.setChecked(bool(state.get("theme_border")))
        self.theme_border.setVisible(bool(state.get("border_available")))
        form.addWidget(self.theme_border)
        row = QFormLayout()
        self.zoom = QComboBox(look)
        for step in settings.ZOOM_STEPS:
            self.zoom.addItem(f"{round(step * 100)} %", step)
        self.zoom.setCurrentIndex(max(0, self.zoom.findData(settings.nearest_zoom(state.get("zoom_factor", 1.0)))))
        row.addRow("Escala de interfaz:", self.zoom)
        form.addLayout(row)
        layout.addWidget(look)

        # --- Descargas ---
        downloads = QGroupBox("Descargas", self)
        form = QVBoxLayout(downloads)
        self._default_dir = str(state.get("default_download_dir", ""))
        self._download_dir = str(state.get("download_dir", ""))
        folder_row = QHBoxLayout()
        self.folder = QLineEdit(downloads)
        self.folder.setReadOnly(True)
        choose = QPushButton("Elegir…", downloads)
        choose.clicked.connect(self._choose_folder)
        default = QPushButton("Predeterminada", downloads)
        default.clicked.connect(lambda: self._set_folder(""))
        for widget in (self.folder, choose, default):
            folder_row.addWidget(widget)
        form.addLayout(folder_row)
        self.ask_location = QCheckBox("Preguntar dónde guardar cada archivo", downloads)
        self.ask_location.setChecked(bool(state.get("ask_download_location")))
        form.addWidget(self.ask_location)
        self._set_folder(self._download_dir)
        layout.addWidget(downloads)

        # --- Ortografía ---
        spelling = QGroupBox("Ortografía", self)
        form = QVBoxLayout(spelling)
        dictionaries = list(state.get("dictionaries") or [])
        self.spellcheck = QCheckBox("Revisar ortografía", spelling)
        self.spellcheck.setChecked(bool(state.get("spellcheck")) and bool(dictionaries))
        self.spellcheck.setEnabled(bool(dictionaries))
        form.addWidget(self.spellcheck)
        self.languages = QListWidget(spelling)
        self.languages.setMaximumHeight(110)
        chosen = set(state.get("spellcheck_languages") or [])
        for name in dictionaries:
            item = QListWidgetItem(name.replace("-", "_"), self.languages)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if name in chosen else Qt.CheckState.Unchecked)
        self.languages.setVisible(bool(dictionaries))
        form.addWidget(self.languages)
        if not dictionaries:
            form.addWidget(_note("No hay diccionarios instalados para el corrector de Qt WebEngine."))
        layout.addWidget(spelling)

        # --- Rendimiento ---
        performance = QGroupBox("Rendimiento", self)
        form = QVBoxLayout(performance)
        self.hardware = QCheckBox("Usar aceleración por hardware", performance)
        self.hardware.setChecked(not state.get("disable_hardware_acceleration"))
        form.addWidget(self.hardware)
        self.discard = QCheckBox("Liberar la memoria de las pestañas que llevan tiempo sin usarse", performance)
        self.discard.setChecked(bool(state.get("discard_inactive_tabs", True)))
        form.addWidget(self.discard)
        form.addWidget(_note("El borde del tema y la aceleración por hardware se aplican al reiniciar."))
        layout.addWidget(performance)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Aceptar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _set_folder(self, folder: str) -> None:
        self._download_dir = folder
        self.folder.setText(folder or f"{self._default_dir} (predeterminada)")
        self.folder.setCursorPosition(0)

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
