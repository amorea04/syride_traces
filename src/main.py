"""
Script used to scrap syride website to
download traces of a list of pilot.

La liste des vols de chaque pilote est lue par HTTP simple (sans Chrome). Chrome n'est ouvert que
s'il y a des fiches de vol à lire. Si Cloudflare ou Turnstile affiche une vérification, le script
se met en pause jusqu'à ce qu'elle soit validée dans la fenêtre.

Déroulement en 3 phases :
  1. liste des vols de TOUS les pilotes (HTTP, sans Chrome) et réconciliation avec le disque :
     vols nouveaux, modifiés, absents de Syride, réapparus ; rapport des doublons probables
  2. lecture des dossiers, puis consultation des fiches des vols à compléter : enregistrement
     de la fiche brute (qui contient la trace) et des informations propres à la fiche, pour tous
     les pilotes ; téléchargement des GPX / IGC pour le SEUL pilote du compte Syride du .env
     (params_scrap_syride.PILOTE_DU_COMPTE) : Syride réserve les fichiers au propriétaire du vol
  3. mise à jour de la base SQLite, puis génération du pkl

Options (valeurs 0 / 1 pour les interrupteurs) :
  uv run python main.py                    les 3 phases, puis le pkl
  --pilots AdrienM,j2f                     pilotes scrapés (défaut : ceux marqués True dans PILOTES) ;
                                           le pkl reprend toujours tous les pilotes connus
  --scrape 0                               saute la phase 1 : on complète seulement les vols déjà
                                           présents sur le disque
  --max-sheets 45                          s'arrête après 45 fiches consultées (défaut :
                                           MAX_SHEETS_PAR_LANCEMENT ; 0 = sans plafond)
  --backfill-raw 0                         ne repasse pas par les vols à qui il ne manque que la
                                           fiche brute (1 par défaut : rattrapage progressif)
  --files auto|none|gpx|gpx,igc            fichiers téléchargés pour le pilote du compte : auto
                                           (défaut) = FICHIERS_DU_COMPTE ; none = aucun
                                           téléchargement (ni connexion)
  --fill-igc 1                             complète aussi l'IGC des vols du pilote du compte qui ont
                                           déjà leur GPX (attention : une fiche consultée par vol)
  --reparse 1                              remplace les phases 1 et 2 par la réanalyse hors ligne des
                                           fiches brutes (ni réseau, ni Chrome), puis phase 3 et pkl
  --pkl 0                                  ne génère pas le pkl
  --regen-sites 1                          recrée entièrement le dictionnaire des coordonnées des sites
  --publish 1                              après le pkl, publie la webapp (src/publish.py : export, build,
                                           contrôles, déploiement Cloudflare Pages) ; fonctionne aussi
                                           avec --pkl 0 (le pkl existant est alors publié)
  --path <dossier>                         dossier des données (défaut : params.main_path)
  --db <chemin>                            base SQLite (défaut : <dossier des données>/flights.db) ;
                                           avec une valeur personnalisée, exige --pkl 0 ou --dry-run 1
  --dry-run 1                              SIMULATION : la phase 1 lit les listes sur Syride mais
                                           n'écrit rien ; la phase 2 liste ce qui serait fait, sans
                                           ouvrir Chrome, sans fiche, sans téléchargement, sans pkl
                                           ni publication (sans --db, l'index est lu sur une copie
                                           temporaire de la base ; avec --db, ce fichier est mis à
                                           jour : utiliser une copie)
"""

# Imports
import argparse
import sys

import params_scrap_syride as params

