# Caspartú

Cliente **no oficial** de Canva para Linux, hecho con Python, PySide6 y Qt WebEngine.
Abre Canva en una ventana propia y añade lo que la versión web no ofrece en Linux:

- Pestañas, como la app de escritorio oficial, con restauración de sesión.
- Cuentagotas, mediante el portal de escritorio (funciona en Wayland).
- Enlaces `canva://` y una sola instancia de la app.
- Descargas con aviso, notificaciones, corrector ortográfico y aviso de «sin conexión».

El nombre viene de *passe-partout*: el cartón que enmarca una obra sin ser la obra.

Este proyecto no está afiliado a Canva ni respaldado por Canva. «Canva» y su logotipo son
marcas de Canva Pty Ltd. No incluye código ni recursos de Canva.

## Requisitos

- Python 3.10 o posterior.
- PySide6 con Qt WebEngine (`python3-pyside6` en Fedora y EPEL).
- Opcionales: PyGObject (`python3-gobject`) y `xdg-desktop-portal` para el cuentagotas;
  `libnotify` para las notificaciones.

## Instalación

### RPM (Fedora, EL10 con EPEL)

```sh
git archive --format=tar.gz --prefix=caspartu-0.1.0/ -o caspartu-0.1.0.tar.gz HEAD
mock -r fedora-45-x86_64 --spec caspartu.spec --sources . --resultdir rpmbuild
sudo dnf install rpmbuild/caspartu-0.1.0-1.*.noarch.rpm
```

### Para el usuario actual, sin RPM

```sh
scripts/install.sh      # instala en ~/.local, sin sudo
scripts/uninstall.sh    # lo quita; con --purge borra también la sesión
```

### Sin instalar

```sh
python3 -m caspartu
```

## El icono

El paquete trae un icono propio. El icono oficial de Canva no se puede redistribuir, así
que cada usuario puede descargarlo desde canva.com a su carpeta de iconos
(`~/.local/share/icons`) con la opción `⋯ ▸ Configuración… ▸ Usar el icono oficial de Canva`.

La «C» del icono propio procede de la fuente [Kaushan Script](https://fonts.google.com/specimen/Kaushan+Script)
(SIL Open Font License 1.1), convertida a trazado.

## Pruebas

```sh
python3 -m unittest discover -s tests
QT_QPA_PLATFORM=offscreen python3 tests/smoke_window.py
QT_QPA_PLATFORM=offscreen python3 tests/smoke_tabs.py
```

## Autoría y licencia

Hecho por Valentina González Luengo ([noquierouser](https://github.com/noquierouser)).
Licencia MIT; ver [LICENSE](LICENSE).
