"""Tests de fichier_infos.py (pytest), sur de vrais fichiers synthétiques créés dans tmp_path.

Lancer :  python -m pytest -q test_fichier_infos.py
Aucune dépendance en dehors de pytest et de la bibliothèque standard.
"""
from __future__ import annotations

import builtins
import bz2
import gzip
import hashlib
import importlib.util
import io
import json
import lzma
import os
import re
import sqlite3
import struct
import sys
import tarfile
import wave
import zipfile
import zlib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ICI = Path(__file__).resolve().parent
SCRIPT = ICI / "fichier_infos.py"


def charger(nom: str, chemin: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(nom, chemin)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[nom] = module
    spec.loader.exec_module(module)
    return module


fi = charger("fichier_infos", SCRIPT)


@pytest.fixture(autouse=True)
def isoler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Jamais de rapport écrit à côté du script pendant les tests ; console sans couleurs ni TTY."""
    dossier = tmp_path / "rapports"
    monkeypatch.setattr(fi, "DOSSIER_RAPPORTS", dossier)
    monkeypatch.setattr(fi, "CONSOLE", fi.EtatConsole())
    monkeypatch.setenv("COLUMNS", "110")
    monkeypatch.delenv("NO_COLOR", raising=False)
    return dossier

# ====================================================================
# FABRIQUES DE FICHIERS SYNTHÉTIQUES (octets réels, conformes aux formats)
# ====================================================================


def _morceau_png(sorte: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + sorte + data + struct.pack(">I", zlib.crc32(sorte + data) & 0xFFFFFFFF)


def png(largeur: int = 4, hauteur: int = 3, couleur: int = 6, trns: bool = False, dpi: int = 0) -> bytes:
    canaux = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[couleur]
    brut = b"".join(b"\x00" + b"\x7f" * (largeur * canaux) for _ in range(hauteur))
    res = b"\x89PNG\r\n\x1a\n" + _morceau_png(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, couleur, 0, 0, 0))
    if dpi:
        ppm = round(dpi / 0.0254)
        res += _morceau_png(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
    if trns:
        res += _morceau_png(b"tRNS", b"\x00\x00\x00\x00\x00\x00")
    return res + _morceau_png(b"IDAT", zlib.compress(brut)) + _morceau_png(b"IEND", b"")


def jpeg(largeur: int = 640, hauteur: int = 480, orientation: int = 6, progressif: bool = False,  # noqa: PLR0913
         *, artiste: bytes = b"", copyright_: bytes = b"") -> bytes:
    tiff = b"MM\x00\x2a\x00\x00\x00\x08"
    textes = [(0x010F, b"Canon\x00"), (0x0110, b"EOS 5D\x00")]
    textes += [(0x013B, artiste + b"\x00")] if artiste else []
    textes += [(0x8298, copyright_ + b"\x00")] if copyright_ else []
    nb = 1 + len(textes)
    position = 8 + 2 + nb * 12 + 4
    entrees = struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0)
    donnees = b""
    for balise, valeur in textes:
        entrees += struct.pack(">HHII", balise, 2, len(valeur), position + len(donnees))
        donnees += valeur
    tiff += struct.pack(">H", nb) + entrees + b"\x00\x00\x00\x00" + donnees
    app1 = b"Exif\x00\x00" + tiff
    app0 = b"JFIF\x00\x01\x01\x01\x00\x48\x00\x48\x00\x00"
    sof = struct.pack(">BHHB", 8, hauteur, largeur, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return (b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", len(app0) + 2) + app0
            + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
            + (b"\xff\xc2" if progressif else b"\xff\xc0") + struct.pack(">H", len(sof) + 2) + sof
            + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34" * 50 + b"\xff\xd9")


def gif(images: int = 3, transparent: bool = True) -> bytes:
    res = b"GIF89a" + struct.pack("<HHBBB", 32, 16, 0x80, 0, 0) + b"\x00\x00\x00\xff\xff\xff"
    res += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    for _ in range(images):
        res += b"\x21\xf9\x04" + bytes([0x01 if transparent else 0]) + b"\x0a\x00\x00\x00"
        res += b"\x2c" + struct.pack("<HHHHB", 0, 0, 32, 16, 0) + b"\x02\x02\x44\x01\x00"
    return res + b"\x3b"


def bmp(largeur: int = 5, hauteur: int = -7, bits: int = 24) -> bytes:
    pixels = b"\x00" * (((largeur * bits // 8 + 3) // 4 * 4) * abs(hauteur))
    dib = struct.pack("<IiiHHIIiiII", 40, largeur, hauteur, 1, bits, 0, len(pixels), 2835, 2835, 0, 0)
    return b"BM" + struct.pack("<IHHI", 14 + len(dib) + len(pixels), 0, 0, 14 + len(dib)) + dib + pixels


def webp_sans_perte(largeur: int = 300, hauteur: int = 200, alpha: bool = True) -> bytes:
    bits = (largeur - 1) | ((hauteur - 1) << 14) | (int(alpha) << 28)
    vp8l = b"\x2f" + struct.pack("<I", bits) + b"\x00" * 8
    corps = b"WEBP" + b"VP8L" + struct.pack("<I", len(vp8l)) + vp8l
    return b"RIFF" + struct.pack("<I", len(corps)) + corps


def ico() -> bytes:
    entrees = [(16, 16), (32, 32), (0, 0)]
    res = struct.pack("<HHH", 0, 1, len(entrees))
    for k, (w, h) in enumerate(entrees):
        res += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, 40, 6 + 16 * len(entrees) + 40 * k)
    return res + b"\x00" * 40 * len(entrees)


def elf64(sorte: int = 3, interpreteur: bytes = b"/lib64/ld-linux-x86-64.so.2") -> bytes:
    ident = b"\x7fELF" + bytes([2, 1, 1, 3]) + b"\x00" * 8
    phoff = 64
    entete = ident + struct.pack("<HHIQQQIHHHHHH", sorte, 0x3E, 1, 0x401000, phoff, 0, 0, 64, 56, 1, 64, 0, 0)
    interp_off = 64 + 56
    ph = struct.pack("<IIQQQQQQ", 3, 4, interp_off, 0, 0, len(interpreteur) + 1, len(interpreteur) + 1, 1)
    return entete + ph + interpreteur + b"\x00" + b"\x00" * 64


def pe(dll: bool = False, bits: int = 64, signe: bool = True) -> bytes:
    pos = 0x80
    dos = b"MZ" + b"\x90" * 0x3A + struct.pack("<I", pos)
    dos += b"\x00" * (pos - len(dos))
    machine = 0x8664 if bits == 64 else 0x14C
    caracteristiques = 0x0002 | (0x2000 if dll else 0)
    taille_opt = 240 if bits == 64 else 224
    coff = struct.pack("<HHIIIHH", machine, 3, 1_700_000_000, 0, 0, taille_opt, caracteristiques)
    opt = bytearray(taille_opt)
    struct.pack_into("<H", opt, 0, 0x20B if bits == 64 else 0x10B)
    struct.pack_into("<H", opt, 68, 3)
    nombre_off, rep = (108, 112) if bits == 64 else (92, 96)
    struct.pack_into("<I", opt, nombre_off, 16)
    if signe:
        struct.pack_into("<II", opt, rep + 4 * 8, 0x5000, 0x200)
    return dos + b"PE\x00\x00" + coff + bytes(opt) + b"\x00" * 256


def macho64_arm() -> bytes:
    return b"\xcf\xfa\xed\xfe" + struct.pack("<IiIIII", 0x0100000C, 0, 2, 0, 0, 0) + b"\x00" * 64


def pdf(titre: str = "Rapport annuel", pages: int = 2, chiffre: bool = False, javascript: bool = False) -> bytes:
    kids = " ".join(f"{3 + k} 0 R" for k in range(pages))
    objets = [b"<< /Type /Catalog /Pages 2 0 R" + (b" /OpenAction << /S /JavaScript /JS (app.alert(1)) >>"
                                                    if javascript else b"") + b" >>",
              f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode()]
    objets += [b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>" for _ in range(pages)]
    info_num = len(objets) + 1
    objets.append(b"<< /Title (" + titre.encode("latin-1") + b") /Author (Jean \\(JD\\) Dupont) "
                  b"/Producer <FEFF004C0069006200720065004F00660066006900630065> "
                  b"/CreationDate (D:20240115093000+01'00') >>")
    corps = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
    for k, o in enumerate(objets, 1):
        corps += f"{k} 0 obj\n".encode() + o + b"\nendobj\n"
    trailer = f"trailer\n<< /Root 1 0 R /Info {info_num} 0 R /Size {len(objets) + 1}".encode()
    if chiffre:
        trailer += b" /Encrypt << /Filter /Standard /V 2 >>"
    return corps + trailer + b" >>\nstartxref\n0\n%%EOF\n"


def creer(tmp: Path, nom: str, contenu: bytes) -> Path:
    p = tmp / nom
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(contenu)
    return p


def base_sqlite(chemin: Path) -> Path:
    con = sqlite3.connect(chemin)
    con.executescript('''
        CREATE TABLE clients (id INTEGER PRIMARY KEY, nom TEXT, ville TEXT);
        CREATE TABLE "commandes ""2024""" (id INTEGER PRIMARY KEY, client INTEGER, total REAL);
        CREATE INDEX idx_ville ON clients(ville);
        CREATE VIEW grosses AS SELECT * FROM "commandes ""2024""" WHERE total > 100;
    ''')
    con.executemany("INSERT INTO clients (nom, ville) VALUES (?, ?)", [(f"c{k}", "Lyon") for k in range(42)])
    con.executemany('INSERT INTO "commandes ""2024""" (client, total) VALUES (?, ?)', [(1, 10.5)] * 7)
    con.commit()
    con.close()
    return chemin


def zip_normal(chemin: Path) -> Path:
    with zipfile.ZipFile(chemin, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("docs/", "")
        z.writestr("docs/lisezmoi.txt", "bonjour " * 2000)
        z.writestr("docs/grand.bin", os.urandom(50_000))
        z.writestr("src/app/main.py", "print('ok')\n" * 300)
        z.writestr("photo.png", png(64, 64))
        z.comment = b"archive de test"
    return chemin


def zip_slip(chemin: Path) -> Path:
    with zipfile.ZipFile(chemin, "w") as z:
        z.writestr("ok.txt", "sans danger")
        z.writestr("../../etc/cron.d/piege", "* * * * * root sh")
        z.writestr("/abs/olu.txt", "absolu")
    return chemin


def docx(chemin: Path) -> Path:
    with zipfile.ZipFile(chemin, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
        z.writestr("docProps/core.xml", "<cp:coreProperties><dc:title>Plan 2025</dc:title>"
                                        "<dc:creator>Calvin</dc:creator></cp:coreProperties>")
    return chemin


def tar_gz(chemin: Path, danger: bool = False) -> Path:
    with tarfile.open(chemin, "w:gz") as tf:
        for nom, data in (("projet/a.txt", b"a" * 5000), ("projet/b/c.bin", os.urandom(3000)),
                          ("projet/vide.txt", b"")):
            info = tarfile.TarInfo(nom)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        d = tarfile.TarInfo("projet/b")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        if danger:
            lien = tarfile.TarInfo("projet/raccourci")
            lien.type, lien.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tf.addfile(lien)
            mauvais = tarfile.TarInfo("../hors.txt")
            mauvais.size = 2
            tf.addfile(mauvais, io.BytesIO(b"xx"))
    return chemin


def capture(capsys: pytest.CaptureFixture[str]) -> str:
    return capsys.readouterr().out


def faux_input(monkeypatch: pytest.MonkeyPatch, *reponses: str) -> None:
    it = iter(reponses)

    def lire(_: str = "") -> str:
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(builtins, "input", lire)


def blocs_tableaux(lignes: list[str]) -> list[list[str]]:
    """Découpe une sortie en tableaux (suites de lignes qui commencent par + ou |)."""
    blocs: list[list[str]] = []
    courant: list[str] = []
    for ligne in lignes:
        if ligne.startswith(("+", "|")):
            courant.append(ligne)
        elif courant:
            blocs.append(courant)
            courant = []
    if courant:
        blocs.append(courant)
    return blocs


def verifier_alignement(lignes: list[str], largeur: int | None = None) -> int:
    """Chaque tableau : toutes ses lignes ont la même largeur affichée, bordures | et + aux deux bouts,
    et les séparateurs de colonnes des filets tombent exactement sur ceux des rangées. Rend le nombre de tableaux."""
    blocs = blocs_tableaux(lignes)
    assert blocs
    for bloc in blocs:
        largeurs = {fi.largeur(ligne) for ligne in bloc}
        assert len(largeurs) == 1, (largeurs, bloc)
        if largeur is not None:
            assert largeurs == {largeur}, (largeurs, largeur, bloc[0])
        for ligne in bloc:
            assert ligne[0] in "+|" and ligne[-1] in "+|", ligne
            if ligne.startswith("+"):
                assert set(ligne) <= set("+-="), ligne
    return len(blocs)

# ====================================================================
# MISE EN FORME, CONSOLE, TABLEAUX
# ====================================================================


def test_nombres_a_la_francaise() -> None:
    assert fi.virgule(7.996, 2) == "8"
    assert fi.virgule(23.976, 3) == "23,976"
    assert fi.milliers(1234567) == "1 234 567"
    assert fi.taille_texte(812) == "812 o"
    assert fi.taille_texte(4.74 * 1024 ** 2) == "4,74 Mo"
    assert fi.taille_complete(1) == "1 o (1 octet)"
    assert fi.taille_complete(2048) == "2 Ko (2 048 octets)"
    assert fi.secondes_texte(0.001) == "< 0,01 s"
    assert fi.pourcent(0.5) == "50 %" or fi.pourcent(0.5) == "50,0 %"
    assert fi.pluriel(1, "fichier") == "1 fichier" and fi.pluriel(3, "fichier") == "3 fichiers"


def test_jauge_et_barre_de_progression_ascii() -> None:
    assert fi.jauge(0.5, 10) == "[#####-----]"
    assert fi.jauge(2, 4) == "[####]" and fi.jauge(-1, 4) == "[----]"
    ligne = fi.retirer_ansi(fi.Progression("Empreintes + entropie").ligne(0.5, 120, 10 * 1024 ** 2))
    assert "[>>]" in ligne and "50 %" in ligne.replace(",0", "")
    assert ligne.isascii() or set(ligne) - set(map(chr, range(128))) <= set()


def test_couleurs_selon_environnement() -> None:
    class Tty:
        def isatty(self) -> bool:
            return True

    assert fi.couleurs_voulues(Tty(), {}) is True
    assert fi.couleurs_voulues(Tty(), {"NO_COLOR": "1"}) is False
    assert fi.couleurs_voulues(Tty(), {"FORCE_COLOR": "0"}) is False
    assert fi.couleurs_voulues(Tty(), {"TERM": "dumb"}) is False
    assert fi.couleurs_voulues(io.StringIO(), {"FORCE_COLOR": "1"}) is True
    assert fi.couleurs_voulues(io.StringIO(), {}) is False


def test_propre_neutralise_ansi_et_bidi() -> None:
    piege = "facture\x1b[2J\x1b]0;titre\x07\u202eexe.pdf\x07"
    nettoye = fi.propre(piege)
    assert "\x1b" not in nettoye and "\x07" not in nettoye and "\u202e" not in nettoye
    assert nettoye.startswith("facture")
    assert fi.propre("normal.txt") == "normal.txt"


def test_largeur_unicode() -> None:
    assert fi.largeur("abc") == 3
    assert fi.largeur("日本") == 4
    assert fi.largeur("e\u0301") == 1


def test_tableau_strictement_aligne() -> None:
    cols = [fi.Colonne("#", ">"), fi.Colonne("Nom", souple=True), fi.Colonne("Taille", ">")]
    lignes = [["1", "un nom très long " * 6, "12 Ko"], ["2", "日本語のファイル名.txt", "3 o"]]
    sortie = fi.tableau(cols, lignes, titre="TEST", note="note", place=60, plein=True, style=fi.sans_style,
                        pied=["", "TOTAL", "12 Ko"])
    assert verifier_alignement(sortie, 60) == 1
    assert any("====" in s for s in sortie)


def test_ecran_etroit_bascule_en_fiches() -> None:
    cols = [fi.Colonne(t) for t in ("Nom", "Type réel", "Taille", "SHA-256", "Nature", "Entropie", "Statut")]
    ligne = ["rapport-annuel-2025.pdf", "PDF", "1,2 Mo", "3f2a9c1b7e4d55aa...", "Document", "7,85 b/o", "[OK]"]
    sortie = fi.tableau(cols, [ligne], titre="SYNTHÈSE", place=44, plein=True, style=fi.sans_style)
    verifier_alignement(sortie, 44)
    texte = "\n".join(sortie)
    assert "Type réel" in texte and "SHA-256" in texte
    assert all(ligne.count("|") <= 3 for ligne in sortie if ligne.startswith("|"))


def test_synthese_en_fiches_dans_terminal_etroit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("COLUMNS", "50")
    f = creer(tmp_path, "image.png", png())
    fi.traiter(f, dossier_rapports=tmp_path / "r")
    sortie = capture(capsys).splitlines()
    verifier_alignement(sortie, 46)
    assert "Type réel" in "\n".join(sortie)

# ====================================================================
# IDENTIFICATION PAR SIGNATURE (magic bytes)
# ====================================================================


@pytest.mark.parametrize(("contenu", "code"), [
    (b"%PDF-1.4\n", "pdf"), (png(), "png"), (jpeg(), "jpeg"), (gif(), "gif"), (bmp(), "bmp"),
    (webp_sans_perte(), "webp"), (ico(), "ico"), (b"7z\xbc\xaf\x27\x1c\x00\x04", "7z"),
    (b"Rar!\x1a\x07\x01\x00", "rar"), (bz2.compress(b"x" * 100), "bzip2"),
    (lzma.compress(b"x" * 100), "xz"), (gzip.compress(b"bonjour"), "gzip"),
    (elf64(), "elf"), (pe(), "pe"), (b"MZ" + b"\x00" * 100, "dos"), (macho64_arm(), "macho"),
    (b"\xca\xfe\xba\xbe\x00\x00\x00\x34" + b"\x00" * 20, "java"),
    (b"SQLite format 3\x00" + b"\x00" * 100, "sqlite"), (b"ID3\x04\x00" + b"\x00" * 20, "mp3"),
    (b"\xff\xfb\x90\x00" + b"\x00" * 20, "mp3"), (b"fLaC" + b"\x00" * 40, "flac"), (b"OggS\x00\x02", "ogg"),
    (b"RIFF\x24\x00\x00\x00WAVEfmt ", "wav"), (b"RIFF\x24\x00\x00\x00AVI LIST", "avi"),
    (b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00", "mp4"), (b"\x00\x00\x00\x14ftypqt  \x00\x00", "mov"),
    (b"\x00\x00\x00\x18ftypheic\x00\x00", "heic"), (b"\x1a\x45\xdf\xa3\x93\x42\x82\x88matroska", "mkv"),
    (b"\x1a\x45\xdf\xa3\x9f\x42\x82\x84webm", "webm"), (b"#!/usr/bin/env python3\nprint(1)\n", "script"),
    (b'{"a": 1}', "json"), (b"<?xml version='1.0'?><racine/>", "xml"),
    (b"<!DOCTYPE html><html><title>x</title></html>", "html"), (b"bonjour\n", "texte"),
    (bytes(range(256)) * 4, "binaire"), (b"", "vide"),
])
def test_identifier(contenu: bytes, code: str) -> None:
    assert fi.identifier(contenu, "x").code == code


def test_identifier_formats_zip_et_tar(tmp_path: Path) -> None:
    assert fi.identifier(zip_normal(tmp_path / "a.zip").read_bytes()[:65536], "a.zip", tmp_path / "a.zip").code == "zip"
    d = docx(tmp_path / "plan.docx")
    assert fi.identifier(d.read_bytes(), d.name, d).code == "docx"
    jar = tmp_path / "app.jar"
    with zipfile.ZipFile(jar, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
    assert fi.identifier(jar.read_bytes(), jar.name, jar).code == "jar"
    apk = tmp_path / "app.apk"
    with zipfile.ZipFile(apk, "w") as z:
        z.writestr("AndroidManifest.xml", "x")
        z.writestr("classes.dex", "dex")
    assert fi.identifier(apk.read_bytes(), apk.name, apk).code == "apk"
    t = tar_gz(tmp_path / "p.tar.gz")
    assert fi.identifier(t.read_bytes()[:65536], t.name, t).code == "tar.gz"
    plain = tmp_path / "p.tar"
    with tarfile.open(plain, "w") as tf:
        tf.add(d, arcname="plan.docx")
    assert fi.identifier(plain.read_bytes()[:65536], plain.name, plain).code == "tar"


def test_encodages_de_texte() -> None:
    assert fi.deviner_encodage("héllo".encode()) == ("utf-8", "UTF-8")
    assert fi.deviner_encodage(b"hello")[1] == "UTF-8 (ASCII pur)"
    assert fi.deviner_encodage(b"\xef\xbb\xbfabc")[0] == "utf-8-sig"
    assert fi.deviner_encodage("été".encode("utf-16"))[0] == "utf-16"
    assert fi.deviner_encodage("bonjour le monde".encode("utf-16-le"))[0] == "utf-16-le"
    assert fi.deviner_encodage("caf\xe9 cr\xe8me".encode("latin-1"))[0] == "latin-1"
    assert fi.deviner_encodage(b"\x93guillemets\x94 caf\xe9")[0] == "cp1252"
    assert fi.deviner_encodage(bytes(range(256))) is None


@pytest.mark.parametrize(("nom", "contenu", "verdict"), [
    ("photo.jpg", jpeg(), "ok"),
    ("photo.jpg", elf64(), "err"),
    ("vacances.jpg", pe(), "err"),
    ("image.png", b"PK\x03\x04" + b"\x00" * 60, "warn"),
    ("note.txt", b"bonjour", "ok"),
    ("donnees.csv", b"a;b\n1;2\n", "ok"),
    ("script.py", b"#!/usr/bin/env python3\n", "ok"),
    ("setup.exe", pe(), "ok"),
    ("lib.so", elf64(), "ok"),
    ("inconnu.xyz", b"\x00\x01", "skip"),
    ("sans_extension", pe(), "skip"),
    ("vide.jpg", b"", "skip"),
    ("doc.pdf", b"\x00\x01\x02\x03" * 40, "warn"),
])
def test_concordance(tmp_path: Path, nom: str, contenu: bytes, verdict: str) -> None:
    p = creer(tmp_path, nom, contenu)
    assert fi.concordance(nom, fi.identifier(contenu, nom, p)).verdict == verdict


def test_pas_de_faux_positif_sur_les_formats_zip(tmp_path: Path) -> None:
    d = docx(tmp_path / "plan.docx")
    sig = fi.identifier(d.read_bytes(), d.name, d)
    assert fi.concordance("plan.docx", sig).verdict == "ok"
    assert fi.concordance("plan.zip", sig).verdict == "ok"
    z = zip_normal(tmp_path / "x.zip")
    assert fi.concordance("x.docx", fi.identifier(z.read_bytes(), "x.docx", z)).verdict == "ok"


def test_pieges_du_nom() -> None:
    assert any("double extension" in a for a in fi.pieges_du_nom("facture.pdf.exe"))
    assert any("inversion" in a for a in fi.pieges_du_nom("photo\u202egpj.exe"))
    assert any("espaces" in a for a in fi.pieges_du_nom("film.avi          .exe"))
    assert any("contrôle" in a for a in fi.pieges_du_nom("a\x1b[31m.txt"))
    assert fi.pieges_du_nom("archive.tar.gz") == []

# ====================================================================
# LECTURE UNIQUE : EMPREINTES + ENTROPIE
# ====================================================================


def test_empreintes_et_entropie_en_une_passe(tmp_path: Path) -> None:
    data = os.urandom(3 * 1024 ** 2 + 123)
    f = creer(tmp_path, "alea.bin", data)
    b = fi.balayer(f, len(data))
    assert b.empreintes == {"MD5": hashlib.md5(data).hexdigest(), "SHA-1": hashlib.sha1(data).hexdigest(),
                            "SHA-256": hashlib.sha256(data).hexdigest()}
    assert b.entropie is not None and 7.99 < b.entropie <= 8.0
    assert b.lus == len(data) and b.mode == "complet" and sum(b.histogramme) == len(data)


def test_entropie_valeurs_limites(tmp_path: Path) -> None:
    assert fi.entropie_de([0] * 256) == 0.0
    assert fi.entropie_de([10] + [0] * 255) == 0.0
    assert fi.entropie_de([1] * 256) == pytest.approx(8.0)
    assert fi.entropie_de([5, 5] + [0] * 254) == pytest.approx(1.0)
    vide = creer(tmp_path, "vide.bin", b"")
    b = fi.balayer(vide, 0)
    assert b.entropie == 0.0 and b.empreintes["SHA-256"] == hashlib.sha256(b"").hexdigest()
    assert fi.lecture_entropie(7.99)[0].startswith("très élevée")
    assert fi.lecture_entropie(4.2)[0].startswith("faible")


def test_tres_gros_fichier_entropie_estimee(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fi, "ENTROPIE_COMPLETE_MAX", 2 * 1024 ** 2)
    data = os.urandom(5 * 1024 ** 2)
    f = creer(tmp_path, "gros.bin", data)
    b = fi.balayer(f, len(data))
    assert b.mode == "partiel" and b.empreintes["SHA-256"] == hashlib.sha256(data).hexdigest()
    assert 0.3 < b.part_entropie < 0.5


def test_mode_rapide_saute_les_empreintes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fi, "SEUIL_RAPIDE", 2 * 1024 ** 2)
    data = os.urandom(6 * 1024 ** 2)
    f = creer(tmp_path, "gros.bin", data)
    b = fi.balayer(f, len(data), rapide=True)
    assert b.empreintes == {} and b.mode == "échantillon" and b.entropie is not None and b.entropie > 7.9
    assert b.lus == fi.ECHANTILLONS_RAPIDE * fi.BLOC
    petit = creer(tmp_path, "petit.bin", b"abc")
    assert fi.balayer(petit, 3, rapide=True).empreintes["MD5"] == hashlib.md5(b"abc").hexdigest()


def test_ctrl_c_pendant_la_lecture(tmp_path: Path) -> None:
    data = os.urandom(3 * 1024 ** 2)
    f = creer(tmp_path, "alea.bin", data)

    class Interruption(fi.Progression):  # type: ignore[misc,name-defined]
        def maj(self, part: float, lus: int = 0) -> None:
            raise KeyboardInterrupt

    b = fi.balayer(f, len(data), progression=Interruption("test"))
    assert b.interrompu and b.empreintes == {} and b.entropie is None
    a = fi.Analyse(f, len(data), fi.Signature("binaire"), b)
    table = fi.table_identification(a, data[:16], fi.Concordance("skip", ""), [])
    assert any("interrompue" in fi._texte(v) for _, v in table.lignes)

# ====================================================================
# ANALYSES PAR TYPE DE CONTENU
# ====================================================================


def valeurs(a: Any, titre: str) -> dict[str, str]:
    for t in a.tables:
        if t.titre == titre:
            return {fi._texte(r[0]): fi._texte(r[1]) for r in t.lignes if len(r) == 2}
    raise AssertionError(f"tableau {titre} absent : {[t.titre for t in a.tables]}")


def table(a: Any, debut: str) -> Any:
    return next(t for t in a.tables if t.titre.startswith(debut))


def test_texte_utf8_crlf(tmp_path: Path) -> None:
    f = creer(tmp_path, "notes.txt", "Première ligne\r\nDeuxième ligne un peu plus longue\r\nfin".encode())
    a = fi.analyser(f)
    v = valeurs(a, "TEXTE")
    assert v["Encodage"] == "UTF-8" and v["Fins de ligne"] == "CRLF (Windows)"
    assert v["Lignes"] == "3" and v["Mots"] == "9" and v["Saut de ligne final"] == "non"
    assert v["Ligne la plus longue"] == "33 caractères (ligne 2)"
    assert a.signature.nature_detaillee() == "Texte UTF-8" and not a.alertes


def test_texte_fins_mixtes_et_latin1(tmp_path: Path) -> None:
    f = creer(tmp_path, "mixte.txt", "a\nb\r\nc\rd\n\tindent\n".encode("latin-1") + b"caf\xe9\n")
    v = valeurs(fi.analyser(f), "TEXTE")
    assert v["Fins de ligne"].startswith("mixtes") and "[!]" in v["Fins de ligne"]
    assert v["Encodage"].startswith("Latin-1")
    assert v["Indentation"] == "tabulations"


def test_texte_utf16_bom(tmp_path: Path) -> None:
    f = creer(tmp_path, "w.txt", "Ligne 1\r\nLigne 2\r\n".encode("utf-16"))
    v = valeurs(fi.analyser(f), "TEXTE")
    assert v["Encodage"] == "UTF-16 LE (BOM)" and v["Lignes"] == "2" and v["Fins de ligne"] == "CRLF (Windows)"


def test_json_valide_et_invalide(tmp_path: Path) -> None:
    f = creer(tmp_path, "config.json", json.dumps({"nom": "x", "liste": [1, 2, {"a": [True, None]}],
                                                   "n": 1.5}).encode())
    v = valeurs(fi.analyser(f), "JSON")
    assert v["Validité"] == "[OK] JSON valide" and v["Type racine"] == "objet { }"
    assert v["Clés (1er niveau)"] == "3" and v["Profondeur"] == "4"
    g = creer(tmp_path, "casse.json", b'{"a": 1,\n "b": }')
    a = fi.analyser(g)
    assert "ligne 2" in valeurs(a, "JSON")["Validité"] and a.statut == "warn"


def test_json_lines(tmp_path: Path) -> None:
    f = creer(tmp_path, "log.jsonl", b'{"a":1}\n{"a":2}\npas du json\n')
    a = fi.analyser(f)
    v = valeurs(a, "JSON LINES")
    assert v["Objets valides"] == "2" and "ligne 3" in v["Lignes invalides"]


def test_csv_point_virgule(tmp_path: Path) -> None:
    lignes = ["nom;âge;ville"] + [f"personne{k};{20 + k};Lyon" for k in range(25)] + ["bancal;1"]
    f = creer(tmp_path, "gens.csv", ("\n".join(lignes) + "\n").encode())
    a = fi.analyser(f)
    v = valeurs(a, "CSV")
    assert v["Délimiteur"] == "point-virgule (;)" and v["Colonnes"] == "3"
    assert v["Lignes de données"] == "26" and v["Ligne d'en-tête"] == "oui (probable)"
    assert "1 ligne(s)" in v["Lignes irrégulières"]
    apercu = table(a, "COLONNES DU CSV")
    assert [fi._texte(r[1]) for r in apercu.lignes] == ["nom", "âge", "ville"]


def test_zip_normal_et_top(tmp_path: Path) -> None:
    a = fi.analyser(zip_normal(tmp_path / "paquet.zip"))
    v = valeurs(a, "ARCHIVE ZIP")
    assert v["Contenu"] == "4 fichiers, 3 dossiers"
    assert v["Chemins"].startswith("[OK]") and v["Commentaire"] == "archive de test"
    assert v["Taux de compression"].startswith("gain")
    top = table(a, "TOP DES PLUS GROS FICHIERS")
    assert fi._texte(top.lignes[0][1]) == "docs/grand.bin" and len(top.lignes) == 4
    assert not a.alertes


def test_zip_slip_detecte(tmp_path: Path) -> None:
    a = fi.analyser(zip_slip(tmp_path / "piege.zip"))
    assert any("Zip Slip" in m for _, m in a.alertes) and a.statut == "warn"
    dangers = table(a, "[!] CHEMINS DANGEREUX")
    noms = {fi._texte(r[1]) for r in dangers.lignes}
    assert noms == {"../../etc/cron.d/piege", "/abs/olu.txt"}
    assert fi.chemin_dangereux("C:\\Windows\\x.dll") and fi.chemin_dangereux("a/../../b")
    assert not fi.chemin_dangereux("a/b..c/d.txt")


def test_bombe_de_decompression(tmp_path: Path) -> None:
    chemin = tmp_path / "bombe.zip"
    with zipfile.ZipFile(chemin, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("zeros.bin", b"\x00" * (20 * 1024 ** 2))
    a = fi.analyser(chemin)
    assert any("bombe" in m for _, m in a.alertes)
    assert "[!] suspect" in valeurs(a, "ARCHIVE ZIP")["Taux de compression"]


def test_docx_metadonnees(tmp_path: Path) -> None:
    a = fi.analyser(docx(tmp_path / "plan.docx"))
    v = valeurs(a, "ARCHIVE (DOCX)")
    assert v["Titre"] == "Plan 2025" and v["Auteur"] == "Calvin"
    assert a.signature.code == "docx" and not a.alertes


def test_tar_gz(tmp_path: Path) -> None:
    a = fi.analyser(tar_gz(tmp_path / "projet.tar.gz"))
    v = valeurs(a, "ARCHIVE TAR")
    assert v["Contenu"] == "3 fichiers, 1 dossier" and v["Taille décompressée"].startswith("7,81 Ko")
    assert fi._texte(table(a, "TOP DES PLUS GROS FICHIERS").lignes[0][1]) == "projet/a.txt"
    assert not a.alertes


def test_tar_dangereux(tmp_path: Path) -> None:
    a = fi.analyser(tar_gz(tmp_path / "piege.tgz", danger=True))
    assert any("chemins dangereux" in m for _, m in a.alertes)
    noms = {fi._texte(r[1]) for r in table(a, "[!] CHEMINS DANGEREUX").lignes}
    assert noms == {"projet/raccourci -> /etc/passwd", "../hors.txt"}


def test_gzip_simple(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="donnees.csv", mode="wb", fileobj=buf, mtime=1_700_000_000) as g:
        g.write(b"a;b\n" * 1000)
    a = fi.analyser(creer(tmp_path, "donnees.csv.gz", buf.getvalue()))
    v = valeurs(a, "FICHIER COMPRESSÉ GZIP")
    assert v["Nom d'origine"] == "donnees.csv" and v["Taille décompressée"].startswith("3,91 Ko")


@pytest.mark.parametrize(("nom", "contenu", "attendu"), [
    ("a.png", png(1920, 1080, 6, dpi=300), {"Dimensions": "1 920 x 1 080 px", "Mégapixels": "2,07 Mpx",
                                            "Orientation": "paysage", "Proportions": "16:9",
                                            "Transparence": "canal alpha", "Couleurs": "RVBA",
                                            "Résolution": "300 ppp"}),
    ("b.png", png(10, 10, 2, trns=True), {"Transparence": "couleur transparente (tRNS)", "Orientation": "carrée"}),
    ("c.gif", gif(3), {"Dimensions": "32 x 16 px", "Transparence": "couleur transparente",
                       "Animation": "oui (3 images, en boucle)"}),
    ("d.bmp", bmp(5, -7), {"Dimensions": "5 x 7 px", "Profondeur": "24 bits par pixel",
                           "Balayage": "de haut en bas", "Orientation": "portrait"}),
    ("e.webp", webp_sans_perte(300, 200), {"Dimensions": "300 x 200 px", "Transparence": "canal alpha",
                                           "Proportions": "3:2"}),
    ("f.ico", ico(), {"Dimensions": "256 x 256 px", "Tailles incluses": "16x16, 32x32, 256x256"}),
])
def test_images(tmp_path: Path, nom: str, contenu: bytes, attendu: dict[str, str]) -> None:
    v = valeurs(fi.analyser(creer(tmp_path, nom, contenu)), "IMAGE")
    for cle, val in attendu.items():
        assert v[cle] == val, (cle, v)


def test_jpeg_exif(tmp_path: Path) -> None:
    v = valeurs(fi.analyser(creer(tmp_path, "photo.jpg", jpeg(4000, 3000, 6, progressif=True))), "IMAGE")
    assert v["Dimensions"] == "4 000 x 3 000 px" and v["Mégapixels"] == "12 Mpx"
    assert v["Orientation"].startswith("portrait (affichée 3 000 x 4 000")
    assert v["Orientation EXIF"] == "à pivoter de 90° (sens horaire)"
    assert v["Appareil photo"] == "Canon EOS 5D" and v["Balayage"] == "progressif"
    assert v["Résolution"] == "72 ppp" and v["Couleurs"] == "YCbCr (couleur)"


def test_image_demesuree(tmp_path: Path) -> None:
    a = fi.analyser(creer(tmp_path, "geante.png", png(30000, 30000, 0)[:33] + b"\x00" * 64))
    assert any("bombe" in m for _, m in a.alertes)


def test_sqlite_lecture_seule(tmp_path: Path) -> None:
    db = base_sqlite(tmp_path / "boutique.db")
    avant = (db.read_bytes(), db.stat().st_mtime_ns)
    a = fi.analyser(db)
    v = valeurs(a, "BASE SQLITE")
    assert v["Encodage du texte"] == "UTF-8" and v["Tables"] == "2" and v["Vues"] == "1" and v["Index"] == "1"
    assert v["Version SQLite"].count(".") == 2
    t = table(a, "TABLES (2)")
    lignes = {fi._texte(r[0]): fi._texte(r[2]) for r in t.lignes}
    assert lignes == {"clients": "42", 'commandes "2024"': "7"}
    assert fi._texte(t.pied[2]) == "49"
    assert (db.read_bytes(), db.stat().st_mtime_ns) == avant
    assert sorted(p.name for p in tmp_path.iterdir()) == ["boutique.db"]


def test_pdf(tmp_path: Path) -> None:
    a = fi.analyser(creer(tmp_path, "rapport.pdf", pdf("Rapport annuel", pages=3)))
    v = valeurs(a, "DOCUMENT PDF")
    assert v["Version PDF"] == "1.7" and v["Pages (estimation)"] == "3" and v["Chiffrement"] == "non"
    assert v["Titre"] == "Rapport annuel" and v["Auteur"] == "Jean (JD) Dupont"
    assert v["Producteur"] == "LibreOffice" and v["Créé le"] == "15/01/2024 09:30:00"
    assert not a.alertes


def test_pdf_chiffre_et_javascript(tmp_path: Path) -> None:
    a = fi.analyser(creer(tmp_path, "piege.pdf", pdf(chiffre=True, javascript=True)))
    v = valeurs(a, "DOCUMENT PDF")
    assert v["Chiffrement"].startswith("[!] oui") and v["Titre"] == "(chiffré)"
    assert v["JavaScript"].startswith("[!]") and any("JavaScript" in m for _, m in a.alertes)


def test_chaines_pdf() -> None:
    assert fi.chaine_pdf(b"(A\\(b\\) \\101\\n)") == "A(b) A\n"
    assert fi.chaine_pdf(b"<FEFF00E9>") == "é"
    assert fi.date_pdf("D:20231231235959Z") == "31/12/2023 23:59:59"


def test_executable_elf(tmp_path: Path) -> None:
    v = valeurs(fi.analyser(creer(tmp_path, "prog", elf64())), "EXÉCUTABLE")
    assert v["Architecture"] == "x86_64 (AMD64)" and v["Bits"] == "64 bits"
    assert v["Type"] == "exécutable PIE (position indépendante)"
    assert v["Interpréteur"] == "/lib64/ld-linux-x86-64.so.2"


@pytest.mark.parametrize(("bits", "dll", "archi", "sorte"), [
    (64, False, "x86_64 (AMD64)", "exécutable (EXE)"), (32, True, "x86 (i386)", "bibliothèque (DLL)")])
def test_executable_pe(tmp_path: Path, bits: int, dll: bool, archi: str, sorte: str) -> None:
    v = valeurs(fi.analyser(creer(tmp_path, "app.exe", pe(dll, bits))), "EXÉCUTABLE")
    assert v["Architecture"] == archi and v["Bits"] == f"{bits} bits" and v["Type"] == sorte
    assert v["Sous-système"] == "console" and v["Signature Authenticode"].startswith("présente")
    assert v["Compilé le"].endswith("UTC")


def test_executable_macho(tmp_path: Path) -> None:
    v = valeurs(fi.analyser(creer(tmp_path, "outil", macho64_arm())), "EXÉCUTABLE")
    assert v["Architecture"] == "ARM64 (Apple Silicon)" and v["Bits"] == "64 bits" and v["Type"] == "exécutable"


def test_audio_wav(tmp_path: Path) -> None:
    chemin = tmp_path / "son.wav"
    with wave.open(str(chemin), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\x00\x00" * 2 * 44100 * 3)
    v = valeurs(fi.analyser(chemin), "AUDIO")
    assert v["Canaux"] == "stéréo" and v["Fréquence"] == "44 100 Hz" and v["Durée"] == "0:00:03"

# ====================================================================
# SÉCURITÉ ET CAS LIMITES
# ====================================================================


def test_jpg_deguise_en_executable(tmp_path: Path) -> None:
    for contenu, libelle in ((elf64(), "ELF"), (pe(), "PE")):
        a = fi.analyser(creer(tmp_path, f"vacances_{libelle}.jpg", contenu))
        assert a.statut == "warn"
        assert any(niveau == "err" and "DANGER" in m for niveau, m in a.alertes)
        assert valeurs(a, "IDENTIFICATION, SÉCURITÉ & EMPREINTES")["Concordance"].startswith("[ERR] DANGER")
        assert fi._texte(fi.table_synthese(a).lignes[0][-1]) == "[!]"


def test_fichier_vide(tmp_path: Path) -> None:
    a = fi.analyser(creer(tmp_path, "vide.dat", b""))
    assert a.signature.code == "vide" and a.taille == 0 and not a.alertes
    assert a.balayage is not None and a.balayage.entropie == 0.0


@pytest.mark.skipif(os.name == "nt", reason="liens symboliques Unix")
def test_lien_symbolique_casse(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lien = tmp_path / "mort.lnk.txt"
    lien.symlink_to(tmp_path / "nexiste_pas.txt")
    a = fi.analyser(lien)
    assert not a.lisible and any("cassé" in m for _, m in a.alertes)
    assert "lien cassé" in valeurs(a, "FICHIER & SYSTÈME")["Lien symbolique vers"]
    r = fi.traiter(lien, dossier_rapports=tmp_path / "r")
    assert r.ok and r.alertes == 1
    assert "lien cassé" in capture(capsys)


@pytest.mark.skipif(os.name == "nt", reason="liens symboliques Unix")
def test_lien_symbolique_valide(tmp_path: Path) -> None:
    cible = creer(tmp_path, "vrai.png", png())
    lien = tmp_path / "raccourci.png"
    lien.symlink_to(cible)
    a = fi.analyser(lien)
    assert a.signature.code == "png" and valeurs(a, "FICHIER & SYSTÈME")["Lien symbolique vers"] == str(cible)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO Unix")
def test_fifo_jamais_lu(tmp_path: Path) -> None:
    tube = tmp_path / "tube"
    os.mkfifo(tube)
    a = fi.analyser(tube)
    assert not a.lisible and a.balayage is None
    assert valeurs(a, "FICHIER & SYSTÈME")["Type d'entrée"] == "tube nommé (FIFO)"


@pytest.mark.skipif(os.name == "nt", reason="noms Unix")
def test_nom_avec_sequences_ansi(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = creer(tmp_path, "rouge\x1b[31m\x1b]0;pirate\x07.txt", b"bonjour")
    r = fi.traiter(f, dossier_rapports=tmp_path / "r")
    sortie = capture(capsys)
    assert "\x1b" not in sortie and "\x07" not in sortie
    assert r.alertes >= 1
    rapport = next((tmp_path / "r").iterdir())
    assert "\x1b" not in rapport.read_text(encoding="utf-8-sig")


def test_permissions_et_systeme(tmp_path: Path) -> None:
    f = creer(tmp_path, "outil.sh", b"#!/bin/sh\necho ok\n")
    f.chmod(0o755)
    v = valeurs(fi.analyser(f), "FICHIER & SYSTÈME")
    if os.name != "nt":
        assert v["Permissions"].startswith("-rwxr-xr-x (0755)") and "exécutable" in v["Permissions"]
        assert "uid" in v["Propriétaire / groupe"]
    assert v["Taille"] == "18 o (18 octets)" and v["Nom"] == "outil.sh"


def test_zone_identifier() -> None:
    z = fi.lire_zone("[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=https://exemple.fr/f.zip\r\n")
    assert z["ZoneId"] == "3" and z["HostUrl"] == "https://exemple.fr/f.zip"


def test_contenu_piege_ne_fait_pas_tomber_l_analyse(tmp_path: Path) -> None:
    a = fi.analyser(creer(tmp_path, "faux.png", b"\x89PNG\r\n\x1a\n\x00\x00"))
    assert any(e.nom == "Analyse du contenu" and e.statut == "warn" for e in a.etapes)
    a2 = fi.analyser(creer(tmp_path, "casse.zip", b"PK\x03\x04" + os.urandom(200)))
    assert a2.signature.code == "zip"


def test_jamais_modifie(tmp_path: Path) -> None:
    fichiers = [creer(tmp_path, "a.png", png()), zip_normal(tmp_path / "z.zip"), base_sqlite(tmp_path / "b.sqlite"),
                creer(tmp_path, "d.pdf", pdf())]
    avant = {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in fichiers}
    for p in fichiers:
        fi.analyser(p)
    assert {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in fichiers} == avant

# ====================================================================
# RENDU, RAPPORT, SESSION
# ====================================================================


def test_rendu_complet_aligne_et_rapport(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = zip_normal(tmp_path / "paquet.zip")
    r = fi.traiter(f, dossier_rapports=tmp_path / "r")
    sortie = capture(capsys).splitlines()
    assert verifier_alignement(sortie, 106) >= 5
    texte = "\n".join(sortie)
    for titre in ("SYNTHÈSE", "FICHIER & SYSTÈME", "IDENTIFICATION, SÉCURITÉ & EMPREINTES", "ARCHIVE ZIP",
                  "TOP DES PLUS GROS FICHIERS", "BILAN DE L'ANALYSE"):
        assert titre in texte
    assert r.ok and r.type_reel == "ZIP"
    rapport = tmp_path / "r" / "paquet.zip.txt"
    contenu = rapport.read_text(encoding="utf-8-sig")
    assert "\x1b" not in contenu and contenu.startswith("INFOS FICHIER - ")
    lignes = contenu.splitlines()
    verifier_alignement(lignes, fi.LARGEUR_RAPPORT)
    assert hashlib.sha256(f.read_bytes()).hexdigest() in contenu
    tables = [ligne for ligne in lignes if ligne.startswith(("+", "|"))]
    assert all(set(ligne[0] + ligne[-1]) <= set("+|") for ligne in tables)
    assert not list((tmp_path / "r").glob("*.tmp"))


def test_rapport_jamais_ecrase(tmp_path: Path) -> None:
    a1 = fi.analyser(creer(tmp_path / "x", "meme.txt", b"un"))
    a2 = fi.analyser(creer(tmp_path / "y", "meme.txt", b"deux"))
    r1, _ = fi.ecrire_rapport(a1, 0.1, tmp_path / "r")
    r2, _ = fi.ecrire_rapport(a2, 0.1, tmp_path / "r")
    r1bis, _ = fi.ecrire_rapport(a1, 0.1, tmp_path / "r")
    assert r1 and r2 and r1.name == "meme.txt.txt" and r2.name == "meme.txt (2).txt" and r1bis == r1


def test_recapitulatif_de_session(tmp_path: Path) -> None:
    rs = [fi.Resultat(tmp_path / "a.png", True, "PNG", 2048, 3.2, 0.05),
          fi.Resultat(tmp_path / "b.jpg", True, "ELF", 9000, 5.1, 0.02, alertes=1),
          fi.Resultat(tmp_path / "c.bin", False, temps=0.01)]
    sortie = fi.rendre_table(fi.table_session(rs), 100, fi.sans_style)
    verifier_alignement(sortie, 100)
    texte = "\n".join(sortie)
    assert "RÉCAPITULATIF DE LA SESSION" in texte
    assert "TOTAL : 3 fichiers, 1 OK, 1 avec alerte," in texte and "1 en erreur" in texte
    assert "3,20" in texte and "5,10" in texte
    assert "[ERR]" in texte and "[!]" in texte and "[OK]" in texte


def test_nettoyer_chemin(tmp_path: Path) -> None:
    f = creer(tmp_path, "mon fichier.txt", b"x")
    assert fi.nettoyer_chemin(f'"{f}"') == str(f)
    assert fi.nettoyer_chemin(f"& '{f}'") == str(f)
    assert fi.nettoyer_chemin(f.as_uri()) == str(f)
    assert fi.nettoyer_chemin("file:///C:/Users/a%20b/x.txt") == "C:/Users/a b/x.txt"
    if os.name != "nt":
        assert fi.nettoyer_chemin(str(f).replace(" ", "\\ ")) == str(f)


def test_lire_arguments() -> None:
    o = fi.lire_arguments(["-r", "--RAPIDE", "--sans-couleur", "--sans-rapport", "a", "--", "-h"])
    assert o.recursif and o.rapide and o.sans_couleur and not o.rapport and o.chemins == ["a", "-h"] and not o.aide
    assert fi.lire_arguments(["/?"]).aide


def test_main_aide(capsys: pytest.CaptureFixture[str]) -> None:
    assert fi.main(["--help"]) == 0
    sortie = capture(capsys)
    assert "--recursif" in sortie and "--rapide" in sortie and "--sans-couleur" in sortie


def test_main_dossier_recursif(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                               monkeypatch: pytest.MonkeyPatch) -> None:
    racine = tmp_path / "lot"
    creer(racine, "a.txt", b"bonjour\n")
    creer(racine, "b.png", png())
    creer(racine / "sous", "c.json", b"[1, 2, 3]")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert fi.main(["--sans-rapport", str(racine)]) == 0
    sortie = capture(capsys)
    assert "2 fichiers dans lot" in sortie and "c.json" not in sortie
    assert fi.main(["-r", "--sans-rapport", "--sans-couleur", str(racine)]) == 0
    sortie = capture(capsys)
    assert "3 fichiers dans lot et ses sous-dossiers" in sortie
    assert "RÉCAPITULATIF DE LA SESSION" in sortie and "TOTAL : 3 fichiers, 3 OK" in sortie
    assert verifier_alignement(sortie.splitlines()) >= 10


def test_main_rapide_et_introuvable(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fi, "SEUIL_RAPIDE", 1024 ** 2)
    gros = creer(tmp_path, "gros.bin", os.urandom(3 * 1024 ** 2))
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert fi.main(["--rapide", str(gros), str(tmp_path / "absent.txt"), "--sans-rapport"]) == 1
    sortie = capture(capsys)
    assert "non calculées : mode rapide" in sortie and "Introuvable" in sortie


def test_commandes_interactives(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                monkeypatch: pytest.MonkeyPatch) -> None:
    f = creer(tmp_path, "note.txt", b"bonjour tout le monde\n")
    d = tmp_path / "lot"
    creer(d, "x.csv", b"a,b\n1,2\n")
    creer(d, "y.json", b"{}")
    faux_input(monkeypatch, "?", "m", "r", f'"{f}"', "", str(d), "o", "m", "r", "q")
    assert fi.main(["--sans-rapport"]) == 0
    sortie = capture(capsys)
    assert "COMMANDES" in sortie and "Mode rapide" in sortie and "Mode complet" in sortie
    assert "aucun fichier analysé pour l'instant" in sortie
    assert sortie.count("RÉCAPITULATIF DE LA SESSION") == 3       # r, r, puis en quittant
    assert "TOTAL : 3 fichiers" in sortie and "Au revoir" in sortie


def test_commande_eof_quitte_proprement(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    faux_input(monkeypatch)
    assert fi.main([]) == 0
    assert "I N F O S   F I C H I E R" in capture(capsys)


def test_sortie_sans_couleur_ni_ansi(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    f = creer(tmp_path, "a.txt", b"x")
    fi.main(["--sans-couleur", "--sans-rapport", str(f)])
    assert "\x1b[" not in capture(capsys)
    fi.main(["--sans-rapport", str(f)])
    assert "\x1b[" in capture(capsys)


def test_dossier_des_rapports_ignore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    racine = tmp_path / "base"
    creer(racine, "a.txt", b"1")
    creer(racine / "infos fichier", "a.txt.txt", b"rapport")
    monkeypatch.setattr(fi, "DOSSIER_RAPPORTS", racine / "infos fichier")
    fichiers, tronque = fi.fichiers_du_dossier(racine, recursif=True)
    assert [p.name for p in fichiers] == ["a.txt"] and not tronque


def test_bandeau_ascii(capsys: pytest.CaptureFixture[str]) -> None:
    fi.bandeau(80)
    lignes = capture(capsys).splitlines()
    bord = [ligne for ligne in lignes if ligne.startswith(("+", "|"))]
    assert {fi.largeur(ligne) for ligne in bord} == {80}


# ====================================================================
# AUTEUR, ORIGINE ET SIGNATURE (v1.1)
# ====================================================================


def wav_avec_info(chemin: Path, artiste: str) -> Path:
    with wave.open(str(chemin), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000)
    sous = b""
    for ident, valeur in ((b"INAM", b"Chanson"), (b"IART", artiste.encode())):
        corps = valeur + b"\x00"
        sous += ident + struct.pack("<I", len(corps)) + corps + (b"\x00" if len(corps) % 2 else b"")
    liste = b"LIST" + struct.pack("<I", 4 + len(sous)) + b"INFO" + sous
    data = bytearray(chemin.read_bytes() + liste)
    struct.pack_into("<I", data, 4, len(data) - 8)
    chemin.write_bytes(bytes(data))
    return chemin


def flac_avec_vorbis(chemin: Path, artiste: str) -> Path:
    freq, canaux, bits, echantillons = 44100, 2, 16, 44100 * 2
    v = (freq << 44) | ((canaux - 1) << 41) | ((bits - 1) << 36) | echantillons
    info = b"\x00" * 10 + v.to_bytes(8, "big") + b"\x00" * 16
    commentaires = [f"ARTIST={artiste}".encode(), b"TITLE=Morceau"]
    vorbis = struct.pack("<I", 4) + b"test" + struct.pack("<I", len(commentaires))
    vorbis += b"".join(struct.pack("<I", len(c)) + c for c in commentaires)
    corps = (b"fLaC" + bytes([0]) + len(info).to_bytes(3, "big") + info
             + bytes([0x80 | 4]) + len(vorbis).to_bytes(3, "big") + vorbis + b"\xff\xf8" + b"\x00" * 32)
    chemin.write_bytes(corps)
    return chemin


def lecteur_xattr(attributs: dict[str, bytes]) -> Any:
    def lire(_chemin: str, nom: str) -> bytes:
        if nom not in attributs:
            raise OSError(61, "No data available")
        return attributs[nom]
    return lire


def proprio_attendu(p: Path) -> str:
    import pwd  # noqa: PLC0415
    return pwd.getpwuid(p.stat().st_uid).pw_name


def test_signature_constante() -> None:
    assert fi.AUTEUR_SCRIPT == "Calvin Enos (@Calvin-Enos)"
    assert fi.AUTEUR_SCRIPT.isascii() and fi.AUTEUR_SCRIPT in fi.SIGNATURE and fi.AUTEUR_SCRIPT in fi.AIDE


def test_origine_windows_zone_identifier(tmp_path: Path) -> None:
    zone = ("[ZoneTransfer]\r\nZoneId=3\r\nReferrerUrl=https://exemple.fr/page\r\n"
            "HostUrl=https://cdn.exemple.fr/f.zip\r\n")
    o = fi.origine_fichier(tmp_path / "f.zip", systeme="nt", zone=zone)
    assert (o.url, o.page, o.zone, o.via) == ("https://cdn.exemple.fr/f.zip", "https://exemple.fr/page", "Internet",
                                              "Windows Zone.Identifier")
    assert o.resume() == "https://cdn.exemple.fr/f.zip (Internet, Windows Zone.Identifier)"
    seule = fi.origine_fichier(tmp_path / "x", systeme="nt", zone="[ZoneTransfer]\nZoneId=1\nHostUrl=about:internet\n")
    assert seule.url == "" and seule.resume() == "réseau local (Windows Zone.Identifier)"
    assert fi.origine_fichier(tmp_path / "x", systeme="nt", zone="").resume() == fi.NON_RENSEIGNE


def test_origine_linux_xattr_simule(tmp_path: Path) -> None:
    lire = lecteur_xattr({"user.xdg.origin.url": b"https://site.fr/doc.pdf",
                          "user.xdg.referrer.url": b"https://site.fr/"})
    o = fi.origine_fichier(tmp_path / "doc.pdf", systeme="posix", lecteur=lire)
    assert o.url == "https://site.fr/doc.pdf" and o.page == "https://site.fr/"
    assert o.resume() == "https://site.fr/doc.pdf (attribut étendu xdg (Linux))"
    piege = lecteur_xattr({"user.xdg.origin.url": b"https://x.fr/\x1b[2J\xe2\x80\xaeexe"})
    assert "\x1b" not in fi.origine_fichier(tmp_path / "a", "posix", piege).url
    assert fi.origine_fichier(tmp_path / "a", "posix", lecteur_xattr({})).resume() == fi.NON_RENSEIGNE


def test_origine_macos_plist_simule(tmp_path: Path) -> None:
    import plistlib  # noqa: PLC0415
    plist = plistlib.dumps(["https://dl.exemple.com/app.dmg", "https://exemple.com/telecharger"],
                           fmt=plistlib.FMT_BINARY)
    o = fi.origine_fichier(tmp_path / "app.dmg", "posix", lecteur_xattr({fi.XATTR_MACOS: plist}))
    assert o.url == "https://dl.exemple.com/app.dmg" and o.page == "https://exemple.com/telecharger"
    assert o.via == "macOS kMDItemWhereFroms"
    casse = lecteur_xattr({fi.XATTR_MACOS: b"bplist00 abime", "user.xdg.origin.url": b"https://repli.fr/"})
    assert fi.origine_fichier(tmp_path / "a", "posix", casse).url == "https://repli.fr/"


def test_lire_xattr_robuste(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def explose(_c: str, _n: str) -> bytes:
        raise AttributeError("pas de xattr")

    assert fi.lire_xattr(tmp_path, "user.x", explose) is None
    monkeypatch.delattr(fi.os, "getxattr", raising=False)
    monkeypatch.setattr(fi.sys, "platform", "linux")
    assert fi.lire_xattr(tmp_path, "user.xdg.origin.url") is None


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="attributs étendus Linux")
def test_origine_xattr_reel(tmp_path: Path) -> None:
    f = creer(tmp_path, "rapport.pdf", pdf())
    try:
        os.setxattr(f, "user.xdg.origin.url", b"https://intranet.exemple/rapport.pdf")
    except OSError:
        pytest.skip("système de fichiers sans attributs étendus utilisateur")
    a = fi.analyser(f)
    assert a.origine.url == "https://intranet.exemple/rapport.pdf"
    assert valeurs(a, "FICHIER & SYSTÈME")["Origine"].startswith("https://intranet.exemple/rapport.pdf")


def test_auteur_pdf_author_puis_creator(tmp_path: Path) -> None:
    assert fi.analyser(creer(tmp_path, "a.pdf", pdf())).auteur == "Jean (JD) Dupont"
    sans_auteur = (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n2 0 obj\n<< /Creator (Writer) >>\n"
                   b"endobj\ntrailer\n<< /Root 1 0 R /Info 2 0 R >>\n%%EOF\n")
    assert fi.analyser(creer(tmp_path, "b.pdf", sans_auteur)).auteur == "Writer (créateur)"


def test_auteur_exif(tmp_path: Path) -> None:
    a = fi.analyser(creer(tmp_path, "p.jpg", jpeg(artiste=b"Calvin Enos", copyright_=b"(c) 2026 CE")))
    assert a.auteur == "Calvin Enos"
    v = valeurs(a, "IMAGE")
    assert v["Artiste (EXIF)"] == "Calvin Enos" and v["Copyright (EXIF)"] == "(c) 2026 CE"
    assert fi.analyser(creer(tmp_path, "c.jpg", jpeg(copyright_=b"Studio X"))).auteur == "© Studio X"
    assert fi.analyser(creer(tmp_path, "d.jpg", jpeg())).auteur == "Canon EOS 5D (appareil photo)"


def test_auteur_audio_wav_et_flac(tmp_path: Path) -> None:
    a = fi.analyser(wav_avec_info(tmp_path / "s.wav", "Angélique Kidjo"))
    assert a.auteur == "Angélique Kidjo"
    v = valeurs(a, "AUDIO")
    assert v["Artiste"] == "Angélique Kidjo" and v["Titre"] == "Chanson" and v["Durée"] == "0:00:01"
    b = fi.analyser(flac_avec_vorbis(tmp_path / "m.flac", "Fela Kuti"))
    vb = valeurs(b, "AUDIO")
    assert b.auteur == "Fela Kuti" and vb["Durée"] == "0:00:02" and vb["Titre"] == "Morceau"


def test_auteur_docx(tmp_path: Path) -> None:
    assert fi.analyser(docx(tmp_path / "plan.docx")).auteur == "Calvin"


@pytest.mark.skipif(os.name == "nt", reason="propriétaire Unix")
def test_auteur_repli_proprietaire(tmp_path: Path) -> None:
    f = creer(tmp_path, "notes.txt", b"bonjour\n")
    a = fi.analyser(f)
    attendu = f"Non renseigné (propriétaire système : {proprio_attendu(f)})"
    assert a.auteur == attendu
    v = valeurs(a, "FICHIER & SYSTÈME")
    assert v["Auteur"] == attendu and v["Origine"] == "Non renseigné"
    cles = [fi._texte(r[0]) for r in a.tables[0].lignes]
    assert cles.index("Auteur") + 1 == cles.index("Origine")


def test_auteur_unifie_assaini() -> None:
    assert fi.auteur_unifie("  \x1b[31mPirate\u202e\x07 ", None) == "Pirate"
    assert fi.auteur_unifie("", None) == fi.NON_RENSEIGNE


@pytest.mark.parametrize("colonnes", ["122", "84", "50"])
def test_synthese_affiche_toujours_auteur_et_origine(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                    monkeypatch: pytest.MonkeyPatch, colonnes: str) -> None:
    monkeypatch.setenv("COLUMNS", colonnes)
    f = creer(tmp_path, "vide.bin", b"")
    fi.traiter(f, dossier_rapports=tmp_path / "r")
    lignes = capture(capsys).splitlines()
    verifier_alignement(lignes, min(int(colonnes) - 4, 118))
    debut = next(k for k, ligne in enumerate(lignes) if "SYNTHÈSE" in ligne)
    synthese = blocs_tableaux(lignes[debut - 1:])[0]
    texte = "\n".join(synthese)
    assert re.search(r"\| Auteur +\| Non renseigné", texte) and re.search(r"\| Origine +\| Non renseigné", texte)
    assert fi.AUTEUR_SCRIPT in "\n".join(lignes) or int(colonnes) < 84


def test_synthese_avec_auteur_et_origine_reels(tmp_path: Path) -> None:
    a = fi.analyser(creer(tmp_path, "a.pdf", pdf()))
    a.origine = fi.Origine("https://exemple.fr/a.pdf", "", "", "attribut étendu xdg (Linux)")
    sortie = fi.rendre_table(fi.table_synthese(a), 110, fi.sans_style)
    verifier_alignement(sortie, 110)
    texte = "\n".join(sortie)
    assert "| Auteur" in texte and "Jean (JD) Dupont" in texte
    assert "https://exemple.fr/a.pdf (attribut étendu xdg (Linux))" in texte
    assert texte.count("SYNTHÈSE") == 1 and len(blocs_tableaux(sortie)) == 1


def test_signature_banniere_bilan_et_rapport(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fi.bandeau(100)
    assert "par Calvin Enos (@Calvin-Enos)" in capture(capsys)
    bilan = "\n".join(fi.rendre_table(fi.table_bilan([], [], 0.1), 110, fi.sans_style))
    assert f"par {fi.AUTEUR_SCRIPT}" in bilan
    a = fi.analyser(creer(tmp_path, "n.txt", b"x"))
    rapport, _ = fi.ecrire_rapport(a, 0.1, tmp_path / "r")
    assert rapport is not None
    lignes = rapport.read_text(encoding="utf-8-sig").splitlines()
    assert lignes[1].endswith(f"- {fi.SIGNATURE}") and lignes[-1] == f"-- {fi.SIGNATURE} --"
    assert "| Auteur" in "\n".join(lignes) and "| Origine" in "\n".join(lignes)
    verifier_alignement(lignes, fi.LARGEUR_RAPPORT)
