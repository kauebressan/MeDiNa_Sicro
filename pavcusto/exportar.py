"""Exportação do orçamento para planilha Excel."""
from __future__ import annotations

import io
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from .orcamento import NOMES_TIPO, TIPOS_RODOVIA, ItemCamada, Parametros, Resultado


def tabela_linhas(res: Resultado) -> pd.DataFrame:
    df = pd.DataFrame(res.linhas, columns=["grupo", "natureza", "codigo", "descricao", "unidade",
                                           "quantidade", "custo_unitario", "custo_total", "origem"])
    return df.rename(columns={"grupo": "Grupo", "natureza": "Natureza", "codigo": "Código",
                              "descricao": "Descrição", "unidade": "Unidade", "quantidade": "Quantidade por km",
                              "custo_unitario": "Custo unitário (R$)", "custo_total": "Custo por km (R$)",
                              "origem": "Origem do preço"})


def salvar_xlsx(res: Resultado, itens: list[ItemCamada], p: Parametros, destino: str | Path | io.BytesIO):
    resumo = pd.DataFrame([
        ("Referência SICRO", res.referencia.rotulo),
        ("Largura pavimentada (m)", p.largura_m),
        ("Origem dos agregados", p.origem_agregado),
        ("DMT usina/jazida → pista (km)", p.dmt_mistura_km),
        ("DMT pedreira/areal/fornecedor → usina (km)", p.dmt_insumos_km),
        ("Tipo de via no transporte", TIPOS_RODOVIA[p.tipo_rodovia]),
        ("Custo direto por km (R$)", round(res.custo_direto, 2)),
        ("BDI (%)", p.bdi_pct),
        ("Custo total por km (R$)", round(res.total, 2)),
        ("Custo por m² (R$)", round(res.por_m2, 2)),
    ] + [("Aviso", a) for a in res.avisos], columns=["Item", "Valor"])
    camadas = pd.DataFrame([{**asdict(i), "tipo": NOMES_TIPO.get(i.tipo, i.tipo)} for i in itens])
    ligantes = pd.DataFrame([{"Código": c, "Descrição": v["descricao"], "Quantidade por km (t)": v["quantidade"],
                              "Preço informado (R$/t)": v["preco"]} for c, v in res.ligantes.items()])
    with pd.ExcelWriter(destino, engine="openpyxl") as w:
        resumo.to_excel(w, sheet_name="Resumo", index=False)
        tabela_linhas(res).to_excel(w, sheet_name="Orçamento por km", index=False)
        camadas.to_excel(w, sheet_name="Camadas MeDiNa", index=False)
        ligantes.to_excel(w, sheet_name="Ligantes", index=False)
