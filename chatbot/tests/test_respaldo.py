"""Respaldo de la base en Hugging Face, con una nube simulada: nada sale a internet."""
from pathlib import Path

from fastapi.testclient import TestClient

from app import ajustes
from app import respaldo as R
from app.config import Config
from app.main import crear_app
from conftest import CLAVE, entrar

REPO = "usuario/asistente-datos"


class NubeFalsa:
    """Imita las dos llamadas de huggingface_hub que usa el respaldo."""

    def __init__(self):
        self.archivos: dict[tuple[str, str], bytes] = {}
        self.subidas = 0

    def upload_file(self, path_or_fileobj, path_in_repo, repo_id, repo_type, commit_message):
        assert repo_type == "dataset"
        self.archivos[(repo_id, path_in_repo)] = Path(path_or_fileobj).read_bytes()
        self.subidas += 1

    def hf_hub_download(self, repo_id, filename, repo_type, local_dir):
        datos = self.archivos.get((repo_id, filename))
        if datos is None:
            raise FileNotFoundError(filename)
        destino = Path(local_dir) / filename
        destino.write_bytes(datos)
        return str(destino)


def con_respaldo(ruta_db, **extra) -> Config:
    return Config(ruta_db=ruta_db, proveedores=[], busqueda_semantica="ninguna", fuentes_web=False,
                  respaldo_repo=REPO, hf_token="token-falso", demo_clave=CLAVE, **extra)


def test_solo_se_activa_con_repositorio_y_token(ruta_db):
    assert not R.activo(Config(ruta_db=ruta_db, proveedores=[], fuentes_web=False))
    assert R.activo(con_respaldo(ruta_db))
    assert "token-falso" not in repr(con_respaldo(ruta_db))


def test_sube_solo_cuando_la_base_cambia(ruta_db, conexion):
    nube = NubeFalsa()
    respaldo = R.Respaldo(con_respaldo(ruta_db), nube)
    assert respaldo.subir() is True
    assert respaldo.subir() is False  # sin cambios no se gasta una subida
    ajustes.actualizar(conexion, {"nombre": "Búho Univalle"})
    assert respaldo.subir() is True
    assert nube.subidas == 2


def test_restaura_la_ultima_copia_si_el_disco_esta_vacio(ruta_db, conexion, tmp_path):
    nube = NubeFalsa()
    ajustes.actualizar(conexion, {"nombre": "Búho Univalle"})
    R.Respaldo(con_respaldo(ruta_db), nube).subir()

    nueva = tmp_path / "servidor" / "asistente.db"
    assert R.restaurar(con_respaldo(nueva), nube) is True
    from app import db
    restaurada = db.conectar(nueva)
    assert ajustes.leer(restaurada, "nombre") == "Búho Univalle"
    restaurada.close()
    # Si ya hay una base en el disco, no se pisa.
    assert R.restaurar(con_respaldo(nueva), nube) is False


def test_sin_copia_previa_arranca_con_el_contenido_inicial(tmp_path):
    assert R.restaurar(con_respaldo(tmp_path / "nueva.db"), NubeFalsa()) is False


def test_lo_publicado_sobrevive_a_un_reinicio_del_servidor(tmp_path, monkeypatch):
    nube = NubeFalsa()
    monkeypatch.setattr(R, "_cliente", lambda config: nube)

    # Primer arranque: un administrador cambia el nombre del asistente.
    with TestClient(crear_app(con_respaldo(tmp_path / "a" / "asistente.db"))) as cliente:
        entrar(cliente, "admin@demo.local")
        r = cliente.post("/api/panel/ajustes", json={"nombre": "Búho Univalle"}, headers={"X-Panel": "1"})
        assert r.status_code == 200
    assert nube.subidas >= 1  # al apagarse guarda la última copia

    # El servidor se reinicia con el disco vacío: recupera la copia y conserva el cambio.
    with TestClient(crear_app(con_respaldo(tmp_path / "b" / "asistente.db"))) as cliente:
        assert cliente.get("/api/config").json()["nombre"] == "Búho Univalle"
