"""Ventana de consulta para los reportes de limpieza de AirVault."""

from __future__ import annotations

from app.utils.mensajes import mensaje_error

from datetime import date
from itertools import islice
from pathlib import Path
from threading import Event
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from loguru import logger

from PySide6.QtCore import (
    QDate, QEvent, QItemSelectionModel, QPointF, QRectF, QSignalBlocker, Qt,
    QThread, QTimer, Signal,
)
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QTextCharFormat
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QCheckBox,
    QDateEdit,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStyle,
    QStyleOptionFrame,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.airvault.config import AIRVAULT_FILENAME, AirVaultConfig
from app.airvault.correcciones import (
    ACCION_BORRAR,
    ACCION_REVISAR,
    Correccion,
    CorrectorLogPageAudit,
    mensaje_error_correccion,
    planificar,
    resumen_del_plan,
)
from app.airvault.web_reports import (
    OPCIONES_REPOSITORIO,
    OPCIONES_LIBRO,
    OPCIONES_MINIMO,
    OPCIONES_MOSTRAR,
    OPCIONES_ORDEN,
    OPCIONES_ACTUALIZAR,
    ParametrosLogPageAudit,
    TIPO_DUPLICADA,
    TIPO_MAL_INDEXADA,
    ClienteLogPageAudit,
    ConsultaCancelada,
    ExcepcionLogPageAudit,
    abrir_en_web_search,
)
from app.utils.preferencias_ui import leer_opcion
from app.gui.cronometro import Cronometro, cronometro_qss
from app.gui.memoria import WEB_REPORTS, recordar
from app.gui.revision_copias_dialog import RevisionCopiasDialog, preparar_vistas
from app.gui.responsive import fit_to_screen
from app.gui.theme import gestor_tema
from app.gui.tokens import (
    CONTROL_HEIGHT,
    CONTROL_HEIGHT_COMPACT,
    RADIUS_CONTROL,
    SPACE_L,
    SPACE_S,
    accent_color,
    blend,
    checked_row_color,
    link_text_color,
    on_accent_text,
    paleta,
)
from app.gui.web_reports_tiempos import (
    TAREA_BUSQUEDA,
    TAREA_CONSULTA,
    TAREA_CORRECCION,
    Estimacion,
)
from app.gui.widgets import (
    FlatSelectionDelegate,
    al_cambiar_tema,
    align_vertical_scrollbar_to_header,
    configure_combo_box,
    data_table_qss,
    pintar_del_tema,
    size_columns_once,
    style_data_table,
    window_stylesheet,
)

# El mismo nombre que le dan la ventana de AirVault y la vista previa al gris
# de las frases de ayuda. Es una función y no una constante porque el gris
# cambia con el tema.
def color_ayuda() -> str:
    """El gris de las frases de ayuda."""
    return paleta().TEXT_SECONDARY

# Con el que se enseñan las dos fechas y con el que se mide cuánto ocupan.
FORMATO_FECHA = "d/M/yyyy"

# La fecha más ancha que pueden llegar a enseñar: día y mes de dos cifras.
FECHA_MAS_LARGA = QDate(2000, 12, 30)

WEB_REPORTS_TOOLTIP = (
    "Consulta páginas mal indexadas y duplicadas en Log Page Audit."
)

CORREGIR_TOOLTIP = (
    "Corrige todas las filas que Log Page Audit permite resolver."
)

CORREGIR_SELECCION_TOOLTIP = (
    "Corrige las filas marcadas."
)

ADVERTENCIA_CORRECCION = "El borrado es irreversible en BITS."

# Las dos columnas que llevan a Web Search, y lo que abre cada una: la
# página, sus copias; el rango, el libro entero al que pertenece.
COLUMNA_SELECCION = 0
LADO_CASILLA = 16
COLUMNA_TIPO = 1
COLUMNA_BITACORA = 4
COLUMNA_RANGO_LIBRO = 6

# La matricula bajo la que quedo indexada la bitacora, al lado de la del
# libro. Vacia en las duplicadas: el reporte solo la dice de las mal
# indexadas.
COLUMNA_MATRICULA_INDEXADA = 3
FILAS_POR_TURNO = 150

# Donde cada una de esas celdas guarda su dirección. No se recalcula al
# pulsar: la tabla se ordena, y la fila que se pulsa ya no es la que trajo
# la consulta.
ROL_ENLACE = int(Qt.ItemDataRole.UserRole) + 1


class _CampoDeFecha(QDateEdit):
    """Campo de fecha que se ensancha hasta que la más larga quepa entera.

    Qt pide el ancho del campo midiendo sus dos límites, y aquí los dos
    (1/1/2000 y el día de hoy) llevan día y mes de una cifra. Tampoco basta
    medir la fecha más larga y sumarla al ancho que sugiere Qt: por dentro
    el estilo se come el hueco de la flecha, el relleno del editor y los dos
    píxeles por lado que todo QLineEdit guarda junto al cursor, y la cuenta
    no sale igual que la que hace el propio campo. Con 22/10/2026 el editor
    quedaba justo del ancho del texto: sin foco se cortaba el año y, con el
    cursor al principio, Qt corría el texto y se perdía la primera cifra.

    Por eso se mide el editor de verdad, ya colocado y con la hoja de estilo
    puesta, y al campo se le pide lo que falte.
    """

    def resizeEvent(self, event) -> None:  # noqa: N802 - API Qt
        # Primero Qt coloca el editor según el nuevo ancho; después se mide.
        super().resizeEvent(event)
        self.ajustar_ancho()

    def showEvent(self, event) -> None:  # noqa: N802 - API Qt
        # El primer reparto llega antes de que el campo cuente como visible,
        # y ahí se descarta: la primera medida buena es al enseñarse.
        super().showEvent(event)
        self.ajustar_ancho()

    def changeEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.ajustar_ancho()

    def ajustar_ancho(self) -> None:
        if not self.isVisible():
            return
        editor = self.lineEdit()
        fecha = editor.fontMetrics().horizontalAdvance(
            FECHA_MAS_LARGA.toString(FORMATO_FECHA)
        )
        if editor.width() <= 0:
            # Más angosto que la flecha y el relleno juntos: no hay editor
            # que medir todavía. Se crece lo que ocupa la fecha y se mide en
            # el siguiente reparto.
            self.setMinimumWidth(self.width() + fecha)
            return
        marco = QStyleOptionFrame()
        editor.initStyleOption(marco)
        libre = editor.style().subElementRect(
            QStyle.SubElement.SE_LineEditContents, marco, editor
        ).width()
        cursor = editor.style().pixelMetric(
            QStyle.PixelMetric.PM_TextCursorWidth, None, editor
        )
        falta = fecha + 2 * 2 + cursor - libre
        if falta > 0:
            self.setMinimumWidth(self.width() + falta)


def _ensanchar_hasta_la_fecha_mas_larga(campo: QDateEdit) -> None:
    """Deja sitio para 30/12/2025 entera, también con el cursor dentro.

    Se llama con el campo ya colgado de la ventana: hasta entonces no lleva
    la hoja de estilo, y el ancho que pide sale sin contar ni el relleno de
    los lados ni el pozo de la flecha del calendario. Ese primer ancho es
    una estimación; :class:`_CampoDeFecha` la corrige con el editor medido.
    """
    fuente = campo.fontMetrics()
    limites = max(
        fuente.horizontalAdvance(fecha.toString(FORMATO_FECHA))
        for fecha in (campo.minimumDate(), campo.maximumDate())
    )
    falta = (
        fuente.horizontalAdvance(FECHA_MAS_LARGA.toString(FORMATO_FECHA))
        - limites
    )
    campo.setMinimumWidth(campo.sizeHint().width() + max(0, falta))


