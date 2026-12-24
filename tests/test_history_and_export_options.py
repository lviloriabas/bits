"""El historial del visor y las casillas con las que arranca una ejecución.

El visor abre una ejecución sin tener que buscarla a mano: lista las últimas y
carga la elegida. Y el cuadro «Salidas» arranca marcado como se entrega
habitualmente (un solo PDF separado por matrícula, con las posibles
discrepancias al final) para no tener que marcarlo en cada ejecución.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QToolButton

from app.gui.csv_utils import find_run_dirs
from app.gui.csv_viewer import CsvViewerWindow
from app.gui.export_options import ExportOptionsGroup
from app.reports.csv_reporter import CSV_DATE_MONTH_END, CSV_DATE_SPECIFIC
from app.gui.widgets import SpinBoxWithButtons


def _run(root: Path, name: str, mtime: float) -> Path:
    run = root / name
    datos = run / "datos"
    datos.mkdir(parents=True)
    (datos / f"{name}.CSV").write_text(
        "file,page,log_number\na.pdf,1,1234500\n", encoding="utf-8"
    )
    os.utime(run, (mtime, mtime))
    return run


def test_las_corridas_se_listan_de_la_mas_reciente_a_la_mas_antigua(tmp_path: Path):
    vieja = _run(tmp_path, "BITS 16 AUG 2026 20 54", 1_000_000)
    nueva = _run(tmp_path, "BITS 18 AUG 2026 05 42", 3_000_000)
    media = _run(tmp_path, "BITS 17 AUG 2026 05 50", 2_000_000)
    # Junto a las ejecuciones viven carpetas que no lo son.
    (tmp_path / "logs").mkdir()
    (tmp_path / "firmas_dataset").mkdir()
    (tmp_path / ".performance.json").write_text("{}", encoding="utf-8")

    assert find_run_dirs(tmp_path) == [nueva, media, vieja]
    assert find_run_dirs(tmp_path, 2) == [nueva, media]
    assert find_run_dirs(tmp_path / "no_existe") == []


def test_las_corridas_historicas_con_el_csv_en_la_raiz_tambien_cuentan(tmp_path: Path):
    antigua = tmp_path / "BITS VIEJO"
    antigua.mkdir()
    (antigua / "BITS VIEJO.CSV").write_text("file,page\na.pdf,1\n", encoding="utf-8")

    assert find_run_dirs(tmp_path) == [antigua]


def test_el_historial_abre_la_corrida_elegida(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    _run(tmp_path, "BITS 16 AUG 2026 20 54", 1_000_000)
    nueva = _run(tmp_path, "BITS 18 AUG 2026 05 42", 3_000_000)
    viewer = CsvViewerWindow(tmp_path)
    try:
        assert [
            viewer.history_combo.itemText(index)
            for index in range(viewer.history_combo.count())
        ] == [
            "Seleccionar ejecución",
            "BITS 18 AUG 2026 05 42",
            "BITS 16 AUG 2026 20 54",
        ]
        # Abre en su propia opción: ninguna ejecución está cargada todavía,
        # y ver un nombre ahí hacía creer que ya se había elegido.
        assert viewer.history_combo.currentIndex() == 0
        assert viewer.history_combo.currentData() is None
        assert viewer.table_model.rowCount() == 0

        # Elegir la opción de abrir no carga nada; la ejecución sí.
        viewer._on_history_activated(0)
        assert viewer.table_model.rowCount() == 0

        viewer._on_history_activated(1)

        assert viewer._folder == nueva
        assert viewer.table_model.rowCount() == 1
        # La ejecución abierta queda marcada en la lista, se haya llegado a ella
        # por el historial o buscándola a mano.
        viewer.load_folder(tmp_path / "BITS 16 AUG 2026 20 54")
        assert viewer.history_combo.currentText() == "BITS 16 AUG 2026 20 54"
    finally:
        viewer.pdf_viewer.shutdown()
        viewer.close()
        app.processEvents()


def test_sin_corridas_el_historial_lo_dice_y_no_se_puede_usar(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    viewer = CsvViewerWindow(tmp_path)
    try:
        assert not viewer.history_combo.isEnabled()
        assert "No hay ejecuciones" in viewer.history_combo.currentText()
        assert viewer.history_combo.currentData() is None
    finally:
        viewer.pdf_viewer.shutdown()
        viewer.close()
        app.processEvents()


def test_las_salidas_arrancan_en_un_pdf_por_matricula_con_discrepancias(
    tmp_path: Path,
):
    QApplication.instance() or QApplication([])
    # Con su propio archivo de preferencias, para que lo que tenga guardado
    # quien ejecuta las pruebas no decida con que arranca el cuadro. Solo
    # lleva las paginas por parte, que aqui no se miran: el resto de esta
    # prueba es lo que trae el programa cuando no hay nada elegido.
    (tmp_path / "airvault.json").write_text(
        '{"paginas_por_batch": 400}', encoding="utf-8"
    )
    options = ExportOptionsGroup(raiz=tmp_path)

    assert isinstance(options.output_mode_combo, QComboBox)
    etiquetas = {
        etiqueta.text() for etiqueta in options.findChildren(QLabel)
    }
    assert "Formato:" in etiquetas
    assert "Fecha de bitácora:" in etiquetas
    assert "PDF:" not in etiquetas
    assert options.un_solo_pdf()
    assert options.csv_date_mode_combo.itemText(0) == "Fin de mes"
    assert options.csv_date_mode_combo.itemText(1) == "Día exacto"
    # Sin nada guardado todavia, la primera de la lista.
    assert options.csv_date_mode() == CSV_DATE_MONTH_END
    assert options.csv_date_mode_combo.maxVisibleItems() == 12
    assert options.csv_date_mode_combo.minimumContentsLength() == 14
    assert isinstance(options.separation_button, QToolButton)
    assert options.separation_button.menu() is options.separation_menu
    assert options.separation_button.property("menuRole") == "dropdown"
    assert options.matricula_check.isChecked()
    assert not options.mes_check.isChecked()
    assert options.separar_por() == ["avion"]
    # Lo que se marca es una sospecha, y el texto lo dice igual que el PDF.
    assert options.discrepancias_check.text() == "Posibles discrepancias"
    assert options.discrepancias_check.isChecked()
    assert not options.errores_check.isChecked()
    assert isinstance(options.partes_control, SpinBoxWithButtons)
    assert options.partes_spin.parentWidget() is options.partes_control
    options.resize(640, options.sizeHint().height())
    options.layout().activate()
    assert options.output_mode_combo.x() == options.csv_date_mode_combo.x()
    assert options.output_mode_combo.width() == options.csv_date_mode_combo.width()
    assert options.output_mode_combo.geometry().right() < options.separation_button.x()
    assert options.separation_button.geometry().right() == options.partes_check.geometry().right()
    assert options.csv_date_mode_combo.geometry().right() < options.partes_check.x()
    assert options.partes_check.geometry().right() < options.partes_control.x()
    assert not options.partes_control.up_button.isEnabled()
    assert not options.partes_control.down_button.isEnabled()

    options.partes_check.setChecked(True)
    assert options.partes_control.up_button.isEnabled()
    assert options.partes_control.down_button.isEnabled()

    options.set_un_solo_pdf(False)
    assert not options.un_solo_pdf()
    assert not options.partes_check.isEnabled()


def test_la_politica_de_fecha_se_recuerda_para_la_proxima_vez(tmp_path: Path):
    """La ventana abre en la ultima elegida, no en una fija del programa."""
    QApplication.instance() or QApplication([])
    options = ExportOptionsGroup(raiz=tmp_path)
    assert options.csv_date_mode() == CSV_DATE_MONTH_END

    options.csv_date_mode_combo.setCurrentIndex(1)
    assert options.csv_date_mode() == CSV_DATE_SPECIFIC
    guardado = json.loads(
        (tmp_path / "airvault.json").read_text(encoding="utf-8")
    )
    assert guardado["csv_date_mode"] == CSV_DATE_SPECIFIC

    # Abrir de nuevo el programa: la eleccion sigue en pie.
    assert ExportOptionsGroup(raiz=tmp_path).csv_date_mode() == (
        CSV_DATE_SPECIFIC
    )

    # Y volver atras tambien se recuerda.
    options.csv_date_mode_combo.setCurrentIndex(0)
    assert ExportOptionsGroup(raiz=tmp_path).csv_date_mode() == (
        CSV_DATE_MONTH_END
    )


def test_una_preferencia_de_fecha_ilegible_abre_en_la_primera(tmp_path: Path):
    """Un valor que ya no existe no deja el desplegable en blanco."""
    QApplication.instance() or QApplication([])
    (tmp_path / "airvault.json").write_text(
        '{"csv_date_mode": "lo_que_sea"}', encoding="utf-8"
    )
    options = ExportOptionsGroup(raiz=tmp_path)
    assert options.csv_date_mode() == CSV_DATE_MONTH_END


def test_la_cantidad_de_paginas_se_recuerda_entre_los_dos_lugares(tmp_path):
    app = QApplication.instance() or QApplication([])
    (tmp_path / "airvault.json").write_text(
        '{"paginas_por_batch": 275}\n', encoding="utf-8"
    )
    options = ExportOptionsGroup(raiz=tmp_path)
    assert options.partes_spin.value() == 275

    options.partes_spin.setValue(425)

    from app.gui.airvault_window import AirVaultWindow

    ventana = AirVaultWindow(tmp_path)
    try:
        assert ventana.limite_batch_spin.value() == 425
    finally:
        ventana.close()
        app.processEvents()
