"""Interface local em Streamlit: custo por km de pavimento (MeDiNa + SICRO).

Execute com:  python -m streamlit run streamlit_app.py
(A versão para o Vercel é public/index.html + api/index.py.)
"""
from __future__ import annotations

import io
import datetime as dt

import pandas as pd
import streamlit as st

from pavcusto.exportar import COLUNAS_LINHAS, salvar_xlsx
from pavcusto.medina import Camada, ler_medina
from pavcusto.orcamento import NOMES_TIPO, TIPOS_RODOVIA, ItemCamada, Parametros, calcular, sugerir_itens
from pavcusto.sicro import ESTADOS, MESES, MESES_SICRO, BancoSICRO, Referencia, ReferenciaIndisponivel, url_sicro

st.set_page_config(page_title="Custo de pavimento por km – MeDiNa + SICRO", layout="wide")


def tabela_linhas(res) -> pd.DataFrame:
    return pd.DataFrame([[l[k] for k, _ in COLUNAS_LINHAS] for l in res.linhas],
                        columns=[t for _, t in COLUNAS_LINHAS])


def brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@st.cache_resource
def abrir_banco() -> BancoSICRO:
    return BancoSICRO()


banco = abrir_banco()

# ============================================================== barra lateral: banco SICRO
with st.sidebar:
    st.header("1. Data-base (SICRO)")
    refs = banco.referencias()
    ref: Referencia | None = None
    if refs:
        ref = st.selectbox("Referência do orçamento", refs, format_func=lambda r: r.rotulo)
    else:
        st.info("O banco ainda está vazio. Baixe uma referência abaixo.")

    with st.expander("Baixar nova referência do DNIT", expanded=not refs):
        ufs = sorted(ESTADOS)
        uf = st.selectbox("Estado", ufs, index=ufs.index("GO"), format_func=lambda u: f"{u} – {ESTADOS[u][2]}")
        c1, c2 = st.columns(2)
        hoje = dt.date.today()
        ano = c1.number_input("Ano", 2017, hoje.year + 1, 2026, step=1)
        mes = c2.selectbox("Mês (trimestral)", MESES_SICRO, index=2, format_func=lambda m: MESES[m - 1])
        url = st.text_input("URL do arquivo .7z", url_sicro(uf, int(ano), int(mes)),
                            help="Preenchida no padrão do portal do DNIT; altere se o arquivo estiver em outro endereço.")
        if st.button("Baixar e importar", type="primary"):
            barra = st.progress(0.0, "Baixando...")
            msg = st.empty()
            try:
                nova = banco.baixar_e_importar(
                    uf, int(ano), int(mes), url=url,
                    progresso=lambda f, t: barra.progress(min(f / t, 1.0) if t else 0.0,
                                                          f"Baixando {f / 1e6:.1f} MB"),
                    aviso=msg.info)
                msg.success(f"{nova.rotulo} importada.")
                st.rerun()
            except ReferenciaIndisponivel as e:
                msg.error(str(e))
            except Exception as e:  # noqa: BLE001
                msg.error(f"Falha ao baixar/importar: {e}")

    with st.expander("Importar arquivo .7z já baixado"):
        arq7z = st.file_uploader("Arquivo .7z do SICRO", type=["7z"])
        c1, c2, c3 = st.columns(3)
        uf_l = c1.selectbox("UF", sorted(ESTADOS), key="uf_l")
        ano_l = c2.number_input("Ano", 2017, 2100, 2026, key="ano_l")
        mes_l = c3.selectbox("Mês", MESES_SICRO, index=2, format_func=lambda m: MESES[m - 1], key="mes_l")
        if arq7z and st.button("Importar"):
            destino = banco.caminho.parent / "brutos" / arq7z.name
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(arq7z.getvalue())
            with st.spinner("Importando..."):
                banco.importar(destino, uf_l, int(ano_l), int(mes_l))
            st.rerun()

st.title("Custo por km de pavimento – MeDiNa + SICRO")
st.caption("Lê a estrutura dimensionada no MeDiNa, associa cada camada a um serviço do SICRO e "
           "calcula o custo de 1 km de pista. Os custos do SICRO são custos diretos (com FIC, sem BDI).")

if ref is None:
    st.stop()

