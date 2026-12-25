#!/usr/bin/env python3
"""
fichier_infos.py - Tout savoir sur n'importe quel fichier, en lecture seule
==========================================================================

USER STORY
  En tant qu'utilisateur,
  je lance le script et je colle (ou glisse) le chemin d'un fichier ou d'un dossier,
  je vois d'abord un tableau de synthèse, puis toutes les informations classées dans des
  tableaux ASCII strictement alignés : système, identification réelle par signature
  (magic bytes), sécurité, empreintes, entropie, et une analyse propre au contenu
  (texte, JSON, CSV, archive, image, base SQLite, PDF, exécutable...). Un rapport texte
  garde le détail, et en quittant un récapitulatif résume tous les fichiers analysés.

Ce qui est affiché
  - Synthèse       : nom, type réel, taille, SHA-256, nature, entropie, statut
  - Fichier        : dossier, lien symbolique, tailles, dates, permissions, propriétaire,
                     origine du téléchargement (Windows)
  - Identification : extension, MIME, signature réelle, discordance extension/contenu,
                     pièges du nom (double extension, caractères d'inversion de texte),
                     MD5, SHA-1, SHA-256 et entropie calculés en UNE seule lecture
  - Contenu        : texte (encodage, fins de ligne, lignes, mots, JSON, CSV), archives
                     (ZIP, TAR, TAR.GZ/BZ2/XZ : taux, Zip Slip, bombes, plus gros fichiers),
                     images (PNG, JPEG, GIF, BMP, WebP, ICO : dimensions, profondeur,
                     transparence, EXIF), SQLite (tables, lignes), PDF (pages, métadonnées,
                     chiffrement, JavaScript), exécutables (ELF, PE, Mach-O), audio WAV/FLAC
  - Bilan          : durée de chaque étape, alertes, emplacement du rapport
  Une information absente du fichier n'est pas affichée.

Le fichier analysé est seulement lu, jamais modifié (une base SQLite est ouverte en lecture
seule immuable). Les rapports sont dans le dossier « infos fichier », à côté du script.

Utilisation
  python fichier_infos.py                       (ou double-clic, ou glisser un fichier dessus)
  python fichier_infos.py photo.jpg "D:\\Téléchargements"
  python fichier_infos.py -r --rapide projet/   (dossier et sous-dossiers, sans lecture complète)

Options (facultatives) : -r / --recursif, --rapide, --sans-rapport, --sans-couleur, -h / --help.
NO_COLOR, FORCE_COLOR=0 ou TERM=dumb désactivent aussi les couleurs.
Ctrl+C pendant la lecture : elle est abandonnée, le reste est affiché.
Aucune bibliothèque externe : Python 3.9+ et sa bibliothèque standard suffisent.

Auteur : Calvin Enos (@Calvin-Enos)
"""

from __future__ import annotations

import bz2
import codecs
import contextlib
import csv
import hashlib
import heapq
import io
import json
import lzma
import math
import mimetypes
import os
import plistlib
import queue
import re
import shutil
import sqlite3
import stat
import struct
import subprocess
import sys
import tarfile
import threading
import time
import unicodedata
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, Union
from urllib.parse import unquote, urlparse

__version__ = "1.1.0"
AUTEUR_SCRIPT = "Calvin Enos (@Calvin-Enos)"
SIGNATURE = f"fichier_infos v{__version__} - {AUTEUR_SCRIPT}"
NON_RENSEIGNE = "Non renseigné"

# ====================================================================
# CONFIGURATION
# ====================================================================

DOSSIER_RAPPORTS = Path(__file__).resolve().parent / "infos fichier"
LARGEUR_CHAMP = 26                    # colonne des noms de champs (au plus)
LARGEUR_ECRAN_MAX = 118               # les tableaux ne s'étalent pas au-delà
LARGEUR_RAPPORT = 110                 # largeur des tableaux dans le rapport texte
BLOC = 1024 ** 2                      # lecture par blocs de 1 Mio : mémoire constante
TAILLE_ENTETE = 64 * 1024             # octets lus pour reconnaître le type réel
SEUIL_RAPIDE = 64 * BLOC              # --rapide : au-delà, ni empreintes ni lecture complète
ECHANTILLONS_RAPIDE = 16              # --rapide : blocs répartis pour estimer l'entropie
ENTROPIE_COMPLETE_MAX = 64 * BLOC     # au-delà, entropie estimée sur 1 bloc sur N (empreintes complètes)
TEXTE_MAX = 32 * BLOC                 # texte analysé au plus (le début au-delà)
TEXTE_MAX_RAPIDE = 4 * BLOC
PDF_MAX = 64 * BLOC                   # PDF lu en entier jusque-là, sinon début + fin
PDF_MAX_RAPIDE = 8 * BLOC
GIF_MAX = 64 * BLOC                   # images d'un GIF comptées jusque-là
TOP_ARCHIVE = 8                       # lignes du tableau des plus gros fichiers
RATIO_SUSPECT = 100                   # archive : décompressée > 100 x compressée = bombe possible
RATIO_SUSPECT_MIN = BLOC              # ... à partir de 1 Mio décompressé (pas d'alerte pour des broutilles)
MEGAPIXELS_SUSPECTS = 178             # image : au-delà, bombe de décompression possible
DELAI_SQLITE = 2.0                    # secondes au plus pour compter les lignes d'une table
TABLES_SQLITE_MAX = 40                # tables détaillées au plus
MEMBRES_TAR_MAX = 1_000_000
FICHIERS_DOSSIER_MAX = 10_000

# ====================================================================
# CONSOLE : couleurs facultatives, badges et barre de progression 100 % ASCII
# ====================================================================

STYLES = {"titre": "1;36", "ok": "1;32", "warn": "1;33", "err": "1;31", "dim": "2", "gras": "1",
          "info": "1;36", "lien": "4;94", "bord": "36", "entete": "1;97", "total": "1"}
BADGES = {"ok": "[OK]", "warn": "[!]", "err": "[ERR]", "info": "[INFO]", "go": "[>>]", "skip": "[--]"}
STYLE_BADGE = {"ok": "ok", "warn": "warn", "err": "err", "info": "info", "go": "info", "skip": "dim"}
SPINNER = "|/-\\"


@dataclass
class EtatConsole:
    tty: bool = False          # sortie vers un vrai terminal
    ansi: bool = False         # codes de contrôle (effacer une ligne, l'écran) compris
    couleurs: bool = False
    liens: bool = False        # liens cliquables OSC 8


CONSOLE = EtatConsole()


def _activer_vt_windows() -> bool:
    """Active les codes ANSI dans la console Windows directement par l'API, sans lancer de shell."""
    try:
        import ctypes  # noqa: PLC0415 (Windows seulement)
        noyau = ctypes.windll.kernel32  # type: ignore[attr-defined]
        poignee = noyau.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not noyau.GetConsoleMode(poignee, ctypes.byref(mode)):
            return False
        return bool(mode.value & 0x0004) or bool(noyau.SetConsoleMode(poignee, mode.value | 0x0004))
    except Exception:
        return False


def couleurs_voulues(flux: Any, env: Mapping[str, str] = os.environ) -> bool:
    """NO_COLOR (https://no-color.org) > FORCE_COLOR > TERM=dumb > terminal ou non."""
    if env.get("NO_COLOR"):
        return False
    force = env.get("FORCE_COLOR", "").lower()
    if force in ("0", "false", "no"):
        return False
    if force or env.get("CLICOLOR_FORCE", "0") not in ("", "0"):
        return True
    if env.get("TERM") == "dumb":
        return False
    return bool(getattr(flux, "isatty", lambda: False)())


def init_console(couleurs: bool | None = None) -> None:
    for flux in (sys.stdout, sys.stderr):
        reconfigurer = getattr(flux, "reconfigure", None)
        if reconfigurer:
            with contextlib.suppress(ValueError, OSError):
                reconfigurer(encoding="utf-8", errors="replace")
    tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    ansi = tty and (os.name != "nt" or _activer_vt_windows())
    voulues = couleurs_voulues(sys.stdout) if couleurs is None else couleurs
    CONSOLE.tty, CONSOLE.ansi = tty, ansi
    CONSOLE.couleurs = voulues and (ansi or not tty)
    CONSOLE.liens = CONSOLE.couleurs and ansi and bool(
        os.environ.get("WT_SESSION") or os.environ.get("VTE_VERSION")
        or os.environ.get("TERM_PROGRAM") in ("vscode", "iTerm.app", "WezTerm"))


Style = Callable[[str, str], str]


def sty(texte: str, style: str = "") -> str:
    return f"\033[{STYLES[style]}m{texte}\033[0m" if CONSOLE.couleurs and style and texte else texte


def sans_style(texte: str, _: str = "") -> str:
    return texte


def badge(genre: str, style: Style = sty) -> str:
    return style(BADGES[genre], STYLE_BADGE[genre])


def lien(texte: str, cible: Path) -> str:
    """Texte cliquable (Ctrl+clic) dans Windows Terminal, VS Code, iTerm2... ; texte normal ailleurs."""
    if not CONSOLE.liens:
        return texte
    return f"\033]8;;{cible.as_uri()}\033\\{sty(texte, 'lien')}\033]8;;\033\\"


def dire(genre: str, message: str, retrait: int = 2) -> None:
    print(f"{' ' * retrait}{badge(genre)} {message}")


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CONTROLES = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def retirer_ansi(texte: str) -> str:
    return _ANSI.sub("", texte)


def propre(texte: object) -> str:
    """Neutralise ce qui pourrait piloter le terminal (ESC, BEL, caractères bidi...) dans les noms
    de fichiers et les métadonnées : un fichier ne doit pas pouvoir réécrire l'écran."""
    t = str(texte)
    if t.isprintable():
        return t
    t = _ANSI.sub("", t)
    return _CONTROLES.sub("", t.replace("\t", " ").replace("\r\n", " ").replace("\n", " ").replace("\r", " "))


@lru_cache(maxsize=8192)
def _largeur_car(c: str) -> int:
    if unicodedata.combining(c) or unicodedata.category(c) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1


def largeur(texte: str) -> int:
    """Largeur affichée : accents combinés = 0, idéogrammes et emojis = 2 colonnes."""
    return len(texte) if texte.isascii() else sum(map(_largeur_car, texte))


def _decouper(texte: str, place: int) -> tuple[str, str]:
    """(début qui tient dans place colonnes, reste) ; prend au moins un caractère."""
    total = 0
    for k, c in enumerate(texte):
        total += _largeur_car(c)
        if total > place and k:
            return texte[:k], texte[k:]
    return texte, ""


def tronquer(texte: str, place: int) -> str:
    if largeur(texte) <= place:
        return texte
    if place <= 3:
        return "." * max(place, 0)
    return _decouper(texte, place - 3)[0].rstrip() + "..."


def couper(texte: str, place: int) -> list[str]:
    """Retour à la ligne selon la largeur affichée (textwrap compte les caractères, pas les colonnes)."""
    place = max(1, place)
    if largeur(texte) <= place:
        return [texte]
    lignes: list[str] = []
    courant, lc = "", 0
    for brut in texte.split():
        mot, lm = brut, largeur(brut)
        while lm > place:
            if courant:
                lignes.append(courant)
                courant, lc = "", 0
            debut, mot = _decouper(mot, place)
            lignes.append(debut)
            lm = largeur(mot)
        if not mot:
            continue
        if courant and lc + 1 + lm <= place:
            courant, lc = f"{courant} {mot}", lc + 1 + lm
        else:
            if courant:
                lignes.append(courant)
            courant, lc = mot, lm
    if courant:
        lignes.append(courant)
    return lignes or [""]


def caler(texte: str, place: int, align: str = "<") -> str:
    vide = " " * max(0, place - largeur(texte))
    if align == ">":
        return vide + texte
    if align == "^":
        moitie = len(vide) // 2
        return vide[:moitie] + texte + vide[moitie:]
    return texte + vide


def largeur_ecran() -> int:
    """Largeur utile des tableaux : s'adapte au terminal, sans s'étaler sur les écrans très larges."""
    colonnes = shutil.get_terminal_size((100, 30)).columns
    return max(40, min(colonnes - 4, LARGEUR_ECRAN_MAX))


def jauge(part: float, n: int = 20, style: Style = sans_style) -> str:
    """[########------------] : barre 100 % ASCII."""
    part = min(max(part, 0.0), 1.0)
    pleins = int(round(part * n))
    return f"[{style('#' * pleins, 'info')}{style('-' * (n - pleins), 'dim')}]"


class Progression:
    """  [>>] | Empreintes + entropie  [##########----------]  50,0 %  0:00:04  120 Mo/s  reste ~0:00:04"""

    def __init__(self, etape: str, total: int = 0) -> None:
        self.etape, self.total, self.debut, self.affichee = etape, total, time.monotonic(), False
        if not CONSOLE.tty:
            dire("go", f"{etape}...")

    def ligne(self, part: float, colonnes: int, lus: int = 0) -> str:
        part = min(max(part, 0.0), 1.0)
        ecoule = time.monotonic() - self.debut
        n = max(10, min(30, colonnes - 80))
        reste = f"  reste ~{duree_texte(ecoule * (1 - part) / part)}" if 0.03 < part < 1 and ecoule > 1 else ""
        vitesse = f"  {taille_texte(lus / ecoule)}/s" if lus and ecoule > 0.2 else ""
        tourne = SPINNER[int(ecoule * 8) % len(SPINNER)]
        return (f"  {sty('[>>]', 'info')} {tourne} {tronquer(self.etape, 24):<24} {jauge(part, n, sty)} "
                f"{virgule(part * 100, 1):>5} %  {duree_texte(ecoule)}{vitesse}{reste}")

    def maj(self, part: float, lus: int = 0) -> None:
        if not CONSOLE.tty:
            return
        colonnes = shutil.get_terminal_size((100, 30)).columns
        sys.stdout.write("\r" + self.ligne(part, colonnes, lus)[: max(colonnes - 1, 20) + 40])
        sys.stdout.flush()
        self.affichee = True

    def fin(self) -> None:
        if CONSOLE.tty and self.affichee:
            colonnes = shutil.get_terminal_size((100, 30)).columns
            sys.stdout.write("\r\033[2K" if CONSOLE.ansi else "\r" + " " * (colonnes - 1) + "\r")
            sys.stdout.flush()
        self.affichee = False

# ====================================================================
# TABLEAUX ASCII
# ====================================================================


Cellule = Union[str, tuple[str, str]]      # texte, ou (texte, style)
SEPARATEUR: list[Cellule] = []             # rangée spéciale : un filet entre deux fiches


@dataclass
class Colonne:
    titre: str = ""
    align: str = "<"        # "<" texte, ">" nombres, "^" centré
    mini: int = 3
    maxi: int = 0           # 0 = sans limite
    souple: bool = False    # prend la place restante, revient à la ligne au lieu de tronquer
    style: str = ""


def _texte(c: Cellule) -> str:
    return propre(c[0] if isinstance(c, tuple) else c)


def _style_de(c: Cellule, defaut: str) -> str:
    return c[1] if isinstance(c, tuple) else defaut


def largeurs_naturelles(colonnes: Sequence[Colonne], lignes: Sequence[Sequence[Cellule]],
                         entetes: bool) -> list[int]:
    nat = []
    for k, col in enumerate(colonnes):
        w = max([col.mini, largeur(col.titre) if entetes else 0]
                + [max((largeur(x) for x in _texte(r[k]).split("\n")), default=0) for r in lignes if k < len(r)])
        nat.append(min(w, col.maxi) if col.maxi else w)
    return nat


def largeurs_colonnes(colonnes: Sequence[Colonne], lignes: Sequence[Sequence[Cellule]], place: int,
                      plein: bool, entetes: bool) -> list[int]:
    nat = []
    for k, col in enumerate(colonnes):
        w = max([col.mini, largeur(col.titre) if entetes else 0]
                + [max((largeur(x) for x in _texte(r[k]).split("\n")), default=0) for r in lignes if k < len(r)])
        nat.append(min(w, col.maxi) if col.maxi else w)
    exces = sum(nat) + 3 * len(nat) + 1 - place
    souples = [k for k, c in enumerate(colonnes) if c.souple]
    while exces > 0:                               # 1) les colonnes souples cèdent leur place
        cible = max((i for i in souples if nat[i] > colonnes[i].mini), key=lambda i: nat[i], default=None)
        if cible is None:
            break
        nat[cible] -= 1
        exces -= 1
    while exces > 0:                               # 2) puis la plus large des autres, une à une
        autre = max((i for i in range(len(nat)) if nat[i] > colonnes[i].mini), key=lambda i: nat[i], default=None)
        if autre is None:
            break
        nat[autre] -= 1
        exces -= 1
    if plein and exces < 0:                        # 3) remplir toute la largeur demandée
        cibles = souples or list(range(len(nat)))
        for j in range(-exces):
            nat[cibles[j % len(cibles)]] += 1
    return nat


