import os
from pathlib import Path

import pytest

from pavcusto.medina import ler_html, ler_medina, ler_texto
from pavcusto.orcamento import Parametros, calcular, classificar, faixa_ca, familia, sugerir_itens
from pavcusto.sicro import DB_PADRAO, BancoSICRO, Referencia, url_sicro

EXEMPLO = Path(__file__).resolve().parent.parent / "exemplos" / "medina_exemplo.html"


def test_le_exemplo_html():
    camadas = ler_medina(EXEMPLO)
    assert [c.numero for c in camadas] == ["1", "2", "3"]
    assert [c.espessura_cm for c in camadas] == [11.8, 20.0, 0.0]
    assert camadas[2].subleito and not camadas[1].subleito
    assert camadas[0].poisson == 0.30
    assert camadas[0].tipo_medina == "CONCRETO ASFÁLTICO"
    assert camadas[0].nome == "Concreto asfáltico Exemplo"
    assert camadas[0].propriedades["teor_asfalto"] == "6,0"
    assert camadas[0].propriedades["massa_especifica"] == "2,4"
    assert camadas[0].propriedades["faixa"] == "#12,5mm"
    assert camadas[1].propriedades["descricao"] == "Brita Graduada"


# Texto como o pdfplumber extrai o relatório do MeDiNa 2.0: em cada camada o tipo fica na linha
# de cima, o nome na de baixo, e número / espessura / Poisson / interface na linha do meio.
TEXTO_PDF_MEDINA = """Estrutura do pavimento
Cam Material Espessura (cm) Módulo de Resiliência Coef de Poisson Interface
CONCRETO ASFÁLTICO Resiliente Linear
1 5,0 0,30 0,00
RJ CAP 30/45 #12,5mm Sepetiba MR = 9000 MPa
MATERIAL GRANULAR Resiliente Linear
2 20,0 0,35 0,00
Brita Graduada - Gnaisse C5 MR = 381 MPa
SOLO FINO, SILTOSO OU ARGILOSO Resiliente Linear
3 20,0 0,45 0,00
Solo Argiloso LG'(1) MR = 250 MPa
SUBLEITO Resiliente Linear
4 SL 0,45 0,00
Solo Siltoso NS' MR = 189 MPa
Materiais
1 - CONCRETO ASFÁLTICO: RJ CAP 30/45 #12,5mm Sepetiba
Propriedades Modelos
Ensaio de Fadiga
Tipo de CAP = CAP 30/45 - PG 70-16
-Modelo: k1 .(et ^ k2)
Massa específica (g/cm³) = 2,4
Teor de asfalto (%) = 6,0
Faixa Granulométrica = #12,5mm
2 - MATERIAL GRANULAR: Brita Graduada - Gnaisse C5
Descrição do Material = Brita Graduada Ensaio de Deformação Permanente
Massa específica (g/cm³) = 2,223 Modelo: ep = psi1.(s3^psi2).(sd ^psi3).(N^psi4)
Definição do tráfego
"""


def test_texto_do_pdf_medina_2():
    from pavcusto.medina import aplicar_propriedades

    c = ler_texto(TEXTO_PDF_MEDINA)
    aplicar_propriedades(c, TEXTO_PDF_MEDINA)
    assert [(x.numero, x.espessura_cm, x.subleito) for x in c] == [
        ("1", 5.0, False), ("2", 20.0, False), ("3", 20.0, False), ("4", 0.0, True)]
    assert c[0].tipo_medina == "CONCRETO ASFÁLTICO" and c[0].nome == "RJ CAP 30/45 #12,5mm Sepetiba"
    assert c[2].tipo_medina == "SOLO FINO, SILTOSO OU ARGILOSO"
    assert c[0].propriedades == {"tipo_cap": "CAP 30/45 - PG 70-16", "massa_especifica": "2,4",
                                 "teor_asfalto": "6,0", "faixa": "#12,5mm"}
    assert c[1].propriedades == {"descricao": "Brita Graduada", "massa_especifica": "2,223"}


def test_tipo_do_medina_em_duas_linhas():
    from pavcusto.medina import _nova_camada

    c = _nova_camada("2", ["BRITA GRADUADA TRATADA COM CIMENTO", "(BGTC)", "Balbo, 1993 c: 80 kg/m³"], "20,0", 1.0)
    assert c.tipo_medina == "BRITA GRADUADA TRATADA COM CIMENTO (BGTC)" and c.nome == "Balbo, 1993 c: 80 kg/m³"
    # nome entre parênteses em minúsculas continua sendo nome
    c = _nova_camada("3", ["MATERIAL GRANULAR", "(Brita C5)", "x"], "20,0", 1.0)
    assert c.tipo_medina == "MATERIAL GRANULAR"


@pytest.mark.skipif(not os.environ.get("MEDINA_PDF"), reason="defina MEDINA_PDF com um relatório real do MeDiNa")
def test_pdf_real_do_medina():
    c = ler_medina(Path(os.environ["MEDINA_PDF"]))
    assert c and c[-1].subleito
    assert all(x.espessura_cm > 0 for x in c[:-1])


def test_numero_br():
    from pavcusto.medina import numero_br
    from pavcusto.orcamento import fmt_br

    assert numero_br("2,4") == 2.4 and numero_br("1.234,5") == 1234.5 and numero_br("7.5") == 7.5
    assert numero_br("2,223 Modelo") == 2.223 and numero_br("abc") is None
    assert fmt_br(1234.5, 2) == "1.234,50" and fmt_br(11.8) == "11,8" and fmt_br(5.0) == "5"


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


