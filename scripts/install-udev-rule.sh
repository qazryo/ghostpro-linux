#!/usr/bin/env bash
# Pusat Ghost Pro için udev kuralını kurar. --kaldir ile kaldırır.
set -euo pipefail

SCRIPT_PATH="$(readlink -f -- "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname -- "$SCRIPT_PATH")"
RULE_SOURCE="$SCRIPT_DIR/../udev/70-ghostpro.rules"
RULE_TARGET="/etc/udev/rules.d/70-ghostpro.rules"

if [[ "$(id -u)" -ne 0 ]]; then
    exec sudo -- bash "$SCRIPT_PATH" "$@"
fi

if [[ "${1:-}" == "--kaldir" ]]; then
    rm -f -- "$RULE_TARGET"
    udevadm control --reload-rules
    echo "Kural kaldırıldı: $RULE_TARGET"
    exit 0
fi

if [[ ! -f "$RULE_SOURCE" ]]; then
    echo "udev kuralı bulunamadı: $RULE_SOURCE" >&2
    exit 1
fi

install -Dm644 -- "$RULE_SOURCE" "$RULE_TARGET"
udevadm control --reload-rules
udevadm trigger --subsystem-match=hidraw

echo "Kurulu: $RULE_TARGET"
echo "Fareyi (veya 2.4G alıcıyı) yeniden takıp 'python3 -m ghostpro battery' komutunu deneyin."