# ============================================================== 2. arquivo do MeDiNa
st.header("2. Estrutura do pavimento (MeDiNa)")
arq = st.file_uploader("Relatório do MeDiNa (.html, .htm ou .pdf)", type=["html", "htm", "pdf"])
if arq is not None:
    chave = (arq.name, arq.size)
    if st.session_state.get("arquivo_lido") != chave:
        try:
            st.session_state.camadas = ler_medina(arq.getvalue(), arq.name)
            st.session_state.arquivo_lido = chave
            st.session_state.pop("editor_base", None)
        except Exception as e:  # noqa: BLE001
            st.error(f"Não consegui ler o arquivo: {e}")
            st.session_state.camadas = []
camadas: list[Camada] = st.session_state.get("camadas", [])
if not camadas:
    st.info("Envie o relatório do MeDiNa. Também é possível digitar as camadas na tabela abaixo.")

# ============================================================== 3. parâmetros
st.header("3. Parâmetros do orçamento")
c1, c2, c3, c4 = st.columns(4)
largura = c1.number_input("Largura pavimentada (m)", 1.0, 40.0, 7.0, 0.5)
origem = c2.radio("Agregados", ["produzida", "comercial"],
                  format_func=lambda o: "Areia extraída / brita produzida" if o == "produzida"
                  else "Areia e brita comerciais")
faixa = c3.selectbox("Faixa do CA (se o MeDiNa não informar)", list("ABCD"), index=2)
densidade = c4.number_input("Massa específica do CA (t/m³)", 2.0, 2.8, 2.40, 0.01)

c1, c2, c3, c4 = st.columns(4)
dmt_mist = c1.number_input("DMT usina/jazida → pista (km)", 0.0, 500.0, 0.0, 1.0)
dmt_ins = c2.number_input("DMT pedreira/areal/fornecedor → usina (km)", 0.0, 1000.0, 0.0, 1.0)
rodovia = c3.selectbox("Via do transporte", list(TIPOS_RODOVIA), format_func=TIPOS_RODOVIA.get)
bdi = c4.number_input("BDI (%)", 0.0, 60.0, 0.0, 0.5)

c1, c2, c3, c4 = st.columns(4)
imprimacao = c1.selectbox("Imprimação", ["asfalto_diluido", "emulsao"],
                          format_func=lambda x: "Asfalto diluído (CM-30)" if x == "asfalto_diluido"
                          else "Emulsão para imprimação")
inc_impr = c2.checkbox("Imprimação / pintura de ligação automáticas", True)
inc_cura = c3.checkbox("Cura de camadas cimentadas", True)
inc_reg = c4.checkbox("Regularização do subleito", True)

p = Parametros(largura_m=largura, origem_agregado=origem, faixa_ca=faixa, densidade_ca=densidade,
               imprimacao=imprimacao, incluir_imprimacao=inc_impr, incluir_pintura_ligacao=inc_impr,
               incluir_cura=inc_cura, incluir_regularizacao=inc_reg, dmt_mistura_km=dmt_mist,
               dmt_insumos_km=dmt_ins, tipo_rodovia=rodovia, bdi_pct=bdi,
               precos_ligante=st.session_state.setdefault("precos", banco.precos_informados()))

# ============================================================== 4. associação camada -> serviço
st.header("4. Serviços do SICRO por camada")
servicos = banco.buscar(ref, prefixo="4011")
opcoes = [f"{s['codigo']} – {s['descricao']} ({s['unidade']})" for s in servicos]
por_codigo = {o.split(" – ")[0]: o for o in opcoes}

itens_sug, avisos_sug = sugerir_itens(camadas, banco, ref, p)
base = pd.DataFrame([{
    "Incluir": True, "Camada": i.camada, "Material (MeDiNa)": i.material, "Tipo identificado": NOMES_TIPO[i.tipo],
    "Espessura (cm)": i.espessura_cm, "Serviço SICRO": por_codigo.get(i.codigo or "", None),
    "Largura (m)": i.largura_m, "Densidade (t/m³)": i.densidade,
} for i in itens_sug], columns=["Incluir", "Camada", "Material (MeDiNa)", "Tipo identificado", "Espessura (cm)",
                                 "Serviço SICRO", "Largura (m)", "Densidade (t/m³)"])