def test_url_e_meses_trimestrais():
    from pavcusto.sicro import MESES_SICRO, ReferenciaIndisponivel, baixar

    assert MESES_SICRO == (1, 4, 7, 10)
    assert url_sicro("GO", 2026, 7).endswith("/centro-oeste/goias/2026/julho/go-07-2026.7z")
    assert url_sicro("sp", 2026, 4).endswith("/sudeste/sao-paulo/2026/abril/sp-04-2026.7z")
    with pytest.raises(ReferenciaIndisponivel, match="trimestral"):
        baixar("GO", 2026, 5)


def test_densidade_padrao():
    from pavcusto.orcamento import densidade_padrao

    p = Parametros()
    assert densidade_padrao("BGS", p) == 1.5 and densidade_padrao("MACADAME_SECO", p) == 1.5
    assert densidade_padrao("SOLO", p) == 1.3 and densidade_padrao("REFORCO", p) == 1.3
    assert densidade_padrao("CA", p) == 2.4 and densidade_padrao("TSD", p) is None
    assert densidade_padrao("BGS", Parametros(densidade_brita=1.8)) == 1.8


def test_pacote_zip(tmp_path):
    import zipfile

    from pavcusto.sicro import _Pacote

    arq = tmp_path / "go-01-2025.zip"
    with zipfile.ZipFile(arq, "w") as z:
        z.writestr("GO 01-2025 Relatório Sintético de Composições de Custos.xlsx", b"conteudo")
    pac = _Pacote(arq)
    assert pac.zip and pac.nomes() == ["GO 01-2025 Relatório Sintético de Composições de Custos.xlsx"]
    saida = pac.extrair(pac.nomes(), tmp_path)
    assert list(saida.values())[0].read_bytes() == b"conteudo"


def test_tipo_escolhido_manualmente():
    from pavcusto.orcamento import TIPOS_ESCOLHA, codigo_para

    p = Parametros(origem_agregado="comercial")
    assert codigo_para("CA", "revestimento", "#19,0mm", p) == "4011459"     # faixa B comercial
    assert codigo_para("BGTC", "base", "", p) == "4011278"
    assert codigo_para("SOLO", "sub-base", "", p) == "4011227"
    assert codigo_para("SOLO", "reforco", "", p) == "4011211"
    assert codigo_para("REFORCO", "base", "", p) == "4011211"
    assert all(codigo_para(t, "base", "", p) for t in TIPOS_ESCOLHA)


REF = Referencia("GO", 2026, 7)


@pytest.mark.skipif(not DB_PADRAO.exists(), reason="banco SICRO não baixado (python -m pavcusto baixar ...)")
def test_orcamento_go_julho_2026():
    banco = BancoSICRO()
    if REF not in banco.referencias():
        pytest.skip("referência GO 07/2026 não importada")
    p = Parametros(largura_m=7.0, densidade_ca=2.30, precos_ligante={"M1943": 4000.0, "M0104": 5000.0})
    itens, avisos = sugerir_itens(ler_medina(EXEMPLO), banco, REF, p)
    assert [i.codigo for i in itens] == ["4011462", "4011275"]
    assert [i.tipo_medina for i in itens] == ["CONCRETO ASFÁLTICO", "MATERIAL GRANULAR"]
    # massa específica e teor de asfalto vêm do MeDiNa (e não dos padrões 2,30 / 1,5)
    assert itens[0].densidade == 2.4 and itens[0].teor_ligante_pct == 6.0
    assert itens[1].densidade == itens[1].densidade_medina == 2.244
    # sem massa específica no MeDiNa: padrão do grupo (britas 1,5)
    camadas = ler_medina(EXEMPLO)
    camadas[1].propriedades.pop("massa_especifica")
    sem, _ = sugerir_itens(camadas, banco, REF, p)
    assert sem[1].densidade == 1.5 and sem[1].densidade_medina is None
    assert any("CAP 30/45" in a for a in avisos)
    res = calcular(itens, banco, REF, p)
    por_cod = {l["codigo"]: l for l in res.linhas if l["codigo"]}
    # CA: 0,118 m x 7 m x 1000 m x 2,40 t/m³ = 1982,4 t
    assert por_cod["4011462"]["quantidade"] == pytest.approx(1982.4)
    assert por_cod["4011462"]["grupo"] == "Camada 1 – 11,8 cm"
    # BGS: 0,20 x 7 x 1000 = 1400 m³
    assert por_cod["4011275"]["quantidade"] == pytest.approx(1400.0)
    # CAP com o teor de projeto do MeDiNa (6,0 %)
    assert por_cod["M1943"]["quantidade"] == pytest.approx(1982.4 * 0.06)
    # sem teor de projeto: usa o teor da usinagem do SICRO (0,05545 t/t)
    itens[0].teor_ligante_pct = None
    res2 = calcular(itens, banco, REF, p)
    cap2 = next(l for l in res2.linhas if l["codigo"] == "M1943")
    assert cap2["quantidade"] == pytest.approx(1982.4 * 0.05545, rel=1e-3)
    # imprimação com CM-30 (0,0012 t/m²)
    assert por_cod["M0104"]["quantidade"] == pytest.approx(7000 * 0.0012)
    assert "4011209" in por_cod  # regularização
    soma = sum(l["custo_total"] for l in res.linhas)
    assert res.custo_direto == pytest.approx(soma)
