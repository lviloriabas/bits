"""Comparación de imágenes antes de eliminar copias de Web Reports."""

from PySide6.QtCore import QEvent, QRect, QSize, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPainter, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QVBoxLayout, QWidget,
)

from app.airvault.correcciones import SeleccionCopias, por_antiguedad
from app.gui.responsive import fit_to_screen
from app.gui.theme import gestor_tema
from app.gui.tokens import SPACE_M, SPACE_S, on_accent_text, paleta
from app.gui.widgets import (
    TABLE_RADIUS, ZoomableScrollArea, ZoomOverlay, hide_overlay_when_tight,
    keep_overlay_clear_of_scrollbars, style_pdf_surface, window_stylesheet,
    zoom_overlay_qss,
)


def preparar_vistas(vistas):
    """Decodifica las páginas y prepara miniaturas en el hilo de corrección."""
    preparadas = []
    for copia, datos in vistas:
        imagen = QImage.fromData(datos, "PNG")
        miniatura = imagen.scaled(
            QSize(360, 440), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ) if not imagen.isNull() else QImage()
        preparadas.append((copia, imagen, miniatura))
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
        if not index.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            marca.state &= ~QStyle.StateFlag.State_Enabled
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

    def editorEvent(self, event, model, option, index):
        if not (index.flags() & Qt.ItemFlag.ItemIsUserCheckable
                and index.flags() & Qt.ItemFlag.ItemIsEnabled):
            return False
        if event.type() == QEvent.Type.KeyPress:
            return super().editorEvent(event, model, option, index)
        if event.type() not in (QEvent.Type.MouseButtonPress,
                               QEvent.Type.MouseButtonRelease,
                               QEvent.Type.MouseButtonDblClick):
            return False
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        if event.button() != Qt.MouseButton.LeftButton or not self._rectangulos(opt)[1].contains(event.position().toPoint()):
            return False
        if event.type() == QEvent.Type.MouseButtonRelease:
            estado = (Qt.CheckState.Unchecked if opt.checkState == Qt.CheckState.Checked
                      else Qt.CheckState.Checked)
            return model.setData(index, estado, Qt.ItemDataRole.CheckStateRole)
        return True


