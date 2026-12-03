"""Linha de comando.

Exemplos::

    python -m pavcusto baixar --uf GO --ano 2026 --mes 7
    python -m pavcusto referencias
    python -m pavcusto orcar --medina relatorio.html --uf GO --ano 2026 --mes 7 \\
        --largura 7 --dmt-mistura 20 --dmt-insumos 50 --preco M1943=4200 --preco M0104=5800
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .exportar import salvar_xlsx
from .medina import ler_medina
from .orcamento import NOMES_TIPO, Parametros, calcular, sugerir_itens
from .medina import numero_br
from .orcamento import fmt_br
from .sicro import (DIR_EMBUTIDOS, ESTADOS, MESES_SICRO, BancoSICRO, Referencia, ReferenciaIndisponivel,
                    descobrir_url)


def _brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _float_br(s: str) -> float:
    """Aceita vírgula decimal na linha de comando (ex.: 7,5)."""
    v = numero_br(s)
    if v is None:
        raise argparse.ArgumentTypeError(f"número inválido: {s}")
    return v


def _progresso(feito: int, total: int) -> None:
    if total:
        print(f"\r  baixado {feito / 1e6:5.1f} de {total / 1e6:.1f} MB", end="\n" if feito >= total else "",
              flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pavcusto", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="caminho do banco SQLite (padrão: dados/sicro.db)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def ref_args(s):
        s.add_argument("--uf", required=True, choices=sorted(ESTADOS))
        s.add_argument("--ano", type=int, required=True)
        s.add_argument("--mes", type=int, required=True, choices=MESES_SICRO, metavar="{1,4,7,10}",
                       help="mês da referência (o SICRO é trimestral: 1, 4, 7 ou 10)")

    s = sub.add_parser("baixar", help="baixa a referência do SICRO e importa no banco")
    ref_args(s)
    s.add_argument("--url", help="URL do .7z, se diferente do padrão do portal")
    s = sub.add_parser("importar", help="importa um .7z do SICRO já baixado")
    ref_args(s)
    s.add_argument("--arquivo", required=True)
    sub.add_parser("referencias", help="lista as referências do banco")
    s = sub.add_parser("exportar-web", help="grava a referência em dados_web/ para embutir no deploy (Vercel)")
    ref_args(s)
    s = sub.add_parser("baixar-todas", help="baixa a mesma referência para todos os estados (e exporta para a web)")
    s.add_argument("--ano", type=int, required=True)
    s.add_argument("--mes", type=int, required=True, choices=MESES_SICRO, metavar="{1,4,7,10}")
    s.add_argument("--ufs", nargs="*", choices=sorted(ESTADOS), help="só estes estados (padrão: todos)")
    s.add_argument("--sem-exportar", action="store_true", help="não gravar em dados_web/")
    s.add_argument("--tentativas", type=int, default=3)

    s = sub.add_parser("orcar", help="custo por km da estrutura do MeDiNa")
    ref_args(s)
    s.add_argument("--medina", required=True, help="relatório do MeDiNa (.html ou .pdf)")
    s.add_argument("--largura", type=_float_br, default=7.0, help="largura pavimentada, m (padrão 7,0)")
    s.add_argument("--origem", choices=["produzida", "comercial"], default="produzida",
                   help="agregados produzidos/extraídos ou comerciais")
    s.add_argument("--faixa", choices=list("ABCD"), default="C", help="faixa do CA se o MeDiNa não informar")
    s.add_argument("--densidade", type=_float_br, default=2.40,
                   help="massa específica do CA, t/m³ (se o MeDiNa não informar)")
    s.add_argument("--densidade-brita", type=_float_br, default=1.5,
                   help="britas, t/m³ (se o MeDiNa não informar a massa específica)")
    s.add_argument("--densidade-solo", type=_float_br, default=1.3,
                   help="solos / 1ª categoria, t/m³ (se o MeDiNa não informar a massa específica)")
    s.add_argument("--imprimacao", choices=["asfalto_diluido", "emulsao"], default="asfalto_diluido")
    s.add_argument("--dmt-mistura", type=_float_br, default=0.0, help="DMT usina/jazida → pista, km")
    s.add_argument("--dmt-insumos", type=_float_br, default=0.0, help="DMT pedreira/areal/fornecedor → usina, km")
    s.add_argument("--rodovia", choices=["P", "RP", "LN"], default="P", help="tipo de via do transporte")
    s.add_argument("--preco", action="append", default=[], metavar="CODIGO=R$/t",
                   help="preço de material sem preço no SICRO (ex.: M1943=4200)")
    s.add_argument("--bdi", type=_float_br, default=0.0, help="BDI, %%")
    s.add_argument("--sem-regularizacao", action="store_true")
    s.add_argument("--xlsx", help="salva o orçamento numa planilha")

    a = ap.parse_args(argv)
    banco = BancoSICRO(a.db)

    if a.cmd == "referencias":
        refs = banco.referencias()
        print("\n".join(r.rotulo for r in refs) if refs else "Nenhuma referência no banco.")
        return 0
    if a.cmd == "baixar":
        print(f"Baixando {a.url or descobrir_url(a.uf, a.ano, a.mes)}")
        ref = banco.baixar_e_importar(a.uf, a.ano, a.mes, url=a.url, progresso=_progresso, aviso=print)
        print(f"\nReferência {ref.rotulo} importada em {banco.caminho}")
        return 0
    if a.cmd == "baixar-todas":
        falhas = []
        existentes = set(banco.referencias())
        for uf in a.ufs or sorted(ESTADOS):
            ref = Referencia(uf, a.ano, a.mes)
            if ref in existentes:
                print(f"{ref.rotulo}: já está no banco")
            else:
                for tentativa in range(1, a.tentativas + 1):
                    try:
                        inicio = time.time()
                        banco.baixar_e_importar(uf, a.ano, a.mes, manter_arquivo=False)
                        print(f"{ref.rotulo}: importada ({time.time() - inicio:.0f} s)", flush=True)
                        break
                    except ReferenciaIndisponivel as e:
                        if "não encontrada" in str(e) or tentativa == a.tentativas:
                            print(f"{ref.rotulo}: FALHOU – {e}", flush=True)
                            falhas.append(uf)
                            break
                        print(f"{ref.rotulo}: tentativa {tentativa} falhou ({e}); repetindo...", flush=True)
                        time.sleep(5)
                    except Exception as e:  # noqa: BLE001
                        print(f"{ref.rotulo}: FALHOU – {e.__class__.__name__}: {e}", flush=True)
                        falhas.append(uf)
                        break
            if not a.sem_exportar and ref in banco.referencias():
                try:
                    banco.exportar_referencia(ref, DIR_EMBUTIDOS / f"{uf.lower()}-{a.mes:02d}-{a.ano}.db")
                except OSError as e:
                    print(f"{ref.rotulo}: não consegui gravar em dados_web/ ({e}). Feche o servidor local e rode "
                          f"python -m pavcusto exportar-web --uf {uf} --ano {a.ano} --mes {a.mes}", flush=True)
                    falhas.append(uf)
        print(f"\nConcluído. Falhas: {', '.join(falhas) or 'nenhuma'}")
        return 1 if falhas else 0
    if a.cmd == "exportar-web":
        ref = Referencia(a.uf, a.ano, a.mes)
        if ref not in banco.referencias():
            print(f"A referência {ref.rotulo} não está no banco. Baixe-a antes.", file=sys.stderr)
            return 1
        destino = banco.exportar_referencia(ref, DIR_EMBUTIDOS / f"{a.uf.lower()}-{a.mes:02d}-{a.ano}.db")
        print(f"{ref.rotulo} gravada em {destino} ({destino.stat().st_size / 1e6:.1f} MB)")
        return 0
    if a.cmd == "importar":
        ref = banco.importar(a.arquivo, a.uf, a.ano, a.mes, aviso=print)
        print(f"Referência {ref.rotulo} importada em {banco.caminho}")
        return 0

    # orcar
    ref = Referencia(a.uf, a.ano, a.mes)
    if ref not in banco.referencias():
        print(f"A referência {ref.rotulo} não está no banco. Rode antes: "
              f"python -m pavcusto baixar --uf {a.uf} --ano {a.ano} --mes {a.mes}", file=sys.stderr)
        return 1
    precos = banco.precos_informados()
    for item in a.preco:
        cod, _, val = item.partition("=")
        precos[cod.strip().upper()] = _float_br(val)
    p = Parametros(largura_m=a.largura, origem_agregado=a.origem, faixa_ca=a.faixa, densidade_ca=a.densidade,
                   densidade_brita=a.densidade_brita, densidade_solo=a.densidade_solo,
                   imprimacao=a.imprimacao, dmt_mistura_km=a.dmt_mistura, dmt_insumos_km=a.dmt_insumos,
                   tipo_rodovia=a.rodovia, precos_ligante=precos, bdi_pct=a.bdi,
                   incluir_regularizacao=not a.sem_regularizacao)
    camadas = ler_medina(Path(a.medina))
    print("Estrutura lida do MeDiNa:")
    for c in camadas:
        print(f"  {c.numero:>3}  {c.material:<55.55} {fmt_br(c.espessura_cm, 1):>6} cm")
    itens, avisos = sugerir_itens(camadas, banco, ref, p)
    print("\nServiços do SICRO associados:")
    for it in itens:
        print(f"  {it.camada:>3}  {NOMES_TIPO[it.tipo]:<38.38} ({it.papel}) -> {it.codigo or '???'}")
    res = calcular(itens, banco, ref, p)
    print(f"\nOrçamento para 1 km – {ref.rotulo} – largura {fmt_br(p.largura_m)} m")
    print(f"{'Grupo':<34} {'Código':<8} {'Descrição':<60} {'Un':>4} {'Qtd/km':>12} {'Unit.':>12} {'Total':>16}")
    for l in res.linhas:
        print(f"{l['grupo']:<34.34} {l['codigo']:<8} {l['descricao']:<60.60} {l['unidade']:>4} "
              f"{fmt_br(l['quantidade'], 2):>12} {fmt_br(l['custo_unitario'], 2):>12} "
              f"{fmt_br(l['custo_total'], 2):>16}")
    print(f"\nCusto direto por km: {_brl(res.custo_direto)}")
    if res.bdi_pct:
        print(f"Com BDI de {fmt_br(res.bdi_pct)}%: {_brl(res.total)}")
    print(f"Custo por m²: {_brl(res.por_m2)}")
    for av in avisos + res.avisos:
        print(f"! {av}")
    if a.xlsx:
        salvar_xlsx(res, itens, p, a.xlsx)
        print(f"Planilha salva em {a.xlsx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
