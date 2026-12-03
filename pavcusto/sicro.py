"""Download dos relatórios do SICRO (DNIT) e montagem de um banco SQLite.

Cada referência (UF + mês + ano) é baixada como um arquivo .7z do portal do
DNIT. Dele são importadas as planilhas:

* Relatório Sintético de Composições de Custos  -> tabela ``composicoes``
* Relatório Sintético de Materiais              -> tabela ``materiais``
* Relatório Analítico de Composições de Custos  -> tabelas ``comp_materiais``,
  ``comp_auxiliares`` e ``comp_transportes`` (insumos, atividades auxiliares e
  momentos de transporte de cada composição)
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import openpyxl
import py7zr
import requests

BASE_URL = (
    "https://www.gov.br/dnit/pt-br/assuntos/planejamento-e-pesquisa/"
    "custos-referenciais/sistemas-de-custos/sicro/relatorios/relatorios-sicro"
)

# UF -> (região no portal, nome no portal, nome por extenso)
ESTADOS: dict[str, tuple[str, str, str]] = {
    "AC": ("norte", "acre", "Acre"),
    "AL": ("nordeste", "alagoas", "Alagoas"),
    "AM": ("norte", "amazonas", "Amazonas"),
    "AP": ("norte", "amapa", "Amapá"),
    "BA": ("nordeste", "bahia", "Bahia"),
    "CE": ("nordeste", "ceara", "Ceará"),
    "DF": ("centro-oeste", "distrito-federal", "Distrito Federal"),
    "ES": ("sudeste", "espirito-santo", "Espírito Santo"),
    "GO": ("centro-oeste", "goias", "Goiás"),
    "MA": ("nordeste", "maranhao", "Maranhão"),
    "MG": ("sudeste", "minas-gerais", "Minas Gerais"),
    "MS": ("centro-oeste", "mato-grosso-do-sul", "Mato Grosso do Sul"),
    "MT": ("centro-oeste", "mato-grosso", "Mato Grosso"),
    "PA": ("norte", "para", "Pará"),
    "PB": ("nordeste", "paraiba", "Paraíba"),
    "PE": ("nordeste", "pernambuco", "Pernambuco"),
    "PI": ("nordeste", "piaui", "Piauí"),
    "PR": ("sul", "parana", "Paraná"),
    "RJ": ("sudeste", "rio-de-janeiro", "Rio de Janeiro"),
    "RN": ("nordeste", "rio-grande-do-norte", "Rio Grande do Norte"),
    "RO": ("norte", "rondonia", "Rondônia"),
    "RR": ("norte", "roraima", "Roraima"),
    "RS": ("sul", "rio-grande-do-sul", "Rio Grande do Sul"),
    "SC": ("sul", "santa-catarina", "Santa Catarina"),
    "SE": ("nordeste", "sergipe", "Sergipe"),
    "SP": ("sudeste", "sao-paulo", "São Paulo"),
    "TO": ("norte", "tocantins", "Tocantins"),
}

MESES_URL = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho",
             "agosto", "setembro", "outubro", "novembro", "dezembro"]
MESES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho",
         "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
# O SICRO é publicado trimestralmente: janeiro, abril, julho e outubro.
MESES_SICRO = (1, 4, 7, 10)
# Transporte com caminhão basculante de 10 m³ (t·km), por tipo de via: usado quando o serviço
# não traz momento de transporte próprio para o material.
TKM_PADRAO = {"LN": "5914359", "RP": "5914374", "P": "5914389"}

RAIZ = Path(__file__).resolve().parent.parent
# No Vercel o disco do projeto é somente leitura: dados baixados vão para /tmp.
DIR_DADOS = Path(os.environ.get("PAVCUSTO_DADOS")
                 or ("/tmp/pavcusto" if os.environ.get("VERCEL") else RAIZ / "dados"))
DB_PADRAO = DIR_DADOS / "sicro.db"
# Bancos embutidos no deploy (um arquivo .db por referência, gerado com `exportar-web`).
DIR_EMBUTIDOS = RAIZ / "dados_web"

ASSINATURA_7Z = b"7z\xbc\xaf\x27\x1c"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS referencias(
    uf TEXT, ano INTEGER, mes INTEGER, url TEXT, arquivo TEXT, importado_em TEXT,
    PRIMARY KEY (uf, ano, mes));
CREATE TABLE IF NOT EXISTS composicoes(
    uf TEXT, ano INTEGER, mes INTEGER, codigo TEXT, descricao TEXT, unidade TEXT, custo REAL,
    PRIMARY KEY (uf, ano, mes, codigo));
CREATE TABLE IF NOT EXISTS materiais(
    uf TEXT, ano INTEGER, mes INTEGER, codigo TEXT, descricao TEXT, unidade TEXT, preco REAL,
    PRIMARY KEY (uf, ano, mes, codigo));
CREATE TABLE IF NOT EXISTS comp_materiais(
    uf TEXT, ano INTEGER, mes INTEGER, composicao TEXT, codigo TEXT, descricao TEXT,
    quantidade REAL, unidade TEXT, preco REAL);
CREATE TABLE IF NOT EXISTS comp_auxiliares(
    uf TEXT, ano INTEGER, mes INTEGER, composicao TEXT, codigo TEXT, descricao TEXT,
    quantidade REAL, unidade TEXT, custo REAL);
CREATE TABLE IF NOT EXISTS comp_transportes(
    uf TEXT, ano INTEGER, mes INTEGER, composicao TEXT, codigo TEXT, descricao TEXT,
    quantidade REAL, unidade TEXT, cod_ln TEXT, cod_rp TEXT, cod_p TEXT);
CREATE TABLE IF NOT EXISTS precos_informados(
    codigo TEXT PRIMARY KEY, preco REAL, atualizado_em TEXT);
CREATE INDEX IF NOT EXISTS ix_cm ON comp_materiais(uf, ano, mes, composicao);
CREATE INDEX IF NOT EXISTS ix_ca ON comp_auxiliares(uf, ano, mes, composicao);
CREATE INDEX IF NOT EXISTS ix_ct ON comp_transportes(uf, ano, mes, composicao);
"""


