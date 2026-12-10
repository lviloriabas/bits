"""Comparación de imágenes antes de eliminar copias de Web Reports."""

from PySide6.QtCore import QEvent, QRect, QSize, QSignalBlocker, Qt, QThreadPool, Signal
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPainter, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QProgressBar, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QVBoxLayout, QWidget,
)

from app.airvault.correcciones import SeleccionCopias
from app.gui.responsive import fit_to_screen
from app.gui.theme import gestor_tema
from app.gui.tokens import SPACE_M, SPACE_S, on_accent_text, paleta
from app.gui.widgets import (
    TABLE_RADIUS, ZoomableScrollArea, ZoomOverlay, hide_overlay_when_tight,
    keep_overlay_clear_of_scrollbars, style_pdf_surface, window_stylesheet,
    zoom_overlay_qss,
)


def preparar_vistas(vistas):
    """Prepara las miniaturas y conserva las páginas comprimidas."""
    preparadas = []
    for copia, datos in vistas:
        imagen = QImage.fromData(datos, "PNG")
        miniatura = imagen.scaled(
            QSize(360, 440), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ) if not imagen.isNull() else QImage()
        preparadas.append((copia, datos, miniatura))
    return preparadas


class _ImagenCopia(QLabel):
    """Dibuja el área visible al ampliar sin crear otra imagen al tamaño del zoom."""

    def __init__(self):
        super().__init__()
        self.imagen = QImage()

    def paintEvent(self, evento):
        if self.imagen.isNull():
            super().paintEvent(evento)
            return
        pintor = QPainter(self)
        pintor.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        pintor.drawImage(self.rect(), self.imagen)
        pintor.end()


class _MiniaturaCopiaDelegate(QStyledItemDelegate):
    """Mantiene la casilla junto al nombre, debajo de la imagen."""

    def _rectangulos(self, option):
        contenido = option.rect.adjusted(SPACE_S, SPACE_S, -SPACE_S, -SPACE_S)
        estilo = option.widget.style()
        ancho = estilo.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, option, option.widget)
        alto = estilo.pixelMetric(QStyle.PixelMetric.PM_IndicatorHeight, option, option.widget)
        fila = max(alto, option.fontMetrics.height())
        ancho_texto = min(option.fontMetrics.horizontalAdvance(option.text),
                          max(0, contenido.width() - ancho - SPACE_S))
        izquierda = contenido.center().x() - (ancho + SPACE_S + ancho_texto) // 2
        etiqueta = QRect(izquierda, contenido.bottom() - fila + 1,
                         ancho + SPACE_S + ancho_texto, fila)
        casilla = QRect(izquierda, etiqueta.center().y() - alto // 2, ancho, alto)
        texto = QRect(casilla.right() + SPACE_S + 1, etiqueta.top(), ancho_texto, fila)
        imagen = QRect(contenido.left(), contenido.top(), contenido.width(),
                       max(0, etiqueta.top() - SPACE_S - contenido.top()))
        return imagen, casilla, texto

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        imagen, casilla, texto = self._rectangulos(opt)
        fondo = QStyleOptionViewItem(opt)
        fondo.text = ""
        fondo.icon = QIcon()
        fondo.features &= ~(QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
                            | QStyleOptionViewItem.ViewItemFeature.HasDecoration
                            | QStyleOptionViewItem.ViewItemFeature.HasDisplay)
        estilo = opt.widget.style()
        painter.save()
        estilo.drawControl(QStyle.ControlElement.CE_ItemViewItem, fondo, painter, opt.widget)
        painter.restore()
        opt.icon.paint(painter, imagen, Qt.AlignmentFlag.AlignCenter)
        marca = QStyleOptionViewItem(opt)
        marca.rect = casilla
        marca.state &= ~(QStyle.StateFlag.State_On | QStyle.StateFlag.State_Off
                         | QStyle.StateFlag.State_NoChange)
        marca.state |= (QStyle.StateFlag.State_On if opt.checkState == Qt.CheckState.Checked
                        else QStyle.StateFlag.State_Off)
        painter.save()
        estilo.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck,
                             marca, painter, opt.widget)
        painter.restore()
        rol = (QPalette.ColorRole.HighlightedText if opt.state & QStyle.StateFlag.State_Selected
               else QPalette.ColorRole.Text)
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(rol))
        painter.drawText(texto, Qt.AlignmentFlag.AlignCenter,
                         opt.fontMetrics.elidedText(opt.text, Qt.TextElideMode.ElideRight,
                                                   texto.width()))
        painter.restore()

