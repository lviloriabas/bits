# BITS - Clasificación de bitácoras

BITS lee y valida bitácoras escaneadas en Windows. El reconocimiento funciona sin conexión y genera archivos PDF, CSV y JSON.

## Preparación

Si recibió la carpeta completa, abra `BITS.exe`. Si clonó el repositorio, ejecute `setup.cmd` y elija una opción.

- **Python portable** guarda Python, las dependencias y los modelos en `portable/`. Permite copiar la carpeta completa a otra PC.
- **Python de la PC** crea un entorno virtual con Python 3.12 de 64 bits (3.12.10 o posterior de esa serie).

Para cambiar de opción, vuelva a ejecutar `setup.cmd`. Para comprobar la configuración, use `setup.cmd -Check`.

## Uso

1. Abra `BITS.exe` y seleccione los PDF.
2. Elija la plantilla. Para el formulario habitual, use `aircraft_log`.
3. En **Salida**, elija el formato, las secciones y la fecha de bitácora. Para AirVault, seleccione **Un solo PDF**.
4. Pulse **Procesar** y compruebe las páginas marcadas como **REVISAR**.
5. Consulte los resultados en `output/`. Para subir la entrega, pulse **Indexar en AirVault**.

AirVault requiere conexión a internet, Microsoft Edge y una cuenta autorizada.

## Uso por consola

Ejecute los comandos desde la carpeta de BITS. En modo portable, sustituya `python` por `.\portable\python312\tools\python.exe`.

| Comando | Función |
| --- | --- |
| `python run_gui.py` | Abrir la ventana principal. |
| `python run_cli.py --help` | Consultar las opciones de procesamiento y los rangos de páginas. |
| `python run_airvault.py --help` | Consultar las opciones de carga e indexado. |
| `python run_editor.py` | Editar plantillas. |
| `python -m pytest` | Ejecutar las pruebas. |

## Guías

- [Manual de uso](docs/MANUAL.md) para procesar, revisar y publicar bitácoras.
- [Guía técnica](docs/TECNICO.md) para consultar las reglas de validación y mantener BITS.
- [Guía visual en PDF](docs/Guia_BITS.pdf) y [presentación en PowerPoint](docs/Guia_BITS.pptx).