editado = st.data_editor(
    base, num_rows="dynamic", width="stretch", hide_index=True,
    key=f"editor_{ref.rotulo}_{st.session_state.get('arquivo_lido')}_{origem}_{faixa}_{largura}_{densidade}",
    column_config={
        "Serviço SICRO": st.column_config.SelectboxColumn(options=opcoes, width="large"),
        "Tipo identificado": st.column_config.TextColumn(disabled=True),
        "Espessura (cm)": st.column_config.NumberColumn(min_value=0.0, step=0.5, format="%.1f"),
        "Largura (m)": st.column_config.NumberColumn(min_value=0.0, step=0.1, format="%.2f"),
        "Densidade (t/m³)": st.column_config.NumberColumn(min_value=0.0, step=0.01, format="%.2f",
                                                          help="Usada só nos serviços medidos em tonelada (CA)."),
    })
st.caption("Camadas de cima para baixo. A densidade só é usada em serviços medidos em t. "
           "Imprimação, pintura de ligação, cura e regularização são acrescentadas conforme a sequência.")
for a in avisos_sug:
    st.warning(a)

def valor(v, padrao):
    return padrao if v is None or pd.isna(v) or v == "" else v


itens: list[ItemCamada] = []
for n, (_, r) in enumerate(editado.iterrows(), start=1):
    serv = r.get("Serviço SICRO")
    if pd.isna(r.get("Espessura (cm)")) or not isinstance(serv, str):
        continue
    itens.append(ItemCamada(str(valor(r["Camada"], n)), str(valor(r["Material (MeDiNa)"], "")),
                            float(r["Espessura (cm)"]), "", "", serv.split(" – ")[0],
                            float(valor(r["Largura (m)"], largura)), float(valor(r["Densidade (t/m³)"], densidade)),
                            bool(valor(r["Incluir"], True))))

if not itens:
    st.stop()

# ============================================================== 5. ligantes
res = calcular(itens, banco, ref, p)
if res.ligantes:
    st.header("5. Preço dos ligantes asfálticos")
    st.caption("O SICRO informa a quantidade de ligante de cada serviço, mas não publica o preço (vem da ANP / "
               "tabela de preços de materiais asfálticos do DNIT). Informe o preço posto na obra em R$/t.")
    cols = st.columns(min(len(res.ligantes), 4))
    novos = {}
    for i, (cod, info) in enumerate(res.ligantes.items()):
        novos[cod] = cols[i % len(cols)].number_input(
            f"{cod} – {info['descricao']} (R$/t)", 0.0, 50000.0, float(p.precos_ligante.get(cod) or 0.0), 50.0,
            key=f"preco_{cod}", help=f"Quantidade por km: {info['quantidade']:.2f} t")
    if novos != {c: p.precos_ligante.get(c) or 0.0 for c in novos}:
        st.session_state.precos.update(novos)
        banco.salvar_precos(novos)
        st.rerun()

# ============================================================== 6. resultado
st.header("6. Resultado por km")
m1, m2, m3 = st.columns(3)
m1.metric("Custo direto por km", brl(res.custo_direto))
m2.metric(f"Custo por km com BDI ({bdi:g}%)", brl(res.total))
m3.metric("Custo por m²", brl(res.por_m2))

grupos = pd.DataFrame([{"Grupo": g, "Custo por km (R$)": v} for g, v in res.por_grupo().items()])
grupos["Participação"] = 100 * grupos["Custo por km (R$)"] / max(res.custo_direto, 1e-9)
st.dataframe(grupos, hide_index=True, width="stretch",
             column_config={"Custo por km (R$)": st.column_config.NumberColumn(format="%.2f"),
                            "Participação": st.column_config.ProgressColumn(format="%.1f%%", min_value=0,
                                                                            max_value=100)})
with st.expander("Orçamento detalhado", expanded=True):
    st.dataframe(tabela_linhas(res), hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.2f")
                                for c in ("Quantidade por km", "Custo unitário (R$)", "Custo por km (R$)")})
for a in res.avisos:
    st.warning(a)

buf = io.BytesIO()
salvar_xlsx(res, itens, p, buf)
st.download_button("Baixar orçamento (.xlsx)", buf.getvalue(),
                   file_name=f"orcamento_pavimento_{ref.uf}_{ref.mes:02d}-{ref.ano}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
