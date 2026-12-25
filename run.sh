#!/usr/bin/env bash
# Lance INFOS FICHIER (Linux / macOS). Au premier lancement, setup.sh est exécuté automatiquement.
#   ./run.sh    ./run.sh photo.jpg    ./run.sh -r --rapide projet/    ./run.sh --help
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VPY="$SCRIPT_DIR/.venv/bin/python"

venv_ok() {
    [ -x "$VPY" ] &&
        "$VPY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1
}

if ! venv_ok; then
    echo "  Premier lancement : installation de l'environnement Python..."
    "$SCRIPT_DIR/setup.sh"
fi

# pas de cd : les chemins relatifs passés en argument restent valables
exec "$VPY" "$SCRIPT_DIR/fichier_infos.py" "$@"