class RevisionCopiasDialog(QDialog):
    respuesta = Signal(object)
    cancelar = Signal()

    def __init__(self, correccion, vistas, elegidas):
        # Una ventana independiente se minimiza a la barra de tareas de Windows.
        super().__init__(None, Qt.WindowType.Window)
        self._densidad = fit_to_screen(self, 1100, 850)
        self._predeterminadas = set()
        self._pendiente = False
        self.continuar_con_predeterminadas = False
        self._imagenes = []
        self._copias = []
        self._zoom = 1.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*([self._densidad.window_margin] * 4))
        layout.setSpacing(SPACE_S)
        self.ayuda = QLabel()
        self.ayuda.setWordWrap(True)
        layout.addWidget(self.ayuda)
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
        navegacion = QHBoxLayout()
        navegacion.setSpacing(SPACE_S)
        self.anterior = QPushButton("Anterior")
        self.anterior.clicked.connect(lambda: self._mover(-1))
        self.siguiente = QPushButton("Siguiente")
        self.siguiente.clicked.connect(lambda: self._mover(1))
        self.datos_copia = QLabel()
        self.datos_copia.setWordWrap(True)
        self.conservar_copia = QPushButton("Conservar esta copia")
        self.conservar_copia.setToolTip("Marca las demás copias para eliminar y conserva esta.")
        self.conservar_copia.clicked.connect(self._conservar_actual)
        navegacion.addWidget(self.anterior)
        navegacion.addWidget(self.datos_copia, 1)
        navegacion.addWidget(self.conservar_copia)
        navegacion.addWidget(self.siguiente)
        detalle.addLayout(navegacion)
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
        self.predeterminadas = QPushButton("Predeterminada para todas")
        self.predeterminadas.setToolTip(
            "Continúa esta bitácora y las restantes sin pedir más revisiones. "
            "Conserva la copia más antigua y elimina las posteriores."
        )
        self.predeterminadas.clicked.connect(self.usar_predeterminadas)
        botones.addWidget(self.predeterminadas)
        botones.addStretch()
        self.omitir = QPushButton("Omitir bitácora")
        self.omitir.clicked.connect(lambda: self._responder(None))
        self.boton_cancelar = QPushButton("Cancelar")
        self.boton_cancelar.clicked.connect(self.reject)
        self.aplicar = QPushButton("Eliminar seleccionadas")
        self.aplicar.setObjectName("primaryButton")
        self.aplicar.clicked.connect(self.accept)
        botones.addWidget(self.boton_cancelar)
        botones.addWidget(self.omitir)
        botones.addWidget(self.aplicar)
        for boton in (
            self.anterior, self.siguiente, self.conservar_copia, self.predeterminadas,
            self.boton_cancelar, self.omitir, self.aplicar,
        ):
            boton.setAutoDefault(False)
        layout.addLayout(botones)
        self.lista.itemChanged.connect(self._actualizar)
        self.lista.currentRowChanged.connect(self._mostrar_actual)
        self._atajos = []
        for tecla in ("Return", "Enter"):
            atajo = QShortcut(QKeySequence(tecla), self.lista)
            atajo.setContext(Qt.ShortcutContext.WidgetShortcut)
            atajo.activated.connect(self._alternar)
            self._atajos.append(atajo)
        gestor_tema().cambiado.connect(self._tema)
        self._tema()
        self.cargar(correccion, vistas, elegidas)

    def cargar(self, correccion, vistas, elegidas):
        """Cambia de bitácora sin cerrar ni recrear el visor."""
        self.setWindowTitle(f"Revisar copias de la bitácora {correccion.log_number}")
        self._pendiente = True
        self.continuar_con_predeterminadas = False
        original, otras = por_antiguedad([copia for copia, _imagen, _miniatura in vistas])
        if original is None and len(vistas) == 1:
            original = vistas[0][0]
        self._original = original.clave if original is not None else None
        self._conservada = self._original
        if otras:
            imagenes = {copia.clave: (imagen, miniatura) for copia, imagen, miniatura in vistas}
            vistas = [(copia, *imagenes[copia.clave]) for copia in (original, *otras)]
        extras = {copia.clave for copia, _imagen, _miniatura in vistas if copia.clave != self._original}
        self._predeterminadas = set(elegidas) & extras
        self._imagenes = []
        self._copias = []
        self._validas = original is not None
        self.ayuda.setText(
            "Seleccione una miniatura para verla en grande. Elija la copia que desea conservar "
            "y revise las casillas de las que se eliminarán."
        )
        with QSignalBlocker(self.lista):
            self.lista.clear()
            for copia, imagen, miniatura in vistas:
                valida = not imagen.isNull()
                self._imagenes.append(imagen)
                self._copias.append(copia)
                self._validas = self._validas and valida
                fecha = copia.cuando.strftime("%d/%m/%Y %H:%M") if copia.cuando else "Sin fecha"
                es_original = copia.clave == self._original
                nombre = "Original" if es_original else f"Copia {len(self._copias)}"
                item = QListWidgetItem(QIcon(QPixmap.fromImage(miniatura)), nombre if valida else f"{nombre}: sin imagen")
                item.setToolTip(f"{copia.matricula}\n{fecha}")
                item.setData(Qt.ItemDataRole.UserRole, copia.clave)
                if es_original:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if copia.clave in self._predeterminadas else Qt.CheckState.Unchecked)
                self.lista.addItem(item)
        self._zoom = 1.0
        self._acomodar_miniaturas()
        self.lista.setCurrentRow(0)
        self._actualizar()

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

    def _mover(self, paso):
        fila = self.lista.currentRow() + paso
        if 0 <= fila < self.lista.count():
            self.lista.setCurrentRow(fila)

    def _mostrar_actual(self, fila):
        if not 0 <= fila < self.lista.count():
            return
        self._rotular_copia_actual()
        self.anterior.setEnabled(fila > 0)
        self.siguiente.setEnabled(fila + 1 < self.lista.count())
        self.imagen.imagen = self._imagenes[fila]
        self._actualizar()
        self._pintar_imagen()
        self.visor.verticalScrollBar().setValue(0)
        self.visor.horizontalScrollBar().setValue(0)

    def _rotular_copia_actual(self):
        fila = self.lista.currentRow()
        if fila < 0:
            self.datos_copia.clear()
            return
        copia = self._copias[fila]
        fecha = copia.cuando.strftime("%d/%m/%Y %H:%M") if copia.cuando else "Sin fecha"
        estado = " (se conserva)" if copia.clave == self._conservada else ""
        self.datos_copia.setText(
            f"Copia {fila + 1} de {self.lista.count()}{estado}\n{copia.matricula} - {fecha}"
        )

    def _pintar_imagen(self):
        fila = self.lista.currentRow()
        if not 0 <= fila < len(self._imagenes):
            return
        imagen = self.imagen.imagen
        if imagen.isNull():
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

    def _conservar_actual(self):
        item = self.lista.currentItem()
        if not self.conservar_copia.isEnabled() or item is None:
            return
        self._conservada = item.data(Qt.ItemDataRole.UserRole)
        with QSignalBlocker(self.lista):
            for fila in range(self.lista.count()):
                copia = self.lista.item(fila)
                if copia is item:
                    copia.setCheckState(Qt.CheckState.Unchecked)
                    copia.setFlags(copia.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                else:
                    copia.setCheckState(Qt.CheckState.Checked)
                    copia.setFlags(copia.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        self._rotular_copia_actual()
        self._actualizar()

    def usar_predeterminadas(self):
        if not self.predeterminadas.isEnabled():
            return
        self.continuar_con_predeterminadas = True
        self._responder(set(self._predeterminadas))

    def accept(self):
        if self.aplicar.isEnabled():
            eliminadas = self.seleccionadas()
            if self._conservada != self._original:
                self._responder(SeleccionCopias(self._conservada, frozenset(eliminadas)))
            else:
                self._responder(eliminadas)

    def _responder(self, seleccion):
        if not self._pendiente:
            return
        self._pendiente = False
        self.ayuda.setText("Procesando la corrección. Puede cancelar o cerrar el visor para detenerla.")
        with QSignalBlocker(self.lista):
            for i in range(self.lista.count()):
                item = self.lista.item(i)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
        self._actualizar()
        self.respuesta.emit(seleccion)

    def reject(self):
        self._pendiente = False
        self.cancelar.emit()
        super().reject()

    def finalizar(self):
        """Cierra al terminar el trabajo sin solicitar una cancelación."""
        self._pendiente = False
        self.done(QDialog.DialogCode.Accepted)

    def _alternar(self):
        if not self._pendiente:
            return
        item = self.lista.currentItem()
        if item and item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            item.setCheckState(Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked)

    def seleccionadas(self):
        if self.continuar_con_predeterminadas:
            return set(self._predeterminadas)
        return {self.lista.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lista.count())
                if self.lista.item(i).checkState() == Qt.CheckState.Checked
                and self.lista.item(i).data(Qt.ItemDataRole.UserRole) != self._conservada}

    def _actualizar(self, copia=None):
        if (
            copia is not None
            and copia.data(Qt.ItemDataRole.UserRole) == self._conservada
            and copia.checkState() != Qt.CheckState.Unchecked
        ):
            with QSignalBlocker(self.lista):
                copia.setCheckState(Qt.CheckState.Unchecked)
        self.aplicar.setEnabled(self._pendiente and self._validas and 0 < len(self.seleccionadas()) < self.lista.count())
        self.predeterminadas.setEnabled(self._pendiente and self._original is not None
                                       and 0 < len(self._predeterminadas) < self.lista.count())
        self.omitir.setEnabled(self._pendiente)
        item = self.lista.currentItem()
        self.conservar_copia.setEnabled(
            self._pendiente and self._validas and item is not None
            and item.data(Qt.ItemDataRole.UserRole) != self._conservada
        )
        self._actualizar_zoom()
