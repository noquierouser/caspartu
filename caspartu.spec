Name:           caspartu
Version:        0.1.0
Release:        1%{?dist}
Summary:        Cliente no oficial de Canva con pestañas, cuentagotas y enlaces canva://
# Nombre anterior del proyecto, nunca publicado fuera de pruebas locales.
Obsoletes:      canva-linux < 0.2

License:        MIT
URL:            https://github.com/noquierouser/caspartu
Source0:        %{url}/archive/v%{version}/%{name}-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  pyproject-rpm-macros
BuildRequires:  desktop-file-utils
# Para las pruebas de %%check
BuildRequires:  python3-pyside6

Requires:       python3-pyside6
Requires:       hicolor-icon-theme
# Cuentagotas (portal de escritorio) y notificaciones; la app funciona sin ellos.
Recommends:     python3-gobject
Recommends:     xdg-desktop-portal
Recommends:     libnotify

%description
Abre Canva en una ventana propia, hecha con PySide6 y Qt WebEngine, y añade lo
que la versión web no ofrece en Linux: pestañas con restauración de sesión,
cuentagotas mediante el portal de escritorio, enlaces canva:// y una sola
instancia de la aplicación.

Proyecto no oficial, sin relación con Canva. No incluye el icono de Canva: la
configuración de la aplicación permite descargarlo en la cuenta de cada usuario.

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
# Importar cada módulo detecta usos de Qt que la versión del sistema no tenga.
%pyproject_check_import -e caspartu.__main__
%{py3_test_envvars} QT_QPA_PLATFORM=offscreen %{python3} -m unittest discover -s tests -p 'test_*.py'

%files -f %{pyproject_files}
%license LICENSE
%doc README.md
%{_bindir}/caspartu
%{_datadir}/applications/caspartu.desktop
%{_datadir}/icons/hicolor/scalable/apps/caspartu.svg

%changelog
* Sat Dec 19 2026 Valentina González Luengo <noquierouser@pm.me> - 0.1.0-1
- Primera versión empaquetada