def _apagar_dias_que_no_se_eligen(campo: QDateEdit) -> None:
    """Pinta en gris los días del calendario que no se pueden elegir.

    El campo ya no deja pasar de hoy, pero Qt a un día fuera de rango solo
    le cambia el fondo, y los días del mes anterior y del siguiente los
    apaga con el color deshabilitado de la paleta, que la hoja de estilo
    iguala al del texto normal. Mañana y el 3 del mes que viene se veían
    igual que cualquier día elegible. Cada día que sobra se marca uno a
    uno, y se rehace al pasar de mes y al cambiar de tema.
    """
    calendario = campo.calendarWidget()
    # Qt pinta sábados y domingos en rojo, un color que no es del tema.
    for dia in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
        calendario.setWeekdayTextFormat(dia, QTextCharFormat())

    def repintar(*_pagina) -> None:
        mes = calendario.monthShown()
        primero = QDate(calendario.yearShown(), mes, 1)
        apagado = QTextCharFormat()
        apagado.setForeground(QColor(paleta().TEXT_DISABLED))
        calendario.setDateTextFormat(QDate(), QTextCharFormat())
        # La rejilla nunca enseña más de dos semanas de los meses vecinos.
        dia, fin = primero.addDays(-14), primero.addMonths(1).addDays(14)
        while dia < fin:
            if dia.month() != mes or dia > campo.maximumDate():
                calendario.setDateTextFormat(dia, apagado)
            dia = dia.addDays(1)

    calendario.currentPageChanged.connect(repintar)
    al_cambiar_tema(calendario, repintar)


class _TrabajoEnEdge(QThread):
    """Lo que comparten los dos hilos que conducen el navegador.

    Consultar el reporte y corregir lo que dice son trabajos distintos, pero
    se cancelan igual, informan igual y acaban igual: quien los lanza no
    tiene por qué saber cuál de los dos está corriendo.
    """

    avance = Signal(str)
    # Cuántas unidades van de cuántas: reportes en la consulta y bitácoras
    # en la corrección. Va aparte de «avance» porque el cronómetro necesita
    # números, y la frase de estado está escrita para leerla una persona.
    paso = Signal(int, int)
    resultado = Signal(object)
    fallo = Signal(str)
    cancelado = Signal()

    def __init__(self, config: AirVaultConfig, parent=None) -> None:
        super().__init__(parent)
        self._config = config
        self._parar = False

    def cancelar(self) -> None:
        self._parar = True
        self.requestInterruption()

    def _cancelado(self) -> bool:
        return self._parar or self.isInterruptionRequested()

    def _trabajar(self):
        """Lo propio de cada hilo. Devuelve lo que se emite al terminar."""
        raise NotImplementedError

    def _mensaje_fallo(self, error: Exception) -> str:
        logger.exception("No se pudo completar el trabajo en AirVault")
        return mensaje_error(error, "No se pudo consultar AirVault. Vuelva a intentarlo.")

    def run(self) -> None:  # noqa: D102 - lo describe la clase
        try:
            hecho = self._trabajar()
            if self._cancelado():
                self.cancelado.emit()
            else:
                self.resultado.emit(hecho)
        except ConsultaCancelada:
            self.cancelado.emit()
        except Exception as exc:  # noqa: BLE001 - llega a la interfaz
            self.fallo.emit(self._mensaje_fallo(exc))


class WebReportsWorker(_TrabajoEnEdge):
    """Consulta SSRS fuera del hilo de la interfaz."""

    paginas = Signal(int, int, int, int)

    def __init__(
        self,
        config: AirVaultConfig,
        desde: date | None,
        hasta: date | None,
        filtros: tuple[str, ...],
        parent=None,
        parametros: ParametrosLogPageAudit | None = None,
    ) -> None:
        super().__init__(config, parent)
        self._desde = desde
        self._hasta = hasta
        self._filtros = filtros
        self._parametros = parametros

    def _trabajar(self):
        return ClienteLogPageAudit(self._config).consultar(
            self._desde,
            self._hasta,
            self._filtros,
            avisar=self.avance.emit,
            cancelar=self._cancelado,
            progreso=self.paso.emit,
            parametros=self._parametros,
            progreso_paginas=self.paginas.emit,
        )


class CorreccionWorker(_TrabajoEnEdge):
    """Aplica el plan en AirVault fuera del hilo de la interfaz."""

    previa = Signal(object)

    def _mensaje_fallo(self, error: Exception) -> str:
        logger.exception("Se interrumpió la corrección de bitácoras")
        return mensaje_error_correccion(error)

    def __init__(
        self,
        config: AirVaultConfig,
        plan: list[Correccion],
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self._plan = list(plan)
        self.mostrar_previas = False
        self.cache_previa = {}
        self._respuesta_previa = Event()
        self._seleccion_previa = None

    def responder_previa(self, seleccion):
        self._seleccion_previa = seleccion
        self._respuesta_previa.set()

    def _revisar_lote(self, casos):
        preparadas = []
        for correccion, vistas in casos:
            if self._cancelado():
                raise ConsultaCancelada()
            preparadas.append((correccion, preparar_vistas(vistas)))
        self._respuesta_previa.clear()
        self._seleccion_previa = None
        self.previa.emit(preparadas)
        while not self._respuesta_previa.wait(.2):
            if self._cancelado():
                raise ConsultaCancelada()
        if self._cancelado():
            raise ConsultaCancelada()
        return self._seleccion_previa

    def _trabajar(self):
        # Sin ensayo porque a este hilo solo se llega después de que alguien
        # haya leído el plan y lo haya autorizado. Cada caso se sigue
        # comprobando contra la pantalla antes de escribir nada.
        corrector = CorrectorLogPageAudit(self._config)
        if self.mostrar_previas and any(correccion.accion == ACCION_BORRAR for correccion in self._plan):
            corrector.revisar_lote = self._revisar_lote
        corrector.cache_previa = self.cache_previa
        return corrector.aplicar(
            self._plan,
            avisar=self.avance.emit,
            cancelar=self._cancelado,
            ensayo=False,
            progreso=self.paso.emit,
        )


class WebSearchWorker(_TrabajoEnEdge):
    """Deja una búsqueda de Web Search abierta y a la vista.

    Es el más corto de los tres, pero va por aquí igual: levantar Edge tarda
    lo suyo, y hacerlo en el hilo de la ventana la dejaba congelada sin
    decir por qué.
    """

    def __init__(
        self,
        config: AirVaultConfig,
        url: str,
        etiqueta: str,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self._url = url
        self._etiqueta = etiqueta

    def _trabajar(self):
        abrir_en_web_search(
            self._config, self._url, avisar=self.avance.emit
        )
        return self._etiqueta


class _TablaWebReports(QTableWidget):
    def selectionCommand(self, indice, evento=None):
        if evento is not None and evento.type() in (
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick,
        ) and not evento.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return QItemSelectionModel.SelectionFlag.NoUpdate
        return super().selectionCommand(indice, evento)


def _pintar_casilla(pintor, rectangulo, estado, habilitada, foco):
    centro = QRectF(rectangulo).center()
    lado = LADO_CASILLA
    caja = QRectF(centro.x() - lado / 2, centro.y() - lado / 2, lado, lado)
    radio = RADIUS_CONTROL / 2
    c = paleta()
    marcada = estado != Qt.CheckState.Unchecked
    if estado == Qt.CheckState.Checked and habilitada:
        fondo = accent_color()
    elif marcada:
        fondo = c.TEXT_TERTIARY
    else:
        fondo = c.TABLE_BASE_BG if habilitada else c.CONTROL_DISABLED
    borde = fondo if marcada else blend(c.TEXT_TERTIARY, c.STROKE_STRONG, 0.25)

    pintor.save()
    pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
    if foco:
        pintor.setPen(Qt.PenStyle.NoPen)
        pintor.setBrush(QColor(blend(accent_color(), c.TABLE_BASE_BG, 0.7)))
        pintor.drawRoundedRect(caja.adjusted(-2, -2, 2, 2), radio + 2, radio + 2)
    pintor.setPen(QPen(QColor(borde), 1))
    pintor.setBrush(QColor(fondo))
    pintor.drawRoundedRect(caja.adjusted(0.5, 0.5, -0.5, -0.5), radio, radio)
    if marcada:
        pluma = QPen(QColor(on_accent_text(fondo)), 1.6)
        pluma.setCapStyle(Qt.PenCapStyle.RoundCap)
        pluma.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pintor.setPen(pluma)
        pintor.setBrush(Qt.BrushStyle.NoBrush)
        if estado == Qt.CheckState.PartiallyChecked:
            pintor.drawLine(QPointF(centro.x() - 3, centro.y()), QPointF(centro.x() + 3, centro.y()))
        else:
            trazo = QPainterPath(QPointF(centro.x() - 4, centro.y()))
            trazo.lineTo(centro.x() - 1, centro.y() + 3)
            trazo.lineTo(centro.x() + 4, centro.y() - 3)
            pintor.drawPath(trazo)
    pintor.restore()


class _CasillaCabecera(QCheckBox):
    def paintEvent(self, evento):
        pintor = QPainter(self)
        _pintar_casilla(pintor, self.rect(), self.checkState(), self.isEnabled(), self.hasFocus())
        pintor.end()

    def hitButton(self, punto):
        return self.rect().contains(punto)

    def nextCheckState(self):
        estado = Qt.CheckState.Unchecked if self.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked
        self.setCheckState(estado)


class _SeleccionWebReports(FlatSelectionDelegate):
    def initStyleOption(self, opcion, indice):
        super().initStyleOption(opcion, indice)
        if self._fila_marcada(indice):
            fondo = blend(checked_row_color(), paleta().TABLE_BASE_BG, 0.45)
            opcion.backgroundBrush = QBrush(QColor(fondo))


class _CasillaDeFila(_SeleccionWebReports):
    def paint(self, pintor, opcion, indice):
        celda = QStyleOptionViewItem(opcion)
        self.initStyleOption(celda, indice)
        indicador = QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        hay_casilla = bool(celda.features & indicador)
        tiene_foco = bool(celda.state & QStyle.StateFlag.State_HasFocus)
        celda.features &= ~indicador
        celda.state &= ~QStyle.StateFlag.State_HasFocus
        celda.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, celda, pintor, celda.widget)
        if hay_casilla:
            habilitada = bool(celda.state & QStyle.StateFlag.State_Enabled)
            _pintar_casilla(pintor, celda.rect, celda.checkState, habilitada, tiene_foco)

    def editorEvent(self, evento, modelo, opcion, indice):
        if evento.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                             QEvent.Type.MouseButtonDblClick):
            return False
        return super().editorEvent(evento, modelo, opcion, indice)


