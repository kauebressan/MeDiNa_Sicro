"""Exportação do orçamento para planilha Excel (somente openpyxl, sem pandas)."""
from __future__ import annotations

import io
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .orcamento import NOMES_TIPO, TIPOS_RODOVIA, ItemCamada, Parametros, Resultado

COLUNAS_LINHAS = [
    ("grupo", "Grupo"), ("natureza", "Natureza"), ("codigo", "Código"), ("descricao", "Descrição"),
    ("unidade", "Unidade"), ("quantidade", "Quantidade por km"), ("custo_unitario", "Custo unitário (R$)"),
    ("custo_total", "Custo por km (R$)"), ("origem", "Origem do preço"),
]
_NUM = "#,##0.00"


def _aba(wb: Workbook, titulo: str, cabecalho: list[str], linhas: list[list], numericas: set[int] = frozenset(),
         primeira: bool = False):
    ws = wb.active if primeira else wb.create_sheet()
    ws.title = titulo
    ws.append(cabecalho)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E79")
    for linha in linhas:
        ws.append(linha)
    larguras = [len(str(h)) for h in cabecalho]
    for linha in linhas:
        for i, v in enumerate(linha):
            larguras[i] = max(larguras[i], min(len(f"{v:,.2f}" if isinstance(v, float) else str(v or "")), 80))
    for i, w in enumerate(larguras, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w + 2
        if i - 1 in numericas:
            for cel in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                cel[0].number_format = _NUM
    ws.freeze_panes = "A2"
    return ws


def salvar_xlsx(res: Resultado, itens: list[ItemCamada], p: Parametros, destino: str | Path | io.BytesIO):
    wb = Workbook()
    resumo = [
        ["Referência SICRO", res.referencia.rotulo],
        ["Largura pavimentada (m)", p.largura_m],
        ["Origem dos agregados", p.origem_agregado],
        ["Densidade padrão – britas, sem dado do MeDiNa (t/m³)", p.densidade_brita],
        ["Densidade padrão – solos / 1ª categoria, sem dado do MeDiNa (t/m³)", p.densidade_solo],
        ["DMT usina/jazida → pista (km)", p.dmt_mistura_km],
        ["DMT pedreira/areal/fornecedor → usina (km)", p.dmt_insumos_km],
        ["Tipo de via no transporte", TIPOS_RODOVIA[p.tipo_rodovia]],
        ["Custo direto por km (R$)", round(res.custo_direto, 2)],
        ["BDI (%)", p.bdi_pct],
        ["Custo total por km (R$)", round(res.total, 2)],
        ["Custo por m² (R$)", round(res.por_m2, 2)],
    ] + [["Aviso", a] for a in res.avisos]
    _aba(wb, "Resumo", ["Item", "Valor"], resumo, primeira=True)
    _aba(wb, "Orçamento por km", [t for _, t in COLUNAS_LINHAS],
         [[l[k] for k, _ in COLUNAS_LINHAS] for l in res.linhas], numericas={5, 6, 7})
    _aba(wb, "Camadas MeDiNa",
         ["Camada", "Tipo no MeDiNa", "Material no MeDiNa", "Espessura (cm)", "Tipo adotado", "Função",
          "Serviço SICRO", "Largura (m)", "Massa específica no MeDiNa (g/cm³)", "Densidade adotada (t/m³)",
          "Teor de ligante (%)", "Incluída"],
         [[i.camada, i.tipo_medina, i.nome or i.material, i.espessura_cm, NOMES_TIPO.get(i.tipo, i.tipo), i.papel,
           i.codigo, i.largura_m, i.densidade_medina, i.densidade, i.teor_ligante_pct, "sim" if i.incluir else "não"]
          for i in itens])
    _aba(wb, "Ligantes", ["Código", "Descrição", "Quantidade por km (t)", "Preço informado (R$/t)"],
         [[c, v["descricao"], v["quantidade"], v["preco"]] for c, v in res.ligantes.items()], numericas={2, 3})
    wb.save(destino)
