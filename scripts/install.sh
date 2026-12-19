#!/usr/bin/env bash
# Instala Canva para el usuario actual: copia de la app, lanzador, icono, entrada de menú
# y protocolo canva://. No usa sudo ni toca nada fuera de ~/.local.
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
data_home="${XDG_DATA_HOME:-${HOME}/.local/share}"
app_dir="${HOME}/.local/lib/caspartu"
bin_dir="${HOME}/.local/bin"
apps_dir="${data_home}/applications"
icons_root="${data_home}/icons/hicolor"
launcher="${bin_dir}/caspartu"
desktop_file="${apps_dir}/caspartu.desktop"

python3 -c 'import PySide6.QtWebEngineWidgets, PySide6.QtWebChannel' 2>/dev/null || {
    echo "Falta PySide6 con Qt WebEngine (paquete python3-pyside6)." >&2
    exit 1
}
python3 -c 'import gi; gi.require_version("Gio", "2.0")' 2>/dev/null || {
    echo "Aviso: falta PyGObject (python3-gobject); el cuentagotas no funcionará." >&2
}

mkdir -p "${bin_dir}" "${apps_dir}"

# Copia propia de la app: así el lanzador no depende de la carpeta del proyecto.
rm -rf "${app_dir}"
mkdir -p "${app_dir}"
cp -r "${project_dir}/caspartu" "${app_dir}/caspartu"
find "${app_dir}" -name '__pycache__' -type d -prune -exec rm -rf {} +

cat > "${launcher}" <<LAUNCHER
#!/usr/bin/env bash
# Generado por scripts/install.sh
export PYTHONPATH="${app_dir}\${PYTHONPATH:+:\${PYTHONPATH}}"
exec python3 -m caspartu "\$@"
LAUNCHER
chmod +x "${launcher}"

# Icono propio de la app. Si el usuario ya tiene el oficial de Canva en su carpeta, se respeta.
if [[ ! -f "${icons_root}/256x256/apps/caspartu.png" ]]; then
    install -D -m 644 "${project_dir}/caspartu/assets/caspartu.svg" "${icons_root}/scalable/apps/caspartu.svg"
fi
# Si existe una caché de iconos y queda desactualizada, el escritorio no encuentra el icono nuevo.
if [[ -f "${icons_root}/icon-theme.cache" ]] && command -v gtk-update-icon-cache >/dev/null; then
    gtk-update-icon-cache -q -f -t "${icons_root}" || rm -f "${icons_root}/icon-theme.cache"
fi
touch "${icons_root}"

sed "s|^Exec=caspartu |Exec=${launcher} |" "${project_dir}/data/caspartu.desktop" > "${desktop_file}"

if command -v update-desktop-database >/dev/null; then
    update-desktop-database "${apps_dir}"
fi
xdg-mime default caspartu.desktop x-scheme-handler/canva 2>/dev/null
if command -v kbuildsycoca6 >/dev/null; then
    kbuildsycoca6 >/dev/null 2>&1 || true  # refresca el menú de aplicaciones de KDE
fi

echo "Instalado:"
echo "  app:           ${app_dir}"
echo "  lanzador:      ${launcher}"
echo "  icono:         ${icons_root} (caspartu)"
echo "  entrada menú:  ${desktop_file}"
echo "  canva://  ->   $(xdg-mime query default x-scheme-handler/canva 2>/dev/null)"