VALID_FILE_EXTENSIONS = ("gpx", "igc")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Récupère sur Syride les vols des pilotes suivis, met à jour la base SQLite "
        "et génère le pkl (voir l'en-tête de main.py).")
    switch = {"type": int, "choices": (0, 1)}

    target = parser.add_argument_group("Pilotes et données")
    target.add_argument(
        "--pilots", type=str, default=None,
        help="Pilotes scrapés, séparés par des virgules (défaut : ceux marqués True dans "
        "params_scrap_syride.PILOTES). Le pkl reprend toujours tous les pilotes connus.")
    target.add_argument(
        "--path", type=str, default=None,
        help="Dossier des données (défaut : params_scrap_syride.main_path).")
    target.add_argument(
        "--db", type=str, default=None,
        help="Base SQLite (défaut : <dossier des données>/flights.db). Une base personnalisée "
        "exige --pkl 0 ou --dry-run 1 (le pkl lit la base par défaut).")

    scraping = parser.add_argument_group("Scraping")
    scraping.add_argument(
        "--scrape", default=1, **switch,
        help="Phase 1, lecture de la liste des vols : 1 (défaut) ; 0 = compléter seulement les "
        "vols déjà présents sur le disque.")
    scraping.add_argument(
        "--max-sheets", type=int, default=None,
        help="Nombre maximum de fiches de vol consultées (défaut : "
        f"params_scrap_syride.MAX_SHEETS_PAR_LANCEMENT, {params.MAX_SHEETS_PAR_LANCEMENT} ; "
        "0 = pas de plafond). Arrêt plus tôt si Syride bloque.")
    scraping.add_argument(
        "--backfill-raw", default=1, **switch,
        help="1 (défaut) = rattraper aussi les fiches brutes manquantes des vols déjà connus ; "
        "0 = ne lire que les fiches utiles aux informations et aux fichiers.")
    scraping.add_argument(
        "--files", type=str, default="auto",
        help=f"Fichiers téléchargés pour le pilote du compte Syride ({params.PILOTE_DU_COMPTE}), "
        "seul autorisé par Syride : auto (défaut) = params_scrap_syride.FICHIERS_DU_COMPTE ; "
        "none, gpx ou gpx,igc.")
    scraping.add_argument(
        "--fill-igc", default=0, **switch,
        help="1 = compléter aussi l'IGC des vols du pilote du compte qui ont déjà leur GPX (une "
        "fiche consultée par vol : consomme le quota quotidien). 0 par défaut.")
    scraping.add_argument(
        "--reparse", default=0, **switch,
        help="1 = réanalyse hors ligne des fiches brutes (ni réseau, ni Chrome) à la place des "
        "phases 1 et 2 ; puis phase 3 et pkl comme d'habitude.")
    scraping.add_argument(
        "--dry-run", default=0, **switch,
        help="1 = simulation : la liste des vols est lue sur Syride mais rien n'est écrit ; "
        "liste les vols à compléter sans ouvrir Chrome ni consulter de fiche, sans pkl ni "
        "publication.")

    output = parser.add_argument_group("Pkl et publication")
    output.add_argument(
        "--pkl", default=1, **switch,
        help="Génération du pkl : 1 (défaut) ; 0 = non.")
    output.add_argument(
        "--regen-sites", default=0, **switch,
        help="1 = recréer entièrement le dictionnaire des coordonnées des sites "
        "(sites_coordinates.json). 0 par défaut : mise à jour incrémentale.")
    output.add_argument(
        "--publish", default=0, **switch,
        help="1 = après le pkl (ou avec --pkl 0, à partir du pkl existant), publier la webapp "
        "avec src/publish.py. 0 par défaut. Ignoré avec --dry-run 1.")
    return parser


def parse_files_option(value: str):
    """
    Valeur de --files. Retourne None pour « auto » (params.FICHIERS_DU_COMPTE), sinon le tuple
    d'extensions du pilote du compte ((), ("gpx",), ("gpx", "igc")).
    Lève ValueError si la valeur n'est pas reconnue.
    """
    text = ("auto" if value is None else value).strip().lower()
    if text == "auto":
        return None
    if text == "none":
        return ()
    extensions = tuple(e.strip() for e in text.split(",") if e.strip())
    if not extensions or any(e not in VALID_FILE_EXTENSIONS for e in extensions):
        raise ValueError(
            f"--files : valeur {value!r} invalide (attendu : auto, none, gpx ou gpx,igc)")
    return extensions


