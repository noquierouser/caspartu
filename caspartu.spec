Name:           caspartu
Version:        0.1.0
Release:        1%{?dist}
Summary:        Unofficial Canva client with tabs, an eyedropper and canva:// links
# Former name of the project, never published beyond local test builds.
Obsoletes:      canva-linux < 0.2

License:        MIT
URL:            https://github.com/noquierouser/caspartu
Source0:        %{url}/archive/v%{version}/%{name}-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  pyproject-rpm-macros
BuildRequires:  desktop-file-utils
# For the tests in %%check
BuildRequires:  python3-pyside6

Requires:       python3-pyside6
Requires:       hicolor-icon-theme
# Eyedropper (desktop portal) and notifications; the app works without them.
Recommends:     python3-gobject
Recommends:     xdg-desktop-portal
Recommends:     libnotify

%description
Caspartú opens Canva in its own window, built with PySide6 and Qt WebEngine,
and adds what the web version lacks on Linux: tabs with session restore, an
eyedropper through the desktop portal, canva:// links, security keys and a
single running instance.

This is an unofficial project, not affiliated with Canva. It does not ship
Canva's icon: the application settings let each user download it into their
own account.

%prep
%autosetup -n %{name}-%{version}

%generate_buildrequires
%pyproject_buildrequires

%build
%pyproject_wheel

%install
%pyproject_install
%pyproject_save_files caspartu
install -D -p -m 0644 data/caspartu.desktop %{buildroot}%{_datadir}/applications/caspartu.desktop
install -D -p -m 0644 caspartu/assets/caspartu.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/caspartu.svg

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/caspartu.desktop
# Importing every module catches Qt APIs the system version does not have.
%pyproject_check_import -e caspartu.__main__
%{py3_test_envvars} CASPARTU_LANG=en QT_QPA_PLATFORM=offscreen %{python3} -m unittest discover -s tests -p 'test_*.py'

%files -f %{pyproject_files}
%license LICENSE
%doc README.md CHANGELOG.md
%{_bindir}/caspartu
%{_datadir}/applications/caspartu.desktop
%{_datadir}/icons/hicolor/scalable/apps/caspartu.svg

%changelog
* Sat Dec 19 2026 Valentina González Luengo <valentina.gonzalez@noquierouser.com> - 0.1.0-1
- Initial package
