# Changelog

## 0.1.0 (2026-12-21)

First release.

- Canva in its own window, built with PySide6 and Qt WebEngine: no Electron and no
  bundled browser.
- Tabs for designs, with session restore, reopening the last closed tab and release of
  the memory of tabs left unused for a long time.
- Eyedropper through the desktop portal, which the web version lacks on Linux.
- `canva://` links open in the running window; a second launch hands its link over to
  the first.
- Security keys and passkeys (WebAuthn), with dialogs for the PIN and for touching the
  key.
- Downloads with a notification that opens the folder, a configurable folder and an
  option to ask every time.
- Confirmation before closing tabs or the window when a design has unsaved changes.
- Settings dialog: downloads, interface scale, spelling dictionaries, the window border
  of the system theme and hardware acceleration.
- Its own icon; Canva's official icon can be downloaded per user from the settings.
- Interface in English and Spanish, following the system language.
- Packages for Fedora 43 to 45, EL10 with EPEL, Debian 13, Ubuntu 26.04 and later, and
  Arch Linux.
