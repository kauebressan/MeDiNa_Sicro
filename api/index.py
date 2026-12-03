"""API HTTP (Flask) do pavcusto – função Python do Vercel.

Rotas (todas sob /api):
  GET  /api/estados                      UFs e meses
  GET  /api/referencias                  referências SICRO disponíveis
  POST /api/referencias                  baixa e importa uma referência do DNIT (vai para /tmp no Vercel)
  GET  /api/servicos?uf=&ano=&mes=       serviços de pavimentação (4011xxx) da referência
  POST /api/medina                       {nome, conteudo(base64)} -> camadas lidas do relatório do MeDiNa
  POST /api/sugerir                      {ref, camadas, parametros} -> serviço SICRO sugerido por camada
  POST /api/orcar                        {ref, itens, parametros} -> orçamento por km
  POST /api/xlsx                         {ref, itens, parametros} -> planilha .xlsx
"""
from __future__ import annotations

import base64
import binascii
import io
import sys
from dataclasses import asdict, fields
from pathlib import Path

from flask import Flask, jsonify, request, send_file

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from pavcusto.exportar import salvar_xlsx  # noqa: E402
from pavcusto.medina import Camada, ler_medina  # noqa: E402
from pavcusto.orcamento import (GRUPO_DENSIDADE, NOMES_TIPO, TIPOS_ESCOLHA, TIPOS_RODOVIA,  # noqa: E402
                                ItemCamada, Parametros, calcular, codigo_para, densidade_padrao, sugerir_itens)
from pavcusto.sicro import (ESTADOS, MESES, MESES_SICRO, Referencia, ReferenciaIndisponivel,  # noqa: E402
                            Repositorio, descobrir_url)

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024   # limite de corpo do Vercel é 4,5 MB
repo = Repositorio()


class ErroAPI(Exception):
    def __init__(self, mensagem: str, status: int = 400):
        super().__init__(mensagem)
        self.status = status


@app.errorhandler(ErroAPI)
def _erro_api(e: ErroAPI):
    return jsonify(erro=str(e)), e.status


@app.errorhandler(Exception)
def _erro_geral(e: Exception):
    code = getattr(e, "code", 500)
    return jsonify(erro=str(e) or e.__class__.__name__), code if isinstance(code, int) else 500


# --------------------------------------------------------------------------- utilitários

def _corpo() -> dict:
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise ErroAPI("Corpo JSON ausente ou inválido.")
    return d


def _ref(d: dict | None) -> Referencia:
    try:
        uf = str(d["uf"]).upper()
        ref = Referencia(uf, int(d["ano"]), int(d["mes"]))
    except (KeyError, TypeError, ValueError):
        raise ErroAPI("Informe a referência: uf, ano e mes.")
    if uf not in ESTADOS or not 1 <= ref.mes <= 12:
        raise ErroAPI("UF ou mês inválido.")
    return ref


def _banco(ref: Referencia):
    b = repo.banco(ref)
    if b is None:
        raise ErroAPI(f"A referência {ref.rotulo} não está disponível. Baixe-a primeiro.", 404)
    return b


def _parametros(d: dict | None) -> Parametros:
    campos = {f.name for f in fields(Parametros)}
    kw = {k: v for k, v in (d or {}).items() if k in campos and v is not None}
    for k in ("largura_m", "densidade_ca", "densidade_brita", "densidade_solo", "dmt_mistura_km", "dmt_insumos_km",
              "bdi_pct"):
        if k in kw:
            kw[k] = float(kw[k])
    kw["precos_ligante"] = {str(c).upper(): float(v) for c, v in (kw.get("precos_ligante") or {}).items()
                            if v not in (None, "") and float(v) > 0}
    if kw.get("tipo_rodovia", "P") not in TIPOS_RODOVIA:
        raise ErroAPI("tipo_rodovia deve ser P, RP ou LN.")
    return Parametros(**kw)


def _itens(lista) -> list[ItemCamada]:
    itens = []
    for n, it in enumerate(lista or [], start=1):
        try:
            itens.append(ItemCamada(
                camada=str(it.get("camada") or n), material=str(it.get("material") or ""),
                espessura_cm=float(it["espessura_cm"]), tipo=str(it.get("tipo") or ""),
                papel=str(it.get("papel") or ""), codigo=(str(it["codigo"]) if it.get("codigo") else None),
                largura_m=float(it.get("largura_m") or 7.0),
                densidade=float(it["densidade"]) if it.get("densidade") else None,
                incluir=bool(it.get("incluir", True)), tipo_medina=str(it.get("tipo_medina") or ""),
                nome=str(it.get("nome") or ""),
                teor_ligante_pct=float(it["teor_ligante_pct"]) if it.get("teor_ligante_pct") else None,
                densidade_medina=float(it["densidade_medina"]) if it.get("densidade_medina") else None))
        except (KeyError, TypeError, ValueError):
            raise ErroAPI(f"Camada {n}: espessura inválida.")
    return itens


def _resultado_json(res) -> dict:
    return {
        "referencia": res.referencia.rotulo,
        "linhas": res.linhas,
        "custo_direto": res.custo_direto,
        "bdi_pct": res.bdi_pct,
        "total": res.total,
        "por_m2": res.por_m2,
        "grupos": [{"grupo": g, "custo": v} for g, v in res.por_grupo().items()],
        "ligantes": [{"codigo": c, **v} for c, v in res.ligantes.items()],
        "avisos": res.avisos,
    }


