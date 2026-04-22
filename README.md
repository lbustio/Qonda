# Qonda!
Interfaz web para la gestión de entornos Conda.

## Funcionalidades
- **Visualización de Entornos:** Listado de entornos Conda detectados en el sistema.
- **Terminal de Eventos:** Streaming de salida de comandos Conda en tiempo real (SSE).
- **Detalles Técnicos:** 
  - Cálculo de tamaño en disco (excluyendo hardlinks de la caché global).
  - Listado de paquetes instalados y versiones.
  - Gestión de descripciones personalizadas por entorno.
- **Importación/Exportación:**
  - Soporte para archivos `.xenv` (empaquetado de entorno).
  - Importación desde archivos `environment.yml`.

## Requisitos
- Conda (Miniconda/Anaconda)
- Python 3.11+

## Instalación y Uso

1. **Instalar dependencias:**
   ```bash
   conda env create -f environment.yml
   conda activate qonda
   ```

2. **Ejecutar servidor:**
   ```bash
   python main.py
   ```
   El sistema inicia un servidor FastAPI en `http://localhost:8000`.

## Stack Tecnológico
- **Backend:** FastAPI, Uvicorn.
- **Frontend:** JavaScript vanilla, Vite, CSS.
- **Gestión:** Conda CLI.

## Estructura del Proyecto
- `/backend`: Lógica de integración con Conda y validación de YAML.
- `/frontend`: Código fuente de la interfaz web.
- `main.py`: Punto de entrada de la aplicación.
- `environment.yml`: Definición de dependencias del proyecto.
