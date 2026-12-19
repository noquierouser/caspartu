#!/usr/bin/env bash
# Quita el lanzador y la entrada de menú. Con --purge borra también la sesión guardada.
set -euo pipefail

data_home="${XDG_DATA_HOME:-${HOME}/.local/share}"
apps_dir="${data_home}/applications"

rm -f "${HOME}/.local/bin/caspartu" "${apps_dir}/caspartu.desktop" \
    "${data_home}/icons/hicolor/scalable/apps/caspartu.svg"
for size in 16 22 24 32 48 64 128 256; do
    rm -f "${data_home}/icons/hicolor/${size}x${size}/apps/caspartu.png"
done
if [[ -f "${data_home}/icons/hicolor/icon-theme.cache" ]] && command -v gtk-update-icon-cache >/dev/null; then
    gtk-update-icon-cache -q -f -t "${data_home}/icons/hicolor" || true
fi
rm -rf "${HOME}/.local/lib/caspartu"
if command -v update-desktop-database >/dev/null; then
    update-desktop-database "${apps_dir}"
fi
echo "Lanzador y entrada de menú eliminados."

if [[ "${1:-}" == "--purge" ]]; then
    rm -rf "${data_home}/caspartu" "${XDG_CACHE_HOME:-${HOME}/.cache}/caspartu" \
        "${XDG_CONFIG_HOME:-${HOME}/.config}/caspartu"
    echo "Sesión y caché eliminadas."
else
    echo "La sesión guardada sigue en ${data_home}/caspartu (usa --purge para borrarla)."
fi