def parse_args(argv=None):
    """
    Analyse la ligne de commande. Ajoute à l'objet retourné `files_override` (None = auto, sinon
    tuple d'extensions pour le pilote du compte).
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.files_override = parse_files_option(args.files)
    except ValueError as e:
        parser.error(str(e))
    if args.max_sheets is not None and args.max_sheets < 0:
        parser.error("--max-sheets : valeur positive attendue (0 = pas de plafond)")
    if args.db and args.pkl == 1 and not args.dry_run:
        parser.error("--db personnalisé : ajouter --pkl 0 (ou --dry-run 1), car la génération "
                     "du pkl lit toujours <dossier des données>/flights.db")
    return args


def effective_files(pilotes, files_override, account_pilot=None, account_files=None) -> dict:
    """
    Fichiers téléchargés par pilote : {pilote: tuple d'extensions}. Syride ne propose les fichiers
    qu'au propriétaire du vol connecté : le dictionnaire ne contient que le pilote du compte
    (params.PILOTE_DU_COMPTE), s'il fait partie de l'exécution et qu'au moins un fichier est
    demandé ; sinon il est vide (aucune connexion, aucun téléchargement).
    """
    account_pilot = params.PILOTE_DU_COMPTE if account_pilot is None else account_pilot
    if files_override is not None:
        files = tuple(files_override)
    else:
        files = tuple(params.FICHIERS_DU_COMPTE if account_files is None else account_files)
    return {account_pilot: files} if account_pilot in pilotes and files else {}


def main(argv=None):
    args = parse_args(argv)

    # Imports tardifs : browser_session charge Chrome (undetected_chromedriver), inutile pour
    # analyser la ligne de commande.
    from browser_session import process_pilots
    from create_global_pkl import PklBuildError, create_gobal_flight_data

    main_path = args.path if args.path is not None else params.main_path

    if args.pilots:
        pilotes = [p.strip() for p in args.pilots.split(",")]
    else:
        pilotes = params.pilots

    # Le pkl est toujours construit à partir de TOUS les pilotes connus
    # (sinon un run avec --pilots écraserait le pkl global avec ces seuls pilotes).
    dict_filenames = dict(params.dict_pilotes)
    known_folders = set(dict_filenames.values())
    for p in pilotes:
        if p not in known_folders:
            dict_filenames[p.lower()] = p

    files_by_pilot = effective_files(pilotes, args.files_override)
    fill_igc = bool(args.fill_igc)
    if fill_igc and not any("igc" in files for files in files_by_pilot.values()):
        print(f"--fill-igc ignoré : seul le pilote du compte ({params.PILOTE_DU_COMPTE}) peut "
              "télécharger ses IGC ; il ne fait pas partie de cette exécution, ou --files exclut "
              "l'IGC.")
        fill_igc = False

    # Plafond de fiches par lancement (Syride en autorise ~50 par jour)
    max_sheets = args.max_sheets
    if max_sheets is None:
        max_sheets = params.MAX_SHEETS_PAR_LANCEMENT or 0

    # Scraping / complétion : une seule fenêtre pour tous les pilotes
    result = process_pilots(
        path=main_path,
        pilots=pilotes,
        do_scrape=bool(args.scrape),
        max_sheets=max_sheets if max_sheets > 0 else None,
        fill_igc=fill_igc,
        db_path=args.db,
        dry_run=bool(args.dry_run),
        files_by_pilot=files_by_pilot,
        backfill_raw=bool(args.backfill_raw),
        reparse=bool(args.reparse),
    )

    print(f"Fiches de vol consultées : {result['sheets_used']}")
    if result["pending"]:
        print(f"Vols restant à compléter : {result['pending']}")
    if result["failed_pilots"]:
        print(f"Pilotes en échec : {', '.join(result['failed_pilots'])}")

    if args.dry_run:
        return

    # Le pkl est généré même si Syride a limité les téléchargements : il contient tous
    # les vols dont la fiche a été lue.
    if args.pkl == 1:
        print("Génération du fichier global flight data...")
        try:
            create_gobal_flight_data(
                common_filename=main_path,
                dict_filenames=dict_filenames,
                regenerate_sites=bool(args.regen_sites),
            )
        except PklBuildError as e:
            print(f"\nERREUR pkl : {e}")
            sys.exit(1)

    if args.publish == 1:
        import publish

        sys.exit(publish.main([]))


if __name__ == "__main__":
    main()
