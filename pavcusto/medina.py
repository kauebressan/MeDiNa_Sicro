"""Leitura da estrutura do pavimento no relatório do programa MeDiNa (HTML ou PDF).

O relatório de resultados do MeDiNa (v2.0) traz a seção "Estrutura do pavimento"::

    Cam | Material                         | Espessura (cm) | Módulo de Resiliência | Coef de Poisson | Interface
    1   | CONCRETO ASFÁLTICO               | 5,0            | Resiliente Linear     | 0,30            | 0,00
        | RJ CAP 30/45 #12,5mm Sepetiba    |                | MR = 9000 MPa         |                 |
    ...
    4   | SUBLEITO                         | SL             | ...                   | 0,45            | 0,00

Cada célula de material tem duas linhas: o tipo de camada do MeDiNa e o nome do
material. O subleito aparece com "SL" na espessura. Em seguida vem a seção
"Materiais", com as propriedades de cada camada (massa específica, teor de
asfalto, faixa granulométrica, descrição do material...).
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup

_ID_CAMADA = re.compile(r"^(?:>>)?\s*(\d{1,2}|SL)\s*(?:<<)?$", re.I)
_NUM = re.compile(r"^-?\d+(?:[.,]\d+)?$")
_FIM_SECAO = re.compile(r"^(materiais|par[âa]metros|tr[áa]fego|defini[çc][ãa]o do tr|modelos?|evolu|defle|"
                        r"contribui|dados do tr|resultados|an[áa]lise de afund|controle por)", re.I)
# Linha do PDF/texto no formato do MeDiNa 2.0: "1 5,0 0,30 0,00" (tipo na linha de cima, nome na de baixo)
_LINHA_MEDINA = re.compile(r"^\s*(?P<id>\d{1,2})\s+(?P<esp>\d+(?:[.,]\d+)?|SL)\s+(?P<poi>0[.,]\d+)"
                           r"(?:\s+(?P<int>\S+))?\s*$", re.I)
# Linha única: "1 Concreto asfáltico 10,0 9000 0,30 Aderida"
_LINHA = re.compile(
    r"^\s*(?:>>\s*)?(?P<id>\d{1,2}|SL)\s*(?:<<)?\s+(?P<mat>.+)\s+(?P<esp>\d+(?:[.,]\d+)?|SL)\s+"
    r"(?P<mod>\S.*?)\s+(?P<poi>0[.,]\d+)\b(?P<resto>.*)$", re.I)
_MODULO = re.compile(r"\s+(Resiliente\b.*|MR\s*=.*|k1\s*=.*)$", re.I)

# Propriedades da seção "Materiais" que interessam ao orçamento
PROPRIEDADES = {
    "massa especifica": "massa_especifica",
    "teor de asfalto": "teor_asfalto",
    "faixa granulometrica": "faixa",
    "descricao do material": "descricao",
    "tipo de cap": "tipo_cap",
    "grupo mct": "grupo_mct",
    "energia compactacao": "energia",
    "norma ou especificacao": "norma",
}


@dataclass
class Camada:
    numero: str
    material: str                 # "TIPO DO MEDINA - nome do material"
    espessura_cm: float
    modulo: str = ""
    poisson: float | None = None
    tipo_medina: str = ""         # ex.: "CONCRETO ASFÁLTICO", "MATERIAL GRANULAR", "SUBLEITO"
    nome: str = ""                # ex.: "RJ CAP 30/45 #12,5mm Sepetiba"
    propriedades: dict = field(default_factory=dict)
    eh_subleito: bool = False

    @property
    def subleito(self) -> bool:
        return (self.eh_subleito or self.numero.upper() in ("SL", "SUBLEITO")
                or "SUBLEITO" in normalizar(self.tipo_medina or self.material))


def normalizar(texto: str) -> str:
    """Maiúsculas, sem acentos e com espaços simples."""
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().upper()


def numero_br(s: str) -> float | None:
    """Converte '2,4', '1.234,5' ou '2.4' em float."""
    s = (s or "").strip().replace(" ", "")
    m = re.match(r"^-?[\d.,]+", s)
    if not m:
        return None
    s = m.group(0)
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _num(s: str) -> float | None:
    s = (s or "").strip()
    return float(s.replace(",", ".")) if _NUM.match(s) else None


def _fator_unidade(texto_cabecalho: str) -> float:
    """1 se a espessura está em cm, 0,1 se em mm."""
    return 0.1 if re.search(r"espessura\s*\(?\s*mm", texto_cabecalho, re.I) else 1.0


def _nova_camada(numero: str, linhas_material: list[str], esp_txt: str, fator: float,
                 modulo: str = "", poisson: float | None = None) -> Camada | None:
    linhas_material = [l.strip() for l in linhas_material if l and l.strip()]
    # tipo quebrado em duas linhas: "BRITA GRADUADA TRATADA COM CIMENTO" + "(BGTC)"
    while (len(linhas_material) > 2 and linhas_material[1].startswith("(")
           and linhas_material[1] == linhas_material[1].upper()):
        linhas_material[0:2] = [f"{linhas_material[0]} {linhas_material[1]}"]
    if len(linhas_material) > 1:
        tipo, nome = linhas_material[0], " ".join(linhas_material[1:])
    elif linhas_material and linhas_material[0] == linhas_material[0].upper():
        tipo, nome = linhas_material[0], ""
    else:
        tipo, nome = "", " ".join(linhas_material)
    sl = esp_txt.strip().upper() == "SL"
    esp = 0.0 if sl else _num(esp_txt)
    if esp is None:
        return None
    material = " - ".join(x for x in (tipo, nome) if x)
    return Camada(numero.upper(), material, round(esp * fator, 2), modulo, poisson, tipo, nome, eh_subleito=sl)


# --------------------------------------------------------------------------- tabelas (HTML / PDF)

def _camada_de_celulas(celulas: list[str], fator: float) -> Camada | None:
    """Células já separadas; quebras de linha dentro da célula são preservadas com '\\n'."""
    celulas = [c.strip() for c in celulas]
    celulas = [c for c in celulas if c != ""]
    if len(celulas) < 3:
        return None
    m = _ID_CAMADA.match(re.sub(r"\s+", " ", celulas[0]))
    if not m:
        return None
    for i in range(2, len(celulas)):
        valor = re.sub(r"\s+", " ", celulas[i])
        if _num(valor) is not None or valor.upper() == "SL":
            linhas = [l for c in celulas[1:i] for l in c.split("\n")]
            modulo = re.sub(r"\s+", " ", celulas[i + 1]) if i + 1 < len(celulas) else ""
            poisson = next((v for v in (_num(c) for c in celulas[i + 2:]) if v is not None and v < 1), None)
            return _nova_camada(m.group(1), linhas, valor, fator, modulo, poisson)
    return None


def _camadas_de_linhas(linhas: list[list[str]]) -> list[Camada]:
    camadas: list[Camada] = []
    fator = 1.0
    for cel in linhas:
        juntas = " ".join(cel)
        if re.search(r"espessura", juntas, re.I):
            if camadas:
                break
            fator = _fator_unidade(juntas)
            continue
        c = _camada_de_celulas(cel, fator)
        if c:
            if any(x.numero == c.numero for x in camadas):
                break
            camadas.append(c)
            if c.subleito:
                break
        elif camadas:
            break
    return camadas


# --------------------------------------------------------------------------- texto corrido

def ler_texto(texto: str) -> list[Camada]:
    linhas = [l.strip() for l in texto.splitlines()]
    inicio = next((i for i, l in enumerate(linhas) if re.search(r"estrutura do pavimento", l, re.I)), 0)
    cab = next((l for l in linhas[inicio:inicio + 15] if re.search(r"espessura", l, re.I)), "")
    fator = _fator_unidade(cab) if cab else 1.0
    camadas: list[Camada] = []
    for k in range(inicio + 1, len(linhas)):
        l = linhas[k]
        if camadas and _FIM_SECAO.match(l):
            break
        c = None
        m = _LINHA_MEDINA.match(l)
        if m:   # formato do MeDiNa 2.0: tipo na linha anterior, nome na seguinte
            anterior = _MODULO.sub("", linhas[k - 1]) if k > inicio + 1 else ""
            seguinte = _MODULO.sub("", linhas[k + 1]) if k + 1 < len(linhas) else ""
            if re.search(r"espessura", anterior, re.I):
                anterior = ""
            if _LINHA_MEDINA.match(seguinte) or _FIM_SECAO.match(seguinte):
                seguinte = ""
            c = _nova_camada(m.group("id"), [anterior, seguinte], m.group("esp"), fator,
                             poisson=float(m.group("poi").replace(",", ".")))
        else:
            m = _LINHA.match(l)
            if m:
                c = _nova_camada(m.group("id"), [m.group("mat")], m.group("esp"), fator, m.group("mod").strip(),
                                 float(m.group("poi").replace(",", ".")))
        if not c:
            continue
        if any(x.numero == c.numero for x in camadas):
            break
        camadas.append(c)
        if c.subleito:
            break
    return camadas


# --------------------------------------------------------------------------- PDF por coordenadas

_COLUNAS = [("cam", r"^cam$"), ("material", r"^material$"), ("espessura", r"^espessura"),
            ("modulo", r"^m[óo]dulo"), ("poisson", r"^coef"), ("interface", r"^interface")]


def _linhas_de_palavras(palavras: list[dict]) -> list[str]:
    linhas: list[list[dict]] = []
    for w in sorted(palavras, key=lambda w: (w["top"], w["x0"])):
        if linhas and abs(linhas[-1][0]["top"] - w["top"]) < 3:
            linhas[-1].append(w)
        else:
            linhas.append([w])
    return [" ".join(x["text"] for x in sorted(l, key=lambda x: x["x0"])) for l in linhas]


def _pdf_por_coordenadas(pdf) -> list[Camada]:
    """Lê a tabela pela posição das palavras: robusto a células com várias linhas."""
    for pagina in pdf.pages:
        palavras = pagina.extract_words(keep_blank_chars=False, use_text_flow=False)
        for w in palavras:
            if not re.match(r"^espessura", w["text"], re.I):
                continue
            mesma = sorted((x for x in palavras if abs(x["top"] - w["top"]) < 3), key=lambda x: x["x0"])
            inicio_col: dict[str, float] = {}
            for nome, padrao in _COLUNAS:
                achou = next((x for x in mesma if re.match(padrao, x["text"], re.I)), None)
                if achou:
                    inicio_col[nome] = achou["x0"]
            if not {"cam", "material", "espessura"} <= inicio_col.keys():
                continue
            fator = _fator_unidade(" ".join(x["text"] for x in mesma))
            topo = max(x["bottom"] for x in mesma)
            fim = min((x["top"] for x in palavras if x["top"] > topo + 2 and x["x0"] < inicio_col["material"]
                       and re.match(r"^[A-Za-zÀ-ú]{4,}", x["text"])), default=pagina.height)
            zona = [x for x in palavras if topo < (x["top"] + x["bottom"]) / 2 < fim]
            colunas = sorted(inicio_col.items(), key=lambda kv: kv[1])

            def coluna(x):
                centro = (x["x0"] + x["x1"]) / 2
                atual = colunas[0][0]
                for nome, x0 in colunas:
                    if centro >= x0 - 3:
                        atual = nome
                return atual

            ancoras = [x for x in zona if coluna(x) == "cam" and re.match(r"^\d{1,2}$", x["text"])]
            if not ancoras:
                continue
            grupos: dict[int, dict[str, list]] = {i: {} for i in range(len(ancoras))}
            for x in zona:
                if x in ancoras:
                    continue
                cy = (x["top"] + x["bottom"]) / 2
                i = min(range(len(ancoras)), key=lambda j: abs((ancoras[j]["top"] + ancoras[j]["bottom"]) / 2 - cy))
                grupos[i].setdefault(coluna(x), []).append(x)
            camadas = []
            for i, a in enumerate(ancoras):
                g = grupos[i]
                esp_txt = " ".join(_linhas_de_palavras(g.get("espessura", [])))
                poi = _num(" ".join(_linhas_de_palavras(g.get("poisson", []))))
                c = _nova_camada(a["text"], _linhas_de_palavras(g.get("material", [])), esp_txt, fator,
                                 " ".join(_linhas_de_palavras(g.get("modulo", []))), poi)
                if c:
                    camadas.append(c)
            if camadas:
                return camadas
    return []


# --------------------------------------------------------------------------- seção "Materiais"

_COLUNA_MODELOS = re.compile(r"\s+(?=Ensaio\b|Modelo\b|Modelo:|Coeficiente\b|Flow\b|Condi[çc][ãa]o\b|-[A-Za-z])")


def _chave(texto: str) -> str | None:
    t = re.sub(r"\(.*?\)", "", normalizar(texto)).strip().lower()
    return next((v for k, v in PROPRIEDADES.items() if t.startswith(k)), None)


def aplicar_propriedades(camadas: list[Camada], texto: str) -> None:
    """Preenche Camada.propriedades com os dados da seção 'Materiais' do relatório."""
    por_numero = {c.numero: c for c in camadas}
    atual: Camada | None = None
    dentro = False
    for l in (x.strip() for x in texto.splitlines()):
        if re.match(r"^materiais$", l, re.I):
            dentro = True
            continue
        if not dentro:
            continue
        if re.match(r"^(defini[çc][ãa]o do tr[áa]fego|evolu[çc][ãa]o dos danos)", l, re.I):
            break
        m = re.match(r"^(\d{1,2})\s*-\s*(.+?):\s*(.*)$", l)
        if m:
            atual = por_numero.get(m.group(1))
            continue
        m = re.match(r"^(.+?)\s*=\s*(.+)$", l)
        if atual is not None and m:
            chave = _chave(m.group(1))
            if chave and chave not in atual.propriedades:
                # No PDF a coluna "Modelos" vem na mesma linha: corta o que vier dela.
                valor = _COLUNA_MODELOS.split(m.group(2))[0].strip()
                atual.propriedades[chave] = valor


# --------------------------------------------------------------------------- HTML e PDF

def ler_html(conteudo: str | bytes) -> list[Camada]:
    if isinstance(conteudo, bytes):
        for cod in ("utf-8", "cp1252", "latin-1"):
            try:
                conteudo = conteudo.decode(cod)
                break
            except UnicodeDecodeError:
                continue
    sopa = BeautifulSoup(conteudo, "html.parser")
    titulo = sopa.find(string=re.compile(r"estrutura do pavimento", re.I))
    trs = titulo.find_all_next("tr") if titulo else sopa.find_all("tr")
    linhas = [[td.get_text("\n", strip=True) for td in tr.find_all(["td", "th"])] for tr in trs]
    texto = sopa.get_text("\n")
    camadas = _camadas_de_linhas(linhas) or ler_texto(texto)
    aplicar_propriedades(camadas, texto)
    return camadas


def ler_pdf(conteudo: bytes) -> list[Camada]:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
        camadas = _pdf_por_coordenadas(pdf)
        texto = "\n".join(p.extract_text() or "" for p in pdf.pages)
        if not camadas:
            tabelas = [[c or "" for c in linha] for p in pdf.pages for t in p.extract_tables() for linha in t]
            camadas = _camadas_de_linhas(tabelas) or ler_texto(texto)
    aplicar_propriedades(camadas, texto)
    return camadas


def ler_medina(arquivo: str | Path | bytes, nome: str | None = None) -> list[Camada]:
    """Lê um relatório do MeDiNa (.html/.htm ou .pdf) e devolve as camadas de cima para baixo."""
    if isinstance(arquivo, (str, Path)):
        nome = nome or str(arquivo)
        conteudo = Path(arquivo).read_bytes()
    else:
        conteudo = arquivo
    eh_pdf = conteudo[:5] == b"%PDF-" or (nome or "").lower().endswith(".pdf")
    camadas = ler_pdf(conteudo) if eh_pdf else ler_html(conteudo)
    if not camadas:
        raise ValueError("Não encontrei a tabela 'Estrutura do pavimento' no arquivo do MeDiNa.")
    return camadas
