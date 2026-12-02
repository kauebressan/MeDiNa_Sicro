# pavcusto: custo por km de pavimento (MeDiNa + SICRO)

O programa lê a estrutura dimensionada no **MeDiNa**, que é o relatório em HTML ou PDF, e associa cada camada a um serviço do **SICRO/DNIT**. O resultado é o custo de 1 km de pista com aquelas camadas, para a UF e o mês de referência escolhidos.

## Estrutura

| Caminho | O que é |
|---|---|
| `pavcusto/` | Núcleo em Python: download e banco do SICRO, leitura do MeDiNa, cálculo e exportação para .xlsx |
| `api/index.py` | API HTTP (Flask), que é a função Python do Vercel |
| `public/index.html` | Frontend estático, servido pelo Vercel |
| `dados_web/*.db` | Referências do SICRO embutidas no deploy, uma por arquivo |
| `streamlit_app.py` | Interface alternativa em Streamlit, só para uso local |
| `servidor_local.py` | Roda localmente a mesma versão web do Vercel |

## Deploy no Vercel

1. **Embuta as referências que vão ficar disponíveis**, porque o disco do Vercel é somente leitura. Cada referência ocupa cerca de 6 MB:
   ```powershell
   python -m pip install -r requirements-local.txt
   python -m pavcusto baixar --uf GO --ano 2026 --mes 7
   python -m pavcusto exportar-web --uf GO --ano 2026 --mes 7   # grava dados_web/go-07-2026.db
   ```
   Repita o par `baixar`/`exportar-web` para cada estado e mês que quiser oferecer. A pasta `dados_web/` precisa ir junto no deploy. Ela **não** está no `.gitignore`.
2. **Suba o projeto** pelo painel do Vercel (*Add New → Project*, importando o repositório) ou pela CLI (`vercel deploy`). Não há etapa de build:
   - o Vercel serve `public/` como site estático;
   - o Vercel instala o `requirements.txt` na função `api/index.py`;
   - o `vercel.json` encaminha `/api/*` para a função e embute `pavcusto/` e `dados_web/`.
3. **Framework Preset**: *Other*. Build Command e Output Directory ficam em branco.

### Comportamento na nuvem

- **Referências embutidas** (`dados_web/`): sempre disponíveis.
- **"Baixar outra referência"**: funciona, mas o arquivo vai para o `/tmp` da função. Ele se perde quando a instância reinicia e não é compartilhado entre instâncias. Para uma referência permanente, use o passo 1 e faça um novo deploy.
- **Tempo de download**: a importação leva de 15 a 30 s. O `vercel.json` define `maxDuration: 60`. Se o portal do DNIT estiver lento, a rota devolve um erro pedindo nova tentativa.
- **Endereços aceitos**: por segurança, a API só baixa de `https://www.gov.br/dnit/...`.
- **Limite de upload**: o relatório do MeDiNa deve ter até 4 MB (o limite de corpo do Vercel é 4,5 MB).
- **Preços dos ligantes**: ficam no `localStorage` do navegador de cada usuário.

### Testar localmente a versão web

```powershell
python servidor_local.py      # http://localhost:8000
```

## Uso local (Streamlit e linha de comando)

```powershell
python -m pip install -r requirements-local.txt
python -m streamlit run streamlit_app.py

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

### Dados lidos do MeDiNa

Da seção **"Estrutura do pavimento"** o programa lê o número da camada, o tipo de camada do MeDiNa (por exemplo, CONCRETO ASFÁLTICO, MATERIAL GRANULAR, SOLO FINO, SILTOSO OU ARGILOSO), o nome do material e a espessura.

Da seção **"Materiais"** ele lê a massa específica, o teor de asfalto, a faixa granulométrica, o tipo de CAP e a descrição do material.

No concreto asfáltico, a massa específica do MeDiNa vira a densidade usada para calcular a tonelagem. O teor de asfalto substitui o teor da composição do SICRO no cálculo do CAP. Os dois campos podem ser editados na tabela de camadas.

Os números usam vírgula decimal, tanto na tela quanto na linha de comando (ex.: `--largura 7,2`).

### Correspondência MeDiNa → SICRO

O tipo de camada sugerido vem do MeDiNa e pode ser trocado manualmente na tabela, por uma lista de tipos. Ao trocar o tipo ou a função (base, sub-base, reforço), o serviço do SICRO é ajustado, e ele também pode ser escolhido diretamente. O tipo é reconhecido por palavras-chave no tipo e no nome do material:

- concreto asfáltico, com variantes de polímero e borracha e faixas A a D;
- TSS, TSD, TST e microrrevestimento;
- BGS e material granular;
- BGTC, solo-cimento, solo melhorado com cimento, solo-cal e CCR;
- macadame seco e hidráulico;
- solo-brita, solos e subleito.

A função da camada também define o serviço. A primeira camada não asfáltica é a base, a segunda é a sub-base e as demais são reforço. O catálogo fica em [pavcusto/orcamento.py](pavcusto/orcamento.py).

## Limitações

- O leitor do MeDiNa foi validado com um relatório real da versão 2.0 em PDF. Nesse relatório, cada camada tem o tipo e o nome em duas linhas, e o subleito aparece com "SL" na espessura. A versão em HTML foi testada só com o exemplo sintético `exemplos/medina_exemplo.html`. Para rodar o teste com um PDF real, use `$env:MEDINA_PDF="caminho\relatorio.pdf"; python -m pytest tests`.
- O SICRO é trimestral (janeiro, abril, julho e outubro). Outubro/2025 e outubro/2026 de GO não estavam no endereço padrão do portal. Se o DNIT publicar em outro endereço, informe a URL do `.7z`.
- Ficam de fora o transporte dos ligantes, a mobilização, o canteiro, a terraplenagem, a drenagem, os acostamentos (a menos que entrem na largura) e a sinalização.

## Testes

```powershell
python -m pytest -q tests
```
