"""La revisión conserva al menos una copia y no borra al cambiar marcas."""

from datetime import datetime
from time import monotonic
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QPushButton

from app.airvault.correcciones import Copia, SeleccionCopias
from app.gui.revision_copias_dialog import RevisionCopiasDialog, preparar_vistas
from app.gui.theme import aplicar_tema, install_application_theme
from app.gui.tokens import TEMA_CLARO, TEMA_OSCURO, paleta, tema


def _vistas(cantidad):
    pixmap = QPixmap(800, 1100)
    pixmap.fill(Qt.GlobalColor.white)
    datos = QByteArray()
    buffer = QBuffer(datos)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buffer, "PNG")
    return preparar_vistas([
        (Copia(str(i), str(i), str(i), datetime(2026, 1, i + 1), "HP-9913CMP", 1, "LOG PAGE"), bytes(datos))
        for i in range(cantidad)
    ])


def _caso(numero, cantidad):
    return SimpleNamespace(log_number=numero), _vistas(cantidad)


def _elegir(dialogo, fila):
    item = dialogo.lista.item(fila)
    QTest.mouseClick(dialogo.lista.viewport(), Qt.MouseButton.LeftButton,
                     pos=dialogo.lista.visualItemRect(item).center())


def test_enter_conserva_la_visible_y_salta_a_la_siguiente_bitacora(app):
    primero = _caso("2008159", 2)
    segundo = _caso("2008160", 3)
    dialogo = RevisionCopiasDialog([primero, segundo])
    respuestas = []
    dialogo.respuesta.connect(respuestas.append)
    dialogo.show()
    app.processEvents()
    assert [dialogo.lista.item(i).text() for i in range(2)] == ["1", "2"]
    assert dialogo.windowTitle() == "Visor de copias"
    assert dialogo.progreso.text() == "2008159 (1 de 2) - 0%"
    assert dialogo.datos_copia.text().splitlines()[1].startswith("2008159 - HP-9913CMP")
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Return)
    assert dialogo.lista.currentRow() == 0
    assert dialogo.progreso.text() == "2008160 (2 de 2) - 50%"
    assert dialogo.datos_copia.text().splitlines()[1].startswith("2008160 - HP-9913CMP")
    assert dialogo.aplicar.isEnabled()
    assert dialogo.progreso.value() == 1
    assert respuestas == []
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    assert dialogo.lista.currentRow() == 1
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Enter)
    assert dialogo.lista.currentRow() == 1
    assert dialogo.lista.item(1).checkState() == Qt.CheckState.Checked
    assert "se conserva la copia 2" in dialogo.datos_copia.text()
    assert dialogo.progreso.value() == 2
    dialogo.anterior.click()
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert dialogo.progreso.text() == "2008159 (1 de 2) - 100%"
    assert dialogo.lista.currentRow() == 0
    assert dialogo.lista.item(0).checkState() == Qt.CheckState.Checked
    _elegir(dialogo, 1)
    assert dialogo.lista.item(0).checkState() == Qt.CheckState.Unchecked
    assert dialogo.lista.item(1).checkState() == Qt.CheckState.Checked
    assert respuestas == []
    dialogo.aplicar.click()
    dialogo.accept()
    assert respuestas == [{
        id(primero[0]): SeleccionCopias("1", frozenset({"0"})),
        id(segundo[0]): SeleccionCopias("1", frozenset({"0", "2"})),
    }]