class WebReportsWindow(QDialog):
    """Suite de consulta para limpiar excepciones de Web Reports."""

    COLUMNAS = (
        "",
        "Tipo",
        "Matrícula del libro",
        # Las dos matrículas van juntas a propósito: la del libro es la que
        # le toca a la bitácora y esta es bajo la que quedó indexada, así
        # que una mal indexada enseña la contradicción de un vistazo. En las
        # duplicadas el reporte no la trae y la celda queda vacía, que es lo
        # que hacen las demás columnas cuando el reporte no dice el dato.
        "Matrícula indexada",
        "Página",
        "Tipo de libro",
        "Rango del libro",
        "Rango de fechas",
        "Detalle",
    )

    def __init__(self, raiz: Path) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self._raiz = Path(raiz)
        self._config = AirVaultConfig.load(self._raiz / AIRVAULT_FILENAME)
        self._worker: Optional[_TrabajoEnEdge] = None
        self._aperturas: set[WebSearchWorker] = set()
        self._revision_actual = None
        self._paginas_leidas = {}
        self._cerrar_al_terminar = False
        self._plan: list[Correccion] = []
        self._aplicables_ids: set[int] = set()
        self._filas_pendientes = None
        # Si ahora mismo no hay ningún trabajo en Edge. Lo consulta el
        # cambio de selección, que llega por su cuenta y no puede encender
        # un botón en mitad de una consulta.
        self._libre = True
        # El trabajo que corre ahora, con lo que lleva y lo que le falta.
        # Sin nada en Edge no hay nada que contar y el reloj se queda quieto.
        self._estimacion: Optional[Estimacion] = None
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._al_latir)

        self.setWindowTitle("Web Reports")
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self._densidad = fit_to_screen(self, 1080, 680)
        self._aplicar_hoja()
        self._build_ui()
        # La hoja lleva el fragmento de la densidad, así que la vuelve a pedir
        # la propia ventana cuando cambia el tema.
        gestor_tema().cambiado.connect(self._al_cambiar_tema)

    def _aplicar_hoja(self) -> None:
        """La hoja de la ventana, con los tonos y las medidas de ahora."""
        self.setStyleSheet(
            window_stylesheet(
                cronometro_qss() + data_table_qss() + self._densidad.qss
            )
        )

    def _al_cambiar_tema(self, _nombre: str) -> None:
        """Rehace la hoja y repinta los enlaces de la tabla.

        Los enlaces llevan su color en el propio elemento, puesto al llenar la
        tabla, así que la hoja no los alcanza: se vuelven a recorrer.
        """
        self._aplicar_hoja()
        self._repintar_enlaces()

    def _repintar_enlaces(self) -> None:
        """Devuelve a las celdas con enlace el color del tema puesto ahora."""
        color = QColor(link_text_color())
        for fila in range(self.tabla.rowCount()):
            for columna in (COLUMNA_BITACORA, COLUMNA_RANGO_LIBRO):
                item = self.tabla.item(fila, columna)
                if item is not None and item.data(ROL_ENLACE):
                    item.setForeground(color)

    def _build_ui(self) -> None:
        cuerpo = QVBoxLayout(self)
        margen = max(8, self._densidad.window_margin)
        cuerpo.setContentsMargins(margen, margen, margen, margen)
        cuerpo.setSpacing(self._densidad.root_spacing)

        consulta = QGroupBox("Log Page Audit")
        grid = QGridLayout(consulta)
        grid.setHorizontalSpacing(SPACE_S)
        grid.setVerticalSpacing(self._densidad.group_spacing)

        hoy = QDate.currentDate()
        inicio = QDate(hoy.year(), hoy.month(), 1)
        grid.addWidget(QLabel("Desde:"), 0, 0)
        self.desde_edit = self._fecha(inicio)
        self.desde_edit.setToolTip("Primer día del reporte, incluido.")
        recordar(WEB_REPORTS, "desde", self.desde_edit)
        grid.addWidget(self.desde_edit, 0, 1)
        grid.addWidget(QLabel("Hasta:"), 0, 2)
        self.hasta_edit = self._fecha(hoy)
        self.hasta_edit.setToolTip("Último día del reporte, incluido.")
        recordar(WEB_REPORTS, "hasta", self.hasta_edit)
        grid.addWidget(self.hasta_edit, 0, 3)
        # Columna vacía entre el rango y el filtro: son dos preguntas
        # distintas y sin ese aire la fila se leía como seis controles
        # seguidos, con «Mostrar:» pegado al campo de la fecha final.
        grid.setColumnMinimumWidth(4, SPACE_L)
        grid.addWidget(QLabel("Mostrar:"), 0, 5)
        self.filtro_combo = self._combo("filtro", OPCIONES_MOSTRAR)
        self.filtro_combo.setToolTip("Duplicadas, mal indexadas o ambas.")
        grid.addWidget(self.filtro_combo, 0, 6)
        grid.setColumnStretch(7, 1)

        opciones = QGridLayout()
        opciones.setHorizontalSpacing(SPACE_S)
        opciones.setVerticalSpacing(self._densidad.group_spacing)
        opciones.addWidget(QLabel("Repositorio:"), 0, 0)
        self.repositorio_combo = self._combo("repositorio", OPCIONES_REPOSITORIO)
        opciones.addWidget(self.repositorio_combo, 0, 1)
        opciones.addWidget(QLabel("Tipo de libro:"), 0, 2)
        self.libro_combo = self._combo("tipo_libro", OPCIONES_LIBRO)
        opciones.addWidget(self.libro_combo, 0, 3)

        opciones.addWidget(QLabel("Aeronaves:"), 1, 0)
        self.aeronaves_edit = QLineEdit()
        self.aeronaves_edit.setPlaceholderText("Todas")
        self.aeronaves_edit.setToolTip("AC Numbers(s): escriba el filtro igual que en AirVault.")
        recordar(WEB_REPORTS, "aeronaves", self.aeronaves_edit)
        opciones.addWidget(self.aeronaves_edit, 1, 1)
        opciones.addWidget(QLabel("Bitácoras:"), 1, 2)
        self.bitacoras_edit = QLineEdit()
        self.bitacoras_edit.setPlaceholderText("Todas")
        self.bitacoras_edit.setToolTip("Log Page(s): escriba el filtro igual que en AirVault.")
        recordar(WEB_REPORTS, "bitacoras", self.bitacoras_edit)
        opciones.addWidget(self.bitacoras_edit, 1, 3)

        opciones.addWidget(QLabel("Mínimo de páginas:"), 2, 0)
        self.minimo_combo = self._combo("minimo_paginas", OPCIONES_MINIMO)
        self.minimo_combo.setToolTip("Min Book Pages Cutoff: el mismo umbral de AirVault.")
        opciones.addWidget(self.minimo_combo, 2, 1)
        opciones.addWidget(QLabel("Orden:"), 2, 2)
        self.orden_combo = self._combo("orden", OPCIONES_ORDEN)
        opciones.addWidget(self.orden_combo, 2, 3)

        opciones.addWidget(QLabel("Refresh:"), 3, 0)
        self.actualizar_combo = self._combo("actualizar", OPCIONES_ACTUALIZAR, "1")
        self.actualizar_combo.setToolTip("YES regenera los datos; NO usa el reporte guardado por AirVault.")
        opciones.addWidget(self.actualizar_combo, 3, 1)
        grid.addLayout(opciones, 1, 0, 1, 8)

        ayuda = QLabel(
            "Haga doble clic en un enlace para abrirlo en Web Search."
        )
        ayuda.setWordWrap(True)
        pintar_del_tema(ayuda, lambda: f"color: {color_ayuda()};")
        grid.addWidget(ayuda, 2, 0, 1, 8)
        cuerpo.addWidget(consulta)
        # Con el cuadro ya colgado de la ventana, que es cuando los campos
        # heredan la hoja de estilo y saben cuánto miden de verdad.
        for campo in (self.desde_edit, self.hasta_edit):
            _ensanchar_hasta_la_fecha_mas_larga(campo)

        self.tabla = _TablaWebReports(0, len(self.COLUMNAS))
        self.tabla.setProperty("checkColumn", COLUMNA_SELECCION)
        self.tabla.setHorizontalHeaderLabels(list(self.COLUMNAS))
        self.tabla.horizontalHeaderItem(COLUMNA_SELECCION).setToolTip("Seleccionar filas")
        self.tabla.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        # Varias filas a la vez porque la selección es lo que elige qué
        # corregir. Con una sola, «Corregir seleccionadas…» habría sido un
        # botón para una bitácora, y lo que se pidió fue elegir un grupo.
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tabla.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.horizontalHeader().setSortIndicator(COLUMNA_TIPO, Qt.SortOrder.DescendingOrder)
        self.tabla.setSortingEnabled(True)
        self.tabla.setToolTip(
            "Consultar no modifica AirVault. Haga clic en las filas para seleccionarlas."
        )
        self.tabla.setAccessibleName("Excepciones de Log Page Audit")
        # Sin seguimiento del ratón no llega «cellEntered», y sin él el
        # cursor no puede cambiar de flecha a mano al pasar por las dos
        # columnas que abren algo.
        self.tabla.setMouseTracking(True)
        self.tabla.cellEntered.connect(self._al_pasar_por_la_celda)
        self.tabla.setItemDelegateForColumn(COLUMNA_SELECCION, _CasillaDeFila(self.tabla))
        self.tabla.cellClicked.connect(self._al_pulsar_fila)
        self.tabla.cellDoubleClicked.connect(self._al_pulsar_la_celda)
        style_data_table(self.tabla, delegado=_SeleccionWebReports(self.tabla))
        self._instalar_casilla_cabecera()
        align_vertical_scrollbar_to_header(self.tabla)
        self._ajustar_columnas()
        cuerpo.addWidget(self.tabla, 1)

        # La barra comparte fila con el reloj. Las acciones y la casilla
        # quedan juntas debajo, sin reservar una fila para cada control.
        fila_progreso = QHBoxLayout()
        fila_progreso.setSpacing(SPACE_S)
        self.progreso = QProgressBar()
        self.progreso.setRange(0, 100)
        self.progreso.setValue(0)
        self.progreso.setTextVisible(True)
        self.progreso.setFormat("%p%")
        fila_progreso.addWidget(self.progreso, 1)

        alto = (
            CONTROL_HEIGHT_COMPACT
            if self._densidad.compact
            else CONTROL_HEIGHT
        )
        self.cronometro = Cronometro(alto, self)
        self.cronometro.fijar_anchos()
        self.cronometro.setToolTip(
            "El tiempo restante se ajusta con las páginas leídas y las bitácoras "
            "terminadas. Muestra 00:00:00 mientras no hay una estimación disponible."
        )
        fila_progreso.addWidget(self.cronometro)
        cuerpo.addLayout(fila_progreso)

        self.resumen = QLabel("Listo para consultar.")
        self.resumen.setWordWrap(True)
        pintar_del_tema(
            self.resumen, lambda: f"color: {color_ayuda()};"
        )
        self.resumen.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        cuerpo.addWidget(self.resumen)

        self.mostrar_previas = QCheckBox("Visor de copias (solo para duplicadas)")
        self.mostrar_previas.setChecked(True)
        self.mostrar_previas.setToolTip("Permite elegir qué copia conservar de cada bitácora duplicada.")
        # Mirar las páginas antes de borrarlas cuesta cargarlas, así que
        # quien trabaja sin ellas las apaga: apagadas se quedan.
        recordar(WEB_REPORTS, "revisar_imagenes", self.mostrar_previas)
        self._cache_previa = {}
        cuerpo.addLayout(self._fila_botones())
        # Después de los botones: lo que hace al cambiar la selección es
        # encenderlos o apagarlos, y hasta aquí no existen.
        self.tabla.selectionModel().selectionChanged.connect(self._al_elegir_filas)
        self.tabla.itemChanged.connect(self._al_marcar_fila)

    def _fila_botones(self) -> QHBoxLayout:
        """Las acciones contra el margen derecho, como en AirVault.

        En azul va «Corregir todas…», que es la que cierra el trabajo de la
        ventana. Las otras dos que arrancan algo quedan en el gris de
        siempre: consultar es el paso previo, y corregir lo elegido es la
        misma acción sobre menos filas.
        """
        fila = QHBoxLayout()
        fila.setContentsMargins(0, 0, 0, 0)
        fila.setSpacing(SPACE_S)
        fila.addWidget(self.mostrar_previas, alignment=Qt.AlignmentFlag.AlignVCenter)
        fila.addStretch()

        self.boton_consultar = QPushButton("Consultar")
        self.boton_consultar.setToolTip(WEB_REPORTS_TOOLTIP)
        self.boton_consultar.clicked.connect(self._consultar)

        self.boton_corregir = QPushButton("Corregir seleccionadas…")
        self.boton_corregir.setEnabled(False)
        self.boton_corregir.setToolTip(CORREGIR_SELECCION_TOOLTIP)
        self.boton_corregir.clicked.connect(self._corregir_seleccion)

        self.boton_corregir_todas = QPushButton("Corregir todas…")
        self.boton_corregir_todas.setObjectName("primaryButton")
        self.boton_corregir_todas.setEnabled(False)
        self.boton_corregir_todas.setToolTip(CORREGIR_TOOLTIP)
        self.boton_corregir_todas.clicked.connect(self._corregir_todas)

        self.boton_cancelar = QPushButton("Cancelar")
        self.boton_cancelar.setEnabled(False)
        self.boton_cancelar.setToolTip("Detiene el trabajo en curso.")
        self.boton_cancelar.clicked.connect(self._cancelar)

        self.boton_cerrar = QPushButton("Cerrar")
        self.boton_cerrar.clicked.connect(self.close)

        for boton in (
            self.boton_consultar,
            self.boton_corregir,
            self.boton_corregir_todas,
            self.boton_cancelar,
            self.boton_cerrar,
        ):
            fila.addWidget(boton)
        return fila

    # ── corregir ────────────────────────────────────────────────────

    def plan(self) -> list[Correccion]:
        """Qué haría la corrección con lo que hay ahora en la tabla."""
        return list(self._plan)

    def seleccionadas(self) -> list[ExcepcionLogPageAudit]:
        """Las excepciones de las filas elegidas, de arriba abajo.

        Salen de la propia celda y no de la posición de la fila: la tabla se
        ordena por cualquier columna, así que la fila tercera de la pantalla
        no tiene por qué ser la tercera que trajo la consulta.
        """
        indices = self.tabla.selectionModel().selectedRows(COLUMNA_SELECCION)
        return [indice.data(Qt.ItemDataRole.UserRole) for indice in sorted(indices, key=lambda i: i.row())]

    def plan_seleccionado(self) -> list[Correccion]:
        """El plan de siempre, recortado a las filas elegidas.

        Se planifica con la tabla entera y después se recorta, y no al
        revés: el plan cruza unas excepciones con otras (una mal indexada
        que además está repetida se deja para después de quitar las
        copias). Planificando solo lo elegido, elegir la mal indexada sin su
        duplicada la habría dado por reindexable, que es justo lo que esa
        regla evita.
        """
        elegidas = {id(excepcion) for excepcion in self.seleccionadas()}
        return [
            correccion
            for correccion in self.plan()
            if id(correccion.excepcion) in elegidas
        ]

    @staticmethod
    def _aplicables(plan: list[Correccion]) -> list[Correccion]:
        return [
            correccion
            for correccion in plan
            if correccion.accion != ACCION_REVISAR
        ]

    def _corregir_todas(self) -> None:
        """Todo lo que el reporte deja decidido, sin elegir nada."""
        self._corregir(self.plan())

    def _corregir_seleccion(self) -> None:
        """Solo las filas elegidas en la tabla."""
        plan = self.plan_seleccionado()
        if not plan:
            self.resumen.setText("Seleccione al menos una fila.")
            return
        self._corregir(plan)

    def _corregir(self, plan: list[Correccion]) -> None:
        """Aplica en AirVault lo que el reporte deja decidido."""
        if self.hilo() is not None:
            return
        if not self._aplicables(plan):
            self.resumen.setText(resumen_del_plan(plan))
            return
        if not self._autorizado(plan):
            return
        self._config = AirVaultConfig.load(self._raiz / AIRVAULT_FILENAME)
        worker = CorreccionWorker(self._config, plan, self)
        worker.mostrar_previas = self.mostrar_previas.isChecked()
        worker.cache_previa = self._cache_previa
        worker.previa.connect(self._revisar_copias)
        worker.avance.connect(self._al_avanzar)
        worker.resultado.connect(self._al_corregir)
        worker.fallo.connect(self._al_fallar_correccion)
        worker.cancelado.connect(self._al_cancelar)
        worker.paso.connect(self._al_pasar)
        worker.finished.connect(self._al_terminar)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        self._habilitar(False)
        self.mostrar_previas.setEnabled(False)
        self.progreso.setRange(0, 100)
        self.progreso.setValue(0)
        self.resumen.setText("Corrigiendo en AirVault…")
        # Por bitácora que de verdad se va a abrir en Edge: las de revisión
        # manual salen del plan resueltas y no cuestan nada de navegador.
        self._arrancar_cronometro(
            TAREA_CORRECCION, len(self._aplicables(plan))
        )
        worker.start()

    def _revisar_copias(self, casos):
        worker = self.sender()
        if worker is not self._worker or worker._cancelado():
            return
        dialogo = RevisionCopiasDialog(casos)
        dialogo.setWindowIcon(self.windowIcon())
        self._revision_actual = dialogo
        dialogo.respuesta.connect(self._responder_revision)
        dialogo.cancelar.connect(self._cancelar_revision)
        dialogo.show()

    def _responder_revision(self, seleccion):
        dialogo = self._revision_actual
        worker = self._worker
        if dialogo is None or not isinstance(worker, CorreccionWorker) or worker._cancelado():
            return
        worker.responder_previa(seleccion)

    def _cancelar_revision(self):
        worker = self._worker
        if isinstance(worker, CorreccionWorker):
            worker.cancelar()
            self.boton_cancelar.setEnabled(False)
            self.resumen.setText("Cancelando…")

    def _cerrar_revision(self):
        if self._revision_actual is not None:
            dialogo = self._revision_actual
            self._revision_actual = None
            dialogo.finalizar()
            dialogo.deleteLater()

    def _autorizado(self, plan: list[Correccion]) -> bool:
        """Pide confirmar las correcciones antes de abrir AirVault."""
        dialogo = QMessageBox(self)
        dialogo.setIcon(QMessageBox.Icon.Question)
        dialogo.setWindowTitle("Corregir en AirVault")
        dialogo.setText(resumen_del_plan(plan))
        if any(correccion.accion == ACCION_BORRAR for correccion in plan):
            dialogo.setInformativeText(ADVERTENCIA_CORRECCION)
        aceptar = dialogo.addButton(
            "Corregir", QMessageBox.ButtonRole.AcceptRole
        )
        dialogo.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        dialogo.exec()
        return dialogo.clickedButton() is aceptar

    def _al_corregir(self, resultados: object) -> None:
        """Cuenta lo que se hizo y lo que no, sin esconder lo segundo."""
        self._cerrar_revision()
        self.progreso.setRange(0, 100)
        self.progreso.setValue(100)
        self._cerrar_cronometro(aprender=True)
        resultados = list(resultados)
        hechos = [resultado for resultado in resultados if resultado.hecho]
        intentados = [
            resultado
            for resultado in resultados
            if resultado.correccion.accion != ACCION_REVISAR and not resultado.aplazada
        ]
        aplazadas = sum(resultado.aplazada for resultado in resultados)
        fallidos = [resultado for resultado in intentados if not resultado.hecho]
        total = len(intentados)
        unidad = "bitácora" if total == 1 else "bitácoras"
        if fallidos:
            pendientes = (
                "1 quedó pendiente de corrección"
                if len(fallidos) == 1
                else f"{len(fallidos)} quedaron pendientes de corrección"
            )
            texto = (
                f"Corregidas {len(hechos)} de {total} {unidad}. "
                f"{pendientes}."
            )
        else:
            texto = f"Corregidas {len(hechos)} {unidad}."
        if aplazadas:
            texto += (
                " 1 por corregir." if aplazadas == 1
                else f" {aplazadas} por corregir."
            )
            self._quitar_corregidas({id(r.correccion.excepcion) for r in hechos})
        self.resumen.setText(texto)

        if not fallidos:
            return
        aviso = QMessageBox(self)
        aviso.setIcon(QMessageBox.Icon.Warning)
        aviso.setWindowTitle("Corrección incompleta")
        aviso.setText(texto)
        primero = fallidos[0]
        aviso.setInformativeText(
            f"Bitácora {primero.log_number}: {primero.detalle}"
        )
        aviso.setDetailedText(
            "\n".join(
                f"{resultado.log_number}: {resultado.detalle}"
                for resultado in fallidos
            )
        )
        for boton in aviso.findChildren(QPushButton):
            if "details" in boton.text().casefold():
                boton.setText("Ver detalles…")
        aviso.exec()

    def _quitar_corregidas(self, corregidas: set[int]) -> None:
        if not corregidas:
            return
        self._plan = [c for c in self._plan if id(c.excepcion) not in corregidas]
        self._aplicables_ids.difference_update(corregidas)
        with QSignalBlocker(self.tabla.selectionModel()):
            for fila in range(self.tabla.rowCount() - 1, -1, -1):
                item = self.tabla.item(fila, COLUMNA_SELECCION)
                if item is not None and id(item.data(Qt.ItemDataRole.UserRole)) in corregidas:
                    self.tabla.removeRow(fila)
        self._actualizar_botones_correccion()

    def _al_fallar_correccion(self, mensaje: str) -> None:
        """Un fallo del corrector no se presenta como fallo de consulta."""
        self._cerrar_revision()
        self._cerrar_cronometro(aprender=False)
        self.resumen.setText(mensaje)

    @staticmethod
    def _combo(nombre, opciones, defecto=None) -> QComboBox:
        control = QComboBox()
        for texto, valor in opciones:
            control.addItem(texto, valor)
        if defecto is not None:
            control.setCurrentIndex(control.findData(defecto))
        configure_combo_box(control, 0)
        control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        # Conserva las elecciones anteriores sin agregar alias al menu.
        anteriores = {
            "repositorio": {"Producción": "1", "Pruebas": "2"},
            "tipo_libro": {"Todos": "1"},
            "orden": {
                "Aeronave y número inicial de página": "1",
                "Aeronave y fecha inicial del libro": "2",
                "Aeronave y fecha final del libro": "3",
            },
            "actualizar": {"Sí": "1", "No": "2"},
        }
        guardado = leer_opcion(f"{WEB_REPORTS}.{nombre}")
        if isinstance(guardado, str):
            valor = anteriores.get(nombre, {}).get(guardado)
            if valor is not None:
                control.setCurrentIndex(control.findData(valor))
        recordar(WEB_REPORTS, nombre, control)
        return control

    def _parametros_consulta(self) -> ParametrosLogPageAudit:
        return ParametrosLogPageAudit(
            repositorio=self.repositorio_combo.currentData(),
            tipo_libro=self.libro_combo.currentData(),
            aeronaves=self.aeronaves_edit.text(),
            bitacoras=self.bitacoras_edit.text(),
            minimo_paginas=self.minimo_combo.currentData(),
            orden=self.orden_combo.currentData(),
            actualizar=self.actualizar_combo.currentData(),
        )

    @staticmethod
    def _fecha(valor: QDate) -> QDateEdit:
        control = _CampoDeFecha(valor)
        control.setCalendarPopup(True)
        control.setDisplayFormat(FORMATO_FECHA)
        control.setMinimumDate(QDate(2000, 1, 1))
        control.setMaximumDate(QDate.currentDate())
        _apagar_dias_que_no_se_eligen(control)
        return control

    def _consultar(self) -> None:
        if self.hilo() is not None or self._filas_pendientes is not None:
            return
        self.desde_edit.interpretText()
        self.hasta_edit.interpretText()
        desde = self.desde_edit.date().toPython()
        hasta = self.hasta_edit.date().toPython()
        if desde > hasta:
            self.resumen.setText(
                "La fecha inicial no puede ser posterior a la fecha final."
            )
            return
        filtros = tuple(self.filtro_combo.currentData())
        self._config = AirVaultConfig.load(self._raiz / AIRVAULT_FILENAME)
        worker = WebReportsWorker(
            self._config, desde, hasta, filtros, self, self._parametros_consulta()
        )
        worker.avance.connect(self._al_avanzar)
        worker.resultado.connect(self._al_recibir)
        worker.fallo.connect(self._al_fallar)
        worker.cancelado.connect(self._al_cancelar)
        worker.paso.connect(self._al_pasar)
        worker.paginas.connect(self._al_leer_paginas)
        worker.finished.connect(self._al_terminar)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        self._habilitar(False)
        self._paginas_leidas = {}
        self.progreso.setRange(0, 100)
        self.progreso.setValue(0)
        self._al_avanzar("Iniciando la consulta de Web Reports")
        self._arrancar_cronometro(TAREA_CONSULTA, len(filtros))
        worker.start()

    def _al_avanzar(self, texto: str) -> None:
        logger.info("Web Reports: {}", texto)
        self.resumen.setText(texto)

    def _arrancar_cronometro(self, tarea: str, unidades: int) -> None:
        """Pone el reloj en marcha con lo que costó ese trabajo la vez pasada."""
        self._estimacion = Estimacion(tarea, unidades)
        self._al_latir()
        self._timer.start()

    def _al_pasar(self, hechas: int, total: int) -> None:
        """Unidades terminadas, contadas por el hilo que conduce Edge.

        El total llega con cada aviso porque es el hilo el que sabe cuántas
        piezas tenía el trabajo de verdad.
        """
        if self._estimacion is not None:
            self._estimacion.avanzo(hechas, total)
        if isinstance(self._worker, CorreccionWorker) and total > 0:
            self.progreso.setRange(0, 100)
            self.progreso.setValue(100 * hechas // total)
            if self._revision_actual is not None:
                self._revision_actual.mostrar_avance(hechas, total)

    def _al_leer_paginas(self, leidas: int, total: int, reporte: int, reportes: int) -> None:
        self._paginas_leidas[reporte] = leidas
        if self._estimacion is not None:
            self._estimacion.leyo_paginas(leidas, total, reporte, reportes)
            self._al_latir()
        # Un total provisional de SSRS no autoriza a dar la lectura por terminada.
        fraccion = leidas / total if total > 0 else 0
        porcentaje = int(100 * (reporte - 1 + fraccion) / reportes)
        self.progreso.setRange(0, 100)
        total_texto = str(total) if total > 0 else "total por confirmar"
        texto = f"Leyendo página {leidas} de {total_texto} (reporte {reporte} de {reportes})"
        self.resumen.setText(texto)
        self.progreso.setValue(max(self.progreso.value(), porcentaje))

    def _al_latir(self) -> None:
        """Repinta las tres cifras, cuatro veces por segundo."""
        estimacion = self._estimacion
        if estimacion is None:
            return
        transcurrido = estimacion.transcurrido()
        restante = estimacion.restante()
        self.cronometro.actualizar(
            transcurrido, restante,
            transcurrido + restante if restante is not None else None,
        )

    def _cerrar_cronometro(self, aprender: bool) -> None:
        """Para el reloj donde acabó el trabajo.

        Solo se guardan las medidas de una corrida que llegó al final. Una
        cancelada o una que falló dejó fuera lo que faltaba, y guardarla
        enseñaría la próxima vez un trabajo más corto de lo que es; en esas
        queda el tiempo que se gastó y ningún pronóstico que ya no se debe.
        """
        estimacion = self._estimacion
        self._timer.stop()
        self._estimacion = None
        if estimacion is None:
            return
        transcurrido = estimacion.transcurrido()
        if not aprender:
            self.cronometro.actualizar(transcurrido, None, None)
            return
        estimacion.aprender()
        self.cronometro.actualizar(transcurrido, 0.0, transcurrido)

    def _al_recibir(self, excepciones: object) -> None:
        self._cerrar_cronometro(aprender=True)
        self.resumen.show()
        resultados = list(excepciones)
        repositorios = {
            int(parse_qs(urlsplit(item.url_busqueda).query)["repoId"][0])
            for item in resultados if item.url_busqueda
        }
        if len(repositorios) == 1:
            self._config = self._config.with_overrides(repo_id=repositorios.pop())
        self._llenar_tabla(resultados)
        self.progreso.setRange(0, 100)
        self.progreso.setValue(100)
        mal_indexadas = sum(
            resultado.tipo == TIPO_MAL_INDEXADA
            for resultado in resultados
        )
        duplicadas = sum(
            resultado.tipo == TIPO_DUPLICADA
            for resultado in resultados
        )
        if not resultados:
            self.resumen.setText("Sin resultados en el rango seleccionado.")
        else:
            tipo_mal = (
                "mal indexada" if mal_indexadas == 1 else "mal indexadas"
            )
            tipo_duplicada = (
                "duplicada" if duplicadas == 1 else "duplicadas"
            )
            texto = (
                f"{mal_indexadas} {tipo_mal}, "
                f"{duplicadas} {tipo_duplicada}."
            )
            aplicables = len(self._aplicables(self.plan()))
            if aplicables:
                texto += (
                    " 1 se puede corregir."
                    if aplicables == 1
                    else f" {aplicables} se pueden corregir."
                )
            else:
                texto += " Requieren revisión manual."
            self.resumen.setText(texto)
        if self._paginas_leidas:
            paginas = sum(self._paginas_leidas.values())
            lectura = "Leída 1 página del reporte." if paginas == 1 else f"Leídas {paginas} páginas del reporte."
            self.resumen.setText(f"{lectura} {self.resumen.text()}")
        logger.info("Web Reports: {}", self.resumen.text())

    def _llenar_tabla(
        self, excepciones: list[ExcepcionLogPageAudit]
    ) -> None:
        self._plan = planificar(excepciones)
        self._aplicables_ids = {id(c.excepcion) for c in self._aplicables(self._plan)}
        self._filas_pendientes = enumerate(excepciones)
        self.boton_consultar.setEnabled(False)
        self._actualizar_botones_correccion()
        self.tabla.clearSelection()
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tabla.setSortingEnabled(False)
        self.tabla.clearContents()
        self.tabla.setRowCount(len(excepciones))
        self._cargar_filas()

    def _cargar_filas(self) -> None:
        # Una consulta grande se reparte en varios turnos del bucle de Qt.
        pendientes = self._filas_pendientes
        if pendientes is None:
            return
        filas = list(islice(pendientes, FILAS_POR_TURNO))
        if filas:
            with QSignalBlocker(self.tabla):
                self._insertar_filas(filas)
        if filas and filas[-1][0] + 1 < self.tabla.rowCount():
            QTimer.singleShot(1, self, self._cargar_filas)
            return
        self._filas_pendientes = None
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tabla.setSortingEnabled(True)
        self._ajustar_columnas()
        self.boton_consultar.setEnabled(self._libre)
        self._actualizar_botones_correccion()

    def _ajustar_columnas(self) -> None:
        size_columns_once(self.tabla, stretch_last=True)
        cabecera = self.tabla.horizontalHeader()
        cabecera.setSectionResizeMode(COLUMNA_SELECCION, QHeaderView.ResizeMode.Fixed)
        self.tabla.setColumnWidth(COLUMNA_SELECCION, LADO_CASILLA + 2 * SPACE_S)

    def _instalar_casilla_cabecera(self):
        cabecera = self.tabla.horizontalHeader()
        self.casilla_todas = _CasillaCabecera(cabecera.viewport())
        self.casilla_todas.setStyleSheet(
            f"QCheckBox {{ min-height: 0; max-height: {cabecera.maximumHeight()}px; }}"
        )
        self.casilla_todas.setTristate(True)
        self.casilla_todas.setAccessibleName("Seleccionar todas las filas")
        self.casilla_todas.setToolTip("Seleccionar todas las filas")
        self.casilla_todas.setEnabled(False)
        self.casilla_todas.clicked.connect(self._al_marcar_todas)
        cabecera.sectionResized.connect(self._ubicar_casilla_cabecera)
        cabecera.geometriesChanged.connect(self._ubicar_casilla_cabecera)
        self.tabla.horizontalScrollBar().valueChanged.connect(self._ubicar_casilla_cabecera)
        self._ubicar_casilla_cabecera()

    def _ubicar_casilla_cabecera(self, *_):
        cabecera = self.tabla.horizontalHeader()
        alto = cabecera.viewport().height()
        self.casilla_todas.setGeometry(
            cabecera.sectionViewportPosition(COLUMNA_SELECCION), 0,
            cabecera.sectionSize(COLUMNA_SELECCION), alto,
        )

    def _al_marcar_todas(self, marcadas):
        if marcadas:
            self.tabla.selectAll()
        else:
            self.tabla.clearSelection()

    def _insertar_filas(self, filas) -> None:
        for fila, excepcion in filas:
            detalle = excepcion.detalle
            if excepcion.tipo == TIPO_DUPLICADA and excepcion.copias:
                unidad = "copia" if excepcion.copias == 1 else "copias"
                detalle = f"{excepcion.copias} {unidad}: {detalle}"
            elif excepcion.destino:
                detalle = (
                    f"Indexada como {excepcion.destino}: {detalle}"
                )
            marca = QTableWidgetItem()
            marca.setCheckState(Qt.CheckState.Unchecked)
            marca.setData(Qt.ItemDataRole.UserRole, excepcion)
            self.tabla.setItem(fila, COLUMNA_SELECCION, marca)
            valores = (
                excepcion.tipo,
                excepcion.matricula_libro,
                excepcion.destino,
                excepcion.log_number,
                excepcion.tipo_libro,
                excepcion.rango_libro,
                excepcion.rango_fechas,
                detalle,
            )
            enlaces = {
                COLUMNA_BITACORA: excepcion.url_busqueda,
                COLUMNA_RANGO_LIBRO: excepcion.url_busqueda_libro,
            }
            for columna, valor in enumerate(valores, start=1):
                item = QTableWidgetItem(str(valor))
                item.setToolTip(str(valor))
                if enlaces.get(columna):
                    self._marcar_enlace(item, columna, enlaces[columna])
                self.tabla.setItem(fila, columna, item)

    def _marcar_enlace(
        self, item: QTableWidgetItem, columna: int, url: str
    ) -> None:
        """Deja la celda con pinta de enlace y con su dirección dentro.

        El subrayado es el indicador que se ve siempre, incluso en la fila
        seleccionada: ahí Qt pinta el texto con el color de la selección y
        el azul se pierde, pero la raya de debajo se queda. El color y el
        cursor lo acompañan mientras la fila no esté elegida.
        """
        item.setData(ROL_ENLACE, url)
        item.setForeground(QColor(link_text_color()))
        fuente = self.tabla.font()
        fuente.setUnderline(True)
        item.setFont(fuente)
        item.setToolTip(
            f"Doble clic para abrir {self._lo_que_abre(columna, item.text())} en "
            "Web Search."
        )

    @staticmethod
    def _lo_que_abre(columna: int, valor: str) -> str:
        """Cómo se nombra lo que hay al otro lado de cada enlace."""
        if columna == COLUMNA_BITACORA:
            return f"la bitácora {valor}"
        return f"el libro {valor}"

    def _al_pasar_por_la_celda(self, fila: int, columna: int) -> None:
        """Mano sobre lo que abre algo, flecha sobre lo demás."""
        item = self.tabla.item(fila, columna)
        enlace = item.data(ROL_ENLACE) if item is not None else None
        self.tabla.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor
            if enlace
            else Qt.CursorShape.ArrowCursor
        )

    def _al_pulsar_la_celda(self, fila: int, columna: int) -> None:
        """Abre en Web Search lo que la celda pulsada tenga guardado."""
        item = self.tabla.item(fila, columna)
        url = str(item.data(ROL_ENLACE) or "") if item is not None else ""
        if not url:
            return
        self._abrir_en_web_search(
            url, self._lo_que_abre(columna, item.text())
        )

    def _al_pulsar_fila(self, fila: int, _columna: int) -> None:
        if self._filas_pendientes is not None or QApplication.keyboardModifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            return
        item = self.tabla.item(fila, COLUMNA_SELECCION)
        if item is not None:
            item.setCheckState(Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked
                               else Qt.CheckState.Checked)

    def _abrir_en_web_search(self, url: str, etiqueta: str) -> None:
        """Abre otra pestaña incluso mientras se consulta, corrige o abre otra."""
        config = AirVaultConfig.load(self._raiz / AIRVAULT_FILENAME)
        worker = WebSearchWorker(config, url, etiqueta, self)
        if self._worker is not None or self._aperturas:
            # Las aperturas adicionales conservan su propio hilo. Sus señales
            # no terminan el trabajo principal ni alteran su cuenta o reloj.
            self._aperturas.add(worker)
            worker.resultado.connect(self._al_abrir_paralela)
            worker.fallo.connect(self._al_fallar_apertura_paralela)
            worker.finished.connect(self._al_terminar_apertura)
            worker.finished.connect(worker.deleteLater)
            worker.start()
            return
        self._config = config
        worker.avance.connect(self._al_avanzar)
        worker.resultado.connect(self._al_abrir)
        worker.fallo.connect(self._al_fallar_al_abrir)
        worker.cancelado.connect(self._al_cancelar_la_apertura)
        worker.finished.connect(self._al_terminar)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        self._habilitar(False)
        self.progreso.setValue(0)
        self.resumen.setText(f"Abriendo {etiqueta} en Web Search.")
        # Sin unidades: abrir una búsqueda es la apertura y nada más.
        self._arrancar_cronometro(TAREA_BUSQUEDA, 0)
        worker.start()

    def _al_abrir_paralela(self, etiqueta: object) -> None:
        if self._worker is None:
            self.resumen.setText(f"Abierto en Web Search: {etiqueta}.")

    def _al_fallar_apertura_paralela(self, mensaje: str) -> None:
        self.resumen.setText(mensaje)

    def _al_terminar_apertura(self) -> None:
        self._aperturas.discard(self.sender())
        if self._worker is None:
            self._habilitar(not self._aperturas)
        self._cerrar_si_termino()

    def _al_abrir(self, etiqueta: object) -> None:
        # La búsqueda no tiene unidades, así que la apertura no termina
        # hasta aquí: lo que costó abrirla es el trabajo entero.
        if self._estimacion is not None:
            self._estimacion.abrio()
        self._cerrar_cronometro(aprender=True)
        self.progreso.setValue(100)
        self.resumen.setText(f"Abierto en Web Search: {etiqueta}.")

    def _al_fallar_al_abrir(self, mensaje: str) -> None:
        self._cerrar_cronometro(aprender=False)
        self.resumen.setText(mensaje)

    def _al_cancelar_la_apertura(self) -> None:
        """Abrir no se puede detener a medias, y no se finge que sí.

        Cuando llega la cancelación, Edge ya está arriba con la búsqueda
        dentro: lo único que queda por decir es dónde quedó la ventana.
        """
        self._cerrar_cronometro(aprender=False)
        self.resumen.setText(
            "Web Search quedó abierto."
        )

    def _al_fallar(self, mensaje: str) -> None:
        self._cerrar_cronometro(aprender=False)
        self.resumen.show()
        self.resumen.setText(mensaje)

    def _al_cancelar(self) -> None:
        self._cerrar_revision()
        self._cerrar_cronometro(aprender=False)
        self.resumen.show()
        self.resumen.setText("Corrección cancelada." if isinstance(self._worker, CorreccionWorker) else "Consulta cancelada.")
        logger.info("Web Reports: {}", self.resumen.text())

    def _al_terminar(self) -> None:
        self._cerrar_revision()
        # Por si el hilo acabó sin decir cómo: el reloj no se queda corriendo
        # detrás de un trabajo que ya no existe.
        self._cerrar_cronometro(aprender=False)
        self._worker = None
        self.mostrar_previas.setEnabled(True)
        self._habilitar(not self._aperturas)
        self.progreso.setRange(0, 100)
        self._cerrar_si_termino()

    def _cerrar_si_termino(self) -> None:
        if self._cerrar_al_terminar and not self.hilos():
            self._cerrar_al_terminar = False
            self.close()

    def _habilitar(self, habilitado: bool) -> None:
        self._libre = habilitado
        for control in (
            self.desde_edit,
            self.hasta_edit,
            self.filtro_combo,
            self.repositorio_combo, self.libro_combo, self.minimo_combo,
            self.aeronaves_edit, self.bitacoras_edit, self.orden_combo,
            self.actualizar_combo,
        ):
            control.setEnabled(habilitado)
        self.boton_cancelar.setEnabled(not habilitado)
        self.boton_consultar.setEnabled(habilitado and self._filas_pendientes is None)
        self._actualizar_botones_correccion()

    def _actualizar_botones_correccion(self) -> None:
        indices = self.tabla.selectionModel().selectedRows(COLUMNA_SELECCION)
        cantidad = len(indices)
        total = self.tabla.rowCount()
        estado = Qt.CheckState.Unchecked
        if cantidad:
            estado = Qt.CheckState.Checked if cantidad == total else Qt.CheckState.PartiallyChecked
        self.casilla_todas.setEnabled(total > 0 and self._filas_pendientes is None)
        self.casilla_todas.setCheckState(estado)
        self.casilla_todas.setToolTip(
            "Desmarcar todas las filas" if estado == Qt.CheckState.Checked else "Seleccionar todas las filas"
        )
        disponible = self._libre and self._filas_pendientes is None and bool(self._aplicables_ids)
        self.boton_corregir_todas.setEnabled(disponible)
        self.boton_corregir.setEnabled(disponible and any(
            id(indice.data(Qt.ItemDataRole.UserRole)) in self._aplicables_ids
            for indice in indices
        ))

    def _al_marcar_fila(self, item) -> None:
        if item.column() != COLUMNA_SELECCION:
            return
        flags = QItemSelectionModel.SelectionFlag
        operacion = flags.Select if item.checkState() == Qt.CheckState.Checked else flags.Deselect
        self.tabla.selectionModel().select(self.tabla.indexFromItem(item), operacion | flags.Rows)

    def _al_elegir_filas(self, elegidas, descartadas) -> None:
        with QSignalBlocker(self.tabla):
            for cambios, estado in ((elegidas, Qt.CheckState.Checked), (descartadas, Qt.CheckState.Unchecked)):
                for rango in cambios:
                    if rango.left() <= COLUMNA_SELECCION <= rango.right():
                        for fila in range(rango.top(), rango.bottom() + 1):
                            item = self.tabla.item(fila, COLUMNA_SELECCION)
                            if item is not None:
                                item.setCheckState(estado)
        self._actualizar_botones_correccion()

    def _cancelar(self) -> None:
        worker = self.hilo()
        if worker is None:
            return
        worker.cancelar()
        self.boton_cancelar.setEnabled(False)
        self.resumen.setText("Cancelando…")

    def hilo(self) -> Optional[QThread]:
        return next(iter(self.hilos()), None)

    def hilos(self) -> list[QThread]:
        """Todos los trabajos vivos, incluidas las aperturas simultáneas."""
        vivos = []
        for worker in (self._worker, *self._aperturas):
            if worker is None:
                continue
            try:
                if worker.isRunning():
                    vivos.append(worker)
            except RuntimeError:
                pass
        return vivos

    def detener(self) -> None:
        for worker in self.hilos():
            worker.cancelar()

    def closeEvent(self, event) -> None:
        if self.hilo() is not None:
            self._cerrar_al_terminar = True
            self._cancelar()
            self.detener()
            event.ignore()
            return
        self._cerrar_revision()
        super().closeEvent(event)
