# Caspartú

An **unofficial** Canva client for Linux, built with Python, PySide6 and Qt WebEngine.
It opens Canva in its own window and adds what the web version lacks on Linux:

- Tabs, like the official desktop app, with session restore.
- An eyedropper, through the desktop portal (works on Wayland).
- `canva://` links and a single running instance.
- Download notifications, web notifications, spell checking and an offline notice.
- Security keys and passkeys (WebAuthn).

The interface is available in English and Spanish, following the system language.

The name comes from *passe-partout*: the mat that frames an artwork without being the artwork.

This project is not affiliated with or endorsed by Canva. "Canva" and its logo are trademarks
of Canva Pty Ltd. No Canva code or assets are included.

## Requirements

- Python 3.10 or later.
- PySide6 with Qt WebEngine (`python3-pyside6` on Fedora and EPEL), Qt 6.7 or later.
- Optional: PyGObject (`python3-gobject`) and `xdg-desktop-portal` for the eyedropper;
  `libnotify` for notifications.

## Installing

### RPM (Fedora, EL10 with EPEL)

```sh
git archive --format=tar.gz --prefix=caspartu-0.1.0/ -o caspartu-0.1.0.tar.gz HEAD
mock -r fedora-45-x86_64 --spec caspartu.spec --sources . --resultdir rpmbuild
sudo dnf install rpmbuild/caspartu-0.1.0-1.*.noarch.rpm
```

### For the current user, without an RPM

```sh
scripts/install.sh      # installs into ~/.local, no sudo
scripts/uninstall.sh    # removes it; --purge also deletes the saved session
```

### Without installing

```sh
python3 -m caspartu
```

## The icon

The package ships its own icon. Canva's official icon cannot be redistributed, so each user
can download it from canva.com into their own icon folder (`~/.local/share/icons`) with
`⋯ ▸ Settings… ▸ Use the official Canva icon`.

The "C" in the bundled icon comes from the [Kaushan Script](https://fonts.google.com/specimen/Kaushan+Script)
typeface (SIL Open Font License 1.1), converted to outlines.

## Translations

Source strings are in English. A translation is a JSON file in `caspartu/locale/` that maps
each English string to its translation; see `es.json`. Missing entries fall back to English.

## Tests

```sh
python3 -m unittest discover -s tests
QT_QPA_PLATFORM=offscreen python3 tests/smoke_window.py
QT_QPA_PLATFORM=offscreen python3 tests/smoke_tabs.py
QT_QPA_PLATFORM=offscreen python3 tests/smoke_webauth.py
```

## Author and license

Made by Valentina González Luengo ([noquierouser](https://github.com/noquierouser)).
MIT licensed; see [LICENSE](LICENSE).