def test_las_flechas_navegan_solo_las_copias_aunque_el_foco_este_en_un_boton(app):
    primero = _caso("2008159", 3)
    segundo = _caso("2008160", 2)
    dialogo = RevisionCopiasDialog([primero, segundo])
    dialogo.show()
    dialogo.atajos.setFocus()
    app.processEvents()

    QTest.keyClick(dialogo.atajos, Qt.Key.Key_Right)
    assert dialogo.lista.hasFocus()
    assert dialogo.lista.currentRow() == 1
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Down)
    assert dialogo.lista.currentRow() == 2
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Right)
    assert dialogo.lista.currentRow() == 2
    assert dialogo.progreso.text() == "2008159 (1 de 2) - 0%"
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Up)
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Left)
    QTest.keyClick(dialogo.lista, Qt.Key.Key_Left)
    assert dialogo.lista.currentRow() == 0
    assert all(dialogo.lista.item(i).checkState() == Qt.CheckState.Unchecked for i in range(3))

    QTest.keyClick(dialogo.lista, Qt.Key.Key_Right)
    dialogo.atajos.setFocus()
    QTest.keyClick(dialogo.atajos, Qt.Key.Key_Return)
    assert dialogo.findChild(QDialog, "paginaAtajos") is None
    assert dialogo.progreso.text() == "2008160 (2 de 2) - 50%"
    assert dialogo.lista.currentRow() == 0
    QTest.keyClick(dialogo.atajos, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert dialogo.lista.currentRow() == 1
    assert dialogo.lista.currentItem().checkState() == Qt.CheckState.Checked


def test_atajos_y_borrado_de_la_seleccion_parcial(app):
    primero = _caso("2008159", 2)
    segundo = _caso("2008160", 2)
    dialogo = RevisionCopiasDialog([primero, segundo])
    respuestas = []
    dialogo.respuesta.connect(respuestas.append)
    assert dialogo.atajos.text() == "Atajos"
    assert dialogo.atajos.menu() is None
    assert dialogo.predeterminadas.text() == "Seleccionar primera copia para todas"
    assert dialogo.aplicar.text() == "Eliminar duplicadas"
    dialogo.show()
    app.processEvents()
    assert dialogo.progreso.x() < dialogo.anterior.x() < dialogo.siguiente.x() < dialogo.atajos.x()
    dialogo.atajos.click()
    pagina = dialogo.findChild(QDialog, "paginaAtajos")
    assert pagina.isVisible()
    assert {
        "Izquierda o Arriba", "Derecha o Abajo", "Enter", "Alt + Izquierda", "Alt + Derecha",
    } <= {r.text() for r in pagina.findChildren(QLabel)}
    assert [b.text() for b in pagina.findChildren(QPushButton)] == ["Cerrar"]
    assert dialogo.lista.currentRow() == 0
    pagina.close()
    _elegir(dialogo, 1)
    dialogo.aplicar.click()
    assert respuestas == [{id(primero[0]): SeleccionCopias("1", frozenset({"0"}))}]
    dialogo.mostrar_avance(1, 1)
    assert dialogo.progreso.text() == "100%"


def test_imagen_ilegible_solo_permite_omitir(app):
    correccion, vistas = _caso("2008159", 2)
    vistas[1] = preparar_vistas([(vistas[1][0], b"error")])[0]
    dialogo = RevisionCopiasDialog([(correccion, vistas)])
    dialogo._elegir(dialogo.lista.item(0))
    assert not dialogo.aplicar.isEnabled()
    dialogo.omitir.click()
    respuestas = []
    dialogo.respuesta.connect(respuestas.append)
    dialogo.aplicar.click()
    assert respuestas == [{id(correccion): None}]


@pytest.mark.parametrize("cantidad", [2, 4, 12])
def test_todas_las_copias_se_pueden_ver_en_grande(app, cantidad):
    dialogo = RevisionCopiasDialog([_caso("2008159", cantidad)])
    dialogo.resize(1100, 760)
    dialogo.show()
    for i in range(1, cantidad):
        dialogo.siguiente.click()
        assert dialogo.lista.currentRow() == i
        assert f"{i + 1} de {cantidad}" in dialogo.datos_copia.text()
    assert not dialogo.siguiente.isEnabled()
    limite = monotonic() + 2
    while dialogo.imagen.imagen.isNull() and monotonic() < limite:
        QTest.qWait(20)
    assert dialogo.imagen.width() > 350
    assert dialogo.imagen.height() <= dialogo.visor.viewport().height()
    dialogo.zoom.btn_in.click()
    assert dialogo.zoom.value_label.text() == "125%"
    assert dialogo.imagen.height() > dialogo.visor.viewport().height()
    dialogo.zoom.btn_fit.click()
    assert dialogo.zoom.value_label.text() == "100%"


def test_las_predeterminadas_completan_pendientes_y_esperan_confirmacion(app):
    primero = _caso("2008159", 2)
    segundo = _caso("2008160", 3)
    dialogo = RevisionCopiasDialog([primero, segundo])
    respuestas = []
    dialogo.respuesta.connect(respuestas.append)
    dialogo.show()
    app.processEvents()
    assert dialogo.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint
    assert dialogo.windowHandle().transientParent() is None
    _elegir(dialogo, 1)
    dialogo.predeterminadas.click()
    assert respuestas == []
    dialogo.aplicar.click()
    assert respuestas == [{
        id(primero[0]): SeleccionCopias("1", frozenset({"0"})),
        id(segundo[0]): SeleccionCopias("0", frozenset({"1", "2"})),
    }]


def test_la_lista_de_copias_forma_una_cuadricula_al_lado_del_visor(app):
    dialogo = RevisionCopiasDialog([_caso("2008159", 12)])
    dialogo.show()
    app.processEvents()
    segunda = dialogo.lista.visualItemRect(dialogo.lista.item(1))
    primera = dialogo.lista.visualItemRect(dialogo.lista.item(0))
    assert segunda.top() == primera.top()
    assert segunda.left() > primera.right()
    assert dialogo.lista.geometry().right() < dialogo.visor.mapTo(dialogo, dialogo.visor.rect().topLeft()).x()
    assert dialogo.lista.verticalScrollBar().maximum() > 0
    assert dialogo.lista.horizontalScrollBar().maximum() == 0


def test_el_visor_abierto_acompana_los_dos_temas(app, monkeypatch):
    previo = tema()
    monkeypatch.setattr("app.gui.theme.guardar_tema", lambda _tema: True)
    install_application_theme(app)
    dialogo = RevisionCopiasDialog([_caso("2008159", 2)])
    try:
        for nombre in (TEMA_CLARO, TEMA_OSCURO):
            aplicar_tema(nombre)
            assert paleta().TABLE_BASE_BG in dialogo.styleSheet()
            assert paleta().PANE_BORDER in dialogo.styleSheet()
            assert "border-radius: 6px" in dialogo.styleSheet()
            assert dialogo.aplicar.sizeHint().height() == dialogo.siguiente.sizeHint().height()
    finally:
        aplicar_tema(previo)
