#!/usr/bin/env bash
# Installation de INFOS FICHIER (Linux / macOS) : vérifie Python 3.9+, crée ou répare .venv.
# Aucun paquet pip n'est requis : le script n'utilise que la bibliothèque standard.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo
echo "  ==== Installation de INFOS FICHIER ===="
echo

# ---- 1. Python 3.9 ou plus récent ----
PY=""
for candidat in python3 python; do
    if command -v "$candidat" >/dev/null 2>&1 &&
       "$candidat" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
        PY="$candidat"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "  [ERREUR] Python 3.9 ou plus récent est introuvable, ou la version installée est trop ancienne." >&2
    echo "           Debian/Ubuntu : sudo apt install python3 python3-venv" >&2
    echo "           Fedora        : sudo dnf install python3" >&2
    echo "           macOS         : brew install python" >&2
    exit 1
fi
echo "  [OK] Python $("$PY" -c 'import sys; print(sys.version.split()[0])')  -  commande : $PY"

# ---- 2. Environnement .venv : créé s'il manque, recréé s'il est cassé ou trop ancien ----
venv_ok() {
    [ -x .venv/bin/python ] &&
        .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1
}

if [ -e .venv ] && ! venv_ok; then
    echo "  [INFO] .venv est abîmé ou trop ancien : il est recréé."
    rm -rf .venv
fi
if [ ! -x .venv/bin/python ]; then
    echo "  [...] Création de l'environnement .venv"
    if ! "$PY" -m venv .venv; then
        rm -rf .venv
        echo "  [ERREUR] Impossible de créer .venv. Debian/Ubuntu : sudo apt install python3-venv" >&2
        exit 1
    fi
fi
if ! venv_ok; then
    echo "  [ERREUR] L'environnement .venv n'est pas utilisable. Supprime .venv puis relance ./setup.sh" >&2
    exit 1
fi
echo "  [OK] Environnement .venv prêt"

# ---- 3. Bibliothèque standard uniquement ----
echo "  [OK] Aucun paquet pip à installer : fichier_infos.py n'utilise que la bibliothèque standard."
echo "       pytest (optionnel, pour les tests) : .venv/bin/python -m pip install pytest"
echo
echo "  Installation terminée. Lance : ./run.sh   (ou ./run.sh photo.jpg)"
echo