class RevisionCopiasDialog(QDialog):
    respuesta = Signal(object)
    cancelar = Signal()
    _imagen_cargada = Signal(object, QImage)
    ATAJOS = (
        (("Left", "Up"), "Izquierda o Arriba", "Copia anterior de esta bitácora"),
        (("Right", "Down"), "Derecha o Abajo", "Copia siguiente de esta bitácora"),
        (("Alt+Left",), "Alt + Izquierda", "Copia anterior"),
        (("Alt+Right",), "Alt + Derecha", "Copia siguiente"),
        (("Return", "Enter"), "Enter", "Conservar la copia y pasar a la siguiente bitácora"),
    )

    def __init__(self, casos):
        # Una ventana independiente se minimiza a la barra de tareas de Windows.
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle("Visor de copias")
        self._densidad = fit_to_screen(self, 1100, 850)
        self._casos = casos
        self._caso = 0
        self._decisiones = {}
        self._pendiente = True
        self._imagen_pedida = None
        self._cargando_imagen = False
        self._imagen_cargada.connect(self._mostrar_imagen, Qt.ConnectionType.QueuedConnection)
        self._validas = [len(vistas) > 1 and all(not miniatura.isNull() for _, _, miniatura in vistas)
                         for _, vistas in casos]
        self._zoom = 1.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*([self._densidad.window_margin] * 4))
        layout.setSpacing(SPACE_S)
        navegacion = QHBoxLayout()
        navegacion.setSpacing(SPACE_S)
        self.anterior = QPushButton("Anterior")
        self.anterior.clicked.connect(lambda: self._mover(-1))
        self.siguiente = QPushButton("Siguiente")
        self.siguiente.clicked.connect(lambda: self._mover(1))
        self.atajos = QPushButton("Atajos")
        self.atajos.clicked.connect(self._mostrar_atajos)
        self.progreso = QProgressBar()
        self.progreso.setAccessibleName("Progreso de la revisión")
        self.progreso.setRange(0, len(casos))
        navegacion.addWidget(self.progreso, 1)
        navegacion.addWidget(self.anterior)
        navegacion.addWidget(self.siguiente)
        navegacion.addWidget(self.atajos)
        layout.addLayout(navegacion)
        contenido = QHBoxLayout()
        contenido.setSpacing(SPACE_S)
        self.lista = QListWidget()
        self.lista.setItemDelegate(_MiniaturaCopiaDelegate(self.lista))
        self.lista.setViewMode(QListWidget.ViewMode.IconMode)
        self.lista.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.lista.setMovement(QListWidget.Movement.Static)
        self.lista.setFlow(QListWidget.Flow.LeftToRight)
        self.lista.setWrapping(True)
        self.lista.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lista.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.lista.setSpacing(SPACE_S)
        contenido.addWidget(self.lista)
        detalle = QVBoxLayout()
        detalle.setSpacing(SPACE_S)
        self.datos_copia = QLabel()
        self.datos_copia.setWordWrap(True)
        detalle.addWidget(self.datos_copia)
        self.visor = ZoomableScrollArea()
        self.visor.setObjectName("visorCopia")
        self.visor.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.visor.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.visor.setMinimumSize(0, 0)
        self.visor.set_zoom_callback(self._ampliar)
        self.imagen = _ImagenCopia()
        self.imagen.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.visor.setWidget(self.imagen)
        style_pdf_surface(self.visor)
        self.visor.viewport().installEventFilter(self)
        panel = QWidget()
        capa = QGridLayout(panel)
        capa.setContentsMargins(0, 0, 0, 0)
        capa.addWidget(self.visor, 0, 0)
        self.zoom = ZoomOverlay(
            ("Acercar la copia", "Acercar la copia", lambda: self._ampliar(1.25)),
            ("Ajustar la copia al visor", "Ajustar la copia al visor", self._ajustar_zoom),
            ("Alejar la copia", "Alejar la copia", lambda: self._ampliar(0.8)),
            panel,
        )
        soporte_zoom = QWidget(panel)
        fila_zoom = QHBoxLayout(soporte_zoom)
        fila_zoom.setContentsMargins(*([SPACE_S] * 4))
        fila_zoom.addWidget(self.zoom)
        soporte_zoom.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        capa.addWidget(soporte_zoom, 0, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter)
        soporte_zoom.raise_()
        keep_overlay_clear_of_scrollbars(soporte_zoom, self.visor)
        hide_overlay_when_tight(soporte_zoom)
        detalle.addWidget(panel, 1)
        contenido.addLayout(detalle, 1)
        layout.addLayout(contenido, 1)
        botones = QHBoxLayout()
        botones.setSpacing(SPACE_S)
        self.predeterminadas = QPushButton("Seleccionar primera copia para todas")
        self.predeterminadas.setToolTip(
            "Elige la primera copia de cada bitácora pendiente."
        )
        self.predeterminadas.clicked.connect(self.usar_predeterminadas)
        botones.addWidget(self.predeterminadas)
        botones.addStretch()
        self.omitir = QPushButton("Omitir bitácora")
        self.omitir.clicked.connect(self._omitir)
        self.boton_cancelar = QPushButton("Cancelar")
        self.boton_cancelar.clicked.connect(self.reject)
        self.aplicar = QPushButton("Eliminar duplicadas")
        self.aplicar.setObjectName("primaryButton")
        self.aplicar.setToolTip("Elimina los sobrantes de las bitácoras con una copia elegida.")
        self.aplicar.clicked.connect(self.accept)
        botones.addWidget(self.boton_cancelar)
        botones.addWidget(self.omitir)
        botones.addWidget(self.aplicar)
        for boton in (
            self.anterior, self.siguiente, self.atajos, self.predeterminadas,
            self.boton_cancelar, self.omitir, self.aplicar,
        ):
            boton.setAutoDefault(False)
        layout.addLayout(botones)
        self.lista.itemClicked.connect(self._elegir)
        self.lista.currentRowChanged.connect(self._mostrar_actual)
        self._configurar_atajos()
        gestor_tema().cambiado.connect(self._tema)
        self._tema()
        self._cargar(0)

    def _configurar_atajos(self):
        acciones = (
            lambda: self._mover_copia(-1),
            lambda: self._mover_copia(1),
            lambda: self._mover(-1),
            lambda: self._mover(1),
            self._elegir_y_avanzar,
        )
        self._atajos = []
        for (teclas, _rotulo, _accion), ejecutar in zip(self.ATAJOS, acciones):
            for tecla in teclas:
                atajo = QShortcut(QKeySequence(tecla), self)
                atajo.setAutoRepeat(False)
                atajo.activated.connect(ejecutar)
                self._atajos.append(atajo)

    def _mostrar_atajos(self):
        pagina = QDialog(self)
        pagina.setObjectName("paginaAtajos")
        pagina.setWindowTitle("Atajos")
        pagina.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QGridLayout(pagina)
        layout.setContentsMargins(*([self._densidad.window_margin] * 4))
        layout.setHorizontalSpacing(SPACE_M)
        layout.setVerticalSpacing(SPACE_S)
        for fila, (_teclas, rotulo, accion) in enumerate(self.ATAJOS):
            layout.addWidget(QLabel(rotulo), fila, 0)
            layout.addWidget(QLabel(accion), fila, 1)
        cerrar = QPushButton("Cerrar")
        cerrar.clicked.connect(pagina.accept)
        layout.addWidget(cerrar, len(self.ATAJOS), 0, 1, 2, Qt.AlignmentFlag.AlignRight)
        pagina.open()

    def _cargar(self, fila):
        correccion, self._vistas = self._casos[self._caso]
        self.progreso.setFormat(
            f"{correccion.log_number} ({self._caso + 1} de {len(self._casos)}) - %p%"
        )
        with QSignalBlocker(self.lista):
            self.lista.clear()
            for numero, (copia, _datos, miniatura) in enumerate(self._vistas, start=1):
                fecha = copia.cuando.strftime("%d/%m/%Y %H:%M") if copia.cuando else "Sin fecha"
                item = QListWidgetItem(QIcon(QPixmap.fromImage(miniatura)), str(numero))
                item.setToolTip(f"{copia.matricula}\n{fecha}")
                item.setData(Qt.ItemDataRole.UserRole, copia.clave)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                self.lista.addItem(item)
        self._zoom = 1.0
        self._acomodar_miniaturas()
        self.lista.setCurrentRow(fila if fila >= 0 else self.lista.count() - 1)

    def _tema(self, *_):
        colores = paleta()
        self.setStyleSheet(window_stylesheet(
            "QListWidget {"
            f"background-color: {colores.TABLE_BASE_BG}; color: {colores.TABLE_TEXT};"
            f"border: 1px solid {colores.PANE_BORDER}; border-radius: {TABLE_RADIUS}px;"
            f"selection-background-color: palette(highlight); selection-color: {on_accent_text()};"
            f"}} QListWidget::item {{ padding: {SPACE_S}px; border-radius: {TABLE_RADIUS}px; }}"
            "QListWidget::item:selected {"
            f"background-color: palette(highlight); color: {on_accent_text()};"
            "}"
            "QScrollArea#visorCopia {"
            f"border: 1px solid {colores.PANE_BORDER}; border-radius: {TABLE_RADIUS}px;"
            "}"
            + zoom_overlay_qss()
            + self._densidad.qss
        ))

    def eventFilter(self, objeto, evento):
        if evento.type() == QEvent.Type.Resize and objeto is self.visor.viewport():
            self._pintar_imagen()
        return super().eventFilter(objeto, evento)

    def resizeEvent(self, evento):
        super().resizeEvent(evento)
        self._acomodar_miniaturas()

    def _acomodar_miniaturas(self):
        ancho_lista = max(120, min(540, self.width() * 3 // 8))
        marco = 2 * self.lista.frameWidth() + self.lista.verticalScrollBar().sizeHint().width()
        disponible = ancho_lista - marco - SPACE_S
        columnas = min(max(1, disponible // 120), max(1, self.lista.count()))
        ancho = disponible // columnas
        alto = min(260, round(ancho * 1.25))
        self.lista.setFixedWidth(ancho_lista)
        self.lista.setIconSize(QSize(ancho - 2 * SPACE_M, alto))
        self.lista.setGridSize(QSize(ancho, alto + self.fontMetrics().height() + 3 * SPACE_S))

    def _mover_copia(self, paso):
        if self._pendiente:
            self.lista.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._mover(paso, cambiar_bitacora=False)

    def _mover(self, paso, *, cambiar_bitacora=True):
        if not self._pendiente:
            return
        fila = self.lista.currentRow() + paso
        if 0 <= fila < self.lista.count():
            self.lista.setCurrentRow(fila)
        elif cambiar_bitacora and 0 <= self._caso + paso < len(self._casos):
            self._caso += paso
            self._cargar_preferida(0 if paso > 0 else -1)

    def _cargar_preferida(self, fila):
        elegida = self._decisiones.get(self._caso)
        _, vistas = self._casos[self._caso]
        preferida = next((i for i, (copia, _, _) in enumerate(vistas) if copia.clave == elegida), fila)
        self._cargar(preferida)

    def _mostrar_actual(self, fila):
        if not 0 <= fila < self.lista.count():
            return
        self.imagen.imagen = QImage()
        self.imagen.clear()
        self.imagen.update()
        self._imagen_pedida = (self._caso, fila)
        if not self._cargando_imagen:
            self._cargar_imagen()
        self._actualizar()
        self.visor.verticalScrollBar().setValue(0)
        self.visor.horizontalScrollBar().setValue(0)

    def _cargar_imagen(self):
        posicion = self._imagen_pedida
        datos = self._vistas[posicion[1]][1]
        self._cargando_imagen = True
        informar = self._imagen_cargada.emit

        def decodificar():
            imagen = QImage.fromData(datos, "PNG")
            try:
                informar(posicion, imagen)
            except RuntimeError:
                # El visor puede haberse cerrado mientras se leía la imagen.
                pass

        QThreadPool.globalInstance().start(decodificar)

    def _mostrar_imagen(self, posicion, imagen):
        self._cargando_imagen = False
        if posicion != self._imagen_pedida:
            self._cargar_imagen()
            return
        self.imagen.imagen = imagen
        self._pintar_imagen()
        self._actualizar_zoom()

    def _rotular_copia_actual(self):
        fila = self.lista.currentRow()
        if fila < 0:
            self.datos_copia.clear()
            return
        correccion, _ = self._casos[self._caso]
        copia = self._vistas[fila][0]
        fecha = copia.cuando.strftime("%d/%m/%Y %H:%M") if copia.cuando else "Sin fecha"
        elegida = self._decisiones.get(self._caso)
        numero = next((i for i, (c, _, _) in enumerate(self._vistas, start=1) if c.clave == elegida), None)
        estado = f" (se conserva la copia {numero})" if numero is not None else ""
        if self._caso in self._decisiones and elegida is None:
            estado = " (omitida)"
        self.datos_copia.setText(
            f"{fila + 1} de {self.lista.count()}{estado}\n"
            f"{correccion.log_number} - {copia.matricula} - {fecha}"
        )

    def _pintar_imagen(self):
        fila = self.lista.currentRow()
        if not 0 <= fila < len(self._vistas):
            return
        imagen = self.imagen.imagen
        if imagen.isNull():
            if self._cargando_imagen:
                return
            self.imagen.setText("Imagen no disponible")
            self.imagen.adjustSize()
            return
        hueco = self.visor.maximumViewportSize() - QSize(2 * SPACE_S, 2 * SPACE_S)
        if not hueco.isValid():
            return
        tamano = imagen.size().scaled(hueco, Qt.AspectRatioMode.KeepAspectRatio) * self._zoom
        self.imagen.resize(tamano.expandedTo(QSize(1, 1)))
        self.imagen.update()

    def _ampliar(self, factor):
        self._zoom = max(0.5, min(4.0, self._zoom * factor))
        self._pintar_imagen()
        self._actualizar_zoom()

    def _ajustar_zoom(self):
        self._zoom = 1.0
        self._ampliar(1.0)

    def _actualizar_zoom(self):
        hay_imagen = not self.imagen.imagen.isNull()
        self.zoom.btn_in.setEnabled(hay_imagen and self._zoom < 4)
        self.zoom.btn_out.setEnabled(hay_imagen and self._zoom > 0.5)
        self.zoom.btn_fit.setEnabled(hay_imagen)
        self.zoom.value_label.setText(f"{round(self._zoom * 100)}%")

    def _elegir(self, item):
        if not self._pendiente or not self._validas[self._caso]:
            return False
        self._decisiones[self._caso] = item.data(Qt.ItemDataRole.UserRole)
        self._actualizar()
        return True

    def _elegir_y_avanzar(self):
        item = self.lista.currentItem()
        if item is not None and self._elegir(item) and self._caso + 1 < len(self._casos):
            self._caso += 1
            self._cargar_preferida(0)

    def _omitir(self):
        self._decisiones[self._caso] = None
        if self._caso + 1 < len(self._casos):
            self._caso += 1
            self._cargar_preferida(0)
        else:
            self._actualizar()

    def usar_predeterminadas(self):
        if not self.predeterminadas.isEnabled():
            return
        for indice, (_, vistas) in enumerate(self._casos):
            self._decisiones.setdefault(indice, vistas[0][0].clave if self._validas[indice] else None)
        self._actualizar()

    def accept(self):
        if not self.aplicar.isEnabled():
            return
        selecciones = {}
        for indice, conservar in self._decisiones.items():
            correccion, vistas = self._casos[indice]
            selecciones[id(correccion)] = SeleccionCopias(
                conservar, frozenset(copia.clave for copia, _, _ in vistas if copia.clave != conservar)
            ) if conservar is not None else None
        self._pendiente = False
        self.setWindowTitle("Aplicando correcciones…")
        self._actualizar()
        self.mostrar_avance(0, sum(seleccion is not None for seleccion in selecciones.values()))
        self.respuesta.emit(selecciones)

    def mostrar_avance(self, hechas, total):
        if not self._pendiente:
            self.progreso.resetFormat()
            self.progreso.setAccessibleName("Progreso de la corrección")
            self.progreso.setToolTip(f"{hechas} de {total} bitácoras procesadas")
            self.progreso.setRange(0, max(1, total))
            self.progreso.setValue(hechas)

    def reject(self):
        self._pendiente = False
        self.cancelar.emit()
        super().reject()

    def finalizar(self):
        """Cierra al terminar el trabajo sin solicitar una cancelación."""
        self._pendiente = False
        self.done(QDialog.DialogCode.Accepted)

    def _actualizar(self):
        elegida = self._decisiones.get(self._caso)
        for fila in range(self.lista.count()):
            item = self.lista.item(fila)
            item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) == elegida
                               else Qt.CheckState.Unchecked)
        fila = self.lista.currentRow()
        revisadas = len(self._decisiones)
        completa = revisadas == len(self._casos)
        hay_seleccion = any(self._decisiones.values())
        if self._pendiente:
            self.progreso.setValue(revisadas)
            self.progreso.setToolTip(f"{revisadas} de {len(self._casos)} bitácoras revisadas")
        self.anterior.setEnabled(self._pendiente and (fila > 0 or self._caso > 0))
        self.siguiente.setEnabled(
            self._pendiente and (fila + 1 < self.lista.count() or self._caso + 1 < len(self._casos))
        )
        self.aplicar.setEnabled(self._pendiente and (hay_seleccion or completa))
        self.aplicar.setText("Terminar revisión" if completa and not hay_seleccion
                             else "Eliminar duplicadas")
        self.predeterminadas.setEnabled(self._pendiente and not completa)
        self.omitir.setEnabled(self._pendiente)
        self._rotular_copia_actual()
        self._actualizar_zoom()
