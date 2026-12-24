"""Opciones compactas de salida compartidas por las ventanas."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QGridLayout,
    QLabel,
    QSpinBox,
    QToolButton,
    QSizePolicy,
    QWidget,
)

from app.airvault.config import (
    AIRVAULT_FILENAME,
    AirVaultConfig,
    guardar_csv_date_mode,
    guardar_paginas_por_batch,
)
from app.gui.memoria import SALIDA, recordar
from app.gui.tokens import CONTROL_PAD_H, SPACE_S, SPACE_XS
from app.gui.widgets import (
    MultiSelectMenu,
    SpinBoxWithButtons,
    configure_combo_box,
    configure_menu_button,
)
from app.reports.csv_reporter import CSV_DATE_MONTH_END, CSV_DATE_SPECIFIC


class ExportOptionsGroup(QGroupBox):
    """Opciones de formato, fecha, separación y división de la entrega."""

    def __init__(
        self,
        parent: QWidget | None = None,
        raiz: Path | str | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__("Salida", parent)
        self._ruta_preferencias = (
            Path(raiz) if raiz is not None else Path.cwd()
        ) / AIRVAULT_FILENAME
        # Una sola lectura del archivo portable para todas las
        # preferencias del cuadro: se abre una vez al construirlo.
        self._preferencias = AirVaultConfig.load(self._ruta_preferencias)
        grid = QGridLayout(self)
        grid.setContentsMargins(SPACE_S, 5, SPACE_S, 5)
        grid.setHorizontalSpacing(SPACE_S)
        grid.setVerticalSpacing(SPACE_XS)
        formato = QLabel("Formato:")
        grid.addWidget(formato, 0, 0)
        self.output_mode_combo = QComboBox()
        self.output_mode_combo.addItem("Un solo PDF", True)
        self.output_mode_combo.addItem("Varios PDF", False)
        self.output_mode_combo.setToolTip(
            "El PDF único conserva todas las secciones; varios PDF crea un "
            "archivo por cada separación marcada."
        )
        configure_combo_box(self.output_mode_combo, 12)
        # Con qué formato se entrega es una decisión de quien entrega y no
        # del programa, igual que la política de fecha de al lado: se abre
        # en el último elegido. Se repone antes de conectar «_sync_parts»
        # porque reponer no es elegir y no tiene que mover la fila de abajo
        # dos veces; al final del constructor se ajusta una sola vez.
        recordar(SALIDA, "formato", self.output_mode_combo)
        grid.addWidget(self.output_mode_combo, 0, 1)
        formato.setBuddy(self.output_mode_combo)
        fecha = QLabel("Fecha:" if compact else "Fecha de bitácora:")
        self.csv_date_mode_combo = QComboBox()
        # «Fin de mes» va primero porque es lo que se elige casi siempre: es
        # la fecha con la que se indexa, y el día exacto solo hace falta
        # cuando alguien quiere ver lo que leyó el OCR. Con qué opción abre
        # el desplegable no lo decide este orden, sino la última elegida.
        self.csv_date_mode_combo.addItem("Fin de mes", CSV_DATE_MONTH_END)
        self.csv_date_mode_combo.addItem("Día exacto", CSV_DATE_SPECIFIC)
        self.csv_date_mode_combo.setItemData(
            0,
            "Usa siempre el último día del mes reconocido.",
            Qt.ItemDataRole.ToolTipRole,
        )
        self.csv_date_mode_combo.setItemData(
            1,
            "Usa el día reconocido; si falta, usa el último día del mes.",
            Qt.ItemDataRole.ToolTipRole,
        )
        self.csv_date_mode_combo.setToolTip(
            "Cambia la fecha representada en el CSV sin volver a ejecutar OCR. "
            "El resultado OCR original se conserva."
        )
        configure_combo_box(self.csv_date_mode_combo, 14)
        # Cambiar de política es una decisión de quien entrega y vale para
        # todo lo que venga después, así que el programa abre en la última
        # elegida en vez de imponer una. Se restaura antes de conectar el
        # guardado para no reescribir el archivo al abrir la ventana, y
        # antes de que las ventanas conecten sus propias reacciones al
        # cambio: restaurar no es elegir, y no debe reescribir ningún CSV.
        guardada = self.csv_date_mode_combo.findData(
            self._preferencias.csv_date_mode or ""
        )
        if guardada >= 0:
            self.csv_date_mode_combo.setCurrentIndex(guardada)
        self.csv_date_mode_combo.currentIndexChanged.connect(
            self._guardar_csv_date_mode
        )

        fecha.setBuddy(self.csv_date_mode_combo)
        self.separation_menu = MultiSelectMenu(self)
        self.matricula_check = self._checkable_action(
            "separar_matricula",
            "Matrícula",
            "Separa la entrega por matrícula.",
            checked=True,
        )
        self.mes_check = self._checkable_action(
            "separar_mes", "Mes", "Separa la entrega por mes."
        )
        self.discrepancias_check = self._checkable_action(
            "discrepancias",
            "Posibles discrepancias",
            "Agrega una sección con posibles discrepancias de firma.",
            checked=True,
        )
        self.errores_check = self._checkable_action(
            "errores",
            "Errores",
            "Genera errores.pdf con las páginas que requieren revisión manual.",
        )
        self.separation_button = QToolButton()
        self.separation_button.setText("Separación" if compact else "Secciones PDF")
        self.separation_button.setToolTip(
            "Elegir cómo se separan los PDF y qué apartados adicionales salen."
        )
        configure_menu_button(self.separation_button, self.separation_menu)
        self.partes_check = QCheckBox("Dividir cada")
        self.partes_check.setToolTip(
            "Reparte el PDF único en varias partes sin cortar secciones."
        )
        # La cantidad de páginas ya se conservaba y la casilla que la
        # enciende no, así que una entrega repartida volvía entera en el
        # siguiente arranque con el número de partes todavía escrito.
        recordar(SALIDA, "dividir", self.partes_check)
        self.partes_spin = QSpinBox()
        self.partes_spin.setRange(10, 5000)
        self.partes_spin.setSingleStep(50)
        guardadas = self._preferencias.paginas_por_batch
        if guardadas is not None:
            self.partes_spin.setValue(guardadas)
        self.partes_spin.setSuffix(" pág.")
        self.partes_spin.setToolTip(
            "Páginas como máximo en cada parte, contando las separadoras"
        )
        self.partes_spin.valueChanged.connect(
            lambda cantidad: guardar_paginas_por_batch(
                self._ruta_preferencias, cantidad
            )
        )
        self.partes_control = SpinBoxWithButtons(self.partes_spin)
        if compact:
            # En el visor CSV la tabla necesita el alto de las otras filas.
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(3, 1)
            grid.addWidget(fecha, 0, 2)
            grid.addWidget(self.csv_date_mode_combo, 0, 3)
            grid.addWidget(self.separation_button, 0, 4)
            grid.addWidget(self.partes_check, 0, 5)
            grid.addWidget(self.partes_control, 0, 6)
        else:
            # Qt reserva sitio para un icono y hasta catorce caracteres
            # anchos aunque las opciones sean cortas y solo lleven texto.
            for combo in (self.output_mode_combo, self.csv_date_mode_combo):
                # El subcontrol de la flecha ya reserva su propio ancho.
                combo.setStyleSheet(f"QComboBox {{ padding-right: {SPACE_XS}px; }}")
                combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                ancho = max(combo.fontMetrics().horizontalAdvance(combo.itemText(i))
                            for i in range(combo.count()))
                combo.setMinimumWidth(ancho + 44)
            # Las flechas son externas. Qt reserva además el ancho de las
            # internas y ensancha toda la columna de formato en pantallas pequeñas.
            spin = self.partes_spin
            spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            maximo = spin.textFromValue(spin.maximum()) + spin.suffix()
            spin.setMinimumWidth(
                spin.fontMetrics().horizontalAdvance(maximo) + 2 * CONTROL_PAD_H + SPACE_S
            )
            for columna in range(1, 4):
                grid.setColumnStretch(columna, 1)
            self.separation_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            grid.addWidget(self.separation_button, 0, 2)
            grid.addWidget(self.partes_check, 1, 0)
            grid.addWidget(self.partes_control, 1, 1)
            grid.addWidget(fecha, 1, 2, Qt.AlignmentFlag.AlignRight)
            grid.addWidget(self.csv_date_mode_combo, 1, 3)

        self.output_mode_combo.currentIndexChanged.connect(self._sync_parts)
        self.partes_check.toggled.connect(self._sync_parts)
        self._sync_parts()

    def _checkable_action(
        self, opcion: str, text: str, tooltip: str, checked: bool = False
    ):
        action = self.separation_menu.addAction(text)
        action.setCheckable(True)
        action.setChecked(checked)
        action.setToolTip(tooltip)
        # El valor de arriba es con el que nace la instalación; a partir de
        # la primera vez que alguien lo mueve manda lo que eligió.
        recordar(SALIDA, opcion, action)
        return action

    def _guardar_csv_date_mode(self, _index: int) -> None:
        """Conserva la política de fecha recién elegida."""
        guardar_csv_date_mode(
            self._ruta_preferencias, self.csv_date_mode()
        )

    def _sync_parts(self, *_args) -> None:
        single = self.un_solo_pdf()
        self.partes_check.setEnabled(single)
        self.partes_spin.setEnabled(single and self.partes_check.isChecked())

    def un_solo_pdf(self) -> bool:
        return bool(self.output_mode_combo.currentData())

    def set_un_solo_pdf(self, single: bool) -> None:
        index = self.output_mode_combo.findData(bool(single))
        if index >= 0:
            self.output_mode_combo.setCurrentIndex(index)

    def separar_por(self) -> list[str] | None:
        separator = []
        if self.matricula_check.isChecked():
            separator.append("avion")
        if self.mes_check.isChecked():
            separator.append("mes")
        return separator or None

    def csv_date_mode(self) -> str:
        return self.csv_date_mode_combo.currentData() or CSV_DATE_MONTH_END
