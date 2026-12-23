"""Comportamiento compartido por las ventanas de trabajo y los diálogos."""

from __future__ import annotations

from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QThread
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QWidget

from app.gui import responsive, theme
from app.gui.csv_viewer import CsvViewerWindow
from app.gui.editor_window import EditorWindow
from app.gui.fleet_editor import FleetEditorDialog, FleetStore
from app.gui.main_window import MainWindow
from app.gui.web_reports_window import WebReportsWindow
from app.gui.widgets import BarraProgreso, mostrar_ventana


@pytest.fixture
def escritorio(app, monkeypatch):
    monkeypatch.setattr(responsive, "available_area", lambda *_: QRect(0, 0, 1920, 1040))
    monkeypatch.setattr(theme, "guardar_tema", lambda _: True)
    theme.install_application_theme(app)
    yield app
    theme.install_application_theme(app)


def test_cambio_de_densidad_mide_las_filas_y_el_visor(escritorio):
    ventana = MainWindow()
    try:
        ventana.show()
        limite = ventana._two_column_width
        for ancho, alto in ((1280, 900), (limite, 632), (limite - 1, 680), (1366, 768)):
            ventana.resize(ancho, alto)
            for _ in range(3):
                escritorio.processEvents()
            assert ventana.minimumSizeHint().width() <= ventana.width()
            assert ventana.minimumSizeHint().height() <= ventana.height()
            assert ventana.preview_scroll.viewport().size() == ventana.preview_label.size()
            assert ventana.table.viewport().height() == ventana.preview_scroll.viewport().height()
            assert ventana.search_next.size() == ventana.btn_next.size()
            if ventana._controls_columns == 2:
                for izquierdo, derecho in (
                    (ventana.input_edit, ventana.export_options.output_mode_combo),
                    (ventana.template_combo, ventana.view_button),
                    (ventana.estimate_label, ventana.btn_airvault),
                ):
                    y = izquierdo.mapTo(ventana, izquierdo.rect().center()).y()
                    assert abs(y - derecho.mapTo(ventana, derecho.rect().center()).y()) <= 1
    finally:
        ventana.close()


def test_el_visor_alinea_los_campos_y_lee_el_historial_una_vez(escritorio, tmp_path, monkeypatch):
    lecturas = []

    def buscar(carpeta, limite):
        lecturas.append(carpeta)
        return []

    monkeypatch.setattr("app.gui.csv_viewer.find_run_dirs", buscar)
    visor = CsvViewerWindow(tmp_path)
    try:
        mostrar_ventana(visor)
        escritorio.processEvents()
        assert lecturas == [tmp_path]
        visor.resize(1264, 632)
        escritorio.processEvents()
        assert visor.height() == 632
        assert visor.minimumSizeHint().height() <= visor.height()
        assert len({campo.x() for campo in (visor.history_combo, visor.folder_edit, visor.csv_combo)}) == 1
        assert visor.csv_combo.y() == visor.fields_check.y()
        assert not visor.search_next.isEnabled()
        visor.close()
        mostrar_ventana(visor)
        assert lecturas == [tmp_path, tmp_path]
    finally:
        visor.close()


def test_reabrir_recupera_el_estado_y_escape_respeta_el_cierre(escritorio, tmp_path, monkeypatch):
    ventana = WebReportsWindow(tmp_path)
    try:
        assert any(etiqueta.text() == "Refresh:" for etiqueta in ventana.findChildren(QLabel))
        ventana.showMaximized()
        ventana.showMinimized()
        mostrar_ventana(ventana)
        assert ventana.isMaximized() and not ventana.isMinimized()
        assert ventana.desde_edit.mapTo(ventana, QPoint()).x() == ventana.repositorio_combo.mapTo(ventana, QPoint()).x()
        cancelaciones = []
        monkeypatch.setattr(ventana, "hilo", lambda: object())
        monkeypatch.setattr(ventana, "_cancelar", lambda: cancelaciones.append(True))
        QTest.keyClick(ventana, Qt.Key.Key_Escape)
        assert cancelaciones and ventana.isVisible()
        monkeypatch.setattr(ventana, "hilo", lambda: None)
        ventana._cerrar_si_termino()
        assert not ventana.isVisible()
    finally:
        ventana.close()


def test_entrar_en_la_matricula_no_guarda_ni_cierra(escritorio, tmp_path):
    ruta = tmp_path / "fleet.json"
    dialogo = FleetEditorDialog(FleetStore(ruta))
    dialogo.show()
    dialogo.entry.setText("HP-1234CMP")
    QTest.keyClick(dialogo.entry, Qt.Key.Key_Return)
    assert dialogo.isVisible() and not ruta.exists()
    assert dialogo.values.findItems("HP-1234CMP", Qt.MatchFlag.MatchExactly)
    assert not dialogo.remove_button.isEnabled()
    dialogo.values.setCurrentRow(0)
    assert dialogo.remove_button.isEnabled()
    dialogo.close()