# --------------------------------------------------------------------------- rotas

@app.get("/api/estados")
def estados():
    return jsonify(estados=[{"uf": uf, "nome": v[2]} for uf, v in sorted(ESTADOS.items())],
                   meses=MESES, meses_sicro=list(MESES_SICRO), rodovias=TIPOS_RODOVIA,
                   tipos=[{"tipo": t, "nome": NOMES_TIPO[t], "grupo_densidade": GRUPO_DENSIDADE.get(t)}
                          for t in TIPOS_ESCOLHA])


@app.post("/api/codigo")
def codigo():
    """Serviço do SICRO para um tipo de camada escolhido manualmente."""
    d = _corpo()
    ref = _ref(d.get("ref"))
    tipo = str(d.get("tipo") or "")
    if tipo not in TIPOS_ESCOLHA:
        raise ErroAPI("Tipo de camada inválido.")
    texto = " ".join(str(d.get(k) or "") for k in ("material", "faixa"))
    p = _parametros(d.get("parametros"))
    cod = codigo_para(tipo, str(d.get("papel") or "base"), texto, p)
    if cod and not _banco(ref).composicao(ref, cod):
        cod = None
    return jsonify(codigo=cod, tipo_nome=NOMES_TIPO[tipo], densidade=densidade_padrao(tipo, p))


@app.get("/api/referencias")
def referencias():
    return jsonify([{"uf": r.uf, "ano": r.ano, "mes": r.mes, "rotulo": r.rotulo, "fonte": f}
                    for r, f in repo.referencias()])


@app.post("/api/referencias")
def baixar_referencia():
    d = _corpo()
    ref = _ref(d)
    if repo.banco(ref) is not None:
        return jsonify(uf=ref.uf, ano=ref.ano, mes=ref.mes, rotulo=ref.rotulo, ja_existia=True)
    url = (d.get("url") or "").strip()
    if not url and ref.mes not in MESES_SICRO:
        raise ErroAPI("O SICRO é trimestral: escolha janeiro, abril, julho ou outubro.")
    # Sem URL informada, procura o arquivo na página do mês (.7z, .zip antigo ou versão revisada)
    url = url or descobrir_url(ref.uf, ref.ano, ref.mes)
    if not url.startswith("https://www.gov.br/dnit/"):
        raise ErroAPI("Por segurança, só são aceitos endereços do portal do DNIT (https://www.gov.br/dnit/...).")
    try:
        nova = repo.gravavel.baixar_e_importar(ref.uf, ref.ano, ref.mes, url=url)
    except ReferenciaIndisponivel as e:
        raise ErroAPI(str(e), 404)
    return jsonify(uf=nova.uf, ano=nova.ano, mes=nova.mes, rotulo=nova.rotulo, ja_existia=False)


@app.get("/api/servicos")
def servicos():
    ref = _ref(request.args)
    return jsonify(_banco(ref).buscar(ref, prefixo="4011"))


@app.post("/api/medina")
def medina():
    d = _corpo()
    try:
        conteudo = base64.b64decode(d.get("conteudo") or "", validate=True)
    except (binascii.Error, ValueError):
        raise ErroAPI("Conteúdo do arquivo inválido (esperado base64).")
    if not conteudo:
        raise ErroAPI("Arquivo vazio.")
    try:
        camadas = ler_medina(conteudo, d.get("nome") or "")
    except ValueError as e:
        raise ErroAPI(str(e), 422)
    return jsonify([{**asdict(c), "subleito": c.subleito} for c in camadas])


@app.post("/api/sugerir")
def sugerir():
    d = _corpo()
    ref = _ref(d.get("ref"))
    p = _parametros(d.get("parametros"))
    camadas = [Camada(str(c["numero"]), str(c.get("material") or ""), float(c["espessura_cm"]),
                      str(c.get("modulo") or ""), c.get("poisson"), str(c.get("tipo_medina") or ""),
                      str(c.get("nome") or ""), dict(c.get("propriedades") or {}), bool(c.get("eh_subleito")))
               for c in d.get("camadas") or []]
    itens, avisos = sugerir_itens(camadas, _banco(ref), ref, p)
    return jsonify(itens=[{**asdict(i), "tipo_nome": NOMES_TIPO.get(i.tipo, i.tipo)} for i in itens],
                   avisos=avisos)


@app.post("/api/orcar")
def orcar():
    d = _corpo()
    ref = _ref(d.get("ref"))
    res = calcular(_itens(d.get("itens")), _banco(ref), ref, _parametros(d.get("parametros")))
    return jsonify(_resultado_json(res))


@app.post("/api/xlsx")
def xlsx():
    d = _corpo()
    ref = _ref(d.get("ref"))
    itens, p = _itens(d.get("itens")), _parametros(d.get("parametros"))
    res = calcular(itens, _banco(ref), ref, p)
    buf = io.BytesIO()
    salvar_xlsx(res, itens, p, buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"orcamento_pavimento_{ref.uf}_{ref.mes:02d}-{ref.ano}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/saude")
def saude():
    return jsonify(ok=True, referencias=len(repo.referencias()))
