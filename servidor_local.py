"""Executa a versão web (a mesma do Vercel) localmente: frontend em public/ + API em api/index.py.

    python servidor_local.py        ->  http://localhost:8000
"""
from pathlib import Path

from flask import send_from_directory

from api.index import app

PUBLICO = Path(__file__).resolve().parent / "public"


@app.get("/")
def _inicio():
    return send_from_directory(PUBLICO, "index.html")


@app.get("/<path:arquivo>")
def _estatico(arquivo: str):
    return send_from_directory(PUBLICO, arquivo)


if __name__ == "__main__":
    app.run(port=8000, debug=False)
