#!/usr/bin/env bash
# Integra la ventana con el tema de ventanas de KDE (Breeze u Oxygen): le pide al tema
# que oculte su barra de título solo para esta app, conservando borde, sombra y redondeo.
#   scripts/theme-integration.sh enable | disable | status
set -euo pipefail

action="${1:-status}"
window_class="caspartu"
library="$(kreadconfig6 --file kwinrc --group org.kde.kdecoration2 --key library --default org.kde.breeze)"
case "${library}" in
    org.kde.oxygen) rc="oxygenrc" ;;
    org.kde.breeze) rc="breezerc" ;;
    *) echo "El tema de ventanas activo (${library}) no admite ocultar la barra de título por app." >&2; exit 1 ;;
esac
rc_path="${XDG_CONFIG_HOME:-${HOME}/.config}/${rc}"

find_group() {  # imprime el índice de la excepción de esta app, si existe
    [[ -f "${rc_path}" ]] || return 0
    awk -v cls="${window_class}" '
        /^\[Windeco Exception [0-9]+\]$/ { idx = $3; sub(/\]/, "", idx) }
        /^\[/ && !/^\[Windeco Exception/ { idx = "" }
        idx != "" && $0 == "ExceptionPattern=" cls { print idx; exit }
    ' "${rc_path}"
}

next_index() {
    local index=0
    while [[ -f "${rc_path}" ]] && grep -q "^\[Windeco Exception ${index}\]$" "${rc_path}"; do
        index=$((index + 1))
    done
    echo "${index}"
}

reload_kwin() {
    for tool in qdbus6 qdbus-qt6 qdbus; do
        if command -v "${tool}" >/dev/null; then
            "${tool}" org.kde.KWin /KWin reconfigure >/dev/null 2>&1 && return 0
        fi
    done
    echo "No se pudo avisar a KWin; el cambio se aplicará al reiniciar la sesión." >&2
}

existing="$(find_group)"
case "${action}" in
    status)
        if [[ -n "${existing}" ]]; then
            echo "Activa en ${rc_path} (excepción ${existing})."
        else
            echo "Inactiva. Tema de ventanas: ${library}."
        fi
        ;;
    enable)
        index="${existing:-$(next_index)}"
        group="Windeco Exception ${index}"
        kwriteconfig6 --file "${rc}" --group "${group}" --key Enabled --type bool true
        kwriteconfig6 --file "${rc}" --group "${group}" --key ExceptionPattern "${window_class}"
        kwriteconfig6 --file "${rc}" --group "${group}" --key ExceptionType 0
        kwriteconfig6 --file "${rc}" --group "${group}" --key HideTitleBar --type bool true
        kwriteconfig6 --file "${rc}" --group "${group}" --key Mask 0
        reload_kwin
        echo "Activada en ${rc_path} (excepción ${index}). Cierra y vuelve a abrir Canva."
        ;;
    disable)
        if [[ -z "${existing}" ]]; then
            echo "No había nada que quitar."
            exit 0
        fi
        for key in Enabled ExceptionPattern ExceptionType HideTitleBar Mask BorderSize; do
            kwriteconfig6 --file "${rc}" --group "Windeco Exception ${existing}" --key "${key}" --delete
        done
        reload_kwin
        echo "Quitada de ${rc_path}. Cierra y vuelve a abrir Canva."
        ;;
    *)
        echo "Uso: $0 enable | disable | status" >&2
        exit 2
        ;;
esac
