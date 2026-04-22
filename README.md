# Qonda!

Qonda! es una interfaz local para gestionar entornos Conda con una experiencia visual más clara, segura y consistente. La aplicación combina un backend FastAPI con una interfaz web sobria para administrar entornos, paquetes, búsquedas online, metadatos y operaciones frecuentes sin depender de la consola.

## Características

- Acceso seguro con usuario y contraseña administrados desde la propia aplicación.
- Sesiones JWT invalidadas automáticamente al reiniciar el servidor.
- Secretos configurables por archivo `.env`, sin valores sensibles hardcodeados en el código.
- Base de datos SQLite de autenticación en una carpeta propia: `data/qonda_auth.db`.
- Migración automática desde la antigua base `qonda_auth.db` si todavía existe y la nueva no fue creada.
- Inventario de entornos Conda con creación, clonación, renombrado, eliminación, importación y exportación.
- Instalación, actualización y desinstalación de paquetes desde la interfaz.
- Búsqueda online de paquetes con retroalimentación visual mientras se consulta.
- Resultados de búsqueda deduplicados para mostrar una versión relevante por paquete.
- Panel de detalles del entorno seleccionado con descripción editable.
- Consola de eventos en vivo para seguir operaciones largas.
- Interfaz rediseñada con un lenguaje visual más profesional y homogéneo entre login, modales, paneles y tablas.

## Requisitos

- Conda o Miniconda instalado y disponible en el sistema.
- Python compatible con el entorno definido en `environment.yml`.
- Windows, Linux o macOS con acceso local al proyecto.

## Instalación

```powershell
conda env create -f environment.yml
conda activate qonda
```

Crea tu archivo local de configuración a partir del ejemplo:

```powershell
Copy-Item .env.example .env
```

Edita `.env` y configura secretos propios antes de crear o usar la base de datos de autenticación.

## Configuración

Qonda! lee la configuración desde variables de entorno y, si existe, desde el archivo `.env` ubicado en la raíz del proyecto.

Variables principales:

```env
QONDA_JWT_SECRET=change-this-to-a-long-random-secret
QONDA_PASSWORD_PEPPER=change-this-before-creating-the-auth-database
QONDA_INITIAL_ADMIN_USERNAME=admin
QONDA_INITIAL_ADMIN_PASSWORD=change-this-in-your-local-env
QONDA_ACCESS_TOKEN_EXPIRE_MINUTES=1440
```

Variables opcionales de almacenamiento:

```env
QONDA_DATA_DIR=data
QONDA_AUTH_DB_PATH=data/qonda_auth.db
```

Notas importantes:

- No subas `.env` al repositorio.
- Cambia `QONDA_JWT_SECRET` y `QONDA_PASSWORD_PEPPER` por valores largos y únicos.
- La contraseña inicial solo se usa cuando no existe todavía ningún usuario en la base de datos.
- Si cambias `QONDA_PASSWORD_PEPPER` después de crear usuarios, las contraseñas existentes dejarán de validar correctamente.

## Ejecución

```powershell
python main.py
```

Después abre la URL local que muestre FastAPI/Uvicorn en la consola.

Si el navegador muestra una versión anterior de la interfaz, fuerza la recarga con `Ctrl+F5`. Qonda! incluye cache busters en los assets principales, pero una pestaña antigua del navegador puede conservar HTML previo durante el desarrollo.

## Seguridad

La autenticación usa una base SQLite local y tokens JWT.

Cada vez que el servidor arranca se genera un identificador interno de sesión. Los tokens emitidos antes de ese arranque quedan invalidados, así que reiniciar el servidor fuerza un nuevo login.

La gestión de contraseña solicita primero la contraseña actual y después la nueva contraseña con su confirmación. Esto evita cambios accidentales y mantiene el flujo más claro para el usuario.

## Base De Datos

La base de autenticación vive por defecto en:

```text
data/qonda_auth.db
```

La carpeta `data/` se mantiene en el repositorio con `.gitkeep`, pero su contenido real queda ignorado por Git para evitar publicar datos locales.

Si existe una base antigua en:

```text
qonda_auth.db
```

y todavía no existe la nueva base en `data/qonda_auth.db`, Qonda! intentará migrarla automáticamente al arrancar.

## Estructura Del Proyecto

```text
backend/
  auth_manager.py     Gestión de usuarios, contraseñas y base SQLite
  config.py           Carga de .env y variables de configuración
  conda_manager.py    Operaciones sobre Conda y paquetes

data/
  .gitkeep            Mantiene la carpeta versionada sin publicar la DB local

frontend/
  index.html          Interfaz principal
  src/
    main.js           Lógica de UI y llamadas al backend
    style.css         Sistema visual de Qonda!

main.py               API FastAPI, autenticación y rutas principales
environment.yml       Entorno Conda del proyecto
.env.example          Plantilla de configuración local
```

## Flujo De Uso

1. Inicia el servidor con `python main.py`.
2. Accede a la interfaz web local.
3. Inicia sesión con las credenciales configuradas.
4. Selecciona un entorno Conda desde el inventario.
5. Gestiona paquetes, busca online, importa/exporta entornos o edita metadatos.
6. Usa la consola de eventos para seguir operaciones largas.

## Solución De Problemas

Si el login parece no responder, revisa que el navegador no esté usando una versión cacheada del frontend y fuerza `Ctrl+F5`.

Si no puedes iniciar sesión después de cambiar secretos, confirma que `QONDA_PASSWORD_PEPPER` coincide con el valor usado al crear la base de autenticación.

Si la búsqueda de paquetes tarda, la interfaz debe mostrar un estado de carga mientras Conda responde. El tiempo real depende de la red, canales configurados y estado del índice local de Conda.

Si la base de datos no aparece en `data/`, comprueba permisos de escritura en la carpeta del proyecto y que `QONDA_AUTH_DB_PATH` no apunte a otra ubicación.

## Publicación

Antes de publicar cambios:

```powershell
git status -sb
```

Revisa especialmente que no se incluyan archivos locales como `.env`, bases SQLite o datos generados. El repositorio debe publicar `.env.example`, no `.env`.
