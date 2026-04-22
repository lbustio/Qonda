import sqlite3
import bcrypt
import os
import shutil
import uuid
from pathlib import Path
from backend.config import BASE_DIR, get_required_setting, get_setting

# Configuración de Seguridad
PEPPER = get_required_setting("QONDA_PASSWORD_PEPPER")
INITIAL_ADMIN_USERNAME = get_setting("QONDA_INITIAL_ADMIN_USERNAME", "admin")
INITIAL_ADMIN_PASSWORD = get_required_setting("QONDA_INITIAL_ADMIN_PASSWORD")
# Forzamos la ruta absoluta a la raíz del proyecto
DATA_DIR = Path(os.getenv("QONDA_DATA_DIR", BASE_DIR / "data")).expanduser().resolve()
DB_PATH = Path(os.getenv("QONDA_AUTH_DB_PATH", DATA_DIR / "qonda_auth.db")).expanduser().resolve()
LEGACY_DB_PATH = BASE_DIR / "qonda_auth.db"

class AuthManager:
    def __init__(self):
        print(f"[AUTH] Inicializando gestor de seguridad...")
        print(f"[AUTH] Directorio de datos: {DATA_DIR}")
        print(f"[AUTH] Ruta de base de datos: {DB_PATH}")
        self._prepare_storage()
        self._init_db()
        self._ensure_admin_exists()

    def _prepare_storage(self):
        try:
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            if LEGACY_DB_PATH.exists() and not DB_PATH.exists() and LEGACY_DB_PATH.resolve() != DB_PATH.resolve():
                print(f"[AUTH] Migrando DB legacy: {LEGACY_DB_PATH} -> {DB_PATH}")
                shutil.move(str(LEGACY_DB_PATH), str(DB_PATH))
                print("[AUTH] Base de datos migrada a la carpeta de datos.")
            elif LEGACY_DB_PATH.exists() and DB_PATH.exists() and LEGACY_DB_PATH.resolve() != DB_PATH.resolve():
                print(f"[AUTH] DB legacy detectada e ignorada: {LEGACY_DB_PATH}")
        except Exception as e:
            print(f"[AUTH] ERROR preparando almacenamiento: {str(e)}")
            raise

    def _get_connection(self):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        try:
            with self._get_connection() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS users (
                        id TEXT PRIMARY KEY,
                        username TEXT UNIQUE NOT NULL,
                        password_hash TEXT NOT NULL,
                        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                conn.commit()
            print("[AUTH] ✅ Base de datos verificada/creada correctamente.")
        except Exception as e:
            print(f"[AUTH] ❌ ERROR al inicializar base de datos: {str(e)}")

    def _ensure_admin_exists(self):
        """Crea el usuario administrador por defecto si no existe ninguno."""
        print("[AUTH] Verificando existencia de usuario administrador...")
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("SELECT COUNT(*) as count FROM users")
                count = cursor.fetchone()["count"]
                if count == 0:
                    print(f"[AUTH] No hay usuarios. Creando administrador inicial ('{INITIAL_ADMIN_USERNAME}')...")
                    success = self.create_user(INITIAL_ADMIN_USERNAME, INITIAL_ADMIN_PASSWORD)
                    if success:
                        print("[AUTH] ✅ Administrador creado con exito.")
                    else:
                        print("[AUTH] ❌ Fallo al crear administrador inicial.")
                else:
                    print(f"[AUTH] Usuarios encontrados en DB: {count}")
        except Exception as e:
            print(f"[AUTH] ❌ ERROR en _ensure_admin_exists: {str(e)}")

    def hash_password(self, password: str) -> str:
        # Combinamos password con el Pepper antes de hashear
        peppered_password = password + PEPPER
        salt = bcrypt.gensalt()
        hashed = bcrypt.hashpw(peppered_password.encode('utf-8'), salt)
        return hashed.decode('utf-8')

    def check_password(self, password: str, hashed_password: str) -> bool:
        peppered_password = password + PEPPER
        return bcrypt.checkpw(peppered_password.encode('utf-8'), hashed_password.encode('utf-8'))

    def create_user(self, username, password):
        """Crea el usuario único. Si ya existe uno, lanza error (limitación de usuario único)."""
        hashed = self.hash_password(password)
        user_id = str(uuid.uuid4())
        
        print(f"[AUTH] Intentando insertar usuario '{username}' (ID: {user_id})...")
        try:
            with self._get_connection() as conn:
                conn.execute(
                    "INSERT INTO users (id, username, password_hash) VALUES (?, ?, ?)",
                    (user_id, username, hashed)
                )
                conn.commit()
                print(f"[AUTH] ✅ Usuario '{username}' guardado en DB.")
                return True
        except sqlite3.IntegrityError:
            print(f"[AUTH] ❌ El usuario '{username}' ya existe.")
            return False
        except Exception as e:
            print(f"[AUTH] ❌ Error critico en create_user: {str(e)}")
            return False

    def update_user(self, current_username, new_username, new_password=None):
        """Actualiza el nombre de usuario y/o la contraseña."""
        with self._get_connection() as conn:
            if new_password:
                hashed = self.hash_password(new_password)
                conn.execute(
                    "UPDATE users SET username = ?, password_hash = ? WHERE username = ?",
                    (new_username, hashed, current_username)
                )
            else:
                conn.execute(
                    "UPDATE users SET username = ? WHERE username = ?",
                    (new_username, current_username)
                )
            conn.commit()
            return True

    def authenticate(self, username, password):
        """Verifica las credenciales y devuelve el usuario si es correcto."""
        print(f"[AUTH] Buscando usuario '{username}' en la base de datos...")
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("SELECT * FROM users WHERE username = ?", (username,))
                user = cursor.fetchone()
                if not user:
                    print(f"[AUTH] ❌ Usuario '{username}' no encontrado en la DB.")
                    return None
                
                print(f"[AUTH] Usuario encontrado. Verificando hash...")
                if self.check_password(password, user["password_hash"]):
                    print(f"[AUTH] ✅ Password verificado para '{username}'.")
                    return {"id": user["id"], "username": user["username"]}
                else:
                    print(f"[AUTH] ❌ Password incorrecto para '{username}'.")
        except Exception as e:
            print(f"[AUTH] ❌ Error durante la autenticacion: {str(e)}")
        return None

    def get_current_user_info(self):
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT id, username FROM users LIMIT 1")
            return cursor.fetchone()
