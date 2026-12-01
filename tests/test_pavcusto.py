from pathlib import Path

import pytest

from pavcusto.medina import ler_html, ler_medina, ler_texto
from pavcusto.orcamento import Parametros, calcular, classificar, faixa_ca, familia, sugerir_itens
from pavcusto.sicro import DB_PADRAO, BancoSICRO, Referencia, url_sicro

EXEMPLO = Path(__file__).resolve().parent.parent / "exemplos" / "medina_exemplo.html"


def test_le_exemplo_html():
    camadas = ler_medina(EXEMPLO)
    assert [c.numero for c in camadas] == ["1", "2", "SL"]
    assert camadas[0].espessura_cm == 11.8
    assert camadas[1].espessura_cm == 20.0
    assert camadas[2].subleito
    assert camadas[0].poisson == 0.30


def test_html_em_mm_e_cabecalho_da_tela_principal():
    html = """<table>
    <tr><td>CAMADA</td><td>DESCRIÇÃO DO MATERIAL</td><td>TIPO</td><td>ESPESSURA (mm)</td><td>MÓDULO (MPa)</td></tr>
    <tr><td>>> 1 <<</td><td>CONCRETO ASFÁLTICO</td><td>CA 50/70 Faixa B</td><td>75</td><td>8000</td></tr>
    <tr><td>2</td><td>MATERIAL ESTABILIZADO</td><td>Solo-cimento</td><td>180</td><td>5000</td></tr>
    <tr><td>3</td><td>MATERIAL GRANULAR</td><td>BGS</td><td>150</td><td>Resiliente Não Linear</td></tr>
    <tr><td>SL</td><td>SUBLEITO</td><td>Argila laterítica</td><td>0</td><td>120</td></tr></table>"""
    c = ler_html(html)
    assert [x.espessura_cm for x in c] == [7.5, 18.0, 15.0, 0.0]
    assert c[0].numero == "1"


def test_texto_de_pdf():
    texto = """Programa MeDiNa
Estrutura do pavimento
Cam Material Espessura (cm) Módulo de Resiliência Coef de Poisson Interface
1 Concreto asfáltico Faixa 12,5 mm CAP 50/70 10,0 9000 0,30 Aderida
2 Brita Graduada Simples 15,0 Resiliente Não Linear 0,35 Aderida
3 Solo laterítico 20,0 Resiliente Não Linear 0,40 Aderida
SL Subleito Argiloso 0,0 Resiliente Não Linear 0,45
Parâmetros de deformabilidade elástica"""
    c = ler_texto(texto)
    assert [(x.numero, x.espessura_cm) for x in c] == [("1", 10.0), ("2", 15.0), ("3", 20.0), ("SL", 0.0)]
    assert c[0].material.startswith("Concreto asfáltico Faixa 12,5 mm")


@pytest.mark.parametrize("texto,tipo", [
    ("CONCRETO ASFÁLTICO - Concreto asfáltico Exemplo", "CA"),
    ("CA com polímero 60/85-E", "CA_POLIMERO"),
    ("Asfalto-borracha", "CA_BORRACHA"),
    ("Concreto asfáltico com asfalto-borracha", "CA_BORRACHA"),
    ("MATERIAL GRANULAR - Brita Graduada", "BGS"),
    ("Brita graduada tratada com cimento", "BGTC"),
    ("BGTC", "BGTC"),
    ("MATERIAL ESTABILIZADO - Solo-cimento", "SOLO_CIMENTO"),
    ("Solo melhorado com cimento", "SOLO_MELHORADO_CIMENTO"),
    ("Solo laterítico", "SOLO"),
    ("Tratamento superficial duplo", "TSD"),
    ("SUBLEITO - argila", "SUBLEITO"),
    ("Macadame hidráulico", "MACADAME_HIDRAULICO"),
])
def test_classificar(texto, tipo):
    assert classificar(texto) == tipo


def test_faixa_e_familia():
    assert faixa_ca("Faixa #12,5 mm") == "C"
    assert faixa_ca("faixa B") == "B"
    assert faixa_ca("sem faixa", "D") == "D"
    assert familia("Concreto asfáltico - faixa C-12,5 - areia e brita comerciais") == "asfaltico"
    assert familia("Base ou sub-base de solo-cimento com 7% de cimento") == "cimentado"
    assert familia("Base ou sub-base de brita graduada com brita produzida") == "granular"


def test_url():
    assert url_sicro("GO", 2026, 7).endswith("/centro-oeste/goias/2026/julho/go-07-2026.7z")
    assert url_sicro("sp", 2026, 3).endswith("/sudeste/sao-paulo/2026/marco/sp-03-2026.7z")


REF = Referencia("GO", 2026, 7)


@pytest.mark.skipif(not DB_PADRAO.exists(), reason="banco SICRO não baixado (python -m pavcusto baixar ...)")
def test_orcamento_go_julho_2026():
    banco = BancoSICRO()
    if REF not in banco.referencias():
        pytest.skip("referência GO 07/2026 não importada")
    p = Parametros(largura_m=7.0, precos_ligante={"M1943": 4000.0, "M0104": 5000.0})
    itens, _ = sugerir_itens(ler_medina(EXEMPLO), banco, REF, p)
    assert [i.codigo for i in itens] == ["4011462", "4011275"]
    res = calcular(itens, banco, REF, p)
    por_cod = {l["codigo"]: l for l in res.linhas if l["codigo"]}
    # CA: 0,118 m x 7 m x 1000 m x 2,40 t/m³ = 1982,4 t
    assert por_cod["4011462"]["quantidade"] == pytest.approx(1982.4)
    # BGS: 0,20 x 7 x 1000 = 1400 m³
    assert por_cod["4011275"]["quantidade"] == pytest.approx(1400.0)
    # CAP a partir do teor da usinagem do SICRO (0,05545 t/t)
    assert por_cod["M1943"]["quantidade"] == pytest.approx(1982.4 * 0.05545, rel=1e-3)
    # imprimação com CM-30 (0,0012 t/m²)
    assert por_cod["M0104"]["quantidade"] == pytest.approx(7000 * 0.0012)
    assert "4011209" in por_cod  # regularização
    soma = sum(l["custo_total"] for l in res.linhas)
    assert res.custo_direto == pytest.approx(soma)
