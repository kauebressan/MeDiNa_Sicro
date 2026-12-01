# pavcusto: custo por km de pavimento (MeDiNa + SICRO)

O programa lê a estrutura dimensionada no **MeDiNa**, que é o relatório em HTML ou PDF, e associa cada camada a um serviço do **SICRO/DNIT**. O resultado é o custo de 1 km de pista com aquelas camadas, para a UF e o mês de referência escolhidos.

## Instalação

```powershell
python -m pip install -r requirements.txt
```

## Uso

### Interface web

```powershell
python -m streamlit run app.py
```

1. **Data-base**: escolha a UF e o mês e clique em *Baixar e importar*. O `.7z` é baixado do portal do DNIT e importado em `dados/sicro.db`. As referências já importadas aparecem para seleção.
2. **MeDiNa**: envie o relatório de resultados (`.html` ou `.pdf`).
3. **Parâmetros**: largura pavimentada, origem dos agregados (produzidos ou comerciais), faixa e massa específica do CA, DMTs e BDI.
4. **Serviços por camada**: confira o serviço sugerido para cada camada e troque-o se precisar. A tabela também aceita camadas digitadas.
5. **Ligantes**: informe o preço em R$/t do CAP, das emulsões e do CM-30. O preço fica salvo no banco.
6. **Resultado**: custo direto por km, custo com BDI e custo por m². O orçamento detalhado pode ser exportado em `.xlsx`.

### Linha de comando

```powershell
python -m pavcusto baixar --uf GO --ano 2026 --mes 7
python -m pavcusto referencias
python -m pavcusto orcar --medina exemplos\medina_exemplo.html --uf GO --ano 2026 --mes 7 `
    --largura 7 --dmt-mistura 20 --dmt-insumos 50 --preco M1943=4500 --preco M0104=6500 `
    --bdi 25 --xlsx orcamento.xlsx
```

A URL segue o padrão `.../relatorios-sicro/<regiao>/<estado>/<ano>/<mes>/<uf>-<mm>-<aaaa>.7z`. Se o DNIT publicar o arquivo em outro endereço, use `--url`. Para um `.7z` já baixado, use `importar --arquivo`.

## Método de cálculo

Quantidades para 1 km, com largura L (m) e espessura e (m):

| Unidade do serviço SICRO | Quantidade por km |
|---|---|
| m³ (bases, sub-bases, reforço) | e · L · 1000 |
| t (concreto asfáltico) | e · L · 1000 · massa específica |
| m² (TS, micro, imprimação, pintura, regularização) | L · 1000 |

Os itens abaixo são acrescentados conforme a sequência de camadas:

- **pintura de ligação** (4011353) entre camadas asfálticas;
- **imprimação** (4011351 ou 4011352) sob a primeira camada asfáltica, quando ela fica sobre uma camada granular ou cimentada;
- **cura** (4011539) nas camadas com cimento;
- **regularização do subleito** (4011209).

O custo unitário do SICRO é custo direto, com FIC e sem BDI. O relatório analítico do SICRO percorre a composição e as atividades auxiliares, e dele saem dois itens:

- **Ligantes asfálticos.** O SICRO traz a quantidade (por exemplo, 0,05545 t de CAP 50/70 por t de CA na faixa C), mas não traz o preço. O preço em R$/t vem da ANP ou da tabela de materiais asfálticos do DNIT e deve ser informado pelo usuário. Sem ele, o custo do ligante fica zerado e o programa emite um aviso.
- **Momentos de transporte** (t·km). São calculados com duas DMTs:
  - *usina/jazida → pista*: o material do próprio serviço;
  - *pedreira/areal/fornecedor → usina*: os insumos das atividades auxiliares.

  O custo do t·km é o da composição de transporte do SICRO para o tipo de via escolhido (pavimentada, revestimento primário ou leito natural).

### Correspondência MeDiNa → SICRO

O tipo de camada é reconhecido por palavras-chave no nome do material:

- concreto asfáltico, com variantes de polímero e borracha e faixas A a D;
- TSS, TSD, TST e microrrevestimento;
- BGS e material granular;
- BGTC, solo-cimento, solo melhorado com cimento, solo-cal e CCR;
- macadame seco e hidráulico;
- solo-brita, solos e subleito.

A função da camada também define o serviço. A primeira camada não asfáltica é a base, a segunda é a sub-base e as demais são reforço. Isso muda o serviço escolhido para os solos (por exemplo, base de solo 4011219, sub-base 4011227 e reforço 4011211). O catálogo fica em [pavcusto/orcamento.py](pavcusto/orcamento.py).

## Limitações

- O leitor do MeDiNa foi feito com base no layout do relatório da versão 2.0 ("Estrutura do pavimento": Cam | Material | Espessura | Módulo | Poisson | Interface). Ainda não foi testado com um relatório real exportado pelo programa. O arquivo `exemplos/medina_exemplo.html` é sintético.
- Ficam de fora o transporte dos ligantes, a mobilização, o canteiro, a terraplenagem, a drenagem, os acostamentos (a menos que entrem na largura) e a sinalização.
- A sobrelargura das camadas inferiores pode ser informada por camada na coluna *Largura (m)*.

## Testes

```powershell
python -m pytest -q tests
```
