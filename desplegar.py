"""
Publica gratis el servidor completo (chat + panel de funcionarios) en Hugging Face Spaces.

Una sola vez, inicia sesión con tu cuenta de Hugging Face (el token se pega sin que se vea):

    .venv\\Scripts\\hf auth login

Después, cada vez que quieras publicar los cambios:

    .venv\\Scripts\\python desplegar.py

Crea en tu cuenta un Space público con el servidor y un dataset privado donde se respalda la base de datos,
para que lo que publiquen los funcionarios no se pierda cuando el servidor gratuito se reinicie.
Las claves de IA se toman de chatbot/.env y se guardan como secretos cifrados del Space: nunca se imprimen.
"""
from __future__ import annotations

import argparse
import getpass
import shutil
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ / "chatbot"))

CLAVES_IA = ("GEMINI_API_KEY", "GROQ_API_KEY", "COHERE_API_KEY")
REPOSITORIO = "https://github.com/Cristianriosrivas/reglamento-univalle-ia"


def leer_env(ruta: Path) -> dict[str, str]:
    valores = {}
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8").splitlines():
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                clave, valor = linea.split("=", 1)
                valores[clave.strip()] = valor.strip().strip('"').strip("'")
    return valores


def tarjeta() -> str:
    """El README que Hugging Face usa para configurar el Space."""
    return f"""---
title: Asistente Virtual Univalle
emoji: 🎓
colorFrom: red
colorTo: yellow
sdk: docker
app_port: 8000
pinned: false
short_description: Chat y panel del asistente de la Universidad del Valle
---

# Asistente Virtual Univalle

Responde a aspirantes y estudiantes sobre admisiones, matrícula, reglamento, trámites, grados y novedades,
citando la norma o la página oficial de cada respuesta. Los funcionarios lo actualizan desde el panel.

- Chat de demostración: `/demo`
- Panel de funcionarios: `/panel`

Código fuente: {REPOSITORIO}
"""


def preparar(destino: Path) -> None:
    """Solo lo que necesita el servidor: sin claves, sin bases de datos locales y sin pruebas."""
    ignorar = shutil.ignore_patterns("__pycache__", "*.pyc", ".env", "datos")
    shutil.copy(RAIZ / "Dockerfile", destino / "Dockerfile")
    shutil.copy(RAIZ / ".dockerignore", destino / ".dockerignore")
    (destino / "chatbot").mkdir()
    shutil.copy(RAIZ / "chatbot" / "requirements.txt", destino / "chatbot" / "requirements.txt")
    for carpeta in ("app", "web", "fuentes"):
        shutil.copytree(RAIZ / "chatbot" / carpeta, destino / "chatbot" / carpeta, ignore=ignorar)
    (destino / "README.md").write_text(tarjeta(), encoding="utf-8")


def pedir_administrador() -> tuple[str, str]:
    from app.seguridad import problema_de_clave

    correo = input("Correo con el que entrarás al panel: ").strip().lower()
    while True:
        clave = getpass.getpass("Contraseña para el panel (no se ve al escribir; mínimo 10, letras y números): ")
        problema = problema_de_clave(clave, correo)
        if problema:
            print(problema)
            continue
        if clave != getpass.getpass("Repítela: "):
            print("No coinciden. Inténtalo de nuevo.")
            continue
        return correo, clave


def main() -> int:
    lector = argparse.ArgumentParser(description="Publica el asistente gratis en Hugging Face Spaces")
    lector.add_argument("--nombre", default="asistente-univalle", help="nombre del Space (parte de la dirección)")
    lector.add_argument("--sin-admin", action="store_true", help="no pedir la cuenta de administración (ya existe)")
    lector.add_argument("--tope-ia", type=int, default=100, help="llamadas diarias a la IA; se puede cambiar en Ajustes")
    datos = lector.parse_args()

    from huggingface_hub import HfApi, get_token

    token = get_token()
    if not token:
        print("Primero inicia sesión en Hugging Face:  .venv\\Scripts\\hf auth login")
        return 1
    api = HfApi(token=token)
    usuario = api.whoami()["name"]
    space = f"{usuario}/{datos.nombre}"
    respaldo = f"{usuario}/{datos.nombre}-datos"
    direccion = "https://" + space.replace("/", "-").replace("_", "-").replace(".", "-").lower() + ".hf.space"

    secretos = {"HF_TOKEN": token}
    entorno = leer_env(RAIZ / "chatbot" / ".env")
    secretos.update({clave: entorno[clave] for clave in CLAVES_IA if entorno.get(clave)})
    if not datos.sin_admin:
        correo, clave = pedir_administrador()
        secretos.update({"ADMIN_CORREO": correo, "ADMIN_CLAVE": clave})

    print(f"Publicando en {space} …")
    api.create_repo(space, repo_type="space", space_sdk="docker", exist_ok=True)
    api.create_repo(respaldo, repo_type="dataset", private=True, exist_ok=True)
    variables = {
        "ENTORNO": "produccion", "CONFIAR_PROXY": "1", "FUENTES_WEB": "1",
        "RESPALDO_HF_REPO": respaldo, "MAX_LLAMADAS_IA_DIA": str(datos.tope_ia),
    }
    for clave, valor in variables.items():
        api.add_space_variable(space, clave, valor)
    for clave, valor in secretos.items():
        api.add_space_secret(space, clave, valor)
    with tempfile.TemporaryDirectory() as carpeta:
        preparar(Path(carpeta))
        api.upload_folder(folder_path=carpeta, repo_id=space, repo_type="space",
                          commit_message="Publica el asistente", delete_patterns=["chatbot/**"])

    servicios = [c.split("_")[0].capitalize() for c in CLAVES_IA if c in secretos]
    print(f"Listo. Hugging Face está construyendo el servidor (tarda unos minutos la primera vez).")
    print(f"  Chat:  {direccion}/demo")
    print(f"  Panel: {direccion}/panel")
    print(f"  IA configurada: {', '.join(servicios) or 'ninguna (responde con las fuentes oficiales)'}")
    print(f"  Respaldo privado de la base: https://huggingface.co/datasets/{respaldo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
