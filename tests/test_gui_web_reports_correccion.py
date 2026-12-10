"""La corrección automática vista desde la ventana de Web Reports."""

from __future__ import annotations

import json
from contextlib import nullcontext
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox, QStyle, QStyleOptionViewItem

from app.gui import web_reports_window as modulo_ventana
from app.airvault.config import AirVaultConfig
from app.airvault.correcciones import (
    ACCION_BORRAR,
    ACCION_REINDEXAR,
    ACCION_REVISAR,
    Resultado,
)
from app.airvault.web_reports import TIPO_MAL_INDEXADA, parsear_filas
from app.gui.tokens import blend, checked_row_color, paleta
from app.gui.web_reports_window import (
    ADVERTENCIA_CORRECCION, COLUMNA_BITACORA, COLUMNA_SELECCION, WebReportsWindow,
)


def _fila(matricula: str, detalle: str) -> list[dict[str, str]]:
    return [
        {"t": matricula},
        {"t": "Copa-7 (50)"},
        {"t": ""},
        {"t": "2008150 - 2008199"},
        {"t": "1/1/2025 - 1/31/2025"},
        {"t": ""},
        {"t": ""},
        {"t": ""},
        {"t": ""},
        {"t": detalle},
    ]


def _excepciones(*detalles: tuple[str, str]):
    return parsear_filas(
        [_fila(matricula, detalle) for matricula, detalle in detalles],
        AirVaultConfig(),
    )


def _elegir(ventana, tipo: str) -> None:
    """Elige la fila de esa excepcion, sin depender de donde caiga.

    La tabla se ordena sola al llenarse, asi que el numero de fila no es el
    orden en el que vinieron del reporte.
    """
    for fila in range(ventana.tabla.rowCount()):
        if ventana.tabla.item(fila, 1).text() == tipo:
            ventana.tabla.selectRow(fila)
            return
    raise AssertionError(f"no hay ninguna fila {tipo}")


def test_corregir_empieza_apagado_y_no_toca_nada(app, tmp_path) -> None:
    ventana = WebReportsWindow(tmp_path)
    try:
        assert ventana.boton_corregir_todas.text() == "Corregir todas…"
        assert (
            ventana.boton_corregir.text() == "Corregir seleccionadas…"
        )
        assert not ventana.boton_corregir_todas.isEnabled()
        assert not ventana.boton_corregir.isEnabled()
        assert ventana.plan() == []
    finally:
        ventana.close()


