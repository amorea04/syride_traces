"""Tests de la ligne de commande de main.py (analyse des options, sans réseau ni Chrome)."""

import pytest

import main
import params_scrap_syride as params


def test_valeurs_par_defaut():
    args = main.parse_args([])
    assert args.files == "auto" and args.files_override is None
    assert args.backfill_raw == 1 and args.reparse == 0 and args.fill_igc == 0
    assert args.scrape == 1 and args.dry_run == 0 and args.db is None


@pytest.mark.parametrize("value,expected", [
    ("auto", None), ("none", ()), ("gpx", ("gpx",)), ("gpx,igc", ("gpx", "igc")),
    ("GPX, IGC", ("gpx", "igc")),
])
def test_option_files(value, expected):
    assert main.parse_args(["--files", value]).files_override == expected


@pytest.mark.parametrize("value", ["kml", "gpx,foo", "", "tout"])
def test_option_files_invalide(value, capsys):
    with pytest.raises(SystemExit):
        main.parse_args(["--files", value])
    assert "--files" in capsys.readouterr().err


def test_scroll_supprime(capsys):
    with pytest.raises(SystemExit):
        main.parse_args(["--scroll", "30"])


@pytest.mark.parametrize("option", ["--scrape", "--fill-igc", "--reparse", "--dry-run", "--pkl",
                                    "--publish", "--regen-sites", "--backfill-raw"])
def test_interrupteurs_0_ou_1(option):
    with pytest.raises(SystemExit):
        main.parse_args([option, "2"])


def test_max_sheets_negatif():
    with pytest.raises(SystemExit):
        main.parse_args(["--max-sheets", "-1"])


def test_reparse_et_backfill():
    args = main.parse_args(["--reparse", "1", "--backfill-raw", "0"])
    assert args.reparse == 1 and args.backfill_raw == 0
    with pytest.raises(SystemExit):
        main.parse_args(["--backfill-raw", "2"])


def test_db_personnalisee_exige_pas_de_pkl(capsys):
    with pytest.raises(SystemExit):
        main.parse_args(["--db", "/x/flights.db"])
    assert "--pkl 0" in capsys.readouterr().err
    assert main.parse_args(["--db", "/x/flights.db", "--dry-run", "1"]).db == "/x/flights.db"
    assert main.parse_args(["--db", "/x/flights.db", "--pkl", "0"]).db == "/x/flights.db"


def test_fichiers_reserves_au_pilote_du_compte():
    assert params.PILOTE_DU_COMPTE == "AdrienM" and params.FICHIERS_DU_COMPTE == ("gpx", "igc")
    assert main.effective_files(["AdrienM", "j2f"], None) == {"AdrienM": ("gpx", "igc")}
    # --files ne s'applique qu'au pilote du compte : les autres ne téléchargent jamais
    assert main.effective_files(["AdrienM", "j2f"], ("gpx",)) == {"AdrienM": ("gpx",)}
    assert main.effective_files(["AdrienM"], ()) == {}
    assert main.effective_files(["j2f"], ("gpx", "igc")) == {}


class _Recorder:
    """Remplace process_pilots / create_gobal_flight_data pour observer ce que main() demande."""

    def __init__(self):
        self.calls = []

    def process_pilots(self, **kwargs):
        self.calls.append(kwargs)
        return {"sheets_used": 0, "pending": 0, "failed_pilots": []}


@pytest.fixture
def recorder(monkeypatch):
    import sys
    import types
    rec = _Recorder()
    try:
        import undetected_chromedriver  # noqa: F401
    except ImportError:
        sys.modules["undetected_chromedriver"] = types.ModuleType("undetected_chromedriver")
    import browser_session
    monkeypatch.setattr(browser_session, "process_pilots", rec.process_pilots)
    return rec


def test_main_transmet_les_options(recorder, capsys):
    main.main(["--dry-run", "1", "--pilots", "AdrienM,j2f", "--db", "/x/copie.db",
               "--files", "gpx", "--backfill-raw", "0", "--reparse", "1", "--fill-igc", "1"])
    kwargs = recorder.calls[0]
    out = capsys.readouterr().out
    assert kwargs["db_path"] == "/x/copie.db" and kwargs["dry_run"] is True
    assert kwargs["files_by_pilot"] == {"AdrienM": ("gpx",)} and kwargs["backfill_raw"] is False
    assert kwargs["reparse"] is True and kwargs["pilots"] == ["AdrienM", "j2f"]
    assert "files_override" not in kwargs
    # --fill-igc : aucun pilote n'a l'IGC avec --files gpx -> message, option neutralisée
    assert "--fill-igc ignoré" in out and kwargs["fill_igc"] is False


def test_main_fill_igc_avec_profil_igc(recorder, capsys):
    main.main(["--dry-run", "1", "--pilots", "AdrienM,j2f", "--fill-igc", "1"])
    assert recorder.calls[0]["fill_igc"] is True
    assert "--fill-igc ignoré" not in capsys.readouterr().out


def test_main_fill_igc_sans_pilote_igc(recorder, capsys):
    main.main(["--dry-run", "1", "--pilots", "j2f", "--fill-igc", "1"])
    assert recorder.calls[0]["fill_igc"] is False
    assert "--fill-igc ignoré" in capsys.readouterr().out


@pytest.mark.parametrize("argv,expected", [
    ([], 50), (["--max-sheets", "12"], 12), (["--max-sheets", "0"], None),
])
def test_main_plafond_de_fiches(recorder, argv, expected):
    # Défaut : MAX_SHEETS_PAR_LANCEMENT (50) ; 0 = sans plafond.
    assert params.MAX_SHEETS_PAR_LANCEMENT == 50
    main.main(["--dry-run", "1", "--pilots", "j2f"] + argv)
    assert recorder.calls[0]["max_sheets"] == expected