def tableau(colonnes: Sequence[Colonne], lignes: Sequence[Sequence[Cellule]], *, titre: str = "", note: str = "",  # noqa: PLR0913
            place: int = 100, plein: bool = False, entetes: bool = True, pied: Sequence[Cellule] | None = None,
            style: Style = sty, vide: str = "(aucune donnée)") -> list[str]:
    """Un tableau ASCII strictement aligné : chaque ligne a exactement la même largeur affichée.

    +------------------------------------------+
    | TITRE                               note |
    +------------+-----------------------------+
    | Colonne    | Colonne                     |
    +============+=============================+
    | texte      |                      12 345 |
    +------------+-----------------------------+
    """
    toutes = list(lignes) + ([pied] if pied else [])
    ws = largeurs_colonnes(colonnes, toutes, place, plein, entetes)
    # trop étroit : une colonne courte (non souple) serait tronquée => fiches verticales lisibles
    nat = largeurs_naturelles(colonnes, toutes, entetes)
    ecrase = any(w < min(n, max(c.mini, 8)) for c, w, n in zip(colonnes, ws, nat) if not c.souple)
    if (ecrase or sum(ws) + 3 * len(ws) + 1 > place) and len(colonnes) > 2 and entetes:
        return fiches(colonnes, lignes, titre=titre, note=note, place=place, pied=pied, style=style, vide=vide)
    interieur = sum(ws) + 3 * len(ws) - 3       # entre « | » et « | »

    def bord(t: str) -> str:
        return style(t, "bord")

    v = bord("|")
    filet = bord("+" + "+".join("-" * (w + 2) for w in ws) + "+")
    double = bord("+" + "+".join("=" * (w + 2) for w in ws) + "+")
    res: list[str] = []
    if titre:
        res.append(bord("+" + "-" * (interieur + 2) + "+"))
        n = tronquer(propre(note), max(0, interieur // 2)) if note else ""
        t = tronquer(propre(titre), interieur - (largeur(n) + 2 if n else 0))
        trou = interieur - largeur(t) - largeur(n)
        res.append(f"{v} {style(t, 'titre')}{' ' * trou}{style(n, 'dim')} {v}")
    res.append(filet)
    if entetes:
        res.append(v + v.join(f" {style(caler(tronquer(c.titre, w), w, c.align), 'entete')} "
                              for c, w in zip(colonnes, ws)) + v)
        res.append(double)

    def rangee(cellules: Sequence[Cellule], fort: bool = False) -> list[str]:
        morceaux = []
        for k, (col, w) in enumerate(zip(colonnes, ws)):
            c: Cellule = cellules[k] if k < len(cellules) else ""
            texte = _texte(c) if "\n" not in (c[0] if isinstance(c, tuple) else c) else "\n".join(
                propre(x) for x in (c[0] if isinstance(c, tuple) else c).split("\n"))
            if col.souple:
                bouts = [b for para in texte.split("\n") for b in couper(para, w)]
            else:
                bouts = [tronquer(texte.replace("\n", " "), w)]
            morceaux.append((bouts, _style_de(c, "total" if fort else col.style), col.align, w))
        hauteur = max(len(m[0]) for m in morceaux)
        sortie = []
        for i in range(hauteur):
            sortie.append(v + v.join(
                f" {style(caler(b[i] if i < len(b) else '', w, a), st)} " for b, st, a, w in morceaux) + v)
        return sortie

    if not lignes:
        res.append(f"{v} {style(caler(tronquer(vide, interieur), interieur, '^'), 'dim')} {v}")
    for r in lignes:
        if r is SEPARATEUR:
            res.append(filet)
        else:
            res.extend(rangee(r))
    if pied:
        res.append(double)
        res.extend(rangee(pied, fort=True))
    res.append(filet)
    return res


def fiches(colonnes: Sequence[Colonne], lignes: Sequence[Sequence[Cellule]], *, titre: str, note: str,  # noqa: PLR0913
           place: int, pied: Sequence[Cellule] | None, style: Style, vide: str) -> list[str]:
    """Terminal trop étroit pour toutes les colonnes : chaque rangée devient une fiche « colonne | valeur »."""
    rangees: list[list[Cellule]] = []
    for k, r in enumerate(list(lignes) + ([pied] if pied else [])):
        if k:
            rangees.append(SEPARATEUR)
        fort = pied is not None and k == len(lignes)
        for col, c in zip(colonnes, r):
            if _texte(c):
                rangees.append([(col.titre or "-", "total" if fort else "dim"),
                                c if isinstance(c, tuple) else (c, "total" if fort else col.style)])
    cols = [Colonne("Champ", maxi=min(LARGEUR_CHAMP, max(12, place * 2 // 5))), Colonne("Valeur", souple=True, mini=6)]
    return tableau(cols, rangees, titre=titre, note=note, place=place, plein=True, entetes=False, style=style,
                   vide=vide)


def cadre(lignes: Sequence[tuple[str, str]], place: int, style: Style = sty, trait: str = "=") -> list[str]:
    """Bandeau encadré : [(texte, style)]."""
    interieur = place - 4
    bord = style("+" + trait * (place - 2) + "+", "bord")
    res = [bord]
    for texte, st in lignes:
        for bout in couper(propre(texte), interieur) if texte else [""]:
            res.append(f"{style('|', 'bord')} {style(caler(bout, interieur), st)} {style('|', 'bord')}")
    res.append(bord)
    return res


@dataclass
class Table:
    """Un tableau à rendre, à l'écran (largeur du terminal, couleurs) comme dans le rapport (110 colonnes)."""
    titre: str
    lignes: list[list[Cellule]]
    colonnes: list[Colonne] | None = None     # None : tableau « champ | valeur »
    note: str = ""
    pied: list[Cellule] | None = None
    vide: str = "(aucune donnée)"
    suite: Table | None = None                # tableau « champ | valeur » accolé dessous (même cadre)


def champs(titre: str, paires: Sequence[tuple[str, Cellule]], note: str = "") -> Table:
    """Section « champ | valeur » ; une information absente (vide) n'est pas affichée."""
    return Table(titre, [[k, v] for k, v in paires if _texte(v)], note=note)


def rendre_table(t: Table, place: int, style: Style = sty) -> list[str]:
    if t.colonnes is None:
        cols = [Colonne("Champ", maxi=min(LARGEUR_CHAMP, max(12, place * 2 // 5)), style="dim"),
                Colonne("Valeur", souple=True, mini=10)]
        lignes = tableau(cols, t.lignes, titre=t.titre, note=t.note, place=place, plein=True, entetes=False,
                         style=style, vide=t.vide)
    else:
        lignes = tableau(t.colonnes, t.lignes, titre=t.titre, note=t.note, place=place, plein=True, pied=t.pied,
                         style=style, vide=t.vide)
    if t.suite is not None:                   # même largeur : le filet du bas devient la jonction
        lignes = lignes[:-1] + rendre_table(t.suite, place, style)
    return lignes

# ====================================================================
# MISE EN FORME DES NOMBRES ET DES DATES
# ====================================================================


def virgule(x: float, decimales: int = 2) -> str:
    """Nombre à la française, sans zéros inutiles au-delà d'une décimale : 23,976 / 25."""
    texte = f"{x:.{decimales}f}"
    if decimales > 1:
        texte = texte.rstrip("0").rstrip(".")
    if texte in ("-0", "-0.0"):
        texte = texte[1:]
    return texte.replace(".", ",")


def deux(x: float) -> str:
    """Toujours deux décimales (colonnes de chiffres bien alignées) : 7,90."""
    return f"{x:.2f}".replace(".", ",")


def milliers(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def duree_texte(secondes: float) -> str:
    s = round(secondes)
    signe, s = ("-", -s) if s < 0 else ("", s)
    return f"{signe}{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def secondes_texte(secondes: float) -> str:
    if 0 <= secondes < 0.01:
        return "< 0,01 s"
    return f"{virgule(secondes, 2)} s" if secondes < 60 else duree_texte(secondes)


def taille_texte(octets: float) -> str:
    """3 chiffres significatifs : 812 o, 4,74 Mo, 23,5 Go."""
    if octets < 1024:
        return f"{octets:.0f} o"
    unite = "Ko"
    for unite in ("Ko", "Mo", "Go", "To", "Po"):
        octets /= 1024
        if octets < 1024 or unite == "Po":
            break
    texte = f"{octets:.{2 if octets < 10 else 1 if octets < 100 else 0}f}"
    if "." in texte:
        texte = texte.rstrip("0").rstrip(".")
    return f"{texte.replace('.', ',')} {unite}"


def taille_complete(octets: int) -> str:
    return f"{taille_texte(octets)} ({milliers(octets)} octet{'s' if octets > 1 else ''})"


def pourcent(part: float, decimales: int = 1) -> str:
    return f"{virgule(part * 100, decimales)} %"


def date_texte(t: float) -> str:
    try:
        return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(t))
    except (OverflowError, OSError, ValueError):
        return "date invalide"


def pluriel(n: int, mot: str, pluriel_de: str = "") -> str:
    return f"{milliers(n)} {mot if n < 2 else (pluriel_de or mot + 's')}"


def octets_hex(data: bytes, n: int = 16) -> str:
    """89 50 4E 47 0D 0A 1A 0A  |.PNG....|"""
    morceau = data[:n]
    ascii_ = "".join(chr(b) if 32 <= b < 127 else "." for b in morceau)
    return f"{morceau.hex(' ').upper()}  |{ascii_}|" if morceau else "(aucun octet)"


def _u(fmt: str, data: bytes, pos: int) -> int:
    """Entier lu dans un en-tête binaire (struct.error si hors limites)."""
    return int(struct.unpack_from(fmt, data, pos)[0])

# ====================================================================
# IDENTIFICATION DU TYPE RÉEL (signatures / magic bytes)
# ====================================================================

# code : (libellé, nature, type MIME du contenu)
CATALOGUE: dict[str, tuple[str, str, str]] = {
    "vide": ("Fichier vide", "Vide", "inode/x-empty"),
    "pdf": ("Document PDF", "Document", "application/pdf"),
    "png": ("Image PNG", "Image", "image/png"),
    "jpeg": ("Image JPEG", "Image", "image/jpeg"),
    "gif": ("Image GIF", "Image", "image/gif"),
    "bmp": ("Image BMP", "Image", "image/bmp"),
    "webp": ("Image WebP", "Image", "image/webp"),
    "ico": ("Icône Windows (ICO)", "Image", "image/vnd.microsoft.icon"),
    "heic": ("Image HEIF/HEIC", "Image", "image/heic"),
    "avif": ("Image AVIF", "Image", "image/avif"),
    "svg": ("Image vectorielle SVG", "Image", "image/svg+xml"),
    "zip": ("Archive ZIP", "Archive", "application/zip"),
    "docx": ("Document Word (OOXML)", "Document",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "xlsx": ("Classeur Excel (OOXML)", "Document", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "pptx": ("Présentation PowerPoint (OOXML)", "Document",
             "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    "odf": ("Document OpenDocument", "Document", "application/vnd.oasis.opendocument"),
    "epub": ("Livre numérique EPUB", "Document", "application/epub+zip"),
    "apk": ("Application Android (APK)", "Exécutable", "application/vnd.android.package-archive"),
    "jar": ("Archive Java (JAR)", "Exécutable", "application/java-archive"),
    "7z": ("Archive 7-Zip", "Archive", "application/x-7z-compressed"),
    "rar": ("Archive RAR", "Archive", "application/vnd.rar"),
    "gzip": ("Fichier compressé GZIP", "Archive", "application/gzip"),
    "bzip2": ("Fichier compressé BZIP2", "Archive", "application/x-bzip2"),
    "xz": ("Fichier compressé XZ", "Archive", "application/x-xz"),
    "tar": ("Archive TAR", "Archive", "application/x-tar"),
    "tar.gz": ("Archive TAR compressée (GZIP)", "Archive", "application/gzip"),
    "tar.bz2": ("Archive TAR compressée (BZIP2)", "Archive", "application/x-bzip2"),
    "tar.xz": ("Archive TAR compressée (XZ)", "Archive", "application/x-xz"),
    "elf": ("Exécutable ELF (Linux/Unix)", "Exécutable", "application/x-executable"),
    "pe": ("Exécutable Windows (PE)", "Exécutable", "application/vnd.microsoft.portable-executable"),
    "dos": ("Exécutable MS-DOS (MZ)", "Exécutable", "application/x-dosexec"),
    "macho": ("Exécutable Mach-O (macOS/iOS)", "Exécutable", "application/x-mach-binary"),
    "java": ("Classe Java compilée", "Exécutable", "application/java-vm"),
    "sqlite": ("Base de données SQLite 3", "Base SQLite", "application/vnd.sqlite3"),
    "mp3": ("Audio MP3", "Audio", "audio/mpeg"),
    "aac": ("Audio AAC (ADTS)", "Audio", "audio/aac"),
    "wav": ("Audio WAV", "Audio", "audio/wav"),
    "flac": ("Audio FLAC", "Audio", "audio/flac"),
    "ogg": ("Média Ogg", "Audio", "audio/ogg"),
    "m4a": ("Audio MPEG-4 (M4A)", "Audio", "audio/mp4"),
    "mp4": ("Vidéo MPEG-4 (MP4)", "Vidéo", "video/mp4"),
    "mov": ("Vidéo QuickTime (MOV)", "Vidéo", "video/quicktime"),
    "3gp": ("Vidéo 3GPP", "Vidéo", "video/3gpp"),
    "mkv": ("Vidéo Matroska (MKV)", "Vidéo", "video/x-matroska"),
    "webm": ("Vidéo WebM", "Vidéo", "video/webm"),
    "avi": ("Vidéo AVI", "Vidéo", "video/x-msvideo"),
    "script": ("Script exécutable (#!)", "Texte", "text/x-script"),
    "json": ("Données JSON", "Texte", "application/json"),
    "jsonl": ("JSON Lines (un objet par ligne)", "Texte", "application/jsonl"),
    "xml": ("Document XML", "Texte", "application/xml"),
    "html": ("Page HTML", "Texte", "text/html"),
    "csv": ("Tableau CSV", "Texte", "text/csv"),
    "texte": ("Texte brut", "Texte", "text/plain"),
    "binaire": ("Données binaires (type inconnu)", "Binaire", "application/octet-stream"),
}
COURTS = {"jpeg": "JPEG", "pe": "PE (EXE/DLL)", "dos": "MS-DOS", "macho": "Mach-O", "java": "Java .class",
          "sqlite": "SQLite", "texte": "Texte", "binaire": "inconnu", "vide": "vide", "script": "Script #!",
          "json": "JSON", "jsonl": "JSON Lines", "odf": "OpenDocument", "heic": "HEIC", "ogg": "Ogg"}

ZIP_FAMILLE = frozenset({"zip", "docx", "xlsx", "pptx", "odf", "epub", "apk", "jar"})
TAR_FAMILLE = frozenset({"tar", "tar.gz", "tar.bz2", "tar.xz"})
TEXTE_FAMILLE = frozenset({"texte", "json", "jsonl", "xml", "html", "csv", "script", "svg"})
IMAGES = frozenset({"png", "jpeg", "gif", "bmp", "webp", "ico"})
EXECUTABLES = frozenset({"elf", "pe", "dos", "macho", "java"})
DANGEREUX = EXECUTABLES | {"script"}          # contenu qui s'exécute : grave s'il est déguisé

# extensions attendues pour chaque type réel (la première sert d'exemple)
EXTENSIONS: dict[str, tuple[str, ...]] = {
    "pdf": (".pdf", ".ai"), "png": (".png", ".apng"), "jpeg": (".jpg", ".jpeg", ".jpe", ".jfif"),
    "gif": (".gif",), "bmp": (".bmp", ".dib"), "webp": (".webp",), "ico": (".ico", ".cur"),
    "heic": (".heic", ".heif"), "avif": (".avif",), "svg": (".svg", ".svgz"),
    "zip": (".zip",), "docx": (".docx", ".docm", ".dotx", ".dotm"), "xlsx": (".xlsx", ".xlsm", ".xltx"),
    "pptx": (".pptx", ".pptm", ".potx", ".ppsx"), "odf": (".odt", ".ods", ".odp", ".odg", ".odf"),
    "epub": (".epub",), "apk": (".apk", ".aab"), "jar": (".jar", ".war", ".ear"),
    "7z": (".7z",), "rar": (".rar", ".cbr"), "gzip": (".gz",), "bzip2": (".bz2",), "xz": (".xz",),
    "tar": (".tar",), "tar.gz": (".tgz", ".gz"), "tar.bz2": (".tbz2", ".tbz", ".bz2"), "tar.xz": (".txz", ".xz"),
    "elf": (".so", ".elf", ".bin", ".o", ".ko", ".axf", ".run", ".appimage"),
    "pe": (".exe", ".dll", ".sys", ".scr", ".ocx", ".cpl", ".efi", ".drv", ".mui", ".pyd"),
    "dos": (".exe", ".com"), "macho": (".dylib", ".bundle", ".o", ".so"), "java": (".class",),
    "sqlite": (".db", ".sqlite", ".sqlite3", ".db3", ".sdb", ".s3db", ".gpkg", ".mbtiles"),
    "mp3": (".mp3",), "aac": (".aac",), "wav": (".wav",), "flac": (".flac",),
    "ogg": (".ogg", ".oga", ".ogv", ".opus", ".spx"), "m4a": (".m4a", ".m4b", ".m4r", ".mp4"),
    "mp4": (".mp4", ".m4v", ".m4a", ".mov", ".f4v"), "mov": (".mov", ".qt", ".mp4"),
    "3gp": (".3gp", ".3g2", ".mp4"), "mkv": (".mkv", ".mka", ".mks", ".mk3d", ".webm"),
    "webm": (".webm", ".mkv"), "avi": (".avi",),
}
EXTENSIONS_TEXTE = frozenset({
    ".txt", ".text", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl", ".ndjson",
    ".geojson", ".xml", ".html", ".htm", ".xhtml", ".svg", ".py", ".pyw", ".js", ".mjs", ".cjs", ".ts",
    ".tsx", ".jsx", ".css", ".scss", ".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1", ".psm1", ".ini",
    ".cfg", ".conf", ".toml", ".yaml", ".yml", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".java",
    ".kt", ".rb", ".php", ".pl", ".go", ".rs", ".swift", ".sql", ".srt", ".vtt", ".ass", ".tex",
    ".env", ".properties", ".gitignore", ".rtf", ".nfo", ".m3u", ".m3u8", ".pem", ".crt", ".vbs"})
EXTENSIONS_RISQUEES = frozenset({".exe", ".scr", ".com", ".pif", ".bat", ".cmd", ".vbs", ".vbe", ".js",
                                 ".jse", ".wsf", ".ps1", ".lnk", ".hta", ".msi", ".jar", ".cpl", ".reg"})
EXTENSIONS_LEURRES = frozenset({".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".jpg",
                                ".jpeg", ".png", ".gif", ".mp3", ".mp4", ".avi", ".mkv", ".zip", ".rar",
                                ".odt", ".csv", ".rtf", ".html"})


@dataclass
class Signature:
    code: str                  # clé de CATALOGUE
    detail: str = ""           # précision : encodage d'un texte, interpréteur, version...
    codec: str = ""            # texte : codec Python pour le décoder

    @property
    def libelle(self) -> str:
        return CATALOGUE[self.code][0]

    @property
    def nature(self) -> str:
        return CATALOGUE[self.code][1]

    @property
    def mime(self) -> str:
        return CATALOGUE[self.code][2]

    @property
    def court(self) -> str:
        return COURTS.get(self.code, self.code.upper())

    def complet(self) -> str:
        return f"{self.libelle} ({self.detail})" if self.detail else self.libelle

    def nature_detaillee(self) -> str:
        if self.code in TEXTE_FAMILLE and self.detail:
            return f"Texte {self.detail.split(' ')[0]}"
        return self.nature


# octets qu'on trouve dans du texte (le reste trahit un binaire)
_OCTETS_TEXTE = bytes({7, 8, 9, 10, 11, 12, 13, 27} | set(range(0x20, 0x100)) - {0x7F})
BOMS = ((b"\xef\xbb\xbf", "utf-8-sig", "UTF-8 avec BOM"), (b"\xff\xfe\x00\x00", "utf-32", "UTF-32 LE (BOM)"),
        (b"\x00\x00\xfe\xff", "utf-32", "UTF-32 BE (BOM)"), (b"\xff\xfe", "utf-16", "UTF-16 LE (BOM)"),
        (b"\xfe\xff", "utf-16", "UTF-16 BE (BOM)"))


def deviner_encodage(e: bytes) -> tuple[str, str] | None:  # noqa: PLR0911
    """(codec Python, libellé) si l'échantillon ressemble à du texte, sinon None (binaire)."""
    for bom, codec, nom in BOMS:
        if e.startswith(bom):
            return codec, nom
    if not e:
        return None
    if b"\x00" in e:                                  # UTF-16 sans BOM : un octet nul sur deux
        n = len(e) // 2
        if n >= 2:
            pairs, impairs = e[0:n * 2:2].count(0) / n, e[1:n * 2:2].count(0) / n
            for codec, nuls, autres in (("utf-16-le", impairs, pairs), ("utf-16-be", pairs, impairs)):
                if nuls > 0.6 and autres < 0.05:
                    with contextlib.suppress(UnicodeDecodeError):
                        t = codecs.getincrementaldecoder(codec)().decode(e, final=False)
                        if sum(c.isprintable() or c in "\r\n\t" for c in t) >= 0.95 * max(len(t), 1):
                            return codec, codec.upper().replace("-LE", " LE").replace("-BE", " BE")
        return None
    if len(e.translate(None, _OCTETS_TEXTE)) > 0.01 * len(e):
        return None
    try:
        codecs.getincrementaldecoder("utf-8")().decode(e, final=False)
        return "utf-8", ("UTF-8 (ASCII pur)" if e.isascii() else "UTF-8")
    except UnicodeDecodeError:
        pass
    if any(0x80 <= b <= 0x9F for b in e):
        return "cp1252", "Windows-1252 (Latin-1 étendu)"
    return "latin-1", "Latin-1 (ISO-8859-1)"


def est_tar(b: bytes) -> bool:
    """En-tête TAR : « ustar » à l'octet 257, ou ancien format v7 à somme de contrôle valide."""
    if len(b) < 512 or not b[0]:
        return False
    if b[257:262] == b"ustar":
        return True
    try:
        attendue = int(b[148:156].split(b"\x00", 1)[0].strip() or b"-1", 8)
    except ValueError:
        return False
    calcul = sum(b[:148]) + 32 * 8 + sum(b[156:512])
    return attendue == calcul


def contient_tar(e: bytes, sorte: str) -> bool:
    """Un .gz/.bz2/.xz qui contient une archive TAR (on ne décompresse que le premier bloc)."""
    try:
        if sorte == "gzip":
            debut = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(e, 1024)
        elif sorte == "bzip2":
            debut = bz2.BZ2Decompressor().decompress(e, 1024)
        else:
            debut = lzma.LZMADecompressor().decompress(e, 1024)
    except (zlib.error, OSError, lzma.LZMAError, EOFError, ValueError):
        return False
    return est_tar(debut)


def affiner_zip(chemin: Path | None) -> Signature:  # noqa: PLR0911
    """Un ZIP peut être un document Office, un EPUB, une application Android ou Java : on regarde dedans."""
    if chemin is None:
        return Signature("zip")
    try:
        with zipfile.ZipFile(chemin) as z:
            noms = z.namelist()
            ensemble = set(noms)
            if "mimetype" in ensemble:
                with z.open("mimetype") as fh:
                    type_mime = fh.read(100).decode("ascii", "replace").strip()
                if type_mime == "application/epub+zip":
                    return Signature("epub")
                if type_mime.startswith("application/vnd.oasis.opendocument."):
                    return Signature("odf", type_mime.rsplit(".", 1)[-1])
            if "[Content_Types].xml" in ensemble:
                for prefixe, code in (("word/", "docx"), ("xl/", "xlsx"), ("ppt/", "pptx")):
                    if any(n.startswith(prefixe) for n in noms):
                        return Signature(code)
            if "AndroidManifest.xml" in ensemble and any(n.endswith(".dex") for n in noms):
                return Signature("apk")
            if "META-INF/MANIFEST.MF" in ensemble:
                return Signature("jar")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, KeyError, NotImplementedError, RuntimeError,
            ValueError, EOFError, zlib.error):
        return Signature("zip", "abîmée ou incomplète")
    return Signature("zip")


def _type_ftyp(e: bytes) -> str:
    marque = e[8:12]
    if marque == b"qt  ":
        return "mov"
    if marque in (b"M4A ", b"M4B ", b"M4P ", b"F4A "):
        return "m4a"
    if marque in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1"):
        return "heic"
    if marque in (b"avif", b"avis"):
        return "avif"
    if marque.startswith(b"3g"):
        return "3gp"
    return "mp4"


def _signature_texte(e: bytes, extension: str, encodage: tuple[str, str]) -> Signature:  # noqa: PLR0911
    codec, nom = encodage
    try:
        texte = codecs.getincrementaldecoder(codec)(errors="replace").decode(e[:8192], final=False)
    except LookupError:
        texte = e[:8192].decode("latin-1")
    debut = texte.lstrip("\ufeff \t\r\n")
    bas = debut[:1024].lower()
    if debut.startswith("#!"):
        return Signature("script", nom, codec)
    if extension in (".jsonl", ".ndjson"):
        return Signature("jsonl", nom, codec)
    if debut[:1] in ("{", "[") or extension in (".json", ".geojson"):
        return Signature("json", nom, codec)
    if "<svg" in bas and (bas.startswith(("<?xml", "<svg", "<!--", "<!doctype svg"))):
        return Signature("svg", nom, codec)
    if bas.startswith(("<!doctype html", "<html")) or (extension in (".html", ".htm") and "<" in bas):
        return Signature("html", nom, codec)
    if bas.startswith("<?xml") or (extension in (".xml", ".xsd", ".xsl", ".plist") and bas.startswith("<")):
        return Signature("xml", nom, codec)
    if extension in (".csv", ".tsv") or _ressemble_csv(texte):
        return Signature("csv", nom, codec)
    return Signature("texte", nom, codec)


def _ressemble_csv(texte: str) -> bool:
    """Au moins 3 lignes avec le même nombre (>= 2) de champs séparés par ; ou tabulation."""
    lignes = [ligne for ligne in texte.splitlines()[:20] if ligne.strip()]
    if len(lignes) < 3:
        return False
    for sep in (";", "\t"):
        comptes = {ligne.count(sep) for ligne in lignes[:-1] or lignes}
        if len(comptes) == 1 and min(comptes) >= 1:
            return True
    return False


def identifier(e: bytes, nom: str = "", chemin: Path | None = None) -> Signature:  # noqa: PLR0911, PLR0912
    """Type réel d'après les premiers octets (et, pour un ZIP, d'après son contenu)."""
    extension = Path(nom).suffix.lower()
    if not e:
        return Signature("vide")
    if b"%PDF-" in e[:1024]:
        m = re.search(rb"%PDF-(\d\.\d)", e[:1024])
        return Signature("pdf", f"version {m.group(1).decode()}" if m else "")
    if e.startswith(b"\x89PNG\r\n\x1a\n"):
        return Signature("png")
    if e.startswith(b"\xff\xd8\xff"):
        return Signature("jpeg")
    if e[:6] in (b"GIF87a", b"GIF89a"):
        return Signature("gif", e[3:6].decode())
    if e[:2] == b"BM" and len(e) >= 26 and _u("<I", e, 14) in (12, 40, 52, 56, 64, 108, 124):
        return Signature("bmp")
    if e[:4] == b"RIFF" and len(e) >= 12:
        return Signature({b"WEBP": "webp", b"WAVE": "wav", b"AVI ": "avi"}.get(e[8:12], "binaire"))
    if e[:4] == b"\x00\x00\x01\x00" and len(e) >= 22 and 0 < _u("<H", e, 4) <= 256 and e[9] == 0:
        return Signature("ico")
    if e[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return affiner_zip(chemin)
    if e.startswith(b"7z\xbc\xaf\x27\x1c"):
        return Signature("7z")
    if e.startswith(b"Rar!\x1a\x07"):
        return Signature("rar", "version 5" if e[6:7] == b"\x01" else "version 4")
    for magie, sorte, code_tar in ((b"\x1f\x8b", "gzip", "tar.gz"), (b"BZh", "bzip2", "tar.bz2"),
                                   (b"\xfd7zXZ\x00", "xz", "tar.xz")):
        if e.startswith(magie):
            return Signature(code_tar if contient_tar(e, sorte) else sorte)
    if est_tar(e):
        return Signature("tar")
    if e.startswith(b"\x7fELF"):
        return Signature("elf")
    if e[:2] == b"MZ":
        with contextlib.suppress(struct.error):
            pos = _u("<I", e, 0x3C)
            if e[pos:pos + 4] == b"PE\x00\x00":
                return Signature("pe")
        return Signature("dos")
    if e[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
                 b"\xca\xfe\xba\xbf"):
        return Signature("macho")
    if e[:4] == b"\xca\xfe\xba\xbe" and len(e) >= 8:
        return Signature("java" if _u(">I", e, 4) >= 30 else "macho")
    if e.startswith(b"SQLite format 3\x00"):
        return Signature("sqlite")
    if e[:4] == b"fLaC":
        return Signature("flac")
    if e[:4] == b"OggS":
        return Signature("ogg")
    if e[4:8] == b"ftyp" and len(e) >= 12:
        return Signature(_type_ftyp(e))
    if e[:4] == b"\x1a\x45\xdf\xa3":
        return Signature("webm" if b"webm" in e[:64] else "mkv")
    if e[:3] == b"ID3":
        return Signature("mp3", f"étiquettes ID3v2.{e[3]}")
    if e.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):      # BOM de texte (avant la synchro MP3)
        encodage_bom = deviner_encodage(e)
        if encodage_bom:
            return _signature_texte(e, extension, encodage_bom)
    if (len(e) >= 3 and e[0] == 0xFF and e[1] & 0xE0 == 0xE0 and (e[1] >> 3) & 3 != 1
            and e[2] >> 4 not in (0, 0xF) and (e[2] >> 2) & 3 != 3):
        if e[1] & 0x06 == 0:
            return Signature("aac")
        return Signature("mp3")
    encodage = deviner_encodage(e)
    if encodage:
        return _signature_texte(e, extension, encodage)
    return Signature("binaire")


@dataclass
class Concordance:
    verdict: str               # "ok", "warn", "err" (exécutable déguisé), "skip" (rien à comparer)
    message: str


def concordance(nom: str, sig: Signature) -> Concordance:  # noqa: PLR0911
    """L'extension annonce-t-elle bien le contenu réel ? Sans faux positif pour les formats bâtis sur
    ZIP (Office, EPUB, APK, JAR) qu'on renomme souvent en .zip, ni pour un texte en .csv ou .py."""
    p = Path(nom)
    ext = p.suffix.lower()
    if sig.code == "vide":
        return Concordance("skip", "fichier vide : rien à comparer")
    if not ext:
        return Concordance("skip", f"pas d'extension ; le contenu est : {sig.libelle}")
    attendus = {code for code, exts in EXTENSIONS.items() if ext in exts}
    if ext in EXTENSIONS_TEXTE:
        attendus |= TEXTE_FAMILLE
    if ext in (".svg", ".svgz"):
        attendus |= {"xml", "gzip"}
    if not attendus:
        return Concordance("skip", f"extension {ext} non répertoriée ; le contenu est : {sig.libelle}")
    if sig.code in attendus or (attendus & ZIP_FAMILLE and sig.code in ZIP_FAMILLE):
        return Concordance("ok", f"l'extension {ext} correspond au contenu ({sig.court})")
    if sig.code in DANGEREUX and not ({"pe", "elf", "macho", "dos", "java", "script"} & attendus):
        return Concordance("err", f"DANGER : un exécutable ({sig.court}) se fait passer pour un fichier {ext}")
    if sig.code == "binaire":
        return Concordance("warn", f"DISCORDANCE : signature attendue pour {ext} absente (contenu inconnu)")
    return Concordance("warn", f"DISCORDANCE : l'extension {ext} annonce autre chose que le contenu réel "
                               f"({sig.libelle})")


def pieges_du_nom(nom: str) -> list[str]:
    """Ruses classiques : « facture.pdf.exe », espaces avant l'extension, inversion de texte (U+202E)."""
    alertes = []
    if _BIDI.search(nom):
        alertes.append("nom piégé : caractère d'inversion de texte (l'extension affichée peut mentir)")
    if any(ord(c) < 32 or 0x7F <= ord(c) <= 0x9F for c in nom):
        alertes.append("nom contenant des caractères de contrôle (neutralisés à l'affichage)")
    suffixes = [s.lower() for s in Path(nom).suffixes]
    if len(suffixes) >= 2 and suffixes[-1] in EXTENSIONS_RISQUEES and suffixes[-2] in EXTENSIONS_LEURRES:
        alertes.append(f"double extension trompeuse : « {suffixes[-2]}{suffixes[-1]} » (le fichier s'exécute)")
    if re.search(r"\s{5,}\.\w+$", nom):
        alertes.append("nombreux espaces avant l'extension (masque la vraie extension)")
    return alertes

# ====================================================================
# LECTURE UNIQUE : MD5 + SHA-1 + SHA-256 + entropie de Shannon
# ====================================================================


@dataclass
class Balayage:
    empreintes: dict[str, str] = field(default_factory=dict)   # vide : non calculées
    histogramme: list[int] = field(default_factory=lambda: [0] * 256)
    entropie: float | None = None
    part_entropie: float = 1.0           # part du fichier qui a servi à l'entropie
    lus: int = 0
    temps: float = 0.0
    mode: str = "complet"                # "complet", "échantillon" (rapide), "partiel" (très gros fichier)
    interrompu: bool = False
    erreur: str = ""


def entropie_de(histogramme: Sequence[int]) -> float:
    """Entropie de Shannon en bits par octet : 0 (un seul octet répété) à 8 (aléatoire parfait)."""
    n = sum(histogramme)
    if not n:
        return 0.0
    return max(0.0, -sum(c / n * math.log2(c / n) for c in histogramme if c))


def lecture_entropie(h: float) -> tuple[str, str]:
    """(interprétation, style)."""
    if h < 1.0:
        return "très faible : données répétitives ou quasi vides", "dim"
    if h < 5.0:
        return "faible : texte ou données structurées", "ok"
    if h < 7.2:
        return "moyenne : binaire mixte (exécutable, base, image brute)", ""
    if h < 7.9:
        return "élevée : données compressées (archive, image, média)", "info"
    return "très élevée : données compressées ou chiffrées", "warn"


def _nouveaux_hacheurs() -> dict[str, Any]:
    try:
        md5 = hashlib.md5(usedforsecurity=False)       # MD5/SHA-1 : identification, pas sécurité
        sha1 = hashlib.sha1(usedforsecurity=False)
    except TypeError:                                   # pragma: no cover (Python < 3.9)
        md5, sha1 = hashlib.md5(), hashlib.sha1()  # noqa: S324
    return {"MD5": md5, "SHA-1": sha1, "SHA-256": hashlib.sha256()}


def balayer(chemin: Path, taille: int, rapide: bool = False,  # noqa: PLR0912, PLR0915
            progression: Progression | None = None) -> Balayage:
    """UNE seule lecture du fichier par blocs de 1 Mio (mémoire constante) : chaque empreinte est calculée
    dans son propre fil (hashlib libère le GIL, les trois tournent en parallèle) pendant que ce fil-ci compte
    les octets pour l'entropie (un bloc sur N au-delà de 64 Mio : le comptage est la partie lente).
    Mode rapide sur un gros fichier : pas d'empreinte, entropie estimée sur 16 blocs répartis."""
    res = Balayage()
    debut = time.monotonic()
    compte: Counter[int] = Counter()
    vus = 0
    try:
        with open(chemin, "rb") as f:
            if rapide and taille > SEUIL_RAPIDE:
                res.mode = "échantillon"
                for k in range(ECHANTILLONS_RAPIDE):
                    f.seek(k * (taille - BLOC) // (ECHANTILLONS_RAPIDE - 1))
                    bloc = f.read(BLOC)
                    compte.update(bloc)
                    vus += len(bloc)
                    res.lus += len(bloc)
                    if progression:
                        progression.maj((k + 1) / ECHANTILLONS_RAPIDE)
            else:
                pas = max(1, math.ceil(taille / ENTROPIE_COMPLETE_MAX))
                res.mode = "complet" if pas == 1 else "partiel"
                hacheurs = _nouveaux_hacheurs()
                files: list[queue.Queue[bytes | None]] = [queue.Queue(maxsize=8) for _ in hacheurs]

                def hacher(h: Any, file: queue.Queue[bytes | None]) -> None:
                    while (morceau := file.get()) is not None:
                        h.update(morceau)

                fils = [threading.Thread(target=hacher, args=(h, q), name=f"empreinte {nom}", daemon=True)
                        for (nom, h), q in zip(hacheurs.items(), files)]
                for fil in fils:
                    fil.start()
                try:
                    k = 0
                    while bloc := f.read(BLOC):
                        for q in files:
                            q.put(bloc)
                        if k % pas == 0:
                            compte.update(bloc)
                            vus += len(bloc)
                        k += 1
                        res.lus += len(bloc)
                        if progression and taille:
                            progression.maj(res.lus / taille, res.lus)
                finally:
                    for q in files:
                        q.put(None)
                    for fil in fils:
                        fil.join()
                res.empreintes = {nom: h.hexdigest() for nom, h in hacheurs.items()}
    except KeyboardInterrupt:
        res.interrompu, res.empreintes = True, {}
    except OSError as e:
        res.erreur, res.empreintes = str(e.strerror or e), {}
    finally:
        if progression:
            progression.fin()
    res.temps = time.monotonic() - debut
    res.histogramme = [compte.get(i, 0) for i in range(256)]
    if not res.interrompu and not res.erreur:
        res.entropie = entropie_de(res.histogramme)
        res.part_entropie = vus / taille if taille else 1.0
    return res


def composition(histogramme: Sequence[int]) -> str:
    n = sum(histogramme)
    if not n:
        return ""
    imprimables = sum(histogramme[32:127]) + histogramme[9] + histogramme[10] + histogramme[13]
    return (f"ASCII imprimable {pourcent(imprimables / n)}, octets nuls {pourcent(histogramme[0] / n)}, "
            f"octets >= 0x80 {pourcent(sum(histogramme[128:]) / n)}")

# ====================================================================
# FICHIER & SYSTÈME
# ====================================================================

ZONES = {"0": "cet ordinateur", "1": "réseau local", "2": "site de confiance", "3": "Internet", "4": "site sensible"}
ATTRIBUTS_WINDOWS = ((0x1, "lecture seule"), (0x2, "caché"), (0x4, "système"), (0x20, "archive"),
                     (0x800, "compressé"), (0x4000, "chiffré (EFS)"), (0x400, "point d'analyse (lien)"),
                     (0x1000, "hors connexion"), (0x200, "creux"))


def lire_zone(contenu: str) -> dict[str, str]:
    return dict(ligne.strip().split("=", 1) for ligne in contenu.splitlines() if "=" in ligne)


def origine(chemin: Path) -> dict[str, str]:
    """Windows note d'où vient un fichier téléchargé, dans un flux caché (ADS) du fichier."""
    if os.name != "nt":
        return {}
    try:
        with open(f"{chemin}:Zone.Identifier", encoding="utf-8", errors="replace") as fh:
            return lire_zone(fh.read(65536))
    except OSError:
        return {}


XATTR_MACOS = "com.apple.metadata:kMDItemWhereFroms"
XATTR_LINUX = ("user.xdg.origin.url", "user.xdg.referrer.url")
LireXattr = Callable[[str, str], bytes]


@dataclass
class Origine:
    """D'où vient le fichier, d'après ce que le système a noté au téléchargement."""
    url: str = ""
    page: str = ""
    zone: str = ""
    via: str = ""

    def resume(self) -> str:
        principal = self.url or self.page or self.zone
        if not principal:
            return NON_RENSEIGNE
        details = [x for x in (self.zone if principal != self.zone else "", self.via) if x]
        return f"{principal} ({', '.join(details)})" if details else principal


def _xattr_macos(chemin: str, nom: str) -> bytes:
    """macOS : Python n'a pas os.getxattr ; on passe par l'outil système xattr (sans shell)."""
    sortie = subprocess.run(["xattr", "-px", nom, chemin], capture_output=True, timeout=5, check=True)  # noqa: S603, S607
    return bytes.fromhex(sortie.stdout.decode("ascii", "replace").replace("\n", " ").replace(" ", ""))


def lire_xattr(chemin: Path, nom: str, lecteur: LireXattr | None = None) -> bytes | None:
    """Attribut étendu, ou None s'il est absent ou illisible (système sans xattr, droits...)."""
    fonction = lecteur or getattr(os, "getxattr", None)
    if fonction is None and sys.platform == "darwin" and shutil.which("xattr"):
        fonction = _xattr_macos
    if fonction is None:
        return None
    try:
        valeur = fonction(str(chemin), nom)
    except (OSError, AttributeError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    return bytes(valeur) if valeur else None


def _url(valeur: object) -> str:
    texte = propre(valeur.decode("utf-8", "replace") if isinstance(valeur, bytes) else str(valeur))
    texte = texte.strip().strip("\x00").strip()
    return "" if texte.startswith("about:") else texte[:500]


def origine_fichier(chemin: Path, systeme: str = os.name, lecteur: LireXattr | None = None,
                    zone: str | None = None) -> Origine:
    """Origine multi-plateforme, 100 % bibliothèque standard :
    Windows Zone.Identifier (HostUrl, ReferrerUrl, ZoneId), macOS kMDItemWhereFroms (plist binaire),
    Linux user.xdg.origin.url / user.xdg.referrer.url (navigateurs, wget --xattr, curl --xattr)."""
    if systeme == "nt":
        infos = origine(chemin) if zone is None else lire_zone(zone)
        if not infos:
            return Origine()
        zid = infos.get("ZoneId", "").strip()
        return Origine(_url(infos.get("HostUrl", "")), _url(infos.get("ReferrerUrl", "")),
                       ZONES.get(zid, f"zone {propre(zid)}" if zid else ""), "Windows Zone.Identifier")
    brut = lire_xattr(chemin, XATTR_MACOS, lecteur)
    if brut:
        try:
            liste = plistlib.loads(brut)
        except Exception:  # noqa: BLE001 (plist abîmé : on l'ignore)
            liste = None
        if isinstance(liste, list):
            urls = [_url(x) for x in liste if isinstance(x, (str, bytes))]
            urls = [u for u in urls if u]
            if urls:
                return Origine(urls[0], urls[1] if len(urls) > 1 else "", "", "macOS kMDItemWhereFroms")
    url, page = (_url(lire_xattr(chemin, nom, lecteur) or b"") for nom in XATTR_LINUX)
    if url or page:
        return Origine(url, page, "", "attribut étendu xdg (Linux)")
    return Origine()


def nom_proprietaire(st: os.stat_result | None) -> str:
    """Nom du compte propriétaire (Unix) ; vide sous Windows ou si inconnu."""
    if st is None or os.name == "nt":
        return ""
    try:
        import pwd  # noqa: PLC0415 (Unix seulement)
        return propre(pwd.getpwuid(st.st_uid).pw_name)
    except (ImportError, KeyError):
        return f"uid {st.st_uid}"


def auteur_unifie(auteur_contenu: str, st: os.stat_result | None) -> str:
    """L'auteur inscrit dans le contenu s'il existe ; sinon on le dit honnêtement, avec le propriétaire."""
    if auteur_contenu.strip():
        return propre(auteur_contenu).strip()[:200]
    proprio = nom_proprietaire(st)
    return f"{NON_RENSEIGNE} (propriétaire système : {proprio})" if proprio else NON_RENSEIGNE


def proprietaire(st: os.stat_result) -> str:
    if os.name == "nt":
        return ""
    try:
        import grp  # noqa: PLC0415 (Unix seulement)
        import pwd  # noqa: PLC0415
    except ImportError:                     # pragma: no cover
        return f"uid {st.st_uid} / gid {st.st_gid}"
    try:
        u = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        u = "?"
    try:
        g = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        g = "?"
    return f"{u} (uid {st.st_uid}) / {g} (gid {st.st_gid})"


def nature_entree(mode: int) -> str:
    for test, nom in ((stat.S_ISREG, "fichier ordinaire"), (stat.S_ISDIR, "dossier"),
                      (stat.S_ISLNK, "lien symbolique"), (stat.S_ISFIFO, "tube nommé (FIFO)"),
                      (stat.S_ISSOCK, "socket"), (stat.S_ISCHR, "périphérique caractère"),
                      (stat.S_ISBLK, "périphérique bloc")):
        if test(mode):
            return nom
    return "inconnue"


def permissions(st: os.stat_result) -> tuple[str, list[str]]:
    mode = st.st_mode
    notes = []
    if os.name != "nt":
        if mode & stat.S_ISUID:
            notes.append("setuid")
        if mode & stat.S_ISGID:
            notes.append("setgid")
        if mode & stat.S_ISVTX:
            notes.append("sticky")
        if mode & 0o111 and stat.S_ISREG(mode):
            notes.append("exécutable")
        if mode & stat.S_IWOTH:
            notes.append("modifiable par tous")
    attributs = getattr(st, "st_file_attributes", 0)
    notes += [nom for bit, nom in ATTRIBUTS_WINDOWS if attributs & bit]
    texte = f"{stat.filemode(mode)} ({mode & 0o7777:04o})"
    return (f"{texte} - {', '.join(notes)}" if notes else texte), notes


@dataclass
class InfosSysteme:
    table: Table
    st: os.stat_result | None          # cible suivie ; None si lien cassé
    alertes: list[tuple[str, str]]
    origine: Origine = field(default_factory=Origine)


def section_systeme(chemin: Path) -> InfosSysteme:
    lst = chemin.lstat()
    st: os.stat_result | None = lst
    alertes: list[tuple[str, str]] = []
    lignes: list[tuple[str, Cellule]] = [("Nom", chemin.name), ("Dossier", str(chemin.parent))]
    if stat.S_ISLNK(lst.st_mode):
        try:
            cible = os.readlink(chemin)
        except OSError:
            cible = "?"
        try:
            st = chemin.stat()
            lignes.append(("Lien symbolique vers", cible))
        except OSError:
            st = None
            lignes.append(("Lien symbolique vers", (f"{cible}  [!] lien cassé : la cible n'existe pas", "warn")))
            alertes.append(("warn", "lien symbolique cassé : cible introuvable"))
    ref = st or lst
    lignes.append(("Type d'entrée", nature_entree(ref.st_mode)))
    if st is not None:
        lignes.append(("Taille", taille_complete(st.st_size)))
        blocs = getattr(st, "st_blocks", None)
        if blocs is not None and os.name != "nt":
            disque = blocs * 512
            creux = " - fichier creux (sparse)" if st.st_size > BLOC and disque < st.st_size // 2 else ""
            lignes.append(("Taille sur le disque", f"{taille_complete(disque)}{creux}"))
    creation = getattr(ref, "st_birthtime", None) or (ref.st_ctime if os.name == "nt" else None)
    lignes += [("Modifié le", date_texte(ref.st_mtime)), ("Dernier accès le", date_texte(ref.st_atime)),
               ("Créé le", date_texte(creation) if creation else "")]
    if os.name != "nt":
        lignes.append(("Métadonnées changées le", date_texte(ref.st_ctime)))
    texte_droits, notes = permissions(ref)
    lignes.append(("Permissions", (texte_droits, "warn" if {"setuid", "modifiable par tous"} & set(notes) else "")))
    lignes.append(("Propriétaire / groupe", proprietaire(ref)))
    if ref.st_nlink > 1 and stat.S_ISREG(ref.st_mode):
        lignes.append(("Liens physiques", f"{ref.st_nlink} noms pour le même contenu"))
    org = origine_fichier(chemin)
    lignes.append(("Origine", org.resume() if org.resume() != NON_RENSEIGNE else (NON_RENSEIGNE, "dim")))
    if org.url and org.page:
        lignes.append(("Page d'origine", org.page))
    return InfosSysteme(champs("FICHIER & SYSTÈME", lignes), st, alertes, org)

# ====================================================================
# ANALYSE DU CONTENU : texte, JSON, CSV
# ====================================================================


@dataclass
class Contenu:
    tables: list[Table] = field(default_factory=list)
    alertes: list[tuple[str, str]] = field(default_factory=list)     # (niveau "warn"/"err", message)
    resume: str = ""                                                  # une ligne pour le bilan
    etape: str = "Analyse du contenu"
    auteur: str = ""                                                  # auteur inscrit dans le contenu


DELIMITEURS = {",": "virgule (,)", ";": "point-virgule (;)", "\t": "tabulation", "|": "barre verticale (|)",
               ":": "deux-points (:)"}
_FINS = re.compile(r"\r\n|\r|\n")


def fins_de_ligne(texte: str) -> tuple[str, str, int]:
    """(description, style, nombre de sauts de ligne)."""
    crlf = texte.count("\r\n")
    cr, lf = texte.count("\r") - crlf, texte.count("\n") - crlf
    presentes = [(n, nom) for n, nom in ((lf, "LF"), (crlf, "CRLF"), (cr, "CR")) if n]
    total = crlf + cr + lf
    if not presentes:
        return "aucune (une seule ligne)", "dim", 0
    if len(presentes) == 1:
        nom = presentes[0][1]
        return {"LF": "LF (Unix, Linux, macOS)", "CRLF": "CRLF (Windows)", "CR": "CR (ancien Mac)"}[nom], "", total
    return "mixtes : " + ", ".join(f"{milliers(n)} {nom}" for n, nom in presentes) + "  [!]", "warn", total


def profondeur_json(racine: Any, limite: int = 2_000_000) -> tuple[int, int]:
    """(profondeur d'imbrication des objets/tableaux, nombre total de valeurs), sans récursion."""
    pile = [(racine, 1)]
    profondeur = valeurs = 0
    while pile and valeurs < limite:
        objet, niveau = pile.pop()
        valeurs += 1
        if isinstance(objet, (dict, list)):
            profondeur = max(profondeur, niveau)
        if isinstance(objet, dict):
            pile.extend((v, niveau + 1) for v in objet.values())
        elif isinstance(objet, list):
            pile.extend((v, niveau + 1) for v in objet)
    return profondeur, valeurs


TYPES_JSON = {dict: "objet { }", list: "tableau [ ]", str: "chaîne", int: "nombre entier", float: "nombre décimal",
              bool: "booléen", type(None): "null"}


def table_json(texte: str, partiel: bool) -> tuple[Table, list[tuple[str, str]]]:
    if partiel:
        return champs("JSON", [("Validité", ("[--] non vérifiée : fichier trop grand pour être lu en entier",
                                             "dim"))]), []
    try:
        racine = json.loads(texte)
    except (ValueError, RecursionError) as e:
        if isinstance(e, json.JSONDecodeError):
            message = f"[!] JSON invalide (ligne {e.lineno}, colonne {e.colno}) : {e.msg}"
        else:
            message = f"[!] JSON invalide : {e}"
        return champs("JSON", [("Validité", (message, "warn"))]), [("warn", message[4:])]
    lignes: list[tuple[str, Cellule]] = [("Validité", ("[OK] JSON valide", "ok")),
                                         ("Type racine", TYPES_JSON.get(type(racine), type(racine).__name__))]
    if isinstance(racine, dict):
        cles = list(racine)
        lignes.append(("Clés (1er niveau)", milliers(len(cles))))
        lignes.append(("Premières clés", ", ".join(str(c) for c in cles[:10]) + (" ..." if len(cles) > 10 else "")))
    elif isinstance(racine, list):
        lignes.append(("Éléments (1er niveau)", milliers(len(racine))))
        sortes = Counter(TYPES_JSON.get(type(x), "?") for x in racine[:10000])
        lignes.append(("Contenu", ", ".join(f"{milliers(n)} {s}" for s, n in sortes.most_common(4))))
    profondeur, valeurs = profondeur_json(racine)
    lignes += [("Profondeur", str(profondeur)), ("Valeurs au total", milliers(valeurs))]
    return champs("JSON", lignes), []


def table_jsonl(texte: str) -> tuple[Table, list[tuple[str, str]]]:
    valides = invalides = 0
    premiere = 0
    for k, ligne in enumerate(_FINS.split(texte), 1):
        if not ligne.strip():
            continue
        try:
            json.loads(ligne)
            valides += 1
        except ValueError:
            invalides += 1
            premiere = premiere or k
    lignes: list[tuple[str, Cellule]] = [("Objets valides", milliers(valides))]
    alertes = []
    if invalides:
        msg = f"{pluriel(invalides, 'ligne invalide', 'lignes invalides')} (première : ligne {premiere})"
        lignes.append(("Lignes invalides", (f"[!] {msg}", "warn")))
        alertes.append(("warn", f"JSON Lines : {msg}"))
    return champs("JSON LINES", lignes), alertes


def tables_csv(texte: str, extension: str, partiel: bool) -> tuple[list[Table], list[tuple[str, str]]]:
    echantillon = texte[:65536]
    devine = True
    try:
        dialecte: Any = csv.Sniffer().sniff(echantillon, delimiters=",;\t|:")
        delim = dialecte.delimiter
    except csv.Error:
        delim, devine = ("\t" if extension == ".tsv" else ";" if echantillon.count(";") > echantillon.count(",")
                         else ","), False
    try:
        entete = csv.Sniffer().has_header(echantillon)
    except csv.Error:
        entete = False
    largeurs: Counter[int] = Counter()
    rangees = 0
    premieres: list[list[str]] = []
    erreur = ""
    try:
        for r in csv.reader(io.StringIO(texte, newline=""), delimiter=delim):
            if not r:
                continue
            rangees += 1
            largeurs[len(r)] += 1
            if len(premieres) < 2:
                premieres.append(r)
    except csv.Error as e:
        erreur = str(e)
    colonnes = largeurs.most_common(1)[0][0] if largeurs else 0
    irregulieres = rangees - largeurs.get(colonnes, 0)
    lignes: list[tuple[str, Cellule]] = [
        ("Délimiteur", DELIMITEURS.get(delim, repr(delim)) + ("" if devine else " (supposé)")),
        ("Colonnes", milliers(colonnes)),
        ("Lignes de données", milliers(max(0, rangees - (1 if entete else 0))) + (" (début du fichier)" if partiel
                                                                                  else "")),
        ("Ligne d'en-tête", "oui (probable)" if entete else "non détectée")]
    alertes: list[tuple[str, str]] = []
    if irregulieres:
        lignes.append(("Lignes irrégulières", (f"[!] {milliers(irregulieres)} ligne(s) sans {colonnes} colonnes",
                                               "warn")))
    if erreur:
        lignes.append(("Lecture", (f"[!] arrêtée : {erreur}", "warn")))
        alertes.append(("warn", f"CSV mal formé : {erreur}"))
    tables = [champs("CSV", lignes)]
    if premieres and colonnes:
        noms = premieres[0] if entete else [f"colonne {k}" for k in range(1, colonnes + 1)]
        exemple = premieres[1] if entete and len(premieres) > 1 else premieres[0]
        apercu: list[list[Cellule]] = [[str(k), nom, exemple[k - 1] if k - 1 < len(exemple) else ""]
                                       for k, nom in enumerate(noms[:12], 1)]
        tables.append(Table(f"COLONNES DU CSV ({colonnes})", apercu,
                            [Colonne("#", ">", mini=2), Colonne("Colonne", mini=8, maxi=40),
                             Colonne("Exemple (1re ligne)", souple=True, mini=10)],
                            note="12 premières" if colonnes > 12 else ""))
    return tables, alertes


def analyser_texte(chemin: Path, sig: Signature, taille: int, rapide: bool) -> Contenu:
    limite = TEXTE_MAX_RAPIDE if rapide else TEXTE_MAX
    with open(chemin, "rb") as f:
        brut = f.read(limite + 1)
    partiel = len(brut) > limite
    brut = brut[:limite]
    texte = brut.decode(sig.codec or "utf-8", errors="replace")
    texte = texte[1:] if texte.startswith("\ufeff") else texte
    fins, style_fins, sauts = fins_de_ligne(texte)
    nb_lignes = sauts + (1 if texte and not texte.endswith(("\n", "\r")) else 0)
    longueurs = [len(ligne) for ligne in _FINS.split(texte)]
    plus_longue = max(longueurs, default=0)
    rang = longueurs.index(plus_longue) + 1 if longueurs else 0
    non_ascii = 0 if texte.isascii() else sum(map(len, re.findall(r"[^\x00-\x7f]+", texte)))
    illisibles = texte.count("\ufffd")
    tabs = len(re.findall(r"^\t", texte, re.M))
    espaces = len(re.findall(r"^ {2,}", texte, re.M))
    indentation = ("tabulations" if tabs and not espaces else "espaces" if espaces and not tabs
                   else f"mixte : {milliers(tabs)} ligne(s) par tabulation, {milliers(espaces)} par espaces"
                   if tabs and espaces else "")
    lignes: list[tuple[str, Cellule]] = [
        ("Encodage", sig.detail or sig.codec),
        ("Fins de ligne", (fins, style_fins)),
        ("Lignes", milliers(nb_lignes)),
        ("Mots", milliers(len(texte.split()))),
        ("Caractères", milliers(len(texte)) + (f" dont {milliers(non_ascii)} non ASCII" if non_ascii else "")),
        ("Ligne la plus longue", f"{pluriel(plus_longue, 'caractère')} (ligne {milliers(rang)})" if texte else ""),
        ("Indentation", indentation),
        ("Saut de ligne final", ("oui" if texte.endswith(("\n", "\r")) else "non") if texte else ""),
    ]
    if sig.code == "script":
        lignes.insert(0, ("Interpréteur", texte.split("\n", 1)[0][2:].strip()))
    if sig.code in ("xml", "svg"):
        m = re.search(r"<(?![?!])([A-Za-z_][\w:.\-]*)", texte[:65536])
        lignes.append(("Élément racine", f"<{m.group(1)}>" if m else ""))
    if sig.code == "html":
        m = re.search(r"<title[^>]*>(.*?)</title>", texte[:262144], re.I | re.S)
        lignes.append(("Titre de la page", " ".join(m.group(1).split())[:200] if m else ""))
    alertes: list[tuple[str, str]] = []
    if illisibles:
        lignes.append(("Caractères illisibles", (f"[!] {milliers(illisibles)} (encodage incohérent)", "warn")))
    note = f"{taille_texte(limite)} premiers analysés" if partiel else ""
    tables = [champs("TEXTE", lignes, note=note)]
    if sig.code == "json":
        t, a = table_json(texte, partiel)
        tables.append(t)
        alertes += a
    elif sig.code == "jsonl":
        t, a = table_jsonl(texte)
        tables.append(t)
        alertes += a
    elif sig.code == "csv":
        ts, a = tables_csv(texte, chemin.suffix.lower(), partiel)
        tables += ts
        alertes += a
    resume = f"{pluriel(nb_lignes, 'ligne')}, {pluriel(len(texte.split()), 'mot')}, {sig.detail or sig.codec}"
    return Contenu(tables, alertes, resume, "Analyse du texte")

# ====================================================================
# ANALYSE DU CONTENU : archives ZIP, TAR, GZIP
# ====================================================================


def chemin_dangereux(nom: str) -> bool:
    """Zip Slip : un chemin absolu ou qui remonte (..) s'extrairait hors du dossier choisi."""
    n = nom.replace("\\", "/")
    return n.startswith("/") or bool(re.match(r"^[A-Za-z]:", n)) or ".." in n.split("/")


def taux(brut: int, compresse: int) -> str:
    if not brut:
        return "-"
    if not compresse:
        return "infini"
    return f"gain {pourcent(1 - compresse / brut)} (x{virgule(brut / compresse, 1)})"


def _top(entrees: Sequence[tuple[int, int, str]], titre: str, avec_compresse: bool) -> Table:
    lignes: list[list[Cellule]] = []
    for k, (brut, comp, nom) in enumerate(entrees, 1):
        ligne: list[Cellule] = [str(k), nom, taille_texte(brut)]
        if avec_compresse:
            ligne += [taille_texte(comp), pourcent(1 - comp / brut) if brut else "-"]
        lignes.append(ligne)
    cols = [Colonne("#", ">", mini=1), Colonne("Fichier", souple=True, mini=12), Colonne("Taille", ">", mini=6)]
    if avec_compresse:
        cols += [Colonne("Compressé", ">", mini=6), Colonne("Gain", ">", mini=5)]
    return Table(titre, lignes, cols, vide="aucun fichier")


def _table_dangers(noms: Sequence[str], titre: str) -> Table:
    return Table(titre, [[str(k), (n, "err")] for k, n in enumerate(noms[:TOP_ARCHIVE], 1)],
                 [Colonne("#", ">", mini=1), Colonne("Chemin dans l'archive", souple=True, mini=12)],
                 note=f"{len(noms)} au total" if len(noms) > TOP_ARCHIVE else "")


def _alerte_ratio(brut: int, compresse: int, alertes: list[tuple[str, str]]) -> Cellule:
    texte = taux(brut, compresse)
    if brut >= RATIO_SUSPECT_MIN and (not compresse or brut / compresse > RATIO_SUSPECT):
        alertes.append(("warn", f"taux de compression suspect (x{virgule(brut / max(compresse, 1), 0)}) : "
                                "bombe de décompression possible"))
        return f"{texte}  [!] suspect (bombe ?)", "warn"
    return texte


def meta_ooxml(z: zipfile.ZipFile) -> list[tuple[str, Cellule]]:
    """Titre / auteur d'un document Office, lus dans docProps/core.xml (sans l'extraire)."""
    try:
        with z.open("docProps/core.xml") as fh:
            xml = fh.read(65536).decode("utf-8", "replace")
    except (KeyError, OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error):
        return []
    res: list[tuple[str, Cellule]] = []
    for balise, nom in (("dc:title", "Titre"), ("dc:creator", "Auteur"), ("cp:lastModifiedBy", "Modifié par"),
                        ("dcterms:created", "Créé le (document)"), ("dcterms:modified", "Modifié le (document)")):
        m = re.search(rf"<{balise}[^>]*>([^<]*)</{balise}>", xml)
        if m and m.group(1).strip():
            res.append((nom, m.group(1).strip()[:200]))
    return res


def analyser_zip(chemin: Path, sig: Signature, taille: int) -> Contenu:
    alertes: list[tuple[str, str]] = []
    with zipfile.ZipFile(chemin) as z:
        infos = z.infolist()
        fichiers = [i for i in infos if not i.is_dir()]
        dossiers = {i.filename.rstrip("/") for i in infos if i.is_dir()}
        for i in fichiers:                                  # dossiers implicites (a/b/c.txt => a, a/b)
            if chemin_dangereux(i.filename):
                continue
            parties = i.filename.replace("\\", "/").split("/")[:-1]
            dossiers.update("/".join(parties[:k]) for k in range(1, len(parties) + 1))
        dossiers.discard("")
        brut = sum(i.file_size for i in fichiers)
        compresse = sum(i.compress_size for i in fichiers)
        chiffres = sum(1 for i in fichiers if i.flag_bits & 0x1)
        dangereux = [i.filename for i in infos if chemin_dangereux(i.filename)]
        liens = [i.filename for i in infos if stat.S_ISLNK(i.external_attr >> 16)]
        methodes = Counter({0: "stockés", 8: "Deflate", 12: "BZIP2", 14: "LZMA", 93: "Zstandard",
                            99: "AES"}.get(i.compress_type, f"méthode {i.compress_type}") for i in fichiers)
        commentaire = z.comment.decode("utf-8", "replace").strip()
        meta = meta_ooxml(z) if sig.code in ("docx", "xlsx", "pptx") else []
    lignes: list[tuple[str, Cellule]] = [
        ("Format", sig.complet()),
        ("Contenu", f"{pluriel(len(fichiers), 'fichier')}, {pluriel(len(dossiers), 'dossier')}"),
        ("Taille décompressée", taille_complete(brut)),
        ("Taille compressée", f"{taille_complete(compresse)} (fichier : {taille_texte(taille)})"),
        ("Taux de compression", _alerte_ratio(brut, compresse, alertes)),
        ("Méthodes", ", ".join(f"{m} ({n})" for m, n in methodes.most_common())),
    ]
    if chiffres:
        lignes.append(("Chiffrement", (f"[!] {pluriel(chiffres, 'fichier')} protégé(s) par mot de passe", "warn")))
    if dangereux:
        msg = f"{pluriel(len(dangereux), 'chemin dangereux', 'chemins dangereux')} (Zip Slip : absolu ou ..)"
        lignes.append(("Chemins", (f"[!] {msg}", "err")))
        alertes.append(("err", msg))
    else:
        lignes.append(("Chemins", ("[OK] aucun chemin absolu ni remontant (..)", "ok")))
    if liens:
        msg = f"{pluriel(len(liens), 'lien symbolique', 'liens symboliques')} dans l'archive"
        lignes.append(("Liens symboliques", (f"[!] {msg}", "warn")))
        alertes.append(("warn", msg))
    lignes += meta
    lignes.append(("Commentaire", commentaire[:300]))
    top = heapq.nlargest(TOP_ARCHIVE, ((i.file_size, i.compress_size, i.filename) for i in fichiers))
    tables = [champs("ARCHIVE ZIP" if sig.code == "zip" else f"ARCHIVE ({sig.court})", lignes),
              _top(top, "TOP DES PLUS GROS FICHIERS", True)]
    if dangereux:
        tables.append(_table_dangers(dangereux, "[!] CHEMINS DANGEREUX (ZIP SLIP)"))
    auteur = next((propre(_texte(v)) for k, v in meta if k == "Auteur"), "")
    return Contenu(tables, alertes, f"{pluriel(len(fichiers), 'fichier')}, {taux(brut, compresse)}",
                   "Analyse de l'archive", auteur)


def analyser_tar(chemin: Path, sig: Signature, taille: int, rapide: bool) -> Contenu:  # noqa: PLR0912, PLR0915
    if rapide and taille > SEUIL_RAPIDE and sig.code != "tar":
        return Contenu([champs("ARCHIVE TAR", [("Format", sig.complet()), (
            "Contenu", ("[--] non listé en mode rapide (il faudrait tout décompresser)", "dim"))])],
            [], "non listée (mode rapide)", "Analyse de l'archive")
    alertes: list[tuple[str, str]] = []
    nb_fichiers = nb_dossiers = nb_liens = nb_speciaux = 0
    brut = 0
    dangereux: list[str] = []
    setuid: list[str] = []
    top: list[tuple[int, int, str]] = []
    incomplete = ""
    try:
        with tarfile.open(chemin, "r:*") as tf:
            for k, m in enumerate(tf):
                if k >= MEMBRES_TAR_MAX:
                    incomplete = f"arrêt après {milliers(MEMBRES_TAR_MAX)} entrées"
                    break
                if m.isdir():
                    nb_dossiers += 1
                elif m.issym() or m.islnk():
                    nb_liens += 1
                    if chemin_dangereux(m.linkname) and m.issym():
                        dangereux.append(f"{m.name} -> {m.linkname}")
                elif m.isfile():
                    nb_fichiers += 1
                    brut += m.size
                    item = (m.size, 0, m.name)
                    if len(top) < TOP_ARCHIVE:
                        heapq.heappush(top, item)
                    else:
                        heapq.heappushpop(top, item)
                    if m.mode & 0o6000:
                        setuid.append(m.name)
                else:
                    nb_speciaux += 1
                if chemin_dangereux(m.name):
                    dangereux.append(m.name)
                if k % 1000 == 999:
                    tf.members = []  # type: ignore[attr-defined]  # mémoire constante (très grosses archives)
    except (tarfile.TarError, EOFError, OSError, zlib.error, lzma.LZMAError, ValueError) as e:
        incomplete = f"archive tronquée ou abîmée : {e}"
    lignes: list[tuple[str, Cellule]] = [
        ("Format", sig.complet()),
        ("Contenu", f"{pluriel(nb_fichiers, 'fichier')}, {pluriel(nb_dossiers, 'dossier')}"
                    + (f", {pluriel(nb_liens, 'lien')}" if nb_liens else "")),
        ("Taille décompressée", taille_complete(brut)),
        ("Taille de l'archive", taille_complete(taille)),
        ("Taux de compression", _alerte_ratio(brut, taille, alertes) if sig.code != "tar" else "sans compression"),
    ]
    if nb_speciaux:
        lignes.append(("Fichiers spéciaux", (f"[!] {nb_speciaux} périphérique(s) ou tube(s)", "warn")))
        alertes.append(("warn", f"{nb_speciaux} fichier(s) spécial(aux) (périphérique, tube) dans l'archive"))
    if setuid:
        lignes.append(("Droits spéciaux", (f"[!] {len(setuid)} fichier(s) setuid/setgid", "warn")))
        alertes.append(("warn", f"{len(setuid)} fichier(s) setuid/setgid dans l'archive"))
    if dangereux:
        msg = f"{pluriel(len(dangereux), 'chemin dangereux', 'chemins dangereux')} (absolu, .. ou lien sortant)"
        lignes.append(("Chemins", (f"[!] {msg}", "err")))
        alertes.append(("err", msg))
    else:
        lignes.append(("Chemins", ("[OK] aucun chemin absolu ni remontant (..)", "ok")))
    if incomplete:
        lignes.append(("Lecture", (f"[!] {incomplete}", "warn")))
        alertes.append(("warn", propre(incomplete)))
    tables = [champs("ARCHIVE TAR", lignes), _top(sorted(top, reverse=True), "TOP DES PLUS GROS FICHIERS", False)]
    if dangereux:
        tables.append(_table_dangers(dangereux, "[!] CHEMINS DANGEREUX"))
    return Contenu(tables, alertes, f"{pluriel(nb_fichiers, 'fichier')}, {taille_texte(brut)} décompressés",
                   "Analyse de l'archive")


def analyser_gzip(chemin: Path, taille: int) -> Contenu:
    with open(chemin, "rb") as f:
        tete = f.read(4096)
        f.seek(max(0, taille - 4))
        fin = f.read(4)
    drapeaux, horodatage = tete[3], _u("<I", tete, 4)
    nom = ""
    if drapeaux & 0x08:                                    # FNAME : nom d'origine, terminé par un octet nul
        pos = 10 + (2 + _u("<H", tete, 10) if drapeaux & 0x04 else 0)
        nom = tete[pos:].split(b"\x00", 1)[0].decode("latin-1")
    brut = _u("<I", fin, 0) if len(fin) == 4 else 0
    alertes: list[tuple[str, str]] = []
    lignes: list[tuple[str, Cellule]] = [
        ("Nom d'origine", nom), ("Date d'origine", date_texte(horodatage) if horodatage else ""),
        ("Taille décompressée", taille_complete(brut) + (" (modulo 4 Gio)" if taille > 2 ** 32 // 8 else "")),
        ("Taux de compression", _alerte_ratio(brut, taille, alertes))]
    return Contenu([champs("FICHIER COMPRESSÉ GZIP", lignes)], alertes, taux(brut, taille), "Analyse du GZIP")

# ====================================================================
# ANALYSE DU CONTENU : images (en-têtes binaires, sans Pillow)
# ====================================================================


@dataclass
class InfosImage:
    format: str
    largeur: int = 0
    hauteur: int = 0
    profondeur: str = ""
    couleurs: str = ""
    transparence: str = ""
    animation: str = ""
    balayage: str = ""          # entrelacé / progressif
    resolution: str = ""
    orientation_exif: int = 0
    appareil: str = ""
    artiste: str = ""
    copyright: str = ""
    date_prise: str = ""
    extra: list[tuple[str, str]] = field(default_factory=list)


COULEURS_PNG = {0: "niveaux de gris", 2: "RVB", 3: "palette indexée", 4: "niveaux de gris + alpha", 6: "RVBA"}
ORIENTATIONS_EXIF = {1: "normale", 2: "miroir horizontal", 3: "retournée (180°)", 4: "miroir vertical",
                     5: "miroir + rotation 90°", 6: "à pivoter de 90° (sens horaire)",
                     7: "miroir + rotation 270°", 8: "à pivoter de 270° (sens horaire)"}


def image_png(e: bytes) -> InfosImage:
    largeur_, hauteur, bits, couleur, _, _, entrelace = struct.unpack_from(">IIBBBBB", e, 16)
    infos = InfosImage("PNG", largeur_, hauteur, f"{bits} bits par canal", COULEURS_PNG.get(couleur, "?"),
                       balayage="entrelacé (Adam7)" if entrelace else "")
    pos, morceaux = 8, set()
    while pos + 8 <= len(e):
        n, sorte = _u(">I", e, pos), e[pos + 4:pos + 8]
        morceaux.add(sorte)
        if sorte == b"pHYs" and pos + 17 <= len(e) and e[pos + 16] == 1:
            infos.resolution = f"{round(_u('>I', e, pos + 8) * 0.0254)} ppp"
        if sorte == b"acTL" and pos + 12 <= len(e):
            infos.animation = f"oui (APNG, {pluriel(_u('>I', e, pos + 8), 'image')})"
        if sorte in (b"IDAT", b"IEND"):
            break
        pos += 12 + n
    infos.transparence = ("canal alpha" if couleur in (4, 6) else "couleur transparente (tRNS)"
                          if b"tRNS" in morceaux else "non")
    if b"iCCP" in morceaux:
        infos.extra.append(("Profil de couleur", "ICC intégré"))
    return infos


def lire_exif(t: bytes) -> dict[str, Any]:
    """Quelques balises EXIF (orientation, appareil, date) lues dans le bloc TIFF, bornes vérifiées."""
    if t[:2] == b"II":
        bo = "<"
    elif t[:2] == b"MM":
        bo = ">"
    else:
        return {}

    def ifd(pos: int) -> dict[int, Any]:
        sortie: dict[int, Any] = {}
        if pos <= 0 or pos + 2 > len(t):
            return sortie
        for k in range(min(_u(bo + "H", t, pos), 512)):
            ent = pos + 2 + 12 * k
            if ent + 12 > len(t):
                break
            balise, sorte, nb = struct.unpack_from(bo + "HHI", t, ent)
            if sorte == 3:
                sortie[balise] = _u(bo + "H", t, ent + 8)
            elif sorte == 4:
                sortie[balise] = _u(bo + "I", t, ent + 8)
            elif sorte == 2:
                debut = ent + 8 if nb <= 4 else _u(bo + "I", t, ent + 8)
                sortie[balise] = t[debut:debut + min(nb, 256)].split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        return sortie

    try:
        if _u(bo + "H", t, 2) != 42:
            return {}
        ifd0 = ifd(_u(bo + "I", t, 4))
        sous = ifd(ifd0[0x8769]) if isinstance(ifd0.get(0x8769), int) else {}
    except struct.error:
        return {}
    return {"orientation": ifd0.get(0x0112), "marque": ifd0.get(0x010F), "modele": ifd0.get(0x0110),
            "artiste": ifd0.get(0x013B), "copyright": ifd0.get(0x8298),
            "date": sous.get(0x9003) or ifd0.get(0x0132)}


def image_jpeg(f: BinaryIO, limite: int = 16 * BLOC) -> InfosImage:  # noqa: PLR0912, PLR0915
    infos = InfosImage("JPEG")
    f.seek(2)
    while f.tell() < limite:
        b = f.read(1)
        if not b:
            break
        if b != b"\xff":
            continue
        m = f.read(1)
        while m == b"\xff":
            m = f.read(1)
        if not m:
            break
        marqueur = m[0]
        if marqueur in (0xD8, 0x01, 0x00) or 0xD0 <= marqueur <= 0xD7:
            continue
        if marqueur in (0xD9, 0xDA):
            break
        brut = f.read(2)
        if len(brut) < 2:
            break
        n = _u(">H", brut, 0) - 2
        if n < 0:
            break
        if 0xC0 <= marqueur <= 0xCF and marqueur not in (0xC4, 0xC8, 0xCC):
            seg = f.read(min(n, 6))
            if len(seg) == 6:
                precision, infos.hauteur, infos.largeur, composantes = struct.unpack(">BHHB", seg)
                infos.profondeur = f"{precision} bits par canal"
                infos.couleurs = {1: "niveaux de gris", 3: "YCbCr (couleur)", 4: "CMJN"}.get(composantes,
                                                                                         f"{composantes} canaux")
                infos.balayage = "progressif" if marqueur in (0xC2, 0xC6, 0xCA, 0xCE) else "séquentiel (baseline)"
            break
        seg = f.read(min(n, 256 * 1024))
        if marqueur == 0xE1 and seg.startswith(b"Exif\x00\x00"):
            exif = lire_exif(seg[6:])
            infos.orientation_exif = exif.get("orientation") or 0
            infos.appareil = " ".join(x for x in (exif.get("marque"), exif.get("modele")) if x)
            date = str(exif.get("date") or "")
            if re.match(r"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d", date):
                date = f"{date[8:10]}/{date[5:7]}/{date[:4]} {date[11:19]}"
            infos.date_prise = date
            infos.artiste = propre(exif.get("artiste") or "")
            infos.copyright = propre(exif.get("copyright") or "")
        elif marqueur == 0xE0 and seg.startswith(b"JFIF\x00") and len(seg) >= 12:
            unite, densite = seg[7], _u(">H", seg, 8)
            if unite in (1, 2) and densite > 1:
                infos.resolution = f"{round(densite * (2.54 if unite == 2 else 1))} ppp"
        elif marqueur == 0xE2 and seg.startswith(b"ICC_PROFILE"):
            infos.extra.append(("Profil de couleur", "ICC intégré"))
        if len(seg) < n:
            f.seek(n - len(seg), 1)
    infos.transparence = "non (le JPEG n'en gère pas)"
    return infos


def image_gif(f: BinaryIO, e: bytes) -> InfosImage:
    largeur_, hauteur, paquet = struct.unpack_from("<HHB", e, 6)
    infos = InfosImage(f"GIF ({e[3:6].decode('ascii', 'replace')})", largeur_, hauteur,
                       f"{(paquet & 0x07) + 1} bits (palette de {2 ** ((paquet & 0x07) + 1)} couleurs)",
                       "palette indexée")
    images, transparente, boucle = 0, False, False
    f.seek(13 + (3 * 2 ** ((paquet & 0x07) + 1) if paquet & 0x80 else 0))

    def sauter_blocs() -> bool:
        while True:
            n = f.read(1)
            if not n:
                return False
            if n[0] == 0:
                return True
            f.seek(n[0], 1)

    while f.tell() < GIF_MAX:
        b = f.read(1)
        if not b or b == b"\x3b":
            break
        if b == b"\x21":
            etiquette = f.read(1)
            if etiquette == b"\xf9":
                bloc = f.read(6)
                transparente = transparente or (len(bloc) >= 2 and bool(bloc[1] & 0x01))
                f.seek(-6, 1)
            elif etiquette == b"\xff":
                bloc = f.read(12)
                boucle = boucle or bloc[1:12] in (b"NETSCAPE2.0", b"ANIMEXTS1.0")
                f.seek(-12, 1)
            if not sauter_blocs():
                break
        elif b == b"\x2c":
            images += 1
            desc = f.read(9)
            if len(desc) < 9:
                break
            if desc[8] & 0x80:
                f.seek(3 * 2 ** ((desc[8] & 0x07) + 1), 1)
            f.read(1)
            if not sauter_blocs():
                break
        else:
            break
    infos.transparence = "couleur transparente" if transparente else "non"
    infos.animation = (f"oui ({pluriel(images, 'image')}{', en boucle' if boucle else ''})" if images > 1
                       else "non (image fixe)")
    return infos


def image_bmp(e: bytes) -> InfosImage:
    dib = _u("<I", e, 14)
    if dib == 12:
        largeur_, hauteur, bits = _u("<H", e, 18), _u("<H", e, 20), _u("<H", e, 24)
        compression = 0
    else:
        largeur_, hauteur, bits, compression = _u("<i", e, 18), _u("<i", e, 22), _u("<H", e, 28), _u("<I", e, 30)
    infos = InfosImage("BMP", abs(largeur_), abs(hauteur), f"{bits} bits par pixel",
                       "palette indexée" if bits <= 8 else "RVB" if bits < 32 else "RVB(A)")
    infos.balayage = "de haut en bas" if hauteur < 0 else "de bas en haut (habituel)"
    alpha = bits == 32 and dib >= 56 and compression in (3, 6) and len(e) >= 58 and _u("<I", e, 54) != 0
    infos.transparence = "canal alpha" if alpha else "non"
    infos.extra.append(("Compression", {0: "aucune", 1: "RLE 8 bits", 2: "RLE 4 bits", 3: "champs de bits",
                                        4: "JPEG", 5: "PNG", 6: "champs de bits + alpha"}.get(compression, "?")))
    return infos


def image_webp(e: bytes) -> InfosImage:
    morceau = e[12:16]
    if morceau == b"VP8X":
        drapeaux = e[20]
        infos = InfosImage("WebP (étendu)", 1 + int.from_bytes(e[24:27], "little"),
                           1 + int.from_bytes(e[27:30], "little"))
        infos.transparence = "canal alpha" if drapeaux & 0x10 else "non"
        infos.animation = "oui" if drapeaux & 0x02 else "non"
        if drapeaux & 0x08:
            infos.extra.append(("EXIF", "présent"))
    elif morceau == b"VP8L":
        bits = _u("<I", e, 21)
        infos = InfosImage("WebP sans perte (VP8L)", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        infos.transparence = "canal alpha" if (bits >> 28) & 1 else "non"
    else:
        infos = InfosImage("WebP avec perte (VP8)", _u("<H", e, 26) & 0x3FFF, _u("<H", e, 28) & 0x3FFF)
        infos.transparence = "non"
    infos.profondeur = "8 bits par canal"
    return infos


def image_ico(e: bytes) -> InfosImage:
    n = _u("<H", e, 4)
    tailles = []
    for k in range(min(n, 64)):
        pos = 6 + 16 * k
        if pos + 16 > len(e):
            break
        tailles.append((e[pos] or 256, e[pos + 1] or 256, _u("<H", e, pos + 6)))
    grande = max(tailles, default=(0, 0, 0))
    infos = InfosImage(f"ICO ({pluriel(n, 'image')})", grande[0], grande[1],
                       f"{grande[2]} bits par pixel" if grande[2] else "")
    infos.extra.append(("Tailles incluses", ", ".join(f"{w}x{h}" for w, h, _ in sorted(set(tailles))[:12])))
    return infos


def orientation(largeur_: int, hauteur: int) -> str:
    if largeur_ == hauteur:
        return "carrée"
    return "paysage" if largeur_ > hauteur else "portrait"


def proportions(largeur_: int, hauteur: int) -> str:
    g = math.gcd(largeur_, hauteur)
    a, b = largeur_ // g, hauteur // g
    return f"{a}:{b}" if a <= 32 and b <= 32 else f"{virgule(largeur_ / hauteur, 2)}:1"


def analyser_image(chemin: Path, sig: Signature, e: bytes) -> Contenu:
    if sig.code == "png":
        infos = image_png(e)
    elif sig.code == "jpeg":
        with open(chemin, "rb") as f:
            infos = image_jpeg(f)
    elif sig.code == "gif":
        with open(chemin, "rb") as f:
            infos = image_gif(f, e)
    elif sig.code == "bmp":
        infos = image_bmp(e)
    elif sig.code == "webp":
        infos = image_webp(e)
    else:
        infos = image_ico(e)
    alertes: list[tuple[str, str]] = []
    l_, h_ = infos.largeur, infos.hauteur
    pivotee = infos.orientation_exif in (5, 6, 7, 8)
    l_aff, h_aff = (h_, l_) if pivotee else (l_, h_)
    mpx = l_ * h_ / 1e6
    lignes: list[tuple[str, Cellule]] = [("Format", infos.format)]
    if l_ and h_:
        lignes += [("Dimensions", f"{milliers(l_)} x {milliers(h_)} px"),
                   ("Mégapixels", f"{virgule(mpx, 2)} Mpx"),
                   ("Orientation", orientation(l_aff, h_aff) + (f" (affichée {milliers(l_aff)} x {milliers(h_aff)}"
                                                                 " après rotation EXIF)" if pivotee else "")),
                   ("Proportions", proportions(l_, h_))]
        if mpx > MEGAPIXELS_SUSPECTS:
            lignes.append(("Taille démesurée", ("[!] bombe de décompression possible", "warn")))
            alertes.append(("warn", f"image démesurée ({virgule(mpx, 0)} Mpx) : bombe de décompression possible"))
    else:
        lignes.append(("Dimensions", ("[!] illisibles (en-tête incomplet)", "warn")))
    lignes += [("Profondeur", infos.profondeur), ("Couleurs", infos.couleurs), ("Transparence", infos.transparence),
               ("Animation", infos.animation), ("Balayage", infos.balayage), ("Résolution", infos.resolution),
               ("Orientation EXIF", ORIENTATIONS_EXIF.get(infos.orientation_exif, "")),
               ("Appareil photo", infos.appareil), ("Prise de vue le", infos.date_prise),
               ("Artiste (EXIF)", infos.artiste), ("Copyright (EXIF)", infos.copyright)]
    lignes += infos.extra
    resume = f"{l_} x {h_} px, {virgule(mpx, 2)} Mpx" if l_ and h_ else "dimensions illisibles"
    auteur = (infos.artiste or (f"© {infos.copyright}" if infos.copyright else "")
              or (f"{infos.appareil} (appareil photo)" if infos.appareil else ""))
    return Contenu([champs("IMAGE", lignes)], alertes, resume, "Analyse de l'image", auteur)

# ====================================================================
# ANALYSE DU CONTENU : base SQLite (lecture seule, immuable)
# ====================================================================


def entete_sqlite(e: bytes) -> list[tuple[str, Cellule]]:
    page = _u(">H", e, 16)
    page = 65536 if page == 1 else page
    pages = _u(">I", e, 28)
    version = _u(">I", e, 96)
    encodage = {1: "UTF-8", 2: "UTF-16 LE", 3: "UTF-16 BE"}.get(_u(">I", e, 56), "?")
    journal = {1: "classique (rollback)", 2: "WAL"}.get(e[18], "?")
    return [("Version SQLite", f"{version // 1_000_000}.{version // 1000 % 1000}.{version % 1000}" if version else ""),
            ("Encodage du texte", encodage),
            ("Taille de page", taille_texte(page)),
            ("Pages", f"{milliers(pages)} ({taille_texte(pages * page)})" if pages else ""),
            ("Journal", journal),
            ("Version utilisateur", str(_u(">I", e, 60)) if _u(">I", e, 60) else ""),
            ("Identifiant d'application", f"0x{_u('>I', e, 68):08X}" if _u(">I", e, 68) else "")]


def ouvrir_sqlite(chemin: Path) -> sqlite3.Connection:
    """Lecture seule garantie : immutable=1 (aucun verrou, aucun fichier -wal/-shm créé), sinon mode=ro."""
    uri = chemin.resolve().as_uri()
    try:
        con = sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True, timeout=1)
        con.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.Error:
        con = sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=1)
    with contextlib.suppress(sqlite3.Error):
        con.execute("PRAGMA query_only = ON")
        con.execute("PRAGMA trusted_schema = OFF")
    return con


def _ident(nom: str) -> str:
    return '"' + nom.replace('"', '""') + '"'


def analyser_sqlite(chemin: Path, e: bytes) -> Contenu:
    lignes = entete_sqlite(e)
    alertes: list[tuple[str, str]] = []
    rangees: list[list[Cellule]] = []
    total = 0
    con = ouvrir_sqlite(chemin)
    try:
        objets = con.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                             "ORDER BY type, name").fetchall()
        sortes = Counter(t for t, _ in objets)
        tables = [str(n) for t, n in objets if t == "table"]
        limite = [0.0]
        con.set_progress_handler(lambda: int(time.monotonic() > limite[0]), 20_000)
        for nom in tables[:TABLES_SQLITE_MAX]:
            try:
                colonnes = len(con.execute(f"PRAGMA table_info({_ident(nom)})").fetchall())
            except sqlite3.Error:
                colonnes = 0
            limite[0] = time.monotonic() + DELAI_SQLITE
            try:
                n = int(con.execute(f"SELECT count(*) FROM {_ident(nom)}").fetchone()[0])
                total += n
                compte: Cellule = milliers(n)
            except sqlite3.OperationalError as err:
                compte = ("> délai", "warn") if "interrupt" in str(err) else ("illisible", "warn")
            rangees.append([nom, str(colonnes) if colonnes else "-", compte])
    finally:
        con.close()
    lignes += [("Tables", str(sortes.get("table", 0))), ("Vues", str(sortes.get("view", 0))),
               ("Index", str(sortes.get("index", 0))), ("Déclencheurs", str(sortes.get("trigger", 0)))]
    if Path(f"{chemin}-wal").exists():
        lignes.append(("Journal WAL", ("[!] fichier -wal présent : ses modifications récentes ne sont pas lues",
                                       "warn")))
    lignes.append(("Accès", ("[OK] lecture seule immuable : la base n'est jamais modifiée", "ok")))
    note = f"{TABLES_SQLITE_MAX} premières sur {len(tables)}" if len(tables) > TABLES_SQLITE_MAX else ""
    cols = [Colonne("Table", souple=True, mini=10), Colonne("Colonnes", ">", mini=8), Colonne("Lignes", ">", mini=8)]
    pied: list[Cellule] = [f"TOTAL : {pluriel(len(tables), 'table')}", "", milliers(total)]
    return Contenu([champs("BASE SQLITE", lignes),
                    Table(f"TABLES ({len(tables)})", rangees, cols, note=note, pied=pied if rangees else None,
                          vide="aucune table")],
                   alertes, f"{pluriel(len(tables), 'table')}, {pluriel(total, 'ligne')}", "Analyse de la base")

# ====================================================================
# ANALYSE DU CONTENU : PDF
# ====================================================================

_ECHAPPEMENTS_PDF = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")",
                     b"\\": b"\\"}


def chaine_pdf(brut: bytes) -> str:
    """(Texte littéral) ou <hexadécimal>, en PDFDocEncoding (~Latin-1) ou UTF-16BE avec BOM."""
    if brut.startswith(b"<"):
        chiffres = re.sub(rb"[^0-9A-Fa-f]", b"", brut)
        data = bytes.fromhex((chiffres + b"0" * (len(chiffres) % 2)).decode())
    else:
        corps, tampon, k = brut[1:-1], bytearray(), 0
        while k < len(corps):
            c = corps[k:k + 1]
            if c == b"\\" and k + 1 < len(corps):
                suivant = corps[k + 1:k + 2]
                m = re.match(rb"[0-7]{1,3}", corps[k + 1:k + 4])
                if m:
                    tampon.append(int(m.group(), 8) & 0xFF)
                    k += 1 + len(m.group())
                    continue
                tampon += _ECHAPPEMENTS_PDF.get(suivant, b"" if suivant in b"\r\n" else suivant)
                k += 2
                continue
            tampon += c
            k += 1
        data = bytes(tampon)
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    return bytes(data).decode("latin-1")


def date_pdf(texte: str) -> str:
    m = re.match(r"D:(\d{4})(\d\d)?(\d\d)?(\d\d)?(\d\d)?(\d\d)?", texte)
    if not m:
        return texte
    a, mo, j, h, mi, s = (g or "00" for g in m.groups())
    return f"{j}/{mo}/{a} {h}:{mi}:{s}"


def analyser_pdf(chemin: Path, taille: int, rapide: bool) -> Contenu:
    limite = PDF_MAX_RAPIDE if rapide else PDF_MAX
    with open(chemin, "rb") as f:
        if taille <= limite:
            data, partiel = f.read(), False
        else:
            tete = f.read(limite // 2)
            f.seek(taille - limite // 2)
            data, partiel = tete + b"\n" + f.read(), True
    m = re.search(rb"%PDF-(\d\.\d)", data[:1024])
    version = m.group(1).decode() if m else "?"
    m2 = re.search(rb"/Version\s*/(\d\.\d)", data)
    if m2 and m2.group(1).decode() > version:
        version = f"{m2.group(1).decode()} (déclarée dans le catalogue)"
    objets_page = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))
    comptes = []
    for arbre in re.finditer(rb"/Type\s*/Pages(?![a-zA-Z])", data):
        fenetre = data[max(0, arbre.start() - 512):arbre.end() + 512]
        comptes += [int(c) for c in re.findall(rb"/Count\s+(\d+)", fenetre)]
    pages = max([objets_page, *comptes])
    chiffre = re.search(rb"/Encrypt\s*(?:\d+\s+\d+\s+R|<<)", data) is not None
    flux_objets = b"/ObjStm" in data
    lignes: list[tuple[str, Cellule]] = [
        ("Version PDF", version),
        ("Pages (estimation)", (milliers(pages) if pages else "inconnu (structure compressée)")
         + (" - objets compressés (/ObjStm)" if flux_objets and not comptes else "")),
        ("Chiffrement", ("[!] oui (/Encrypt) : protégé ou restreint", "warn") if chiffre else ("non", "ok")),
    ]
    meta_pdf: dict[str, str] = {}
    for cle, nom in (("Title", "Titre"), ("Author", "Auteur"), ("Subject", "Sujet"), ("Creator", "Créé avec"),
                     ("Producer", "Producteur"), ("CreationDate", "Créé le"), ("ModDate", "Modifié le")):
        trouves = re.findall(rb"/" + cle.encode() + rb"\s*(\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>)", data, re.S)
        if trouves:
            if chiffre:
                lignes.append((nom, ("(chiffré)", "dim")))
                continue
            valeur = propre(chaine_pdf(trouves[-1])).strip()
            lignes.append((nom, date_pdf(valeur) if "Date" in cle else valeur[:200]))
            if cle in ("Author", "Creator") and valeur:
                meta_pdf[cle] = valeur[:200]
    alertes: list[tuple[str, str]] = []
    revisions = data.count(b"%%EOF")
    lignes += [("Optimisé pour le web", "oui (linéarisé)" if b"/Linearized" in data[:4096] else ""),
               ("Révisions", f"{revisions} (modifié après création)" if revisions > 1 else ""),
               ("Formulaire", "oui (AcroForm)" if b"/AcroForm" in data else ""),
               ("Fichiers joints", "oui (/EmbeddedFile)" if b"/EmbeddedFile" in data else "")]
    if re.search(rb"/(?:JavaScript|JS)(?![a-zA-Z])", data):
        lignes.append(("JavaScript", ("[!] présent : peut s'exécuter à l'ouverture", "warn")))
        alertes.append(("warn", "PDF contenant du JavaScript"))
    if re.search(rb"/Launch(?![a-zA-Z])", data):
        lignes.append(("Action /Launch", ("[!] présente : peut lancer un programme", "err")))
        alertes.append(("err", "PDF avec action /Launch (lancement de programme)"))
    if b"/OpenAction" in data:
        lignes.append(("Action à l'ouverture", "oui (/OpenAction)"))
    note = f"début et fin analysés ({taille_texte(limite)})" if partiel else ""
    auteur = meta_pdf.get("Author") or (f"{meta_pdf['Creator']} (créateur)" if "Creator" in meta_pdf else "")
    return Contenu([champs("DOCUMENT PDF", lignes, note=note)], alertes,
                   f"PDF {version.split(' ')[0]}, {pluriel(pages, 'page')}" + (", chiffré" if chiffre else ""),
                   "Analyse du PDF", auteur)

# ====================================================================
# ANALYSE DU CONTENU : exécutables ELF, PE, Mach-O, classes Java
# ====================================================================

ELF_MACHINES = {3: "x86 (i386)", 0x3E: "x86_64 (AMD64)", 0x28: "ARM", 0xB7: "ARM64 (AArch64)", 0xF3: "RISC-V",
                8: "MIPS", 0x14: "PowerPC", 0x15: "PowerPC 64", 0x2B: "SPARC V9", 0x16: "IBM S/390",
                0x32: "IA-64 (Itanium)", 0x102: "LoongArch"}
ELF_TYPES = {1: "objet relogeable (.o)", 2: "exécutable", 3: "bibliothèque partagée (.so)",
             4: "image mémoire (core dump)"}
ELF_OS = {0: "System V / Linux", 3: "Linux (GNU)", 6: "Solaris", 9: "FreeBSD", 12: "OpenBSD"}
PE_MACHINES = {0x14C: "x86 (i386)", 0x8664: "x86_64 (AMD64)", 0xAA64: "ARM64", 0x1C0: "ARM", 0x1C4: "ARM (Thumb-2)",
               0x200: "IA-64 (Itanium)", 0xA641: "ARM64EC", 0x5064: "RISC-V 64"}
PE_SOUS_SYSTEMES = {1: "natif (pilote)", 2: "graphique (fenêtres)", 3: "console", 9: "Windows CE",
                    10: "application EFI", 11: "pilote EFI de démarrage", 12: "pilote EFI d'exécution",
                    14: "Xbox", 16: "application de démarrage Windows"}
MACHO_CPU = {7: "x86", 0x01000007: "x86_64", 12: "ARM", 0x0100000C: "ARM64 (Apple Silicon)",
             0x0200000C: "ARM64_32", 18: "PowerPC", 0x01000012: "PowerPC 64"}
MACHO_TYPES = {1: "objet (.o)", 2: "exécutable", 6: "bibliothèque dynamique (.dylib)", 7: "éditeur de liens",
               8: "bundle (module)", 10: "symboles de débogage (dSYM)", 11: "extension du noyau (kext)"}


def details_elf(e: bytes) -> list[tuple[str, Cellule]]:
    bits = {1: 32, 2: 64}.get(e[4], 0)
    bo = "<" if e[5] == 1 else ">"
    sorte, machine = struct.unpack_from(bo + "HH", e, 16)
    interpreteur = ""
    with contextlib.suppress(struct.error):
        if bits == 64:
            phoff, phent, phnum = _u(bo + "Q", e, 32), _u(bo + "H", e, 54), _u(bo + "H", e, 56)
        else:
            phoff, phent, phnum = _u(bo + "I", e, 28), _u(bo + "H", e, 42), _u(bo + "H", e, 44)
        for k in range(min(phnum, 64)):
            p = phoff + k * phent
            if _u(bo + "I", e, p) == 3:                    # PT_INTERP
                off = _u(bo + ("Q" if bits == 64 else "I"), e, p + (8 if bits == 64 else 4))
                n = _u(bo + ("Q" if bits == 64 else "I"), e, p + (32 if bits == 64 else 16))
                interpreteur = e[off:off + min(n, 256)].split(b"\x00", 1)[0].decode("latin-1")
                break
    nature = ELF_TYPES.get(sorte, f"type {sorte}")
    if sorte == 3 and interpreteur:
        nature = "exécutable PIE (position indépendante)"
    return [("Format", "ELF"), ("Architecture", ELF_MACHINES.get(machine, f"machine 0x{machine:X}")),
            ("Bits", f"{bits} bits" if bits else "?"), ("Boutisme", "petit-boutiste" if bo == "<" else "gros-boutiste"),
            ("Type", nature), ("Système (ABI)", ELF_OS.get(e[7], f"ABI {e[7]}")),
            ("Interpréteur", interpreteur or ("aucun (lien statique)" if sorte == 2 else ""))]


def details_pe(e: bytes) -> list[tuple[str, Cellule]]:
    pos = _u("<I", e, 0x3C)
    machine, sections, horodatage = struct.unpack_from("<HHI", e, pos + 4)
    caracteristiques = _u("<H", e, pos + 22)
    opt = pos + 24
    bits = 64 if _u("<H", e, opt) == 0x20B else 32
    lignes: list[tuple[str, Cellule]] = [
        ("Format", "PE32+" if bits == 64 else "PE32"),
        ("Architecture", PE_MACHINES.get(machine, f"machine 0x{machine:04X}")),
        ("Bits", f"{bits} bits"),
        ("Type", "bibliothèque (DLL)" if caracteristiques & 0x2000 else "exécutable (EXE)"
         if caracteristiques & 0x0002 else "objet")]
    with contextlib.suppress(struct.error):
        sous = _u("<H", e, opt + 68)
        lignes.append(("Sous-système", PE_SOUS_SYSTEMES.get(sous, f"{sous}")))
        nombre = _u("<I", e, opt + (108 if bits == 64 else 92))
        rep = opt + (112 if bits == 64 else 96)
        if nombre > 4:
            signee = _u("<I", e, rep + 4 * 8 + 4) > 0
            lignes.append(("Signature Authenticode", "présente (non vérifiée ici)" if signee else "absente"))
        if nombre > 14 and _u("<I", e, rep + 14 * 8 + 4) > 0:
            lignes.append(("Plateforme", ".NET (code managé)"))
    lignes.append(("Sections", str(sections)))
    if 946684800 < horodatage < time.time() + 86400 * 366:
        quand = datetime.fromtimestamp(horodatage, tz=timezone.utc).strftime("%d/%m/%Y %H:%M:%S UTC")
        lignes.append(("Compilé le", quand))
    elif horodatage:
        lignes.append(("Compilé le", "non significatif (compilation reproductible)"))
    return lignes


def details_macho(e: bytes) -> list[tuple[str, Cellule]]:
    if e[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        n = _u(">I", e, 4)
        larg = 32 if e[3] == 0xBF else 20
        archis = []
        for k in range(min(n, 16)):
            with contextlib.suppress(struct.error):
                cpu = _u(">I", e, 8 + k * larg)
                archis.append(MACHO_CPU.get(cpu, f"cpu 0x{cpu:X}"))
        return [("Format", "Mach-O universel (fat)"), ("Architectures", " + ".join(archis)),
                ("Bits", "selon l'architecture")]
    bo = "<" if e[:4] in (b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe") else ">"
    bits = 64 if e[:4] in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf") else 32
    cpu, _, sorte = struct.unpack_from(bo + "IiI", e, 4)
    return [("Format", "Mach-O"), ("Architecture", MACHO_CPU.get(cpu, f"cpu 0x{cpu:X}")), ("Bits", f"{bits} bits"),
            ("Boutisme", "petit-boutiste" if bo == "<" else "gros-boutiste"),
            ("Type", MACHO_TYPES.get(sorte, f"type {sorte}"))]


def analyser_executable(sig: Signature, e: bytes) -> Contenu:
    if sig.code == "elf":
        lignes = details_elf(e)
    elif sig.code == "pe":
        lignes = details_pe(e)
    elif sig.code == "macho":
        lignes = details_macho(e)
    elif sig.code == "java":
        majeure = _u(">H", e, 6)
        lignes = [("Format", "classe Java (bytecode)"), ("Version du bytecode", f"{majeure}.{_u('>H', e, 4)}"),
                  ("Java requis", f"Java {majeure - 44}+" if majeure >= 49 else f"Java 1.{majeure - 44}")]
    else:
        lignes = [("Format", "MS-DOS (MZ) 16 bits"), ("Architecture", "x86 (16 bits)"), ("Bits", "16 bits")]
    lignes.append(("Prudence", ("[INFO] n'exécute un programme que s'il vient d'une source sûre", "info")))
    archi = next((str(v) for k, v in lignes if k in ("Architecture", "Architectures")), "")
    bits = next((str(v) for k, v in lignes if k == "Bits"), "")
    return Contenu([champs("EXÉCUTABLE", lignes)], [], ", ".join(x for x in (archi, bits) if x),
                   "Analyse de l'exécutable")

# ====================================================================
# ANALYSE DU CONTENU : audio WAV et FLAC
# ====================================================================


def etiquettes_vorbis(corps: bytes) -> dict[str, str]:
    """Bloc VORBIS_COMMENT d'un FLAC : « CLÉ=valeur » (ARTIST, TITLE...), bornes vérifiées."""
    res: dict[str, str] = {}
    try:
        p = 4 + _u("<I", corps, 0)
        nombre = _u("<I", corps, p)
        p += 4
        for _ in range(min(nombre, 1000)):
            n = _u("<I", corps, p)
            cle, _, valeur = corps[p + 4:p + 4 + n].decode("utf-8", "replace").partition("=")
            res.setdefault(cle.upper(), propre(valeur).strip()[:200])
            p += 4 + n
    except struct.error:
        pass
    return res


def etiquettes_riff(corps: bytes) -> dict[str, str]:
    """Sous-blocs LIST/INFO d'un WAV : IART (artiste), INAM (titre), ICOP, ISFT..."""
    res: dict[str, str] = {}
    p = 4
    while p + 8 <= len(corps):
        ident, n = corps[p:p + 4].decode("latin-1"), _u("<I", corps, p + 4)
        valeur = corps[p + 8:p + 8 + n].split(b"\x00", 1)[0].decode("utf-8", "replace")
        res.setdefault(ident.upper(), propre(valeur).strip()[:200])
        p += 8 + n + (n & 1)
    return res


def analyser_audio(chemin: Path, sig: Signature, e: bytes, taille: int) -> Contenu:  # noqa: PLR0912
    lignes: list[tuple[str, Cellule]] = [("Format", sig.libelle)]
    duree = 0.0
    tags: dict[str, str] = {}
    with open(chemin, "rb") as f:
        if sig.code == "wav":
            pos, octets_s, donnees = 12, 0, 0
            for _ in range(1000):                          # les blocs, sans charger les données audio
                if pos + 8 > taille:
                    break
                f.seek(pos)
                tete = f.read(8)
                if len(tete) < 8:
                    break
                ident, n = tete[:4], _u("<I", tete, 4)
                if ident == b"fmt " and n >= 16:
                    fmt, canaux, freq, octets_s, _, bits = struct.unpack("<HHIIHH", f.read(16))
                    lignes += [("Codage", {1: "PCM", 3: "PCM flottant", 0xFFFE: "PCM étendu", 6: "A-law",
                                           7: "mu-law", 85: "MP3"}.get(fmt, f"format {fmt}")),
                               ("Canaux", {1: "mono", 2: "stéréo"}.get(canaux, str(canaux))),
                               ("Fréquence", f"{milliers(freq)} Hz"), ("Résolution", f"{bits} bits")]
                elif ident == b"data":
                    donnees = min(n, taille - pos - 8)
                elif ident == b"LIST" and n >= 4:
                    corps = f.read(min(n, BLOC))
                    if corps[:4] == b"INFO":
                        tags.update(etiquettes_riff(corps))
                pos += 8 + n + (n & 1)
            duree = donnees / octets_s if octets_s else 0.0
            titre, artiste = tags.get("INAM", ""), tags.get("IART", "")
            lignes += [("Titre", titre), ("Artiste", artiste), ("Copyright", tags.get("ICOP", "")),
                       ("Logiciel", tags.get("ISFT", ""))]
            auteur = artiste or tags.get("IENG", "") or tags.get("ICOP", "")
        else:
            f.seek(4)
            for _ in range(200):
                tete = f.read(4)
                if len(tete) < 4:
                    break
                sorte, n = tete[0] & 0x7F, int.from_bytes(tete[1:4], "big")
                if sorte in (0, 4):
                    corps = f.read(n)
                    if sorte == 0 and len(corps) >= 18:
                        v = int.from_bytes(corps[10:18], "big")
                        freq, canaux, bits = v >> 44, ((v >> 41) & 7) + 1, ((v >> 36) & 31) + 1
                        duree = (v & (2 ** 36 - 1)) / freq if freq else 0.0
                        lignes += [("Canaux", {1: "mono", 2: "stéréo"}.get(canaux, str(canaux))),
                                   ("Fréquence", f"{milliers(freq)} Hz"), ("Résolution", f"{bits} bits")]
                    elif sorte == 4:
                        tags.update(etiquettes_vorbis(corps))
                else:
                    f.seek(n, 1)
                if tete[0] & 0x80:                          # dernier bloc de métadonnées
                    break
            lignes += [("Titre", tags.get("TITLE", "")), ("Artiste", tags.get("ARTIST", "")),
                       ("Album", tags.get("ALBUM", ""))]
            auteur = next((tags[k] for k in ("ARTIST", "AUTHOR", "CREATOR", "ALBUMARTIST", "COMPOSER")
                           if tags.get(k)), "")
    if duree:
        lignes.append(("Durée", duree_texte(duree)))
    return Contenu([champs("AUDIO", lignes)], [], f"durée {duree_texte(duree)}" if duree else sig.libelle,
                   "Analyse de l'audio", auteur)


def analyser_contenu(chemin: Path, sig: Signature, e: bytes, taille: int, rapide: bool) -> Contenu | None:  # noqa: PLR0911
    code = sig.code
    if code in TEXTE_FAMILLE:
        return analyser_texte(chemin, sig, taille, rapide)
    if code in ZIP_FAMILLE:
        return analyser_zip(chemin, sig, taille)
    if code in TAR_FAMILLE:
        return analyser_tar(chemin, sig, taille, rapide)
    if code == "gzip":
        return analyser_gzip(chemin, taille)
    if code in IMAGES:
        return analyser_image(chemin, sig, e)
    if code == "sqlite":
        return analyser_sqlite(chemin, e)
    if code == "pdf":
        return analyser_pdf(chemin, taille, rapide)
    if code in EXECUTABLES:
        return analyser_executable(sig, e)
    if code in ("wav", "flac"):
        return analyser_audio(chemin, sig, e, taille)
    return None

# ====================================================================
# ANALYSE COMPLÈTE D'UN FICHIER
# ====================================================================


@dataclass
class Etape:
    nom: str
    duree: float | None
    statut: str                 # clé de BADGES
    detail: str = ""


@dataclass
class Analyse:
    chemin: Path
    taille: int = 0
    signature: Signature = field(default_factory=lambda: Signature("binaire"))
    balayage: Balayage | None = None
    tables: list[Table] = field(default_factory=list)
    alertes: list[tuple[str, str]] = field(default_factory=list)
    etapes: list[Etape] = field(default_factory=list)
    lisible: bool = True        # faux : lien cassé, FIFO, périphérique... (contenu non lu)
    auteur: str = NON_RENSEIGNE
    origine: Origine = field(default_factory=Origine)

    @property
    def statut(self) -> str:
        return "warn" if self.alertes else "ok"


def table_identification(a: Analyse, entete: bytes, conc: Concordance, pieges: Sequence[str]) -> Table:
    sig, b = a.signature, a.balayage
    ext = a.chemin.suffix.lower()
    mime_ext = mimetypes.guess_type(a.chemin.name, strict=False)[0] or ""
    style_conc = {"ok": "ok", "warn": "warn", "err": "err", "skip": "dim"}[conc.verdict]
    lignes: list[tuple[str, Cellule]] = [
        ("Extension", ext or "(aucune)"),
        ("Type MIME (extension)", mime_ext or "inconnu"),
        ("Signature réelle", f"{sig.complet()} - {sig.mime}"),
        ("Octets de tête", octets_hex(entete)),
        ("Concordance", (f"{BADGES[conc.verdict]} {conc.message}", style_conc)),
    ]
    lignes += [("Nom du fichier", (f"[!] {p}", "warn")) for p in pieges]
    if b is None:
        lignes.append(("Empreintes", ("[--] contenu non lu", "dim")))
    elif b.empreintes:
        lignes += [(nom, valeur) for nom, valeur in b.empreintes.items()]
    else:
        raison = ("lecture interrompue (Ctrl+C)" if b.interrompu else f"lecture impossible : {b.erreur}" if b.erreur
                  else f"mode rapide, fichier > {taille_texte(SEUIL_RAPIDE)}")
        lignes.append(("Empreintes", (f"[--] non calculées : {raison}", "dim")))
    if b is not None and b.entropie is not None:
        texte, st = lecture_entropie(b.entropie)
        estime = "" if b.part_entropie >= 0.999 else f" (estimée sur {pourcent(b.part_entropie)} du fichier)"
        lignes += [("Entropie", (f"{jauge(b.entropie / 8, 16)} {deux(b.entropie)} / 8 bits par octet"
                                 f"{estime}", st)),
                   ("Interprétation", (texte, st)),
                   ("Composition", composition(b.histogramme))]
    if b is not None and b.lus and not b.interrompu and not b.erreur:
        debit = f" ({taille_texte(b.lus / b.temps)}/s)" if b.temps > 0.05 else ""
        quoi = {"complet": "lecture complète, une seule passe", "partiel": "empreintes complètes, entropie estimée",
                "échantillon": f"échantillon de {ECHANTILLONS_RAPIDE} blocs (mode rapide)"}[b.mode]
        lignes.append(("Lecture", f"{quoi} : {taille_texte(b.lus)} en {secondes_texte(b.temps)}{debit}"))
    return champs("IDENTIFICATION, SÉCURITÉ & EMPREINTES", lignes)


def analyser(chemin: Path, rapide: bool = False, progression: bool = True) -> Analyse:  # noqa: PLR0912, PLR0915
    """Toute l'analyse, sans rien afficher (sauf la barre de progression) : facile à tester."""
    a = Analyse(chemin)
    t0 = time.monotonic()
    systeme = section_systeme(chemin)
    a.tables.append(systeme.table)
    a.alertes += systeme.alertes
    a.origine = systeme.origine
    st = systeme.st
    a.lisible = st is not None and stat.S_ISREG(st.st_mode)
    a.taille = st.st_size if st is not None and a.lisible else 0
    a.etapes.append(Etape("Informations système", time.monotonic() - t0, "warn" if systeme.alertes else "ok",
                          nature_entree(st.st_mode) if st else "lien cassé"))
    entete = b""
    t1 = time.monotonic()
    if a.lisible:
        try:
            with open(chemin, "rb") as f:
                entete = f.read(TAILLE_ENTETE)
        except OSError as e:
            a.lisible = False
            a.alertes.append(("err", f"lecture impossible : {e.strerror or e}"))
    a.signature = identifier(entete, chemin.name, chemin) if a.lisible else Signature("binaire")
    conc = concordance(chemin.name, a.signature) if a.lisible else Concordance("skip", "contenu non lu")
    pieges = pieges_du_nom(chemin.name)
    if conc.verdict in ("warn", "err"):
        a.alertes.append((conc.verdict, conc.message))
    a.alertes += [("warn", p) for p in pieges]
    a.etapes.append(Etape("Identification (magic bytes)", time.monotonic() - t1,
                          "skip" if not a.lisible else "warn" if conc.verdict in ("warn", "err") else "ok",
                          a.signature.libelle if a.lisible else "contenu non lu"))
    if a.lisible:
        prog = Progression("Empreintes + entropie", a.taille) if progression and a.taille > 4 * BLOC else None
        a.balayage = balayer(chemin, a.taille, rapide, prog)
        b = a.balayage
        if b.interrompu:
            a.etapes.append(Etape("Empreintes + entropie", b.temps, "warn", "interrompues (Ctrl+C)"))
        elif b.erreur:
            a.etapes.append(Etape("Empreintes + entropie", b.temps, "err", b.erreur))
            a.alertes.append(("err", f"lecture impossible : {b.erreur}"))
        else:
            quoi = ("MD5, SHA-1, SHA-256 et entropie en une passe" if b.empreintes
                    else "entropie estimée (mode rapide)")
            a.etapes.append(Etape("Empreintes + entropie", b.temps, "ok", f"{quoi}, {taille_texte(b.lus)} lus"))
            if b.lus != a.taille and b.mode != "échantillon":
                a.alertes.append(("warn", "la taille du fichier a changé pendant la lecture"))
        if (b.entropie is not None and b.entropie >= 7.95 and a.signature.code == "binaire"
                and a.taille >= 4096):
            a.alertes.append(("warn", "données très denses sans signature connue : chiffrées ou compressées ?"))
    a.tables.append(table_identification(a, entete, conc, pieges))
    auteur_contenu = ""
    if a.lisible and a.taille:
        t2 = time.monotonic()
        try:
            contenu = analyser_contenu(chemin, a.signature, entete, a.taille, rapide)
        except Exception as e:  # noqa: BLE001 (un fichier piégé ne doit jamais faire tomber la session)
            a.etapes.append(Etape("Analyse du contenu", time.monotonic() - t2, "warn",
                                  f"impossible : {propre(str(e)) or type(e).__name__}"))
            contenu = None
        else:
            if contenu is None:
                a.etapes.append(Etape("Analyse du contenu", None, "skip",
                                      f"pas d'analyse dédiée pour : {a.signature.libelle}"))
        if contenu is not None:
            a.tables += contenu.tables
            a.alertes += contenu.alertes
            a.etapes.append(Etape(contenu.etape, time.monotonic() - t2,
                                  "warn" if contenu.alertes else "ok", contenu.resume))
            auteur_contenu = contenu.auteur
    a.auteur = auteur_unifie(auteur_contenu, st)
    lignes_sys = systeme.table.lignes                 # Auteur toujours visible, juste avant l'Origine
    rang = next((k for k, r in enumerate(lignes_sys) if _texte(r[0]) == "Origine"), len(lignes_sys))
    lignes_sys.insert(rang, ["Auteur", a.auteur if auteur_contenu else (a.auteur, "dim")])
    return a


def table_synthese(a: Analyse) -> Table:
    b = a.balayage
    sha = b.empreintes.get("SHA-256", "") if b else ""
    entropie = f"{deux(b.entropie)} b/o" if b and b.entropie is not None else "-"
    statut: Cellule = (BADGES["warn"], "warn") if a.alertes else (BADGES["ok"], "ok")
    nature = a.signature.nature_detaillee() if a.lisible else "non lu"
    ligne: list[Cellule] = [a.chemin.name, a.signature.court if a.lisible else "-",
                            taille_texte(a.taille) if a.lisible else "-", f"{sha[:16]}..." if sha else "-",
                            nature, entropie, statut]
    cols = [Colonne("Nom", souple=True, mini=12), Colonne("Type réel", mini=6, maxi=16), Colonne("Taille", ">", mini=6),
            Colonne("SHA-256", mini=7), Colonne("Nature", mini=6, maxi=22), Colonne("Entropie", ">", mini=8),
            Colonne("Statut", "^", mini=6)]
    nb = len(a.alertes)
    origine_ = a.origine.resume()
    suite = Table("", [["Auteur", a.auteur if not a.auteur.startswith(NON_RENSEIGNE) else (a.auteur, "dim")],
                       ["Origine", origine_ if origine_ != NON_RENSEIGNE else (origine_, "dim")]])
    return Table("SYNTHÈSE", [ligne], cols, note=f"{pluriel(nb, 'alerte')}" if nb else "aucune alerte",
                 suite=suite)


def table_bilan(etapes: Sequence[Etape], alertes: Sequence[tuple[str, str]] = (),
                total: float | None = None) -> Table:
    lignes: list[list[Cellule]] = [
        [e.nom, secondes_texte(e.duree) if e.duree is not None else "-",
         (BADGES[e.statut], STYLE_BADGE[e.statut]), e.detail] for e in etapes]
    lignes += [["Alerte", "-", (BADGES["warn"], niveau), message] for niveau, message in alertes]
    pied: list[Cellule] | None = None
    if total is not None:
        nb = len(alertes)
        pied = ["TOTAL", secondes_texte(total), (BADGES["ok"], "ok") if not nb else (BADGES["warn"], "warn"),
                "aucun problème" if not nb else f"{pluriel(nb, 'point')} à vérifier"]
    cols = [Colonne("Étape", mini=6, maxi=30), Colonne("Durée", ">", mini=5), Colonne("Statut", "^", mini=6),
            Colonne("Détail", souple=True, mini=10)]
    return Table("BILAN DE L'ANALYSE", lignes, cols, pied=pied, note=f"par {AUTEUR_SCRIPT}")


def rendre(a: Analyse, place: int, style: Style = sty, avec_synthese: bool = True) -> list[str]:
    sortie: list[str] = []
    for t in ([table_synthese(a)] if avec_synthese else []) + a.tables:
        sortie += [""] + rendre_table(t, place, style)
    return sortie


def entete_rapport(chemin: Path) -> str:
    return f"INFOS FICHIER - {propre(str(chemin))}"


def chemin_rapport(chemin: Path, dossier: Path | None = None) -> Path:
    """photo.jpg.txt ; si une autre photo.jpg (autre dossier) a déjà son rapport : photo.jpg (2).txt."""
    dossier = dossier or DOSSIER_RAPPORTS
    nom = re.sub(r'[<>:"/\\|?*]', "_", propre(chemin.name))[:200] or "sans_nom"
    entete = entete_rapport(chemin)
    for k in range(1, 1000):
        candidat = dossier / (f"{nom}.txt" if k == 1 else f"{nom} ({k}).txt")
        if not candidat.exists():
            return candidat
        try:
            with open(candidat, encoding="utf-8-sig", errors="replace") as fh:
                if fh.readline().rstrip("\r\n") == entete:
                    return candidat
        except OSError:
            continue
    return dossier / f"{nom} ({int(time.time())}).txt"


def ecrire_rapport(a: Analyse, total: float, dossier: Path | None = None) -> tuple[Path | None, str]:
    """Écriture atomique (fichier temporaire puis remplacement) : jamais de rapport à moitié écrit,
    jamais d'écrasement du rapport d'un autre fichier du même nom. Aucun code ANSI."""
    dossier = dossier or DOSSIER_RAPPORTS
    try:
        dossier.mkdir(parents=True, exist_ok=True)
        rapport = chemin_rapport(a.chemin, dossier)
        texte = [entete_rapport(a.chemin),
                 f"Relevé du {time.strftime('%d/%m/%Y %H:%M')} - {SIGNATURE}"]
        texte += rendre(a, LARGEUR_RAPPORT, sans_style)
        texte += [""] + rendre_table(table_bilan(a.etapes, a.alertes, total), LARGEUR_RAPPORT, sans_style)
        texte += ["", f"-- {SIGNATURE} --"]
        temporaire = rapport.with_name(f".{rapport.name}.{os.getpid()}.tmp")
        temporaire.write_text("\n".join(retirer_ansi(ligne).rstrip() for ligne in texte) + "\n",
                              encoding="utf-8-sig")
        os.replace(temporaire, rapport)
        return rapport, ""
    except OSError as e:
        return None, str(e.strerror or e)


@dataclass
class Resultat:
    chemin: Path
    ok: bool
    type_reel: str = "-"
    taille: int = 0
    entropie: float | None = None
    temps: float = 0.0
    alertes: int = 0
    message: str = ""


def traiter(chemin: Path, rapide: bool = False, dossier_rapports: Path | None = None,
            rapport: bool = True) -> Resultat:
    debut = time.monotonic()
    place = largeur_ecran()
    print()
    dire("go", sty(propre(str(chemin)), "gras"))
    try:
        a = analyser(chemin, rapide)
    except OSError as e:
        message = propre(str(e.strerror or e))
        print()
        print("\n".join(tableau([Colonne("Fichier", maxi=40), Colonne("Problème", souple=True, mini=12)],
                                [[chemin.name, (message, "err")]], titre="ERREUR : fichier illisible",
                                place=place, plein=True)))
        return Resultat(chemin, False, temps=time.monotonic() - debut, message=message)
    print("\n".join(rendre(a, place)))
    if a.balayage and a.balayage.interrompu:
        dire("warn", sty("Lecture interrompue : le reste est affiché.", "warn"))
    etapes = list(a.etapes)
    if rapport:
        t = time.monotonic()
        chemin_txt, probleme = ecrire_rapport(a, t - debut, dossier_rapports)
        etapes.append(Etape("Rapport texte", time.monotonic() - t, "ok" if chemin_txt else "err",
                            chemin_txt.name if chemin_txt else f"non écrit : {probleme}"))
    else:
        chemin_txt = None
        etapes.append(Etape("Rapport texte", None, "skip", "désactivé (--sans-rapport)"))
    total = time.monotonic() - debut
    print()
    print("\n".join(rendre_table(table_bilan(etapes, a.alertes, total), place)))
    if chemin_txt:
        dire("info", "Rapport : " + lien(propre(str(chemin_txt)), chemin_txt))
    b = a.balayage
    return Resultat(chemin, True, a.signature.court if a.lisible else "non lu", a.taille,
                    b.entropie if b else None, total, len(a.alertes))


def table_session(resultats: Sequence[Resultat]) -> Table:
    lignes: list[list[Cellule]] = []
    for k, r in enumerate(resultats, 1):
        statut: Cellule = ((BADGES["err"], "err") if not r.ok else
                           (BADGES["warn"], "warn") if r.alertes else (BADGES["ok"], "ok"))
        lignes.append([str(k), r.chemin.name, r.type_reel if r.ok else "-", taille_texte(r.taille) if r.ok else "-",
                       deux(r.entropie) if r.entropie is not None else "-", secondes_texte(r.temps), statut])
    ok = sum(r.ok for r in resultats)
    alertes = sum(1 for r in resultats if r.ok and r.alertes)
    erreurs = len(resultats) - ok
    pied: list[Cellule] = [
        "", f"TOTAL : {pluriel(len(resultats), 'fichier')}, {ok - alertes} OK, {alertes} avec alerte, "
            f"{erreurs} en erreur", "", taille_texte(sum(r.taille for r in resultats)), "",
        secondes_texte(sum(r.temps for r in resultats)),
        (BADGES["ok"], "ok") if not alertes and not erreurs else (BADGES["warn"], "warn")]
    cols = [Colonne("#", ">", mini=1), Colonne("Fichier", souple=True, mini=12), Colonne("Type réel", mini=6, maxi=16),
            Colonne("Taille", ">", mini=6), Colonne("Entropie", ">", mini=8), Colonne("Analyse", ">", mini=7),
            Colonne("Statut", "^", mini=6)]
    return Table("RÉCAPITULATIF DE LA SESSION", lignes, cols, pied=pied if resultats else None,
                 vide="aucun fichier analysé pour l'instant")

# ====================================================================
# PROGRAMME
# ====================================================================


def nettoyer_chemin(brut: str) -> str:
    """Accepte un chemin collé tel quel, entre guillemets, glissé-déposé dans PowerShell (& 'C:\\...'),
    une adresse file:///..., ou glissé dans le Terminal macOS/Linux (espaces échappés : Mon\\ fichier.pdf)."""
    brut = brut.strip()
    if brut.startswith("& "):
        brut = brut[2:].strip()
    brut = brut.strip('"').strip("'").strip()
    if brut.lower().startswith("file://"):
        u = urlparse(brut)
        p = unquote(u.path)
        if re.match(r"^/[A-Za-z]:", p):
            p = p[1:]
        brut = f"//{u.netloc}{p}" if u.netloc not in ("", "localhost") else p
    if os.name != "nt" and "\\" in brut and not os.path.lexists(brut):
        sans = re.sub(r"\\(.)", r"\1", brut)
        if os.path.lexists(sans):
            brut = sans
    return brut


def fichiers_du_dossier(dossier: Path, recursif: bool = False) -> tuple[list[Path], bool]:
    """(fichiers triés, liste tronquée ?) ; les liens symboliques sont listés mais jamais suivis
    dans les sous-dossiers, et le dossier des rapports est ignoré."""
    trouves: list[Path] = []
    rapports = DOSSIER_RAPPORTS.resolve()

    def lister(d: Path) -> Iterator[Path]:
        try:
            entrees = sorted(os.scandir(d), key=lambda x: x.name.lower())
        except OSError:
            return
        sous = []
        for ent in entrees:
            p = Path(ent.path)
            try:
                if ent.is_dir(follow_symlinks=False):
                    if recursif and p.resolve() != rapports:
                        sous.append(p)
                elif ent.is_file() or ent.is_symlink():
                    yield p
            except OSError:
                continue
        for s in sous:
            yield from lister(s)

    for p in lister(dossier):
        if len(trouves) >= FICHIERS_DOSSIER_MAX:
            return trouves, True
        trouves.append(p)
    return trouves, False


COMMANDES = (("q", "quitter (affiche le récapitulatif)"), ("?", "afficher cette aide"),
             ("r", "récapitulatif des fichiers déjà analysés"), ("m", "mode complet / mode rapide"))


def aide_commandes(place: int) -> list[str]:
    return tableau([Colonne("Touche", "^", mini=6), Colonne("Action", souple=True)],
                   [[k, a] for k, a in COMMANDES] + [["chemin", "analyser un fichier, ou tous ceux d'un dossier"]],
                   titre="COMMANDES", place=min(place, 72), plein=True)


AIDE = f"""fichier_infos.py v{__version__} - tout savoir sur un fichier, en lecture seule
Auteur : {AUTEUR_SCRIPT}

Utilisation :
  python fichier_infos.py [options] [fichier ou dossier ...]

Options :
  -r, --recursif   inclure les sous-dossiers des dossiers donnés
  --rapide         fichiers > {taille_texte(SEUIL_RAPIDE)} : ni empreintes ni lecture complète (entropie estimée)
  --sans-rapport   ne pas écrire de rapport texte
  --sans-couleur   désactiver les couleurs (ou NO_COLOR=1, FORCE_COLOR=0, TERM=dumb)
  -h, --help       afficher cette aide

Commandes pendant la session : q quitter | ? aide | r récapitulatif | m mode rapide/complet
Sans argument, le script demande un chemin (on peut glisser le fichier dans la fenêtre).
Le fichier analysé n'est jamais modifié. Code de sortie : 0 si tout est lisible, 1 sinon.
Les rapports texte sont écrits dans : {DOSSIER_RAPPORTS}
"""


@dataclass
class Options:
    rapide: bool = False
    sans_couleur: bool = False
    aide: bool = False
    recursif: bool = False
    rapport: bool = True
    chemins: list[str] = field(default_factory=list)


def lire_arguments(argv: Sequence[str]) -> Options:
    opts, fin_options = Options(), False
    for a in argv:
        cle = a.lower()
        if fin_options:
            opts.chemins.append(a)
        elif cle == "--":
            fin_options = True
        elif cle in ("--rapide", "--fast"):
            opts.rapide = True
        elif cle in ("--sans-couleur", "--no-color"):
            opts.sans_couleur = True
        elif cle in ("-r", "--recursif", "--récursif", "--recursive"):
            opts.recursif = True
        elif cle in ("--sans-rapport", "--no-report"):
            opts.rapport = False
        elif cle in ("-h", "--help", "/?", "--aide"):
            opts.aide = True
        else:
            opts.chemins.append(a)
    return opts


def bandeau(place: int, rapide: bool = False) -> None:
    if CONSOLE.ansi:
        sys.stdout.write("\033[2J\033[H")      # efface l'écran sans lancer de shell (au lieu de cls/clear)
    titre = "I N F O S   F I C H I E R"
    print("\n".join(cadre([(titre + f"v{__version__}".rjust(max(1, place - 4 - len(titre))), "titre"),
                           ("Tout savoir sur un fichier - lecture seule, le fichier n'est jamais modifié", "dim"),
                           (f"par {AUTEUR_SCRIPT}", "dim")],
                          place)))
    mode = "rapide (gros fichiers survolés)" if rapide else "complet (lecture intégrale)"
    dire("info", f"Colle ou glisse le chemin d'un fichier ou d'un dossier.  Mode : {sty(mode, 'gras')}")
    dire("info", "Commandes : q quitter | ? aide | r récapitulatif | m changer de mode")


def demander(rapide: bool) -> str | None:
    try:
        return input("\n  " + sty("[>>]", "info") + " " + sty("Fichier ou dossier", "gras")
                     + sty(f" ({'rapide' if rapide else 'complet'}, q = quitter, ? = aide)", "dim") + " : ")
    except EOFError:
        return None


def main(argv: Sequence[str] | None = None) -> int:  # noqa: PLR0912, PLR0915
    opts = lire_arguments(sys.argv[1:] if argv is None else argv)
    init_console(False if opts.sans_couleur else None)
    if opts.aide:
        print(AIDE)
        return 0
    place = largeur_ecran()
    bandeau(place, opts.rapide)
    rapide = opts.rapide
    attente: list[Path] = []
    resultats: list[Resultat] = []
    interactif = bool(sys.stdin and sys.stdin.isatty())

    def ajouter(brut: str, confirmer: bool) -> None:
        p = Path(nettoyer_chemin(brut)).expanduser()
        if p.is_dir():                                      # dossier (ou lien vers un dossier) donné exprès
            fichiers, tronque = fichiers_du_dossier(p, opts.recursif)
            if not fichiers:
                dire("err", sty(f"Aucun fichier dans ce dossier : {propre(str(p))}"
                                + ("" if opts.recursif else " (sous-dossiers : relance avec -r)"), "err"))
                return
            dire("info", f"{pluriel(len(fichiers), 'fichier')} dans {propre(p.name or str(p))}"
                         + (" et ses sous-dossiers" if opts.recursif else "")
                         + (f" (limité à {milliers(FICHIERS_DOSSIER_MAX)})" if tronque else ""))
            if confirmer:
                try:
                    ok = input("  " + sty("[>>]", "info") + " Les analyser tous ? [O/n] : ").strip().lower()
                except EOFError:
                    ok = "n"
                if ok not in ("", "o", "oui", "y", "yes"):
                    return
            attente.extend(fichiers)
        elif p.is_file() or p.is_symlink():
            attente.append(p.absolute())
        elif os.path.lexists(p):
            attente.append(p.absolute())                    # FIFO, périphérique : infos système seulement
        else:
            dire("err", sty(f"Introuvable, vérifie le chemin : {propre(str(p))}", "err"))
            resultats.append(Resultat(p, False, message="introuvable"))

    for a in opts.chemins:
        ajouter(a, confirmer=False)
    poser_questions = interactif or not opts.chemins
    try:
        while True:
            if attente:
                chemin = attente.pop(0)
            else:
                if not poser_questions:
                    break
                reponse = demander(rapide)
                if reponse is None:
                    break
                commande = nettoyer_chemin(reponse).lower()
                if commande in ("q", "quit", "exit", "quitter", ":q"):
                    break
                if not commande:
                    continue
                if commande in ("?", "h", "aide", "help"):
                    print("\n".join(aide_commandes(largeur_ecran())))
                    continue
                if commande in ("r", "recap", "récap"):
                    print("\n".join(rendre_table(table_session(resultats), largeur_ecran())))
                    continue
                if commande == "m":
                    rapide = not rapide
                    dire("ok", f"Mode {'rapide (gros fichiers survolés)' if rapide else 'complet (lecture intégrale)'}")
                    continue
                ajouter(reponse, confirmer=True)
                continue
            if not os.path.lexists(chemin):
                dire("err", sty(f"Ce fichier n'existe plus : {propre(str(chemin))}", "err"))
                resultats.append(Resultat(chemin, False, message="disparu"))
                continue
            resultats.append(traiter(chemin, rapide, rapport=opts.rapport))
    finally:
        if len(resultats) >= 2:
            print()
            print("\n".join(rendre_table(table_session(resultats), largeur_ecran())))
    print()
    dire("info", sty("Au revoir.", "dim"))
    print()
    return 0 if all(r.ok for r in resultats) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\n  " + sty("[INFO] Au revoir.", "dim") + "\n")
        sys.exit(130)
