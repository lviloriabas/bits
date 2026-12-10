"""El arranque real con pythonw conserva el registro y puede cerrar con Qt."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("sin_consola", [False, True])
@pytest.mark.parametrize("con_edge", [False, True])
def test_arranque_y_cierre_con_interprete_portable(tmp_path, sin_consola, con_edge):
    interprete = Path(sys.executable)
    if sin_consola:
        if os.name != "nt":
            pytest.skip("pythonw solo existe en Windows")
        interprete = interprete.with_name("pythonw.exe")
    raiz = Path(__file__).resolve().parents[1]
    guion = tmp_path / "arranque.py"
    resultado = tmp_path / "resultado.json"
    guion.write_text(
        f"""
import json, sys
from pathlib import Path
from threading import Event
sys.path.insert(0, {str(raiz)!r})
import run_gui
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from app.airvault import navegador
from app.gui.main_window import MainWindow
from app.utils import preferencias_ui
from app.utils.logging import setup_logging
from loguru import logger
carpeta = Path({str(tmp_path)!r})
preferencias_ui.ruta_preferencias = lambda raiz=None: carpeta / 'interfaz.json'
run_gui.setup_logging = lambda _ruta: setup_logging(carpeta / 'logs')
MainWindow.load_initial_data = lambda self: None
MainWindow.mostrar_novedades_instaladas = lambda self: None
MainWindow.vigilar_actualizaciones = lambda self: None
liberar = Event()
limpieza = Event()
ventana_cerrada = False
def cerrar_edge():
    if liberar.wait(5):
        limpieza.set()
if {con_edge!r}:
    navegador.hay_navegadores_abiertos = lambda: True
    navegador.cerrar_navegadores_al_salir = cerrar_edge

ejecutar = QApplication.exec
def ejecutar_y_cerrar(self):
    def solicitar_cierre():
        global ventana_cerrada
        ventana = next(w for w in self.topLevelWidgets() if isinstance(w, MainWindow))
        self.closeAllWindows()
        ventana_cerrada = not ventana.isVisible() and not limpieza.is_set()
        liberar.set()
    QTimer.singleShot(100, solicitar_cierre)
    return ejecutar()
QApplication.exec = ejecutar_y_cerrar
codigo = run_gui.main()
logger.complete()
(carpeta / 'resultado.json').write_text(json.dumps({{
    'codigo': codigo, 'sin_consola': sys.stderr is None,
    'ventana_cerrada': ventana_cerrada, 'edge_cerrado': limpieza.is_set(),
}}))
""",
        encoding="utf-8",
    )
    inicio = None
    if sin_consola:
        inicio = subprocess.STARTUPINFO()
        inicio.dwFlags |= subprocess.STARTF_USESTDHANDLES
        inicio.hStdInput = inicio.hStdOutput = inicio.hStdError = 0
    proceso = subprocess.run(
        [str(interprete), "-B", str(guion)], cwd=raiz,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        capture_output=not sin_consola, timeout=20, startupinfo=inicio,
    )
    assert proceso.returncode == 0, (proceso.stderr or b"").decode(errors="replace")
    assert json.loads(resultado.read_text()) == {
        "codigo": 0, "sin_consola": sin_consola,
        "ventana_cerrada": True, "edge_cerrado": con_edge,
    }
    assert any("GUI iniciada" in ruta.read_text(encoding="utf-8")
               for ruta in (tmp_path / "logs").glob("*.log"))
