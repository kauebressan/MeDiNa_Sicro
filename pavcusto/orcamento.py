"""Associação das camadas do MeDiNa a serviços do SICRO e cálculo do custo por km.

Quantidades para 1 km de pista, com largura L (m) e espessura e (m):

* serviços em m³ (bases, sub-bases, reforço): e · L · 1000
* serviços em t (concreto asfáltico):          e · L · 1000 · densidade
* serviços em m² (TS, imprimação, pintura...): L · 1000

Além do custo unitário do serviço (que no SICRO é custo direto, já com FIC),
o cálculo percorre a composição analítica para levantar:

* materiais sem preço no SICRO (ligantes asfálticos: CAP, emulsões, CM-30).
  O SICRO informa a quantidade, mas o preço vem da ANP/DNIT e deve ser
  informado pelo usuário (R$/t);
* momentos de transporte (t por unidade do serviço), que dependem da DMT
  do projeto e por isso não entram no custo unitário publicado.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .medina import Camada, normalizar, numero_br
from .sicro import TKM_PADRAO, BancoSICRO, Referencia

# ----------------------------------------------------------------------------- catálogo
# Códigos de serviço do SICRO (iguais em todas as UFs). Pares: (comercial, produzida)
CA_FAIXAS = {
    "CA": {"A": ("4011454", "4011453"), "B": ("4011459", "4011458"),
           "C": ("4011463", "4011462"), "D": ("4011495", "4011496")},
    "CA_POLIMERO": {"A": ("4011457", "4011456"), "B": ("4011461", "4011460"), "C": ("4011466", "4011465")},
    "CA_BORRACHA": {"A": ("4011469", "4011473"), "B": ("4011470", "4011474"), "C": ("4011471", "4011475")},
}
SERVICOS = {
    "TSS": ("4011358", "4011357"),
    "TSD": ("4011370", "4011369"),
    "TST": ("4011382", "4011381"),
    "MICRO": ("4011410", "4011409"),
    "BGS": ("4011276", "4011275"),
    "BGTC": ("4011278", "4011277"),
    "CCR": ("4011214", "4011213"),
    "MACADAME_SECO": ("4011279", "4011280"),
    "MACADAME_HIDRAULICO": ("4011282", "4011281"),
    "SOLO_BRITA": ("4011320", "4011321"),
    "SOLO_CIMENTO": ("4011315", "4011315"),
}
POR_PAPEL = {
    "SOLO_MELHORADO_CIMENTO": {"base": "4011287", "sub-base": "4011300", "reforco": "4011300"},
    "SOLO_CAL": {"base": "4011305", "sub-base": "4011306", "reforco": "4011304"},
    "SOLO": {"base": "4011219", "sub-base": "4011227", "reforco": "4011211"},
    "REFORCO": {"base": "4011211", "sub-base": "4011211", "reforco": "4011211"},
}
AUX = {
    "imprimacao_asfalto_diluido": "4011351",
    "imprimacao_emulsao": "4011352",
    "pintura_ligacao": "4011353",
    "regularizacao": "4011209",
    "cura": "4011539",
}
REVESTIMENTOS = {"CA", "CA_POLIMERO", "CA_BORRACHA", "TSS", "TSD", "TST", "MICRO"}
NOMES_TIPO = {
    "CA": "Concreto asfáltico", "CA_POLIMERO": "Concreto asfáltico com polímero",
    "CA_BORRACHA": "Concreto asfáltico com borracha", "TSS": "Tratamento superficial simples",
    "TSD": "Tratamento superficial duplo", "TST": "Tratamento superficial triplo",
    "MICRO": "Microrrevestimento", "BGS": "Brita graduada simples", "BGTC": "Brita graduada tratada com cimento",
    "CCR": "Concreto compactado com rolo", "MACADAME_SECO": "Macadame seco",
    "MACADAME_HIDRAULICO": "Macadame hidráulico", "SOLO_BRITA": "Solo-brita", "SOLO_CIMENTO": "Solo-cimento",
    "SOLO_MELHORADO_CIMENTO": "Solo melhorado com cimento", "SOLO_CAL": "Solo-cal",
    "SOLO": "Solo estabilizado granulometricamente", "REFORCO": "Reforço do subleito (solo de jazida)",
    "SUBLEITO": "Subleito", "DESCONHECIDO": "Não identificado",
}
# Tipos que o usuário pode escolher manualmente para uma camada
TIPOS_ESCOLHA = ["CA", "CA_POLIMERO", "CA_BORRACHA", "TSS", "TSD", "TST", "MICRO", "BGS", "BGTC", "MACADAME_SECO",
                 "MACADAME_HIDRAULICO", "SOLO_BRITA", "SOLO_CIMENTO", "SOLO_MELHORADO_CIMENTO", "SOLO_CAL", "CCR",
                 "SOLO", "REFORCO"]
# Grupos para a densidade padrão (t/m³) usada no transporte e, no CA, na tonelagem
GRUPO_DENSIDADE = {
    **{t: "ca" for t in ("CA", "CA_POLIMERO", "CA_BORRACHA")},
    **{t: "brita" for t in ("BGS", "BGTC", "MACADAME_SECO", "MACADAME_HIDRAULICO", "CCR")},
    **{t: "solo" for t in ("SOLO", "REFORCO", "SOLO_CIMENTO", "SOLO_MELHORADO_CIMENTO", "SOLO_CAL", "SOLO_BRITA")},
}
CUSTO_TKM = {"LN": "cod_ln", "RP": "cod_rp", "P": "cod_p"}
TIPOS_RODOVIA = {"P": "Pavimentada", "RP": "Revestimento primário", "LN": "Leito natural"}


def classificar(texto: str) -> str:
    """Identifica o tipo de camada a partir do nome do material no MeDiNa."""
    t = normalizar(texto)
    if "SUBLEITO" in t:
        return "SUBLEITO"
    if "MICRORREVEST" in t:
        return "MICRO"
    if "TRATAMENTO SUPERFICIAL" in t or re.search(r"\bTS[SDT]\b", t):
        if "TRIPLO" in t or re.search(r"\bTST\b", t):
            return "TST"
        if "SIMPLES" in t or re.search(r"\bTSS\b", t):
            return "TSS"
        return "TSD"
    if "BGTC" in t or ("BRITA GRADUADA" in t and "CIMENTO" in t):
        return "BGTC"
    if re.search(r"CONCRETO ASFALTICO|CBUQ|MISTURA ASFALTICA|REVESTIMENTO ASFALTICO|ASFALTO[- ]BORRACHA|"
                 r"\bCA\b|\bSMA\b", t):
        if "BORRACHA" in t:
            return "CA_BORRACHA"
        if "POLIMERO" in t or re.search(r"\d{2,3}/\d{2,3}-E\b", t):
            return "CA_POLIMERO"
        return "CA"
    if "CCR" in t or "COMPACTADO COM ROLO" in t:
        return "CCR"
    if re.search(r"SOLO[- ]?CIMENTO", t):
        return "SOLO_CIMENTO"
    if "SOLO" in t and "CIMENTO" in t:
        return "SOLO_MELHORADO_CIMENTO"
    if "SOLO" in t and re.search(r"\bCAL\b", t):
        return "SOLO_CAL"
    if "MACADAME" in t:
        return "MACADAME_HIDRAULICO" if "HIDRAULICO" in t else "MACADAME_SECO"
    if re.search(r"SOLO[- ]?BRITA", t):
        return "SOLO_BRITA"
    if re.search(r"BRITA GRADUADA|\bBGS\b|\bBG\b|BRITA CORRIDA", t):
        return "BGS"
    if "ESTABILIZAD" in t and "QUIMICAMENTE" in t:
        return "SOLO_CIMENTO"
    if re.search(r"SOLO|LATERIT|ARGILOS|SILTOS|ARENOS", t):
        return "SOLO"
    if "GRANULAR" in t:
        return "BGS"
    return "DESCONHECIDO"


def faixa_ca(texto: str, padrao: str = "C") -> str:
    t = normalizar(texto)
    m = re.search(r"FAIXA\s*([ABCD])\b", t)
    if m:
        return m.group(1)
    for faixa, padr in (("D", r"9[.,]5"), ("C", r"12[.,]5"), ("B", r"\b19\b"), ("A", r"\b25\b")):
        if re.search(padr, t):
            return faixa
    return padrao


def familia(descricao: str) -> str:
    """Família construtiva de um serviço do SICRO, a partir da descrição."""
    d = normalizar(descricao)
    if any(k in d for k in ("TRATAMENTO SUPERFICIAL", "MICRORREVESTIMENTO", "LAMA ASFALTICA")):
        return "ts"
    if any(k in d for k in ("CONCRETO ASFALTICO", "PRE-MISTURADO", "AREIA ASFALTO", "MACADAME BETUMINOSO",
                            "MICRO PRE-MISTURADO")):
        return "asfaltico"
    if any(k in d for k in ("CIMENTO", "SOLO-CAL", " CAL ", "CONCRETO")):
        return "cimentado"
    return "granular"


def _unidade(u: str) -> str:
    u = (u or "").strip().lower()
    return {"m³": "m3", "m3": "m3", "m²": "m2", "m2": "m2", "t": "t"}.get(u, u)


# ----------------------------------------------------------------------------- estruturas

@dataclass
class Parametros:
    largura_m: float = 7.0                 # largura pavimentada (pista)
    origem_agregado: str = "produzida"     # "produzida" (areia extraída/brita produzida) ou "comercial"
    faixa_ca: str = "C"                    # faixa padrão do CA quando o MeDiNa não informa
    densidade_ca: float = 2.40             # t/m³ (massa específica da mistura compactada)
    densidade_brita: float = 1.5           # t/m³ – britas, se o MeDiNa não informar a massa específica
    densidade_solo: float = 1.3            # t/m³ – solos / 1ª categoria, se o MeDiNa não informar
    imprimacao: str = "asfalto_diluido"    # ou "emulsao"
    incluir_imprimacao: bool = True
    incluir_pintura_ligacao: bool = True
    incluir_cura: bool = True
    incluir_regularizacao: bool = True
    dmt_mistura_km: float = 0.0            # usina / jazida -> pista
    dmt_insumos_km: float = 0.0            # pedreira, areal ou fornecedor -> usina
    tipo_rodovia: str = "P"                # rodovia por onde se transporta: P, RP ou LN
    precos_ligante: dict[str, float] = field(default_factory=dict)  # R$/t por código de material
    bdi_pct: float = 0.0


@dataclass
class ItemCamada:
    camada: str
    material: str
    espessura_cm: float
    tipo: str
    papel: str
    codigo: str | None
    largura_m: float
    densidade: float | None                # t/m³: tonelagem do CA e transporte dos serviços em m³
    incluir: bool = True
    tipo_medina: str = ""                  # tipo de camada informado pelo MeDiNa
    nome: str = ""                         # nome do material no MeDiNa
    teor_ligante_pct: float | None = None  # teor de projeto (MeDiNa); None = teor da composição do SICRO
    densidade_medina: float | None = None  # massa específica (g/cm³ = t/m³) informada no MeDiNa


@dataclass
class Resultado:
    referencia: Referencia
    linhas: list[dict]
    custo_direto: float
    bdi_pct: float
    avisos: list[str]
    ligantes: dict[str, dict]   # código -> {descricao, quantidade_t, preco}
    largura_m: float

    @property
    def total(self) -> float:
        return self.custo_direto * (1 + self.bdi_pct / 100)

    @property
    def por_m2(self) -> float:
        return self.total / (self.largura_m * 1000) if self.largura_m else 0.0

    def por_grupo(self) -> dict[str, float]:
        g: dict[str, float] = {}
        for l in self.linhas:
            g[l["grupo"]] = g.get(l["grupo"], 0.0) + l["custo_total"]
        return g


# ----------------------------------------------------------------------------- sugestão

def fmt_br(v: float, casas: int | None = None) -> str:
    """Número no formato brasileiro (vírgula decimal, ponto de milhar)."""
    s = f"{v:,.{casas}f}" if casas is not None else f"{v:,g}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def densidade_padrao(tipo: str, p: Parametros) -> float | None:
    """Densidade inicial da camada; None para serviços medidos em m² (TS, micro)."""
    grupo = GRUPO_DENSIDADE.get(tipo)
    return {"ca": p.densidade_ca, "brita": p.densidade_brita, "solo": p.densidade_solo}.get(grupo)


def papel_da_posicao(tipo: str, n_inferiores: int) -> str:
    if tipo in REVESTIMENTOS:
        return "revestimento"
    return ("base", "sub-base")[n_inferiores] if n_inferiores < 2 else "reforco"


def codigo_para(tipo: str, papel: str, texto: str, p: Parametros) -> str | None:
    """Serviço do SICRO para um tipo de camada (catálogo em CA_FAIXAS, SERVICOS e POR_PAPEL)."""
    idx = 1 if p.origem_agregado == "produzida" else 0
    if tipo in CA_FAIXAS:
        faixas = CA_FAIXAS[tipo]
        return (faixas.get(faixa_ca(texto, p.faixa_ca)) or faixas["C"])[idx]
    if tipo in SERVICOS:
        return SERVICOS[tipo][idx]
    if tipo in POR_PAPEL:
        return POR_PAPEL[tipo].get(papel) or POR_PAPEL[tipo]["base"]
    return None


def sugerir_itens(camadas: list[Camada], banco: BancoSICRO, ref: Referencia,
                  p: Parametros) -> tuple[list[ItemCamada], list[str]]:
    """Propõe um serviço do SICRO para cada camada lida do MeDiNa."""
    itens, avisos = [], []
    n_inferiores = 0
    for c in camadas:
        if c.subleito:
            continue
        props = c.propriedades or {}
        texto = " ".join(x for x in (c.material, props.get("descricao", ""), props.get("faixa", "")) if x)
        tipo = classificar(texto)
        papel = papel_da_posicao(tipo, n_inferiores)
        if papel != "revestimento":
            n_inferiores += 1
        codigo = codigo_para(tipo, papel, texto, p)
        if codigo and not banco.composicao(ref, codigo):
            avisos.append(f"Camada {c.numero}: serviço {codigo} não existe na referência {ref.rotulo}.")
            codigo = None
        if not codigo:
            avisos.append(f"Camada {c.numero} ({c.material}): escolha manualmente o tipo de camada ou o serviço.")
        if c.espessura_cm <= 0:
            avisos.append(f"Camada {c.numero}: espessura nula no MeDiNa.")

        # Densidade: massa específica do material no MeDiNa (g/cm³ = t/m³); sem ela, o padrão do grupo
        me = numero_br(props.get("massa_especifica", ""))
        me = me if me and 1.0 <= me <= 3.5 else None
        densidade, teor = densidade_padrao(tipo, p), None
        if densidade is not None and me:
            densidade = me
        if tipo in CA_FAIXAS:
            teor = numero_br(props.get("teor_asfalto", "")) or None
            cap = props.get("tipo_cap", "")
            if cap and not re.search(r"50/70", cap) and tipo == "CA":
                avisos.append(f"Camada {c.numero}: o MeDiNa indica {cap}; a composição do SICRO usa CAP 50/70. "
                              "Informe no preço do ligante o valor do CAP de projeto.")
        itens.append(ItemCamada(c.numero, c.material, c.espessura_cm, tipo, papel, codigo,
                                p.largura_m, densidade, True, c.tipo_medina, c.nome, teor, me))
    return itens, avisos


# ----------------------------------------------------------------------------- cálculo

def _explodir(banco: BancoSICRO, ref: Referencia, codigo: str, fator: float, nivel: int = 0,
              visitados: tuple = ()) -> tuple[dict, list]:
    """Percorre a composição e suas atividades auxiliares.

    Devolve (materiais sem preço {código: [descrição, quantidade]},
             lista de transportes [(nivel, item, quantidade_t, codigos tkm)]).
    """
    sem_preco: dict[str, list] = {}
    transportes: list = []
    if nivel > 6 or codigo in visitados:
        return sem_preco, transportes
    for m in banco.materiais_da(ref, codigo):
        if not m["preco"]:
            atual = sem_preco.setdefault(m["codigo"], [m["descricao"], 0.0, m["unidade"]])
            atual[1] += m["quantidade"] * fator
    for t in banco.transportes_da(ref, codigo):
        transportes.append((nivel, t, t["quantidade"] * fator))
    for a in banco.auxiliares_da(ref, codigo):
        sp, tr = _explodir(banco, ref, a["codigo"], fator * a["quantidade"], nivel + 1, visitados + (codigo,))
        for k, v in sp.items():
            atual = sem_preco.setdefault(k, [v[0], 0.0, v[2]])
            atual[1] += v[1]
        transportes.extend(tr)
    return sem_preco, transportes


def _linhas_servico(banco: BancoSICRO, ref: Referencia, p: Parametros, camada: str, grupo: str,
                    codigo: str, quantidade: float, ligantes: dict, avisos: list,
                    teor_pct: float | None = None, densidade_transporte: float | None = None) -> list[dict]:
    comp = banco.composicao(ref, codigo)
    if not comp:
        avisos.append(f"Serviço {codigo} não encontrado em {ref.rotulo}.")
        return []
    custo = comp["custo"] or 0.0
    linhas = [dict(camada=camada, grupo=grupo, natureza="Execução", codigo=codigo, descricao=comp["descricao"],
                   unidade=comp["unidade"], quantidade=quantidade, custo_unitario=custo,
                   custo_total=quantidade * custo, origem="SICRO")]
    sem_preco, transportes = _explodir(banco, ref, codigo, quantidade)

    # Ligantes e demais materiais sem preço no SICRO
    for cod, (desc, qtd, un) in sem_preco.items():
        nota = ""
        # Teor de projeto (MeDiNa) no lugar do teor da composição do SICRO, para misturas medidas em t
        if (teor_pct and _unidade(comp["unidade"]) == "t" and _unidade(un) == "t"
                and normalizar(desc).startswith("CIMENTO ASFALTICO")):
            qtd = quantidade * teor_pct / 100
            nota = f" – teor de projeto {fmt_br(teor_pct)}%"
        preco = p.precos_ligante.get(cod)
        info = ligantes.setdefault(cod, {"descricao": desc, "quantidade": 0.0, "unidade": un, "preco": preco})
        info["quantidade"] += qtd
        linhas.append(dict(camada=camada, grupo=grupo, natureza="Material sem preço no SICRO", codigo=cod,
                           descricao=desc + nota, unidade=un, quantidade=qtd, custo_unitario=preco or 0.0,
                           custo_total=qtd * (preco or 0.0),
                           origem="Preço informado" if preco else "PREÇO NÃO INFORMADO"))

    # Momentos de transporte
    campo = CUSTO_TKM[p.tipo_rodovia]
    nota_dens = ""
    if densidade_transporte and _unidade(comp["unidade"]) == "m3":
        # Tonelagem do material levado à pista = volume x densidade da camada (informada pelo usuário),
        # no lugar do coeficiente do SICRO; mantém a proporção entre os itens de transporte do SICRO.
        alvo = quantidade * densidade_transporte
        nivel0 = sum(q for n, _t, q in transportes if n == 0)
        if nivel0 > 0:
            transportes = [(n, t, q * alvo / nivel0 if n == 0 else q) for n, t, q in transportes]
        else:
            transportes = [(0, {"codigo": "", "cod_ln": TKM_PADRAO["LN"], "cod_rp": TKM_PADRAO["RP"],
                                "cod_p": TKM_PADRAO["P"]}, alvo)] + transportes
        nota_dens = f" ({fmt_br(alvo, 0)} t; densidade {fmt_br(densidade_transporte)} t/m³)"
    acum = {"mistura": [0.0, 0.0], "insumos": [0.0, 0.0]}   # [tkm, custo]
    for nivel, t, qtd_t in transportes:
        # nível 0: o próprio serviço recebe o material (usina/jazida -> pista);
        # níveis internos: insumos levados à usina (pedreira, areal, fornecedor).
        cat = "mistura" if nivel == 0 else "insumos"
        dmt = p.dmt_insumos_km if cat == "insumos" else p.dmt_mistura_km
        if dmt <= 0:
            continue
        ctkm = banco.composicao(ref, t[campo]) if t[campo] else None
        tkm = qtd_t * dmt
        acum[cat][0] += tkm
        acum[cat][1] += tkm * ((ctkm or {}).get("custo") or 0.0)
    rotulos = {"mistura": "Transporte de mistura/material (usina ou jazida → pista)",
               "insumos": "Transporte de insumos (pedreira, areal ou fornecedor → usina)"}
    for cat, (tkm, total) in acum.items():
        if tkm > 0:
            linhas.append(dict(camada=camada, grupo=grupo, natureza="Transporte", codigo="",
                               descricao=f"{rotulos[cat]} – {TIPOS_RODOVIA[p.tipo_rodovia].lower()}"
                                         + (nota_dens if cat == "mistura" else ""),
                               unidade="tkm", quantidade=tkm, custo_unitario=total / tkm,
                               custo_total=total, origem="SICRO (momento de transporte)"))
    return linhas


def quantidade_por_km(unidade: str, espessura_cm: float, largura_m: float, densidade: float) -> float:
    u = _unidade(unidade)
    if u == "m3":
        return espessura_cm / 100 * largura_m * 1000
    if u == "t":
        return espessura_cm / 100 * largura_m * 1000 * densidade
    if u == "m2":
        return largura_m * 1000
    raise ValueError(f"Unidade '{unidade}' não suportada para camada de pavimento.")


def calcular(itens: list[ItemCamada], banco: BancoSICRO, ref: Referencia, p: Parametros) -> Resultado:
    """Calcula o custo de 1 km de pavimento com as camadas indicadas."""
    avisos: list[str] = []
    linhas: list[dict] = []
    ligantes: dict[str, dict] = {}
    if not banco.tem_analitico(ref):
        avisos.append("A referência foi importada sem o relatório analítico: ligantes e transportes não "
                      "foram levantados.")
    validos = []
    for it in itens:
        if not it.incluir or not it.codigo:
            continue
        comp = banco.composicao(ref, it.codigo)
        if not comp:
            avisos.append(f"Camada {it.camada}: serviço {it.codigo} não existe em {ref.rotulo}.")
            continue
        validos.append((it, comp, familia(comp["descricao"])))

    for it, comp, _fam in validos:
        qtd = quantidade_por_km(comp["unidade"], it.espessura_cm, it.largura_m, it.densidade or p.densidade_ca)
        grupo = f"Camada {it.camada} – {fmt_br(it.espessura_cm)} cm"
        linhas += _linhas_servico(banco, ref, p, it.camada, grupo, it.codigo, qtd, ligantes, avisos,
                                  it.teor_ligante_pct, it.densidade)

    # Serviços complementares definidos pela sequência das camadas
    for (sup, _c1, f_sup), (inf, _c2, f_inf) in zip(validos, validos[1:]):
        if f_sup in ("asfaltico", "ts") and f_inf == "asfaltico" and p.incluir_pintura_ligacao:
            linhas += _linhas_servico(banco, ref, p, f"{sup.camada}/{inf.camada}", "Pintura de ligação",
                                      AUX["pintura_ligacao"], sup.largura_m * 1000, ligantes, avisos)
        elif f_sup in ("asfaltico", "ts") and f_inf in ("granular", "cimentado") and p.incluir_imprimacao:
            linhas += _linhas_servico(banco, ref, p, inf.camada, "Imprimação", AUX[f"imprimacao_{p.imprimacao}"],
                                      inf.largura_m * 1000, ligantes, avisos)
    if p.incluir_cura:
        for it, _c, f in validos:
            if f == "cimentado":
                linhas += _linhas_servico(banco, ref, p, it.camada, "Cura de camada cimentada", AUX["cura"],
                                          it.largura_m * 1000, ligantes, avisos)
    if p.incluir_regularizacao and validos:
        base = validos[-1][0]
        linhas += _linhas_servico(banco, ref, p, "SL", "Regularização do subleito", AUX["regularizacao"],
                                  base.largura_m * 1000, ligantes, avisos)

    faltando = [f"{c} ({v['descricao']})" for c, v in ligantes.items() if not v["preco"]]
    if faltando:
        avisos.append("Sem preço informado (o SICRO não publica preço de ligante asfáltico): "
                      + "; ".join(faltando) + ". O custo desses materiais ficou zerado.")
    if p.dmt_mistura_km <= 0 and p.dmt_insumos_km <= 0:
        avisos.append("DMT igual a zero: os momentos de transporte não foram incluídos.")
    avisos.append("Não incluído: transporte dos ligantes asfálticos, mobilização, canteiro, terraplenagem, "
                  "drenagem e sinalização.")
    total = sum(l["custo_total"] for l in linhas)
    return Resultado(ref, linhas, total, p.bdi_pct, avisos, ligantes, p.largura_m)