def test_las_casillas_acumulan_filas_y_conservan_su_bitacora_al_ordenar(app, tmp_path):
    ventana = WebReportsWindow(tmp_path)
    ventana._al_recibir(_excepciones(
        ("HP-9913CMP", "DUPLICATED 2008159(3x)"),
        ("HP-9913CMP", "DUPLICATED 2008158(2x)"),
    ))
    ventana.show()
    app.processEvents()
    tabla = ventana.tabla
    assert ventana.mostrar_previas.text() == "Visor de copias (solo para duplicadas)"

    def marcar(fila):
        casilla = tabla.visualItemRect(tabla.item(fila, COLUMNA_SELECCION))
        QTest.mouseClick(tabla.viewport(), Qt.MouseButton.LeftButton, pos=casilla.center())

    try:
        marcar(0)
        rect = tabla.visualItemRect(tabla.item(1, 1))
        QTest.mouseClick(tabla.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        assert {c.log_number for c in ventana.plan_seleccionado()} == {"2008158", "2008159"}
        tabla.sortItems(COLUMNA_BITACORA, Qt.SortOrder.AscendingOrder)
        marcar(0)
        assert [c.log_number for c in ventana.plan_seleccionado()] == ["2008159"]
        assert tabla.item(1, tabla.columnCount() - 1).text().startswith("3 copias")
        marcar(1)
        assert not ventana.boton_corregir.isEnabled()
    finally:
        ventana.close()


def test_la_fila_marcada_no_recibe_otro_resaltado_bajo_el_cursor(app, tmp_path):
    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_recibir(_excepciones(("HP-9913CMP", "DUPLICATED 2008159(3x)")))
        tabla = ventana.tabla
        tabla.selectRow(0)

        estados_nativos = QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver
        for columna in range(tabla.columnCount()):
            indice = tabla.model().index(0, columna)
            opcion = QStyleOptionViewItem()
            opcion.initFrom(tabla)
            opcion.state |= estados_nativos
            tabla.itemDelegateForIndex(indice).initStyleOption(opcion, indice)

            assert not (opcion.state & estados_nativos)
            assert opcion.backgroundBrush.color() == QColor(blend(checked_row_color(), paleta().TABLE_BASE_BG, 0.45))
    finally:
        ventana.close()


def test_la_casilla_de_cabecera_refleja_y_cambia_la_seleccion_de_ambos_tipos(app, tmp_path):
    ventana = WebReportsWindow(tmp_path)
    ventana._al_recibir(_excepciones(
        ("HP-9913CMP", "DUPLICATED 2008159(2x)"),
        ("HP-1523CMP", "2284906 MIS-INDEX to ACN [HP-9813CMP]"),
    ))
    ventana.show()
    app.processEvents()
    casilla = ventana.casilla_todas
    tabla = ventana.tabla
    try:
        assert casilla.checkState() == Qt.CheckState.Unchecked
        cabecera = tabla.horizontalHeader()
        assert casilla.geometry().center().x() == tabla.visualItemRect(tabla.item(0, COLUMNA_SELECCION)).center().x()
        assert casilla.height() == cabecera.viewport().height()
        tabla.selectRow(0)
        assert casilla.checkState() == Qt.CheckState.PartiallyChecked

        QTest.mouseClick(casilla, Qt.MouseButton.LeftButton, pos=casilla.rect().center())
        assert casilla.checkState() == Qt.CheckState.Checked
        assert {c.accion for c in ventana.plan_seleccionado()} == {ACCION_BORRAR, ACCION_REINDEXAR}
        tabla.sortItems(COLUMNA_BITACORA, Qt.SortOrder.AscendingOrder)
        assert casilla.checkState() == Qt.CheckState.Checked

        QTest.mouseClick(casilla, Qt.MouseButton.LeftButton, pos=casilla.rect().center())
        assert casilla.checkState() == Qt.CheckState.Unchecked
        assert not ventana.boton_corregir.isEnabled()
    finally:
        ventana.close()


def test_la_tabla_larga_devuelve_el_control_antes_de_terminar(app, tmp_path, monkeypatch):
    monkeypatch.setattr(modulo_ventana, "FILAS_POR_TURNO", 1)
    ventana = WebReportsWindow(tmp_path)
    turnos = []

    class Temporizador:
        @staticmethod
        def singleShot(_demora, _ventana, callback):
            turnos.append(callback)

    monkeypatch.setattr(modulo_ventana, "QTimer", Temporizador)
    ventana._al_recibir(_excepciones(
        ("HP-9913CMP", "DUPLICATED 2008159(3x)"),
        ("HP-9913CMP", "DUPLICATED 2008158(2x)"),
    ))
    assert not ventana.boton_corregir_todas.isEnabled()
    assert ventana.tabla.item(1, COLUMNA_BITACORA) is None
    assert len(turnos) == 1
    turnos.pop()()
    assert ventana.boton_corregir_todas.isEnabled()
    assert ventana.tabla.item(1, COLUMNA_BITACORA) is not None
    ventana.close()


def test_una_correccion_completa_no_abre_otro_aviso(
    app, tmp_path, monkeypatch
) -> None:
    ventana = WebReportsWindow(tmp_path)
    ventana._al_recibir(
        _excepciones(("HP-9913CMP", "DUPLICATED 2008159(2x)"))
    )
    plan = ventana.plan()

    class _SinAviso:
        Icon = modulo_ventana.QMessageBox.Icon

        def __init__(self, *_args):
            raise AssertionError("no debe abrir un aviso de éxito")

    monkeypatch.setattr(
        modulo_ventana,
        "QMessageBox",
        _SinAviso,
    )
    try:
        ventana._al_corregir([Resultado(plan[0], hecho=True)])
        assert ventana.resumen.text() == "1 corregida."
        assert ventana.plan() == []
        assert ventana.tabla.rowCount() == 0
    finally:
        ventana.close()


def test_corregir_parte_deja_las_bitacoras_aplazadas_en_la_tabla(app, tmp_path, monkeypatch):
    ventana = WebReportsWindow(tmp_path)
    ventana._al_recibir(_excepciones(
        ("HP-9913CMP", "DUPLICATED 2008159(2x)"),
        ("HP-9913CMP", "DUPLICATED 2008158(2x)"),
    ))
    completa, aplazada = ventana.plan()

    def aviso(*_):
        raise AssertionError("Aplazar una bitácora no es un fallo")

    monkeypatch.setattr(modulo_ventana, "QMessageBox", aviso)
    ventana._al_corregir([Resultado(completa, hecho=True), Resultado(aplazada, aplazada=True)])
    assert ventana.plan() == [aplazada]
    assert ventana.tabla.rowCount() == 1
    assert ventana.tabla.item(0, COLUMNA_BITACORA).text() == aplazada.log_number
    assert "1 por corregir" in ventana.resumen.text()
    assert ventana.boton_corregir_todas.isEnabled()


def test_el_aviso_de_fallo_muestra_el_primer_motivo(
    app, tmp_path, monkeypatch
) -> None:
    visto: dict[str, str] = {}

    class _AvisoFalso:
        Icon = modulo_ventana.QMessageBox.Icon

        def __init__(self, _parent):
            pass

        def setIcon(self, _icon):
            pass

        def setWindowTitle(self, texto):
            visto["titulo"] = texto

        def setText(self, texto):
            visto["texto"] = texto

        def setInformativeText(self, texto):
            visto["motivo"] = texto

        def setDetailedText(self, texto):
            visto["detalle"] = texto

        def findChildren(self, _tipo):
            return []

        def exec(self):
            pass

    plan = modulo_ventana.planificar(
        _excepciones(("HP-9913CMP", "DUPLICATED 2008159(2x)"))
    )
    monkeypatch.setattr(modulo_ventana, "QMessageBox", _AvisoFalso)
    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_corregir(
            [Resultado(plan[0], detalle="No apareció el botón Borrar.")]
        )
    finally:
        ventana.close()

    assert visto["titulo"] == "Corrección incompleta"
    assert "2008159" in visto["motivo"]
    assert "botón Borrar" in visto["motivo"]


def test_se_enciende_con_lo_que_el_reporte_deja_resuelto(app, tmp_path) -> None:
    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_recibir(
            _excepciones(
                ("HP-9913CMP", "DUPLICATED 2008159(3x)"),
                ("HP-9913CMP", "2008152 MIS-INDEX to ACN [HP-9813CMP]"),
            )
        )
        ventana._habilitar(True)

        assert [correccion.accion for correccion in ventana.plan()] == [
            ACCION_BORRAR,
            ACCION_REINDEXAR,
        ]
        assert ventana.boton_corregir_todas.isEnabled()
        # Sin filas elegidas, la otra no tiene sobre qué actuar.
        assert not ventana.boton_corregir.isEnabled()
        assert ventana.resumen.text() == (
            "1 mal indexada, 1 duplicada. 2 se pueden corregir."
        )
    finally:
        ventana.close()


def test_sigue_apagado_si_todo_queda_para_revisar(app, tmp_path) -> None:
    """Una duplicada sin cuántas copias hay no la resuelve el reporte."""
    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_recibir(
            _excepciones(("HP-9913CMP", "DUPLICATED 2008159(1x)"))
        )
        ventana._habilitar(True)

        assert ventana.plan()
        assert not ventana.boton_corregir_todas.isEnabled()
        assert "Requieren revisión manual" in ventana.resumen.text()
    finally:
        ventana.close()


def test_no_autorizar_no_abre_el_navegador(app, tmp_path, monkeypatch) -> None:
    """Es la única puerta: sin el sí de alguien no se lanza ningún hilo."""
    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_recibir(
            _excepciones(("HP-9913CMP", "DUPLICATED 2008159(3x)"))
        )
        monkeypatch.setattr(
            WebReportsWindow, "_autorizado", lambda self, plan: False
        )

        ventana._corregir_todas()

        assert ventana.hilo() is None
    finally:
        ventana.close()


def test_el_cuadro_resume_las_acciones_y_avisa_del_borrado(app, tmp_path) -> None:
    ventana = WebReportsWindow(tmp_path)
    avisos = []

    def leer_y_cancelar():
        dialogo = next(d for d in ventana.findChildren(QMessageBox) if d.isVisible())
        avisos.append((dialogo.text(), dialogo.informativeText()))
        dialogo.reject()

    try:
        ventana._al_recibir(
            _excepciones(
                ("HP-9913CMP", "DUPLICATED 2008159(3x)"),
                ("HP-1523CMP", "2284906 MIS-INDEX to ACN [HP-9813CMP]"),
            )
        )

        QTimer.singleShot(0, leer_y_cancelar)
        ventana.boton_corregir_todas.click()
        _elegir(ventana, TIPO_MAL_INDEXADA)
        QTimer.singleShot(0, leer_y_cancelar)
        ventana.boton_corregir.click()

        assert avisos == [
            ("Revisar 1 bitácora duplicada.\nReindexar 1 bitácora.", ADVERTENCIA_CORRECCION),
            ("Reindexar 1 bitácora.", ""),
        ]
        assert ventana.hilo() is None
    finally:
        ventana.close()


def test_solo_se_corrigen_las_elegidas(app, tmp_path, monkeypatch) -> None:
    """El botón de la selección no lleva a AirVault lo que nadie eligió."""
    visto: dict[str, object] = {}

    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_recibir(
            _excepciones(
                ("HP-9913CMP", "DUPLICATED 2008159(3x)"),
                ("HP-1523CMP", "2284906 MIS-INDEX to ACN [HP-9813CMP]"),
            )
        )
        ventana._habilitar(True)
        assert not ventana.boton_corregir.isEnabled()

        _elegir(ventana, TIPO_MAL_INDEXADA)
        assert ventana.boton_corregir.isEnabled()
        assert [
            excepcion.log_number for excepcion in ventana.seleccionadas()
        ] == ["2284906"]

        def _mirar(self, plan):
            visto["plan"] = list(plan)
            return False

        monkeypatch.setattr(WebReportsWindow, "_autorizado", _mirar)
        ventana._corregir_seleccion()

        assert [
            correccion.accion for correccion in visto["plan"]
        ] == [ACCION_REINDEXAR]
        assert visto["plan"][0].log_number == "2284906"
        assert ventana.hilo() is None
    finally:
        ventana.close()


def test_revisa_cinco_bitacoras_separadas_y_corrige_las_copias_actuales(app, tmp_path, monkeypatch):
    from app.airvault import correcciones as remotas
    from tests.test_revision_copias import _vistas

    numeros = [str(2008150 + i) for i in range(6)]
    previstas = [2, 4, 2, 3, 2, 2]
    actuales = [2, 2, 3, 3, 2, 2]
    rejillas = {
        numero: [{
            "fila": str(i), "clave": f"{numero}-{i}", "documento": f"{numero}{i}",
            "log": numero, "matricula": "HP-9913CMP", "cuando": f"2025-01-0{i + 1}",
            "imagenes": "1", "tipo": "LOG PAGE",
        } for i in range(cantidad)]
        for numero, cantidad in zip(numeros, actuales)
    }
    consultas = []
    borradas = []
    imagen = _vistas(2)[0][1]

    class Navegador:
        def abrir(self, *_args, **_kwargs):
            return {}

        def abrir_pestana(self, url, _version=None, **_kwargs):
            parametros = parse_qs(urlsplit(url).query)["searchParams"][0]
            filtros = dict(campo.split("=", 1) for campo in parametros.split("\t"))
            assert filtros["3"] == filtros["4"]
            return filtros["3"]

    class Pagina:
        def __init__(self, _version, numero, _cancelar):
            self.numero = numero
            self.incompleta = numero == numeros[2]
            consultas.append(numero)

        def esperar(self, *_args):
            return True

        def cerrar(self, *, forzar):
            assert forzar

        def evaluar(self, expresion):
            filas = rejillas[self.numero]
            if expresion == remotas._LEER_REJILLA:
                return list(filas[:1] if self.incompleta else filas)
            if expresion == remotas._TOTAL_REJILLA_COMPLETA:
                return None if self.incompleta else len(filas)
            if "location.reload()" in expresion:
                self.incompleta = False
            if expresion == remotas._MENSAJE:
                return ""
            if expresion.startswith(remotas._CONFIRMAR_BORRADO.splitlines()[0]):
                argumentos = expresion.rsplit("\n})(", 1)[1][:-1]
                quitar, conservar, _textos = json.loads(f"[{argumentos}]")
                assert quitar != conservar
                assert conservar == f"{self.numero}-0"
                fila = next(fila for fila in filas if fila["clave"] == quitar)
                borradas.append(quitar)
                filas.remove(fila)
            return "OK"

    monkeypatch.setattr(remotas, "_NavegadorDeCorrecciones", lambda _perfil: nullcontext(Navegador()))
    monkeypatch.setattr(remotas, "esperar_acceso", lambda *_: None)
    monkeypatch.setattr(remotas, "_Pagina", Pagina)
    monkeypatch.setattr(remotas, "_paralelismo_correcciones", lambda _n: 2)
    monkeypatch.setattr(remotas, "app_root", lambda: tmp_path)
    monkeypatch.setattr(remotas.CorrectorLogPageAudit, "_imagen_previa", lambda *_: imagen)
    monkeypatch.setattr(WebReportsWindow, "_autorizado", lambda *_: True)
    avisos = []
    monkeypatch.setattr(QMessageBox, "exec", lambda aviso: avisos.append(aviso.informativeText()) or 0)

    ventana = WebReportsWindow(tmp_path)
    ventana.mostrar_previas.setChecked(True)
    ventana._al_recibir(_excepciones(*[
        ("HP-9913CMP", f"DUPLICATED {numero}({cantidad}x)")
        for numero, cantidad in zip(numeros, previstas)
    ]))
    ventana.show()
    app.processEvents()

    def esperar(condicion):
        limite = monotonic() + 5
        while not condicion() and monotonic() < limite:
            QTest.qWait(20)
        assert condicion()

    try:
        for fila in range(ventana.tabla.rowCount()):
            if ventana.tabla.item(fila, COLUMNA_BITACORA).text() != numeros[-1]:
                item = ventana.tabla.item(fila, COLUMNA_SELECCION)
                QTest.mouseClick(ventana.tabla.viewport(), Qt.MouseButton.LeftButton,
                                 pos=ventana.tabla.visualItemRect(item).center())
        assert [c.log_number for c in ventana.plan_seleccionado()] == numeros[:-1]
        ventana.boton_corregir.click()
        esperar(lambda: ventana._revision_actual is not None)
        dialogo = ventana._revision_actual
        for i, numero in enumerate(numeros[:-1], start=1):
            assert dialogo.progreso.text().startswith(f"{numero} ({i} de 5)")
            assert dialogo.lista.count() == actuales[i - 1]
            QTest.keyClick(dialogo.lista, Qt.Key.Key_Return)
        assert borradas == []
        dialogo.aplicar.click()
        esperar(lambda: ventana._worker is None)
        assert len(borradas) == sum(actuales[:-1]) - 5
        assert all(len(rejillas[numero]) == 1 for numero in numeros[:-1])
        assert len(rejillas[numeros[-1]]) == 2
        assert numeros[-1] not in consultas
        assert [c.log_number for c in ventana.plan()] == [numeros[-1]]
        assert ventana.resumen.text() == "5 corregidas."
        assert avisos == []
    finally:
        ventana.close()
        esperar(lambda: ventana._worker is None)


def test_sin_filas_elegidas_lo_dice_y_no_corrige(app, tmp_path) -> None:
    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_recibir(
            _excepciones(("HP-9913CMP", "DUPLICATED 2008159(3x)"))
        )
        ventana.tabla.clearSelection()

        ventana._corregir_seleccion()

        assert ventana.resumen.text() == "Seleccione al menos una fila."
        assert ventana.hilo() is None
    finally:
        ventana.close()


def test_elegir_la_mal_indexada_sola_no_la_da_por_reindexable(
    app, tmp_path
) -> None:
    """El plan cruza las dos excepciones aunque solo se elija una.

    Esa bitácora está además repetida, y quitar las copias que sobran puede
    arreglar de paso el archivado. Planificando solo la fila elegida esa
    regla no se habría aplicado.
    """
    ventana = WebReportsWindow(tmp_path)
    try:
        ventana._al_recibir(
            _excepciones(
                ("HP-9913CMP", "DUPLICATED 2008159(3x)"),
                ("HP-1523CMP", "2008159 MIS-INDEX to ACN [HP-9813CMP]"),
            )
        )
        _elegir(ventana, TIPO_MAL_INDEXADA)

        plan = ventana.plan_seleccionado()

        assert [correccion.accion for correccion in plan] == [ACCION_REVISAR]
        assert "primero se quitan las copias" in plan[0].motivo
    finally:
        ventana.close()


def _revision_abierta(app, tmp_path, monkeypatch):
    from tests.test_revision_copias import _vistas

    ventana = WebReportsWindow(tmp_path)
    worker = modulo_ventana.CorreccionWorker(AirVaultConfig(), [], ventana)
    worker.mostrar_previas = True
    ventana._worker = worker
    monkeypatch.setattr(ventana, "sender", lambda: worker)
    correccion = _excepciones(("HP-9913CMP", "DUPLICATED 2008159(3x)"))[0]
    ventana._revisar_copias([(correccion, _vistas(3))])
    return ventana, worker, correccion


def test_la_revision_entrega_sus_elecciones_solo_al_confirmar(app, tmp_path, monkeypatch):
    ventana, worker, correccion = _revision_abierta(app, tmp_path, monkeypatch)
    dialogo = ventana._revision_actual
    dialogo.predeterminadas.click()
    assert not worker._respuesta_previa.is_set()
    dialogo.aplicar.click()
    assert worker._respuesta_previa.is_set()
    assert worker._seleccion_previa[id(correccion)].eliminar == {"1", "2"}
    ventana._al_terminar()
    assert ventana._revision_actual is None
    assert not dialogo.isVisible()


def test_la_x_del_visor_cancela_tambien_despues_de_aplicar(app, tmp_path, monkeypatch):
    ventana, worker, _ = _revision_abierta(app, tmp_path, monkeypatch)
    dialogo = ventana._revision_actual
    dialogo.predeterminadas.click()
    dialogo.aplicar.click()
    dialogo.close()
    assert worker._cancelado()
    assert not dialogo.isVisible()
    assert ventana.resumen.text() == "Cancelando…"
    ventana._al_cancelar()
    assert ventana.resumen.text() == "Corrección cancelada."


def test_cancelar_en_el_visor_detiene_la_revision(app, tmp_path, monkeypatch):
    ventana, worker, _ = _revision_abierta(app, tmp_path, monkeypatch)
    ventana._revision_actual.boton_cancelar.click()
    assert worker._cancelado()
    assert not worker._respuesta_previa.is_set()


def test_la_barra_muestra_la_correccion_y_conserva_el_porcentaje_al_cancelar(app, tmp_path):
    ventana = WebReportsWindow(tmp_path)
    worker = modulo_ventana.CorreccionWorker(AirVaultConfig(), [], ventana)
    ventana._worker = worker
    ventana._al_pasar(1, 4)
    assert ventana.progreso.value() == 25
    ventana._al_pasar(2, 4)
    assert ventana.progreso.value() == 50
    ventana._al_cancelar()
    ventana._al_terminar()
    assert ventana.progreso.value() == 50
    assert ventana.progreso.text() == "50%"
