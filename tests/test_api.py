"""Testes da API do Vercel usando só os bancos embutidos em dados_web/."""
import base64
import io
from pathlib import Path

import pytest
from openpyxl import load_workbook

RAIZ = Path(__file__).resolve().parent.parent
EMBUTIDO = RAIZ / "dados_web" / "go-07-2026.db"
pytestmark = pytest.mark.skipif(not EMBUTIDO.exists(), reason="rode: python -m pavcusto exportar-web ...")

REF = {"uf": "GO", "ano": 2026, "mes": 7}


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    import api.index as mod
    from pavcusto.sicro import Repositorio

    # banco gravável vazio e temporário, como no Vercel
    monkeypatch.setattr(mod, "repo", Repositorio(gravavel=tmp_path / "sicro.db"))
    return mod.app.test_client()


def test_referencias_embutidas(cliente):
    r = cliente.get("/api/referencias").get_json()
    assert {"uf": "GO", "ano": 2026, "mes": 7, "rotulo": "GO – Julho/2026", "fonte": "embutida"} in r


def test_fluxo_completo(cliente):
    html = (RAIZ / "exemplos" / "medina_exemplo.html").read_bytes()
    camadas = cliente.post("/api/medina", json={"nome": "x.html", "conteudo": base64.b64encode(html).decode()})
    assert camadas.status_code == 200
    camadas = camadas.get_json()
    assert [c["espessura_cm"] for c in camadas] == [11.8, 20.0, 0.0]
    assert camadas[0]["tipo_medina"] == "CONCRETO ASFÁLTICO" and camadas[2]["eh_subleito"]

    params = {"largura_m": 7, "dmt_mistura_km": 20, "precos_ligante": {"M1943": 4500}}
    sug = cliente.post("/api/sugerir", json={"ref": REF, "camadas": camadas, "parametros": params}).get_json()
    assert [i["codigo"] for i in sug["itens"]] == ["4011462", "4011275"]
    assert sug["itens"][0]["teor_ligante_pct"] == 6.0

    res = cliente.post("/api/orcar", json={"ref": REF, "itens": sug["itens"], "parametros": params}).get_json()
    # execução 539.215,49 + transporte 91.123,20 + CAP com teor do MeDiNa (1982,4 t x 6 % x R$ 4.500)
    assert res["custo_direto"] == pytest.approx(539215.49 + 91123.20 + 1982.4 * 0.06 * 4500, abs=0.05)
    assert {l["codigo"] for l in res["ligantes"]} == {"M1943", "M0104"}

    # troca manual do tipo da camada 2 para BGTC
    r = cliente.post("/api/codigo", json={"ref": REF, "tipo": "BGTC", "papel": "base", "parametros": params})
    assert r.get_json()["codigo"] == "4011277"

    x = cliente.post("/api/xlsx", json={"ref": REF, "itens": sug["itens"], "parametros": params})
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.data))
    assert wb.sheetnames == ["Resumo", "Orçamento por km", "Camadas MeDiNa", "Ligantes"]


def test_servicos_e_erros(cliente):
    s = cliente.get("/api/servicos?uf=GO&ano=2026&mes=7").get_json()
    assert any(x["codigo"] == "4011463" for x in s)
    assert cliente.get("/api/servicos?uf=SP&ano=2020&mes=1").status_code == 404
    r = cliente.post("/api/medina", json={"nome": "a.html", "conteudo": base64.b64encode(b"<p>nada</p>").decode()})
    assert r.status_code == 422 and "Estrutura do pavimento" in r.get_json()["erro"]
    r = cliente.post("/api/referencias", json={**REF, "mes": 4, "url": "https://exemplo.com/x.7z"})
    assert r.status_code == 400
    r = cliente.post("/api/referencias", json={**REF, "mes": 5})
    assert r.status_code == 400 and "trimestral" in r.get_json()["erro"]
    assert cliente.get("/api/estados").get_json()["meses_sicro"] == [1, 4, 7, 10]
