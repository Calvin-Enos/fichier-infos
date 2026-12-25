# Infos fichier

Outil Python en console pour **tout savoir sur n’importe quel fichier, en lecture seule**. Colle ou glisse un chemin : le script affiche d’abord un tableau de synthèse, puis le détail classé dans des tableaux ASCII strictement alignés. Le fichier analysé n’est **jamais modifié**.

**Auteur :** Calvin Enos ([@Calvin-Enos](https://github.com/Calvin-Enos))

## Fonctionnalités

- **Tableaux ASCII adaptatifs** : `SYNTHÈSE`, `FICHIER & SYSTÈME`, tableaux propres au contenu, puis `BILAN`. Les colonnes s’ajustent à la largeur du terminal ; un écran étroit bascule en fiches, sans casser l’alignement.
- **100 % bibliothèque standard** : aucune dépendance pip pour l’exécution. Python 3.9+ suffit.
- **Plus de 50 signatures (magic bytes)** : PDF, PNG, JPEG, GIF, BMP, WebP, ICO, HEIC, AVIF, ZIP et dérivés (DOCX, XLSX, PPTX, ODT, EPUB, APK, JAR), 7z, RAR, GZIP, BZIP2, XZ, TAR, ELF, PE, Mach-O, SQLite, MP3, AAC, WAV, FLAC, Ogg, MP4, MOV, MKV, WebM, AVI, scripts `#!`, JSON, JSON Lines, XML, HTML, CSV, texte, etc.
- **Discordance extension / contenu** : un exécutable déguisé (ELF, PE, Mach-O, script…) déclenche l’alerte `[!] DANGER`.
- **Pièges du nom** : double extension (`facture.pdf.exe`), caractères d’inversion de texte (bidi, U+202E), espaces masquant l’extension, séquences ANSI.
- **Empreintes et entropie en une seule lecture** : MD5, SHA-1, SHA-256 et entropie de Shannon, par blocs de 1 Mio (mémoire constante).
- **Analyseurs de contenu** :
  - texte, JSON, JSON Lines, CSV (encodage, fins de ligne, validité, colonnes) ;
  - ZIP et TAR (taux de compression, **Zip Slip**, **bombe de décompression**, plus gros fichiers) ;
  - images PNG, JPEG (EXIF), GIF, BMP, WebP, ICO ;
  - base **SQLite** ouverte en lecture seule immuable ;
  - PDF (pages, métadonnées, chiffrement, JavaScript) ;
  - exécutables ELF, PE, Mach-O ;
  - audio WAV et FLAC ;
  - documents DOCX (titre, auteur).
- **Champs permanents `Auteur` et `Origine`** : Windows `Zone.Identifier`, Linux `xattr` (`user.xdg.origin.url`), macOS `kMDItemWhereFroms`. Si l’auteur n’est pas dans le fichier, le propriétaire système est indiqué.
- **Rapports atomiques** dans le dossier `infos fichier/` à côté du script. Un rapport existant n’est jamais écrasé (`nom.txt`, puis `nom (2).txt`, …).
- **Modes interactif et ligne de commande** : session avec commandes (`q`, `?`, `r`, `m`), ou analyse directe de fichiers et dossiers.

## Prérequis

| Outil | Rôle | Installation |
|---|---|---|
| **Python 3.9+** | Exécuter le script | Windows : `winget install Python.Python.3.13` (ou [python.org](https://www.python.org/downloads/), en cochant « Add python.exe to PATH »). Debian/Ubuntu : `sudo apt install python3 python3-venv`. macOS : `brew install python`. |

Aucune dépendance pip n’est requise pour analyser des fichiers. `requirements.txt` le rappelle et mentionne seulement `pytest`, optionnel, pour les tests.

## Installation et lancement clé en main

Clone le dépôt, puis place-toi à sa racine.

### Windows

1. Double-clique sur `run.bat`. Au premier lancement, l’environnement `.venv` est créé (aucune connexion Internet n’est nécessaire : pas de paquet à installer).
2. Une invite s’affiche : colle ou glisse le chemin d’un fichier ou d’un dossier.

Autres façons de lancer :

- glisser un fichier ou un dossier sur `run.bat` : il est analysé directement ;
- `setup.bat` : installe ou répare l’environnement sans rien lancer.

### Linux / macOS

```bash
chmod +x setup.sh run.sh   # si les droits d’exécution ont été perdus
./setup.sh                 # installe ou répare l’environnement, sans rien lancer
./run.sh                   # installe .venv au premier lancement, puis ouvre la session
./run.sh photo.jpg
```

Le dossier `.venv` n’est pas fourni dans le dépôt : il dépend du système et est créé sur ta machine. Pour le réparer, relance `setup.bat` ou `./setup.sh` (l’environnement cassé est recréé).

## Utilisation en ligne de commande

Après installation de l’environnement :

```bash
# Windows
run.bat
run.bat photo.jpg
run.bat "D:\Téléchargements\rapport.pdf"
run.bat -r --rapide projet\
run.bat --sans-rapport --sans-couleur notes.txt
run.bat --help

# Linux / macOS
./run.sh
./run.sh photo.jpg
./run.sh "/chemin/du/fichier"
./run.sh -r --rapide projet/
./run.sh --sans-rapport --sans-couleur notes.txt
./run.sh --help
```

Appel direct du script Python (l’environnement `.venv` doit déjà exister, ou utilise le Python du système) :

```bash
python3 fichier_infos.py --help
python3 fichier_infos.py photo.jpg
.venv/bin/python fichier_infos.py -r --rapide projet/
```

Sous Windows, l’interpréteur de l’environnement est `.venv\Scripts\python.exe`.

| Option | Effet |
|---|---|
| `-r`, `--recursif` | Inclure les sous-dossiers des dossiers donnés |
| `--rapide` | Fichiers de plus de 64 Mio : ni empreintes ni lecture complète (entropie estimée) |
| `--sans-rapport` | Ne pas écrire de rapport texte |
| `--sans-couleur` | Désactiver les couleurs (ou `NO_COLOR=1`, `FORCE_COLOR=0`, `TERM=dumb`) |
| `-h`, `--help` | Afficher l’aide complète |

Sans argument, le script demande un chemin. On peut coller un chemin entre guillemets, une URI `file://`, ou glisser le fichier dans la fenêtre. Code de sortie : `0` si tout est lisible, `1` sinon. `Ctrl+C` pendant la lecture abandonne cette lecture ; le reste est affiché.

### Commandes de session

| Touche | Action |
|---|---|
| `chemin` | Analyser un fichier, ou tous ceux d’un dossier |
| `q` | Quitter (affiche le récapitulatif) |
| `?` | Afficher l’aide |
| `r` | Récapitulatif des fichiers déjà analysés |
| `m` | Basculer mode complet / mode rapide |

## Rapports et lecture seule

- Les rapports texte sont écrits dans `infos fichier/`, à côté du script. L’écriture est atomique (fichier temporaire, puis remplacement).
- Le dossier des rapports est ignoré lorsqu’on analyse un répertoire.
- Une base SQLite est ouverte en lecture seule immuable : ni le fichier ni son horodatage ne changent.
- Les noms piégés (ANSI, bidi) sont neutralisés à l’affichage et dans le rapport.

## Tests

`pytest` n’est pas requis pour utiliser l’outil. Pour lancer la suite :

```bash
python3 -m venv .venv
# Windows : .venv\Scripts\activate
source .venv/bin/activate
python -m pip install pytest
python -m pytest test_fichier_infos.py
```

Les tests créent de vrais fichiers synthétiques (PNG, JPEG, ZIP, SQLite, PDF, ELF, PE, etc.) dans un dossier temporaire. Aucune dépendance en dehors de pytest et de la bibliothèque standard.

## Structure du projet

```
.
├── fichier_infos.py         # Script principal
├── test_fichier_infos.py    # Tests pytest
├── requirements.txt         # Stdlib uniquement ; pytest optionnel pour les tests
├── setup.bat / run.bat      # Installation et lancement Windows
├── setup.sh / run.sh        # Installation et lancement Linux / macOS
├── README.md
├── .gitignore
└── .gitattributes
```

Fichiers et dossiers créés à l’usage, non versionnés : `.venv/`, `infos fichier/`, caches pytest et bytecode Python.
