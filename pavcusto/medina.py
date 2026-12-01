"""Leitura da estrutura do pavimento no relatório do programa MeDiNa (HTML ou PDF).

O relatório de resultados do MeDiNa (aba RESULTADOS > Completo) traz a seção
"Estrutura do pavimento" com as colunas::

    Cam | Material | Espessura (cm) | Módulo de Resiliência | Coef de Poisson | Interface

A leitura não depende da posição exata das colunas: procura as linhas cuja
primeira célula é o número da camada (1, 2, 3 ... ou SL para o subleito) e
toma como espessura o primeiro valor numérico depois da descrição do material.
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup

_ID_CAMADA = re.compile(r"^(?:>>)?\s*(\d{1,2}|SL|SUBLEITO)\s*(?:<<)?$", re.I)
_NUM = re.compile(r"^-?\d+(?:[.,]\d+)?$")
_FIM_SECAO = re.compile(r"^(par[âa]metros|tr[áa]fego|defini[çc][ãa]o do tr|modelos?|evolu|defle|contribui|"
                        r"dados do tr|resultados)", re.I)
_LINHA = re.compile(
    r"^\s*(?:>>\s*)?(?P<id>\d{1,2}|SL)\s*(?:<<)?\s+(?P<mat>.+)\s+(?P<esp>\d+(?:[.,]\d+)?)\s+"
    r"(?P<mod>\S.*?)\s+(?P<poi>0[.,]\d+)\b(?P<resto>.*)$", re.I)
_LINHA_SIMPLES = re.compile(
    r"^\s*(?:>>\s*)?(?P<id>\d{1,2}|SL)\s*(?:<<)?\s+(?P<mat>.+?)\s+(?P<esp>\d+(?:[.,]\d+)?)(?:\s+(?P<mod>.*))?$", re.I)


@dataclass
class Camada:
    numero: str
    material: str
    espessura_cm: float
    modulo: str = ""
    poisson: float | None = None

    @property
    def subleito(self) -> bool:
        return self.numero.upper() in ("SL", "SUBLEITO") or "SUBLEITO" in normalizar(self.material)


def normalizar(texto: str) -> str:
    """Maiúsculas, sem acentos e com espaços simples."""
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().upper()


def _num(s: str) -> float | None:
    s = (s or "").strip()
    if not _NUM.match(s):
        return None
    return float(s.replace(",", "."))


def _fator_unidade(texto_cabecalho: str) -> float:
    """1 se a espessura está em cm, 0,1 se em mm."""
    return 0.1 if re.search(r"espessura\s*\(?\s*mm", texto_cabecalho, re.I) else 1.0


# --------------------------------------------------------------------------- a partir de tabelas

def _camada_de_celulas(celulas: list[str], fator: float) -> Camada | None:
    celulas = [re.sub(r"\s+", " ", c).strip() for c in celulas]
    celulas = [c for c in celulas if c != ""]
    if len(celulas) < 3:
        return None
    m = _ID_CAMADA.match(celulas[0])
    if not m:
        return None
    for i in range(2, len(celulas)):
        esp = _num(celulas[i])
        if esp is not None:
            material = " - ".join(celulas[1:i])
            modulo = celulas[i + 1] if i + 1 < len(celulas) else ""
            poisson = next((v for v in (_num(c) for c in celulas[i + 2:]) if v is not None and v < 1), None)
            return Camada(m.group(1).upper(), material, round(esp * fator, 2), modulo, poisson)
    return None


def _camadas_de_linhas(linhas: list[list[str]]) -> list[Camada]:
    """Recebe linhas de tabela (listas de células) e extrai o primeiro bloco de camadas."""
    camadas: list[Camada] = []
    fator = 1.0
    for cel in linhas:
        juntas = " ".join(cel)
        if re.search(r"espessura", juntas, re.I):
            if camadas:          # um segundo cabeçalho indica outra tabela: para no primeiro bloco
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


# --------------------------------------------------------------------------- a partir de texto corrido

def ler_texto(texto: str) -> list[Camada]:
    linhas = [l.strip() for l in texto.splitlines()]
    inicio = next((i for i, l in enumerate(linhas) if re.search(r"estrutura do pavimento", l, re.I)), 0)
    fator = 1.0
    cab = next((l for l in linhas[inicio:inicio + 15] if re.search(r"espessura", l, re.I)), "")
    if cab:
        fator = _fator_unidade(cab)
    camadas: list[Camada] = []
    for l in linhas[inicio + 1:]:
        if camadas and _FIM_SECAO.match(l):
            break
        m = _LINHA.match(l) or _LINHA_SIMPLES.match(l)
        if not m:
            continue
        num = m.group("id").upper()
        if any(c.numero == num for c in camadas):
            break
        poi = m.groupdict().get("poi")
        camadas.append(Camada(num, m.group("mat").strip(), round(float(m.group("esp").replace(",", ".")) * fator, 2),
                              (m.group("mod") or "").strip(), float(poi.replace(",", ".")) if poi else None))
        if camadas[-1].subleito:
            break
    return camadas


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
    linhas: list[list[str]] = []
    # Procura a partir do título "Estrutura do pavimento", se existir.
    titulo = sopa.find(string=re.compile(r"estrutura do pavimento", re.I))
    trs = titulo.find_all_next("tr") if titulo else sopa.find_all("tr")
    for tr in trs:
        linhas.append([td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])])
    camadas = _camadas_de_linhas(linhas)
    if camadas:
        return camadas
    return ler_texto(sopa.get_text("\n"))


def ler_pdf(conteudo: bytes) -> list[Camada]:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
        linhas: list[list[str]] = []
        texto = []
        for pagina in pdf.pages:
            for tabela in pagina.extract_tables():
                linhas.extend([[c or "" for c in linha] for linha in tabela])
            texto.append(pagina.extract_text() or "")
    camadas = _camadas_de_linhas(linhas)
    return camadas or ler_texto("\n".join(texto))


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