class ReferenciaIndisponivel(RuntimeError):
    """O portal do DNIT não tem o arquivo da referência pedida."""


@dataclass(frozen=True)
class Referencia:
    uf: str
    ano: int
    mes: int

    @property
    def rotulo(self) -> str:
        return f"{self.uf} – {MESES[self.mes - 1]}/{self.ano}"

    @property
    def chave(self) -> tuple[str, int, int]:
        return (self.uf, self.ano, self.mes)


def url_sicro(uf: str, ano: int, mes: int) -> str:
    """Monta a URL do .7z no padrão do portal do DNIT."""
    uf = uf.upper()
    regiao, nome, _ = ESTADOS[uf]
    return f"{BASE_URL}/{regiao}/{nome}/{ano}/{MESES_URL[mes - 1]}/{uf.lower()}-{mes:02d}-{ano}.7z"


def _ascii(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def _numero(valor) -> float | None:
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    s = str(valor).strip()
    if s in ("", "-"):
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _texto(valor) -> str:
    return "" if valor is None else str(valor).replace("\xa0", " ").strip()


# --------------------------------------------------------------------------- download

def pasta_sicro(uf: str, ano: int, mes: int) -> str:
    regiao, nome, _ = ESTADOS[uf.upper()]
    return f"{BASE_URL}/{regiao}/{nome}/{ano}/{MESES_URL[mes - 1]}"


def descobrir_url(uf: str, ano: int, mes: int) -> str:
    """Procura na página da pasta do mês o arquivo da referência.

    Até 2025 os relatórios eram publicados em .zip; depois em .7z. Alguns meses
    têm uma versão "revisado", que é preferida. Se a página não puder ser lida,
    devolve o endereço no padrão atual (url_sicro).
    """
    padrao = re.compile(rf'href="([^"]*/{uf.lower()}-{mes:02d}-{ano}[^"/]*\.(?:7z|zip))(?:/view)?"', re.I)
    try:
        r = requests.get(pasta_sicro(uf, ano, mes), timeout=(10, 30), headers=CABECALHOS)
        if r.status_code == 200:
            links = list(dict.fromkeys(padrao.findall(r.text)))
            if links:
                links.sort(key=lambda u: ("revisad" not in u.lower(), not u.lower().endswith(".7z")))
                link = links[0]
                return link if link.startswith("http") else "https://www.gov.br" + link
    except requests.RequestException:
        pass
    return url_sicro(uf, ano, mes)


CABECALHOS = {"User-Agent": "Mozilla/5.0 (pavcusto)"}
ASSINATURAS = {ASSINATURA_7Z: ".7z", b"PK\x03\x04": ".zip"}


def baixar(uf: str, ano: int, mes: int, url: str | None = None, destino: Path | None = None,
           progresso: Callable[[int, int], None] | None = None) -> Path:
    """Baixa o arquivo (.7z ou .zip) da referência e devolve o caminho local."""
    if not url and mes not in MESES_SICRO:
        raise ReferenciaIndisponivel(f"O SICRO é trimestral: escolha janeiro, abril, julho ou outubro "
                                     f"(foi pedido {MESES[mes - 1].lower()}).")
    url = url or descobrir_url(uf, ano, mes)
    destino = Path(destino or DIR_DADOS / "brutos")
    destino.mkdir(parents=True, exist_ok=True)
    base = destino / f"{uf.lower()}-{mes:02d}-{ano}"
    parcial = base.with_suffix(".part")
    # (conexão, leitura): curto o bastante para falhar com mensagem antes do limite de 60 s do Vercel
    with requests.get(url, stream=True, timeout=(10, 30), headers=CABECALHOS) as r:
        if r.status_code == 404:
            raise ReferenciaIndisponivel(
                f"Referência {uf} {mes:02d}/{ano} não encontrada no portal do DNIT ({url}).")
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        feito = 0
        try:
            with open(parcial, "wb") as f:
                for bloco in r.iter_content(1 << 20):
                    f.write(bloco)
                    feito += len(bloco)
                    if progresso:
                        progresso(feito, total)
        except requests.RequestException as e:
            parcial.unlink(missing_ok=True)
            raise ReferenciaIndisponivel(f"O download do portal do DNIT foi interrompido ({e.__class__.__name__}). "
                                         "Tente novamente.") from e
    with open(parcial, "rb") as f:
        inicio = f.read(6)
    ext = next((e for assin, e in ASSINATURAS.items() if inicio.startswith(assin)), None)
    if not ext:
        parcial.unlink(missing_ok=True)
        raise ReferenciaIndisponivel(f"O endereço não devolveu um arquivo .7z ou .zip: {url}")
    arquivo = base.with_suffix(ext)
    parcial.replace(arquivo)
    return arquivo


class _Pacote:
    """Lista e extrai arquivos de um .7z ou de um .zip."""

    def __init__(self, caminho: Path):
        self.caminho = Path(caminho)
        with open(self.caminho, "rb") as f:
            self.zip = f.read(4) == b"PK\x03\x04"

    def nomes(self) -> list[str]:
        if self.zip:
            with zipfile.ZipFile(self.caminho) as z:
                return [i.filename for i in z.infolist() if not i.is_dir()]
        with py7zr.SevenZipFile(self.caminho) as z:
            return z.getnames()

    def extrair(self, nomes: list[str], pasta: Path) -> dict[str, Path]:
        """Extrai os arquivos pedidos para 'pasta' com nomes seguros; devolve {nome original: caminho}."""
        saida = {n: Path(pasta) / f"arquivo_{i}.xlsx" for i, n in enumerate(nomes)}
        if self.zip:
            with zipfile.ZipFile(self.caminho) as z:
                for n, destino in saida.items():
                    with z.open(n) as origem, open(destino, "wb") as f:
                        shutil.copyfileobj(origem, f)
            return saida
        bruto = Path(pasta) / "bruto"
        with py7zr.SevenZipFile(self.caminho) as z:
            z.extract(path=bruto, targets=nomes)
        for n, destino in saida.items():
            (bruto / n).replace(destino)
        return saida


# --------------------------------------------------------------------------- leitura das planilhas

def _localizar(nomes: list[str], *chaves: str, excluir: tuple[str, ...] = ()) -> str | None:
    # Os nomes dentro do .7z podem vir com acentuação corrompida; por isso a
    # busca usa só trechos sem acento ("sint", "composi", "anal" ...).
    for n in nomes:
        a = _ascii(Path(n).name)
        if a.endswith(".xlsx") and all(c in a for c in chaves) and not any(e in a for e in excluir):
            return n
    return None


def _ler_sintetico(caminho: Path) -> Iterator[tuple[str, str, str, float | None]]:
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    try:
        cabecalho = False
        for linha in wb.worksheets[0].iter_rows(values_only=True):
            if not linha or linha[0] is None or len(linha) < 4:
                continue
            codigo = _texto(linha[0])
            if not cabecalho:
                cabecalho = _ascii(codigo).startswith("codigo")
                continue
            yield codigo, _texto(linha[1]), _texto(linha[2]), _numero(linha[3])
    finally:
        wb.close()


def _ler_analitico(caminho: Path) -> Iterator[tuple[str, str, tuple]]:
    """Percorre o relatório analítico e gera (tabela, composição, valores).

    As seções C (material), D (atividades auxiliares) e F (momento de
    transporte) de cada composição são as únicas aproveitadas.
    """
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    try:
        comp, secao = None, None
        for linha in wb.worksheets[0].iter_rows(values_only=True):
            if not linha:
                continue
            r = tuple(linha) + (None,) * max(0, 9 - len(linha))
            c0 = _texto(r[0])
            if r[7] == "Valores em reais (R$)" and c0:
                comp, secao = c0, None
                continue
            m = re.match(r"^([A-F]) - ", c0)
            if m:
                secao = m.group(1)
                continue
            if c0.startswith("SISTEMA DE CUSTOS"):
                comp, secao = None, None
                continue
            if not comp or not c0 or c0.startswith(("Obs", "Custo Unit")):
                continue
            qtd = _numero(r[2])
            if qtd is None:
                continue
            if secao == "C":
                yield "comp_materiais", comp, (c0, _texto(r[1]), qtd, _texto(r[3]), _numero(r[5]))
            elif secao == "D":
                yield "comp_auxiliares", comp, (c0, _texto(r[1]), qtd, _texto(r[3]), _numero(r[5]))
            elif secao == "F":
                yield "comp_transportes", comp, (c0, _texto(r[1]), qtd, _texto(r[3]),
                                                 _texto(r[4]), _texto(r[5]), _texto(r[6]))
    finally:
        wb.close()


# --------------------------------------------------------------------------- banco

class BancoSICRO:
    """Acesso ao banco SQLite com as referências do SICRO já importadas."""

    def __init__(self, caminho: Path | str | None = None, somente_leitura: bool = False):
        self.caminho = Path(caminho or DB_PADRAO)
        self.somente_leitura = somente_leitura
        if somente_leitura:
            uri = self.caminho.resolve().as_uri() + "?mode=ro&immutable=1"
            self.con = sqlite3.connect(uri, uri=True, check_same_thread=False)
        else:
            self.caminho.parent.mkdir(parents=True, exist_ok=True)
            self.con = sqlite3.connect(self.caminho, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        if not somente_leitura:
            self.con.executescript(ESQUEMA)
        self._cache: dict = {}

    def exportar_referencia(self, ref: Referencia, destino: Path | str) -> Path:
        """Grava só a referência indicada num banco SQLite compacto (para embutir no deploy)."""
        destino = Path(destino)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.unlink(missing_ok=True)
        # Só o necessário para orçar pavimento: serviços 4011xxx, as atividades auxiliares que eles
        # usam (em qualquer nível) e as composições de transporte (t·km) citadas.
        k = ref.chave
        manter = {r[0] for r in self.con.execute(
            "SELECT codigo FROM composicoes WHERE uf=? AND ano=? AND mes=? AND codigo LIKE '4011%'", k)}
        fila = list(manter)
        while fila:
            atual = fila.pop()
            for (aux,) in self.con.execute("SELECT codigo FROM comp_auxiliares WHERE uf=? AND ano=? AND mes=? "
                                           "AND composicao=?", k + (atual,)):
                if aux not in manter:
                    manter.add(aux)
                    fila.append(aux)
        tkm = set()
        for linha in self.con.execute("SELECT composicao, cod_ln, cod_rp, cod_p FROM comp_transportes "
                                      "WHERE uf=? AND ano=? AND mes=?", k):
            if linha[0] in manter:
                tkm.update(c for c in linha[1:] if c)
        tkm.update(TKM_PADRAO.values())
        materiais = {r[0] for r in self.con.execute(
            "SELECT DISTINCT codigo, composicao FROM comp_materiais WHERE uf=? AND ano=? AND mes=?", k)
            if r[1] in manter}

        out = sqlite3.connect(destino)
        out.executescript(ESQUEMA)
        out.execute("CREATE TEMP TABLE manter(codigo TEXT PRIMARY KEY)")
        out.executemany("INSERT OR IGNORE INTO manter VALUES (?)", [(c,) for c in manter])
        out.execute("CREATE TEMP TABLE manter_comp(codigo TEXT PRIMARY KEY)")
        out.executemany("INSERT OR IGNORE INTO manter_comp VALUES (?)", [(c,) for c in manter | tkm])
        out.execute("CREATE TEMP TABLE manter_mat(codigo TEXT PRIMARY KEY)")
        out.executemany("INSERT OR IGNORE INTO manter_mat VALUES (?)", [(c,) for c in materiais])
        out.execute("ATTACH DATABASE ? AS orig", (str(self.caminho),))
        filtro = "uf=? AND ano=? AND mes=?"
        out.execute(f"INSERT INTO referencias SELECT * FROM orig.referencias WHERE {filtro}", k)
        out.execute(f"INSERT INTO composicoes SELECT * FROM orig.composicoes WHERE {filtro} "
                    "AND codigo IN (SELECT codigo FROM manter_comp)", k)
        out.execute(f"INSERT INTO materiais SELECT * FROM orig.materiais WHERE {filtro} "
                    "AND codigo IN (SELECT codigo FROM manter_mat)", k)
        for tabela in ("comp_materiais", "comp_auxiliares", "comp_transportes"):
            out.execute(f"INSERT INTO {tabela} SELECT * FROM orig.{tabela} WHERE {filtro} "
                        "AND composicao IN (SELECT codigo FROM manter)", k)
        out.execute("UPDATE referencias SET arquivo=''")
        out.commit()
        out.execute("DETACH DATABASE orig")
        out.execute("VACUUM")
        out.close()
        return destino

    # ----------------------------------------------------------- importação
    def importar(self, arquivo_7z: Path | str, uf: str, ano: int, mes: int, url: str | None = None,
                 analitico: bool = True, aviso: Callable[[str], None] | None = None) -> Referencia:
        """Importa um .7z ou .zip do SICRO (baixado ou local) para o banco."""
        aviso = aviso or (lambda _m: None)
        ref = Referencia(uf.upper(), int(ano), int(mes))
        arquivo_7z = Path(arquivo_7z)
        pacote = _Pacote(arquivo_7z)
        nomes = pacote.nomes()
        alvo_comp = _localizar(nomes, "sint", "composi", excluir=("anal",))
        alvo_mat = _localizar(nomes, "sint", "materiais")
        alvo_anal = _localizar(nomes, "anal", "composi") if analitico else None
        if not alvo_comp:
            raise ValueError("O arquivo não contém o Relatório Sintético de Composições de Custos (.xlsx).")
        alvos = [n for n in (alvo_comp, alvo_mat, alvo_anal) if n]

        with tempfile.TemporaryDirectory() as tmp:
            caminhos = pacote.extrair(alvos, Path(tmp))
            alvo_comp, alvo_mat, alvo_anal = (caminhos.get(n) if n else None
                                              for n in (alvo_comp, alvo_mat, alvo_anal))
            cur = self.con.cursor()
            for tabela in ("composicoes", "materiais", "comp_materiais", "comp_auxiliares",
                           "comp_transportes", "referencias"):
                cur.execute(f"DELETE FROM {tabela} WHERE uf=? AND ano=? AND mes=?", ref.chave)

            aviso("Lendo o relatório sintético de composições...")
            cur.executemany("INSERT OR REPLACE INTO composicoes VALUES (?,?,?,?,?,?,?)",
                            (ref.chave + t for t in _ler_sintetico(alvo_comp)))
            if alvo_mat:
                aviso("Lendo o relatório sintético de materiais...")
                cur.executemany("INSERT OR REPLACE INTO materiais VALUES (?,?,?,?,?,?,?)",
                                (ref.chave + t for t in _ler_sintetico(alvo_mat)))
            if alvo_anal:
                aviso("Lendo o relatório analítico de composições (pode levar 1–2 minutos)...")
                lotes: dict[str, list] = {"comp_materiais": [], "comp_auxiliares": [], "comp_transportes": []}
                for tabela, comp, valores in _ler_analitico(alvo_anal):
                    lotes[tabela].append(ref.chave + (comp,) + valores)
                for tabela, linhas in lotes.items():
                    marcas = ",".join("?" * (len(linhas[0]) if linhas else 1))
                    cur.executemany(f"INSERT INTO {tabela} VALUES ({marcas})", linhas)
            cur.execute("INSERT OR REPLACE INTO referencias VALUES (?,?,?,?,?,?)",
                        ref.chave + (url or "", str(arquivo_7z), dt.datetime.now().isoformat(timespec="seconds")))
            self.con.commit()
        self._cache.clear()
        return ref

    def baixar_e_importar(self, uf: str, ano: int, mes: int, url: str | None = None,
                          progresso: Callable[[int, int], None] | None = None,
                          aviso: Callable[[str], None] | None = None, manter_arquivo: bool = True) -> Referencia:
        if not url and mes not in MESES_SICRO:
            raise ReferenciaIndisponivel("O SICRO é trimestral: escolha janeiro, abril, julho ou outubro.")
        url = url or descobrir_url(uf, ano, mes)
        arquivo = baixar(uf, ano, mes, url=url, destino=self.caminho.parent / "brutos", progresso=progresso)
        try:
            return self.importar(arquivo, uf, ano, mes, url=url, aviso=aviso)
        finally:
            if not manter_arquivo or os.environ.get("VERCEL"):
                arquivo.unlink(missing_ok=True)

    # ----------------------------------------------------------- consultas
    def referencias(self) -> list[Referencia]:
        q = self.con.execute("SELECT uf, ano, mes FROM referencias ORDER BY uf, ano DESC, mes DESC")
        return [Referencia(r["uf"], r["ano"], r["mes"]) for r in q]

    def tem_analitico(self, ref: Referencia) -> bool:
        q = self.con.execute("SELECT 1 FROM comp_materiais WHERE uf=? AND ano=? AND mes=? LIMIT 1", ref.chave)
        return q.fetchone() is not None

    def composicao(self, ref: Referencia, codigo: str) -> dict | None:
        chave = ("comp", ref, codigo)
        if chave not in self._cache:
            r = self.con.execute("SELECT codigo, descricao, unidade, custo FROM composicoes "
                                 "WHERE uf=? AND ano=? AND mes=? AND codigo=?", ref.chave + (codigo,)).fetchone()
            self._cache[chave] = dict(r) if r else None
        return self._cache[chave]

    def buscar(self, ref: Referencia, prefixo: str = "", texto: str = "") -> list[dict]:
        q = self.con.execute(
            "SELECT codigo, descricao, unidade, custo FROM composicoes WHERE uf=? AND ano=? AND mes=? "
            "AND codigo LIKE ? AND descricao LIKE ? ORDER BY descricao",
            ref.chave + (prefixo + "%", f"%{texto}%"))
        return [dict(r) for r in q]

    def _itens(self, tabela: str, ref: Referencia, comp: str) -> list[dict]:
        chave = (tabela, ref, comp)
        if chave not in self._cache:
            q = self.con.execute(f"SELECT * FROM {tabela} WHERE uf=? AND ano=? AND mes=? AND composicao=?",
                                 ref.chave + (comp,))
            self._cache[chave] = [dict(r) for r in q]
        return self._cache[chave]

    def materiais_da(self, ref: Referencia, comp: str) -> list[dict]:
        return self._itens("comp_materiais", ref, comp)

    def auxiliares_da(self, ref: Referencia, comp: str) -> list[dict]:
        return self._itens("comp_auxiliares", ref, comp)

    def transportes_da(self, ref: Referencia, comp: str) -> list[dict]:
        return self._itens("comp_transportes", ref, comp)

    def material(self, ref: Referencia, codigo: str) -> dict | None:
        r = self.con.execute("SELECT codigo, descricao, unidade, preco FROM materiais "
                             "WHERE uf=? AND ano=? AND mes=? AND codigo=?", ref.chave + (codigo,)).fetchone()
        return dict(r) if r else None

    # ----------------------------------------------------------- preços informados pelo usuário
    def precos_informados(self) -> dict[str, float]:
        return {r["codigo"]: r["preco"] for r in self.con.execute("SELECT codigo, preco FROM precos_informados")}

    def salvar_precos(self, precos: dict[str, float]) -> None:
        agora = dt.datetime.now().isoformat(timespec="seconds")
        self.con.executemany("INSERT OR REPLACE INTO precos_informados VALUES (?,?,?)",
                             [(c, p, agora) for c, p in precos.items() if p is not None])
        self.con.commit()


class Repositorio:
    """Junta os bancos embutidos no deploy (somente leitura) e o banco gravável.

    Localmente o banco gravável é ``dados/sicro.db``; no Vercel fica em ``/tmp``
    e dura só enquanto a instância da função estiver ativa.
    """

    def __init__(self, gravavel: Path | str | None = None, dir_embutidos: Path | str = DIR_EMBUTIDOS):
        self._embutidos: dict[Referencia, BancoSICRO] = {}
        pasta = Path(dir_embutidos)
        if pasta.is_dir():
            for arq in sorted(pasta.glob("*.db")):
                b = BancoSICRO(arq, somente_leitura=True)
                for r in b.referencias():
                    self._embutidos.setdefault(r, b)
        self._caminho_gravavel = Path(gravavel or DB_PADRAO)
        self._gravavel: BancoSICRO | None = None

    @property
    def gravavel(self) -> BancoSICRO:
        if self._gravavel is None:
            self._gravavel = BancoSICRO(self._caminho_gravavel)
        return self._gravavel

    def referencias(self) -> list[tuple[Referencia, str]]:
        refs = [(r, "embutida") for r in self._embutidos]
        if self._gravavel is not None or self._caminho_gravavel.exists():
            refs += [(r, "baixada") for r in self.gravavel.referencias() if r not in self._embutidos]
        return sorted(refs, key=lambda x: (x[0].uf, -x[0].ano, -x[0].mes))

    def banco(self, ref: Referencia) -> BancoSICRO | None:
        if ref in self._embutidos:
            return self._embutidos[ref]
        if (self._gravavel is not None or self._caminho_gravavel.exists()) and ref in self.gravavel.referencias():
            return self.gravavel
        return None
