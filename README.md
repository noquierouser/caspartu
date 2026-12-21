<p align="center">
  <img src="caspartu/assets/caspartu.svg" width="96" alt="Caspartú icon">
</p>

# Caspartú

> — ¿Oui qué?
> — Que la chanson, of course, passe-partout.
>
> — Les Luthiers, *Les nuits de Paris*

**Caspartú is an unofficial Canva client for Linux.** Canva has desktop apps for
Windows and macOS but not for Linux, where the only option is the website in a
browser tab. Caspartú gives Canva its own window, with the pieces the official
app has and the website lacks.

It is small: a few thousand lines of Python on top of PySide6 and Qt WebEngine,
using the Qt your distribution already ships. No Electron, no bundled browser.

## What it does

- **Tabs for your designs**, like the official app. They come back when you
  reopen the app, and you can reopen the last one you closed.
- **An eyedropper** that picks a colour from anywhere on the screen, through the
  desktop portal. It works on Wayland.
- **`canva://` links** open in the window that is already running.
- **Security keys and passkeys** for signing in.
- **Downloads** with a notification that takes you to the file, and a folder you
  choose.
- **A warning before you close** a design that has unsaved changes.
- **Spell checking** with your system's dictionaries, and a notice when you are
  offline.
- **English and Spanish**, following your system language.

## About the name

A *passe-partout* is the mat that frames an artwork without being the artwork,
and also a key that opens every door. Caspartú does a bit of both for Canva,
borrows its initial, and takes the rest from the Spanish spelling, *paspartú*.

## Not affiliated with Canva

This project is not affiliated with or endorsed by Canva. "Canva" and its logo
are trademarks of Canva Pty Ltd. No Canva code or assets are included; you need
your own Canva account, and everything you do in it goes straight to Canva.

## Requirements

- Python 3.10 or later.
- PySide6 with Qt WebEngine, Qt 6.7 or later (`python3-pyside6` on Fedora and EPEL,
  `python3-pyside6.qtwebenginewidgets` on Debian and Ubuntu, `pyside6` on Arch).
- Optional: PyGObject (`python3-gobject`) and `xdg-desktop-portal` for the eyedropper;
  `libnotify` for notifications.

## Installing

Packages for each release are on the
[releases page](https://github.com/noquierouser/caspartu/releases).

| Distribution | Package | Install with |
|---|---|---|
| Fedora 43, 44, 45 | `caspartu-<version>-1.fc<N>.noarch.rpm` | `sudo dnf install ./caspartu-*.rpm` |
| RHEL, AlmaLinux, Rocky 10 (with EPEL) | `caspartu-<version>-1.el10.noarch.rpm` | `sudo dnf install ./caspartu-*.rpm` |
| Debian 13, Ubuntu 26.04 and later | `caspartu_<version>-1_all.deb` | `sudo apt install ./caspartu_*.deb` |
| Arch Linux | `PKGBUILD` | `makepkg -si` in the folder holding it |

Distributions without PySide6 and Qt WebEngine 6.7 or later in their repositories
(Debian 12, Ubuntu 24.04) are not supported by these packages.

### Building the packages

All of them build from a source tarball of the tagged commit:

```sh
git archive --format=tar.gz --prefix=caspartu-0.1.0/ -o caspartu-0.1.0.tar.gz v0.1.0
```

- **RPM:** `mock -r fedora-45-x86_64 --spec caspartu.spec --sources . --resultdir rpmbuild`
  (also `fedora-43-x86_64`, `fedora-44-x86_64` and `centos-stream+epel-10-x86_64`).
- **deb:** unpack the tarball in a Debian 13 system or container and run
  `apt-get build-dep ./ && dpkg-buildpackage -us -uc -b` inside it.
- **Arch:** `makepkg` next to `packaging/arch/PKGBUILD`.

### For the current user, without a package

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
