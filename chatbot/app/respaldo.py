"""
Respaldo gratuito de la base de datos en un dataset privado de Hugging Face.

En los servidores gratuitos (como Hugging Face Spaces) el disco se borra cada vez que el servidor se reinicia o se
duerme. Para no perder lo que publican los funcionarios, la base se copia cada pocos minutos, solo si cambió, a un
repositorio privado de la misma cuenta, y al arrancar se recupera la última copia.

Se activa con dos variables: RESPALDO_HF_REPO (por ejemplo «usuario/asistente-univalle-datos») y HF_TOKEN.
"""
from __future__ import annotations

import hashlib
import logging
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path

from .config import Config

logger = logging.getLogger("asistente.respaldo")
ARCHIVO = "asistente.db"


def activo(config: Config) -> bool:
    return bool(config.respaldo_repo and config.hf_token)


def _cliente(config: Config):
    from huggingface_hub import HfApi  # Solo se necesita cuando el respaldo está activo.

    return HfApi(token=config.hf_token)


def instantanea(ruta_db: Path | str, destino: Path) -> None:
    """Copia coherente aunque haya escrituras en curso: usa la API de respaldo de SQLite, no una copia del archivo."""
    origen = sqlite3.connect(ruta_db, timeout=15)
    copia = sqlite3.connect(destino)
    try:
        origen.backup(copia)
    finally:
        copia.close()
        origen.close()


def restaurar(config: Config, cliente=None) -> bool:
    """Si el servidor arranca sin base de datos, trae la última copia guardada. Devuelve True si la trajo."""
    destino = Path(config.ruta_db)
    if not activo(config) or destino.exists():
        return False
    cliente = cliente or _cliente(config)
    try:
        with tempfile.TemporaryDirectory() as carpeta:
            bajado = cliente.hf_hub_download(repo_id=config.respaldo_repo, filename=ARCHIVO, repo_type="dataset", local_dir=carpeta)
            destino.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bajado, destino)
    except Exception as error:  # noqa: BLE001 - la primera vez no hay copia: se arranca con el contenido inicial
        logger.info("No se restauró la base desde %s (%s)", config.respaldo_repo, type(error).__name__)
        return False
    logger.info("Base de datos restaurada desde el respaldo")
    return True


class Respaldo:
    """Sube una copia de la base cada `respaldo_minutos`, solo si cambió, y una última al apagarse."""

    def __init__(self, config: Config, cliente=None):
        self.config = config
        self._cliente = cliente
        self._ultima = ""
        self._parar = threading.Event()
        self._candado = threading.Lock()
        self._hilo: threading.Thread | None = None

    @property
    def cliente(self):
        if self._cliente is None:
            self._cliente = _cliente(self.config)
        return self._cliente

    def subir(self) -> bool:
        if not activo(self.config) or not Path(self.config.ruta_db).exists():
            return False
        with self._candado, tempfile.TemporaryDirectory() as carpeta:
            copia = Path(carpeta) / ARCHIVO
            instantanea(self.config.ruta_db, copia)
            huella = hashlib.sha256(copia.read_bytes()).hexdigest()
            if huella == self._ultima:
                return False
            self.cliente.upload_file(
                path_or_fileobj=str(copia), path_in_repo=ARCHIVO, repo_id=self.config.respaldo_repo,
                repo_type="dataset", commit_message="Respaldo automático de la base de datos",
            )
            self._ultima = huella
        logger.info("Respaldo de la base guardado")
        return True

    def _bucle(self) -> None:
        while not self._parar.wait(max(1, self.config.respaldo_minutos) * 60):
            try:
                self.subir()
            except Exception:  # noqa: BLE001 - un fallo de red no debe detener el servidor; se reintenta luego
                logger.exception("No se pudo guardar el respaldo")

    def iniciar(self) -> None:
        self._hilo = threading.Thread(target=self._bucle, name="respaldo", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._parar.set()
        try:
            self.subir()
        except Exception:  # noqa: BLE001
            logger.exception("No se pudo guardar el último respaldo")