def test_aviso_estandar_en_espanol_conserva_la_respuesta_segura(escritorio):
    aviso = QMessageBox()
    aviso.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    aviso.setDefaultButton(QMessageBox.StandardButton.No)
    aviso.show()
    assert aviso.button(QMessageBox.StandardButton.Yes).text().replace("&", "") == "Sí"
    QTest.keyClick(aviso, Qt.Key.Key_Return)
    assert aviso.result() == QMessageBox.StandardButton.No


def test_avance_sin_efectos_y_reinicio_inmediato(escritorio, monkeypatch):
    barra = BarraProgreso()
    barra.show()
    monkeypatch.setattr(QApplication, "isEffectEnabled", lambda _: False)
    barra.setValue(50)
    assert barra._avance == 0.5
    monkeypatch.setattr(QApplication, "isEffectEnabled", lambda _: True)
    barra.setValue(90)
    assert barra.value() == 90 and barra.text() == "90%"
    barra.setValue(0)
    assert barra._avance == 0.0
    barra.close()


class _Trabajo(QThread):
    def __init__(self, padre):
        super().__init__(padre)
        self.liberar = Event()

    def run(self):
        self.liberar.wait(3)


def test_cerrar_el_visor_espera_la_escritura_sin_bloquear(escritorio, tmp_path):
    visor = CsvViewerWindow(tmp_path)
    visor.show()
    trabajo = _Trabajo(visor)
    visor._outputs_worker = trabajo
    trabajo.finished.connect(visor._on_outputs_finished)
    trabajo.start()
    try:
        assert not visor.close()
        assert visor.isVisible() and trabajo.isRunning()
        assert not visor.centralWidget().isEnabled()
        trabajo.liberar.set()
        assert trabajo.wait(1000)
        escritorio.processEvents()
        assert not visor.isVisible()
        mostrar_ventana(visor)
        assert visor.centralWidget().isEnabled()
    finally:
        trabajo.liberar.set()
        trabajo.wait()
        visor.close()


def test_dialogo_sigue_al_padre_dentro_del_monitor(escritorio, monkeypatch):
    area = QRect(-1600, 0, 1600, 900)
    padre = QWidget()
    padre.setGeometry(-630, 410, 600, 450)
    padre.show()
    dialogo = QDialog(padre)
    monkeypatch.setattr(responsive, "available_area", lambda w: area if w is padre else QRect())
    responsive.fit_to_screen(dialogo, 750, 600)
    marco = QRect(dialogo.pos(), dialogo.size() + responsive.FRAME_ALLOWANCE)
    assert area.contains(marco)
    assert marco.bottomRight() == area.bottomRight()
    padre.close()


def test_etiqueta_del_editor_conserva_el_identificador(escritorio):
    editor = EditorWindow()
    editor._select_row("pilot_signature")
    elegido = editor.field_list.currentItem()
    assert elegido.data(Qt.ItemDataRole.UserRole) == "pilot_signature"
    assert elegido.text().startswith("pilot_signature  [signature]")
    assert "pilot_signature" in editor.info_label.text()
    editor.close()


def test_cerrar_el_visor_detiene_el_render_y_permite_reabrir(escritorio, tmp_path):
    visor = CsvViewerWindow(tmp_path)
    visor.show()
    visor.pdf_viewer._ensure_loader()
    hilo = visor.pdf_viewer._loader_thread
    try:
        assert hilo.isRunning()
        visor.close()
        assert hilo.wait(1000)
        for _ in range(3):
            escritorio.processEvents()
        assert not visor.isVisible()
        mostrar_ventana(visor)
        visor.pdf_viewer._ensure_loader()
        assert hilo.isRunning()
    finally:
        visor.pdf_viewer.shutdown()
        visor.close()


def test_destruir_el_contenedor_detiene_el_lector_de_pdf(escritorio, tmp_path):
    visor = CsvViewerWindow(tmp_path)
    visor.pdf_viewer._ensure_loader()
    hilo = visor.pdf_viewer._loader_thread
    assert hilo.isRunning()
    terminado = Event()
    hilo.finished.connect(terminado.set, Qt.ConnectionType.DirectConnection)
    visor.deleteLater()
    escritorio.sendPostedEvents(visor, QEvent.Type.DeferredDelete)
    assert terminado.is_set()


def test_reabrir_reanuda_la_pagina_que_quedo_en_cola(escritorio, tmp_path, monkeypatch):
    visor = CsvViewerWindow(tmp_path)
    visor.show()
    panel = visor.pdf_viewer
    lector = panel._ensure_loader()
    panel.shutdown()
    visor.close()
    # Reproduce el cierre después de solicitar la página y antes de que
    # se ejecute la lectura. El pedido sigue en la cola del hilo detenido.
    with monkeypatch.context() as cambio:
        cambio.setattr(panel, "_ensure_loader", lambda: lector)
        panel.show_page(1, Path(__file__).parent / "fixtures" / "test.pdf")
    try:
        visor.show()
        for _ in range(500):
            if panel._pending_render is None:
                break
            QTest.qWait(10)
        assert panel._pending_render is None
        assert panel._base_image is not None
    finally:
        panel.shutdown()
        visor.close()
