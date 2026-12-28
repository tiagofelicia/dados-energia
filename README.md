# dados-energia

Dados do mercado de energia em Portugal — preços OMIE/OMIP, gás MIBGAS, produção REN, albufeiras, encargos de regulação (ERC), mapas europeus (ENTSO-E), preços ao consumidor e renováveis na Europa (Eurostat), intensidade carbónica e o resumo de cada dia — **atualizados automaticamente** várias vezes por dia, quase tudo via GitHub Actions.

Este repositório alimenta os simuladores e dashboards de **[www.tiagofelicia.pt](https://www.tiagofelicia.pt)** e está aberto a qualquer pessoa que queira reutilizar os dados (ver [Licença](#licença-e-atribuição)).

## Como aceder

Todos os ficheiros são públicos, sem registo nem chave de API. Página de apresentação: **[dados.tiagofelicia.pt](https://dados.tiagofelicia.pt/)**.

```
https://dados.tiagofelicia.pt/data/<caminho>
```

Exemplos:

```bash
# curl
curl -s https://dados.tiagofelicia.pt/data/agregados/omie_anual.csv
```

```python
# Python / pandas
import pandas as pd
df = pd.read_csv("https://dados.tiagofelicia.pt/data/agregados/omie_mensal.csv")
```

```js
// JavaScript (CORS aberto: Access-Control-Allow-Origin: *)
const r = await fetch("https://dados.tiagofelicia.pt/data/omie/hoje.json");
const hoje = await r.json();
console.log(hoje.hoje.pt.medio);   // preço médio de hoje, €/MWh
```

Espelho alternativo (mesmos caminhos): `https://raw.githubusercontent.com/tiagofelicia/dados-energia/main/data/<caminho>`

### Catálogo e estado

- **[`data/manifest.json`](https://dados.tiagofelicia.pt/data/manifest.json)** — catálogo legível por máquina: para cada dataset, o caminho, o schema, a cadência de atualização, a última data disponível e os avisos relevantes.
- **`resolucao_nativa`** — nas séries com intervalos intra-diários, o manifesto declara a resolução a que a **fonte** publicou ao longo do tempo, que não é a mesma coisa que o número de linhas por dia do ficheiro. É uma lista de períodos (`de`, `ate`, `intervalo_minutos`); `de: null` significa desde o início da série e `ate: null`, até hoje. Nos preços europeus há ainda `excepcoes`, porque 9 das 48 zonas continuam horárias. A ausência do campo quer dizer que o dataset não é uma série intra-diária — um índice diário, um agregado mensal, uma tabela de referência.
- **[Estado dos dados](https://dados.tiagofelicia.pt/status.html)** — mostra se algum dataset está atrasado face à cadência prometida. O cálculo é feito no navegador, pelo que a página continua a reportar atrasos mesmo que os processos de recolha parem.
- **Validação diária** — uma vez por dia o workflow `Validar dados` corre o `scripts/validar_dados.py`, que confronta cada dataset com o que o manifesto promete: frescura face à `tolerancia_dias`, presença das colunas, chaves naturais sem duplicados, número de intervalos por dia (96, ou 92 e 100 nos dias de mudança de hora) e colunas que tenham deixado de vir preenchidas. Ao contrário da página de estado, não exige que alguém esteja a olhar: a corrida chumba.

### Por onde começar

Se quer médias e totais, use **[`data/agregados/`](#dataagregados--séries-pré-calculadas)** em vez das séries quarto-horárias: 3 KB em vez de ~40 MB. Se quer mostrar o dia corrente numa página, use os **`hoje.json`**.

## Estrutura

```
data/
├── omie/         Preços do mercado diário OMIE e futuros OMIP
├── producao/     Produção elétrica em Portugal (REN) e na Europa (ENTSO-E)
├── gas/          Mercado ibérico de gás natural (MIBGAS)
├── mapas/        Preços e mix de produção por país/zona europeia
├── agregados/    Médias e totais pré-calculados (diário, mensal, anual)
├── resumo/      O resumo de cada dia dos mercados de energia, já calculado
├── emissoes/     Intensidade carbónica (da produção e do consumo), origem das importações e preço do CO2
├── precos-consumidor/  Preços da eletricidade e do gás nas famílias e nas empresas, por país (Eurostat)
├── renovaveis/   Quota de renováveis e potência instalada por país (Eurostat), e as metas do PNEC 2030
├── erc/          Encargos de regulação imputados ao consumo (REN)
├── referencia/   Tabelas de referência (tecnologias, vocabulários)
├── regulado/     Dados regulados ERSE/E-Redes (atualização anual)
└── manifest.json Catálogo de tudo o que está acima
```

## Datasets

### `data/omie/` — Preços de mercado

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `omie_dados_atuais.csv` | Preços quarto-horários do ano corrente, incluindo datas futuras estimadas a partir dos futuros OMIP | ~5×/dia útil |
| `historico/omie_historico_AAAA.csv` | Séries históricas anuais (2010–presente), mesmo schema | Fecho de ano |
| `hoje.json` | Instantâneo do dia: preços de hoje e de amanhã, médias por período do ciclo horário (~8 KB); no último dia publicado a última hora (23h–24h PT, ainda por leiloar) vem a `null` e fica fora das médias — ver `intervalos_reais` | A cada atualização |
| `precos-horarios.csv` | Preço quarto-horário final por tarifário indexado e opção horária. **Direitos reservados**: fora da CC BY 4.0 (ver [Licença](#licença-e-atribuição)) | ~5×/dia útil |
| `futuros_omip.csv` | Versão leve só com as tabelas de metadados e futuros OMIP da sessão em curso (~3 KB) | ~5×/dia útil |
| `omie_recentes.csv` | Versão leve de `omie_dados_atuais.csv`: os últimos 100 dias reais e as estimativas até ao fim do mês do último dia real, com as mesmas tabelas no fim (~100 KB comprimidos, contra ~310 KB). Não passa de 1 de janeiro | ~5×/dia útil |
| `historico/omip_historico_AAAA.csv` | Histórico de sessões OMIP: uma linha por sessão × zona × contrato | Diária |
| `historico/omip_anual_historico.csv` | O produto anual do OMIP para Portugal (FPB YR) na última sessão antes de cada ano, de 2010 a 2025 (antes do histórico de sessões), no mesmo formato. Para a TAR e o OMIP por período (`data/agregados/tar_omie_btn.csv`) | À mão |
| `records_omie.json` | Recordes históricos OMIE (dia/hora mais caro e mais barato, etc.) + agregados mensais e anuais | Diária (incremental) |
| `MIBEL_ano_atual_ACUM.csv` | ⚙️ Intermédio de pipeline — preços horários PT/ES acumulados dos últimos 12 meses. Não recomendado para consumo direto | ~5×/dia útil |
| `tecnologia-marginal/tecnologia_marginal_AAAA-MM.csv` | **Que tecnologias estão ao preço do mercado diário**, período a período, desde 2018 (ver abaixo) | 1×/dia, 90 dias depois do dia de mercado |
| `tecnologia-marginal/unidades.csv` | A classificação de cada unidade que já esteve ao preço | 1×/dia |
| `tecnologia-marginal/resumo.json`, `resumo_cet.json` | Totais por ano e por mês para Portugal e Espanha (a página [/quem-marca-o-preco](https://www.tiagofelicia.pt/quem-marca-o-preco)): Portugal em hora de Portugal e em hora CET (dia de mercado) | 1×/dia |

Schema de `omie_dados_atuais.csv` e dos históricos:

```
dia,hora,intervalo,Simples,BD,BS,TD,TS,preco_pt,preco_es,data_utc
01/01/2026,00:15,[00:00-00:15[,S,V,V,V,V,104.70,104.70,2026-01-01 00:00
```

- `dia` em `DD/MM/AAAA`; `intervalo` de 15 minutos; preços em **€/MWh**.
- `dia`, `hora` e `intervalo` são hora de Portugal; `data_utc` é o início do intervalo em UTC (`AAAA-MM-DD HH:MM`). Nos dias de mudança de hora o `intervalo` repete-se (no último domingo de outubro a hora 01:00–02:00 aparece duas vezes) ou salta (março); o `data_utc` não, e é a chave única de cada linha.
- `Simples`, `BD` (bi-horário diário), `BS` (bi-horário semanal), `TD` (tri-horário diário), `TS` (tri-horário semanal): classificação do período horário BTN no intervalo (V = Vazio, C = Cheias, P = Ponta, F = Fora de Vazio, S = Simples). Ciclos oficiais em [tiagofelicia.pt/periodos-horarios](https://www.tiagofelicia.pt/periodos-horarios).
- ⚠️ **O ficheiro tem 96 linhas por dia desde 2010, mas o MIBEL só casa por quartos de hora desde 1 de outubro de 2025.** Antes dessa data são 24 preços horários replicados pelos 4 intervalos. Uma média não nota diferença — replicar preserva o peso —, mas qualquer cálculo de *dispersão dentro da hora* (desvio-padrão, volatilidade, contagem de preços distintos) dá zero artificial para quinze dos dezasseis anos da série, e sugere que o mercado se tornou subitamente volátil em outubro de 2025. O que mudou foi a granularidade da publicação. A resolução a que a fonte publicou está declarada por dataset no `manifest.json`, no campo `resolucao_nativa`.
- As fórmulas dos tarifários indexados de `precos-horarios.csv` estão documentadas em [tiagofelicia.pt/formulas-tarifarios-indexados](https://www.tiagofelicia.pt/formulas-tarifarios-indexados).

⚠️ **Dois avisos de formato**, importantes antes de escrever código sobre estes ficheiros:

- **`omie_dados_atuais.csv` tem blocos extra no fim** (`TABELA_ATUALIZACOES`, `TABELA_FUTUROS_PT`, `TABELA_FUTUROS_ES`), a partir da linha ~35 135. Um `pd.read_csv` simples traz essas linhas como se fossem dados. Corte no primeiro `TABELA_`, ou use os [agregados](#dataagregados--séries-pré-calculadas) se só precisar de médias.
- **`precos-horarios.csv` não abre com `pd.read_csv` sem argumentos.** Tem duas tabelas concatenadas *horizontalmente* — `TABELA_HORARIA` a partir da coluna 11 e `TABELA_CONSTANTES` a partir da 19 — o que produz linhas de 10, 11, 16, 19 e 20 campos e um `ParserError`. A tabela quarto-horária acaba no `data_utc`, como os outros ficheiros, e a 2.ª passagem pela hora que se repete em outubro leva ` (2.ª)` no `intervalo`.

Além disso, `omie_dados_atuais.csv` contém **datas futuras estimadas a partir dos futuros OMIP**, não preços de mercado. O último dia real está declarado em `futuros_omip.csv`, na chave `Data_Valores_OMIE` — as datas posteriores são estimativas. Os agregados e a intensidade carbónica já as excluem.

#### `data/omie/tecnologia-marginal/` — Quem está ao preço do mercado diário

Em cada período do mercado diário do MIBEL (uma hora até 30/09/2025, um quarto de hora desde 01/10/2025), as unidades com ofertas **casadas** — de venda ou de compra — cujo preço é **igual ao preço marginal** de Portugal, e as que são iguais ao de Espanha (a menos de 0,005 €/MWh). A OMIE publica as curvas com o código de cada unidade 90 dias depois do dia de mercado, por isso o último dia é sempre de há cerca de três meses. Desde janeiro de 2018, o primeiro mês que a OMIE tem no repositório público.

Colunas de `tecnologia_marginal_AAAA-MM.csv` (um ficheiro por mês do dia de mercado): `dia_mercado` e `periodo` (os da OMIE, hora de Espanha: o período 1 começa às 23:00 da véspera em Portugal), `minutos` (60 ou 15), `preco_pt`, `preco_es` (€/MWh), `tecnologias_pt`, `tecnologias_es` (os grupos ao preço, separados por `+`; vazio = nenhuma oferta casada exatamente ao preço), `unidades_pt`, `unidades_es` (os códigos OMIE das unidades, separados por espaço; `/C` no fim = a oferta ao preço era de compra, porque a mesma unidade pode estar dos dois lados, como as ligações entre as zonas `MIE` e `MIP`) e `data_utc` (início do período).

Grupos, primeiro os de venda e depois os de compra (o lado de cada um está em `resumo.json` → `lados` e em `metadata.json`). Venda: `HID` hídrica, `BOMP` bombagem a produzir, `GAS` gás natural (ciclo combinado), `CAR` carvão, `NUC` nuclear, `SOL` solar, `EOL` eólica, `TER` cogeração e outras térmicas, `REN` biomassa e outras renováveis, `ARM` baterias a descarregar, `REP` produção sem tecnologia identificada (vendas de representantes e de carteiras), `INT` interligações (venda), `OUT` outras ofertas de venda. Compra: `BOMC` bombagem a consumir, `ARMC` baterias a carregar, `PRO` comercializadores e consumidores, `INTC` interligações (compra), `OUTC` outras ofertas de compra.

- **Classificação das unidades** (`unidades.csv`: `codigo`, `nome`, `lado` (V, C ou CV: os lados em que a unidade já esteve ao preço), `tipo_unidade`, `tecnologia_omie`, `zona`, `grupo`, `origem`, `primeira` e `ultima` vez ao preço): pela tecnologia da lista de unidades da OMIE (`origem` = `lista`); as que já lá não estão, pelo nome nas ofertas (`nome`: «C.T. SINES 4» = carvão, «C.C. TURBOGÁS 1» = ciclo combinado) ou pelo padrão do código (`codigo`: `…VDnn` e `…REnn` são vendas de representantes do regime especial, `…RMnn` e `…Cnn` compras de comercializadores); `lado` = só compra; `interligacao`; `sem`. Os grupos dos ficheiros mensais são recalculados sempre que uma classificação muda. A parte das horas por classificar, por ano, está em `metadata.json`.
- **`resumo.json`** e **`resumo_cet.json`**: o mesmo conteúdo, com Portugal contado pelo dia e pela hora de Portugal no primeiro (até à véspera do último dia de mercado, `metadata.json` → `ultima_data_pt`, porque a última hora do dia português, 23h–24h, pertence ao dia de mercado seguinte) e pelo dia de mercado, em hora CET, no segundo; Espanha conta sempre pelo dia e pela hora de Espanha, como nos agregados `omie_es_*`. Os meses de Portugal batem com `pt_medio` de `agregados/omie_mensal.csv` (hora de Portugal) e de `agregados/omie_es_mensal.csv` (dia de mercado). Por ano, por mês e nos últimos 12 meses (`u12`), para `PT` e `ES`: `h` (horas), `preco` (média), `pv` e `pc` (horas com alguma oferta de venda / de compra ao preço), `pres` (horas com cada grupo ao preço), `rep` (horas repartidas por igual pelos grupos de cada período; somam `h`), `pm` (preço médio quando o grupo está ao preço) e `q` (o mesmo nos 25 % de horas mais baratas e mais caras, com os limites em `lim`); por ano e em `u12` também `horas` (por hora do dia, hora de Portugal).
- ⚠️ **Estar ao preço não é o mesmo que marcar o preço.** Num período podem estar várias tecnologias ao preço; com o acoplamento europeu o preço pode vir de fora do MIBEL; e uma hídrica ao preço oferece a água pelo que espera ganhar com ela, o que depende do preço do gás.
- Se o ficheiro da OMIE de um dia vier incompleto (sem o preço), esse dia fica de fora e aparece em `metadata.json` → `dias_em_falta`; o workflow volta a tentar durante cerca de um mês. Aconteceu com 12/08/2026, entretanto recuperado.

### `data/producao/` — Produção elétrica

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `producao_dados_atuais.csv` | Produção por fonte no ano corrente, potência média (MW) por intervalo de 15 min | A cada 2 h |
| `historico/producao_historico_AAAA.csv` | Séries históricas anuais (2010–presente), mesmo schema | Fecho de ano |
| `hoje.json` | Instantâneo do dia: mix quarto-horário, resumo diário e estado no último intervalo (~15 KB) | A cada atualização |
| `producao_bombagem_diaria.csv` | Consumo diário em bombagem hidroelétrica (GWh), desde 2010 | A cada 2 h |
| `entsoe-pt-diario/entsoe_pt_diario_AAAA.csv` | **Portugal segundo a ENTSO-E, dia a dia** (hora de Lisboa), desde 2015, para comparar com a REN: `dia`, `data_iso`, a produção por tipo em GWh (`biomassa_gwh`, `gas_gwh`, `carvao_gwh`, `petroleo_gwh`, `residuos_gwh`, `outras_gwh`, `outras_renov_gwh`, `hidrica_fio_gwh`, `hidrica_albufeira_gwh`, `bombagem_producao_gwh`, `eolica_terra_gwh`, `eolica_mar_gwh`, `solar_gwh`, `ondas_gwh`, `baterias_descarga_gwh`, `outros_tipos_gwh`), o consumo das bombas, das baterias e próprio de outras centrais (`bombagem_consumo_gwh`, `baterias_carga_gwh`, `consumo_centrais_gwh`), o consumo (`consumo_gwh`, Total Load), os fluxos físicos com Espanha (`importacao_gwh`, `exportacao_gwh`, só nas horas com os dois sentidos) e as horas com dados (`horas_producao`, `horas_consumo`, `horas_trocas`: 23 e 25 nos dias da mudança de hora). Um tipo que não veio fica vazio, e não a zero. A ENTSO-E põe em `bombagem_producao_gwh` toda a produção das centrais reversíveis, também a da água que chegou pelo rio (a REN só a da água antes bombeada). Fonte: ENTSO-E (A75, A65, A11) | Diária (revisão de 400 dias ao domingo) |
| `entsoe-es-fr-horario/entsoe_es_fr_horario_AAAA.csv` | **Espanha e França segundo a ENTSO-E, hora a hora** (UTC), desde 2015, para saber de onde vem o que Portugal importa: `data_utc` (início da hora) e, para cada país (`es_`, `fr_`), os MW médios de `hidrica` (fio de água + albufeira), `eolica`, `solar`, `biomassa`, `outras_renov` (geotérmica, ondas, outras renováveis), `nuclear`, `gas` (em Espanha com a cogeração), `carvao` (hulha, lenhite e afins), `petroleo`, `residuos`, `outros`, `armazenamento` (o que devolvem a bombagem e as baterias) e `armazenamento_consumo` (o que absorvem); e os fluxos físicos `fluxo_fr_es` e `fluxo_es_fr`. Uma tecnologia sem valor fica vazia, e não a zero. Até dezembro de 2022, a ENTSO-E soma a turbinação por bombagem de Espanha à `es_hidrica` (o `es_armazenamento` fica vazio). A fronteira com Marrocos não está na ENTSO-E. Fonte: ENTSO-E (A75, A11) | Diária (revisão de 400 dias ao domingo) |
| `entsoe-pt-previsao/entsoe_pt_previsao_AAAA.csv` | **A previsão da véspera de Portugal e o que aconteceu, hora a hora** (UTC), desde 2015, para medir quanto falha a previsão: `data_utc` (início da hora) e os MW médios de `eolica_prevista` e `eolica` (em terra + no mar), `solar_prevista` e `solar`, `consumo_previsto` e `consumo`. A previsão é a que a ENTSO-E publica na véspera (sai por dia de mercado, de meia-noite a meia-noite em Madrid); uma série que não veio numa hora fica vazia, e não a zero (em julho de 2018, por exemplo, falta a do vento e do sol). Fonte: ENTSO-E (A69, A75, A65) | Diária (revisão de 400 dias ao domingo) |
| `erro-previsao/erro_previsao_pt_diario.csv` | **Quanto falhou a previsão da véspera** do vento, do sol e do consumo em Portugal, dia a dia (dia de Lisboa), desde 2015: `dia`, `data_iso` e, para cada fonte (`eolica`, `solar`, `consumo`), as somas das horas com a previsão e o real: `<fonte>_prev_gwh`, `<fonte>_real_gwh`, `<fonte>_erro_gwh` (Σ\|previsto − real\|) e `<fonte>_horas`; e, para a eólica e a solar, o mesmo só nas horas em que o OMIE PT (média da hora) foi zero ou negativo: `<fonte>_prev_p0_gwh`, `<fonte>_real_p0_gwh`, `<fonte>_erro_p0_gwh` e `<fonte>_horas_p0`. O erro de um período é `erro_gwh ÷ real_gwh` (o erro médio por hora, em % do real) e o real face ao previsto é `(real_gwh − prev_gwh) ÷ prev_gwh` (negativo quando se produziu menos do que o previsto). De outubro de 2016 a março de 2018 o erro da eólica é anormalmente baixo (5 a 10 % por hora, contra 14 a 19 % nos outros anos; a solar não muda): a previsão publicada nesse período pode não ser a da véspera | Diária |
| `erro-previsao/erro_previsao_pt_mensal.csv`, `erro_previsao_pt_anual.csv` | O mesmo, por mês (`mes`, AAAA-MM) e por ano (`ano`), com os `dias` que entraram | Diária |
| `erro-previsao/erro_previsao_europa_mensal.csv` | **O erro da previsão da véspera nos países da Europa**, mês a mês (no fuso de cada país), desde janeiro de 2026: `pais`, `mes` (AAAA-MM) e as somas de cada fonte, como no de Portugal (sem as horas de preço zero ou negativo), a partir dos semanais de `producao-entsoe/`. Ficam de fora a Dinamarca, a Itália, a Noruega e a Suécia: a previsão é só de uma das zonas de preço do país e o real soma-as todas. Noutros países a previsão e o real podem não cobrir as mesmas centrais (nos Países Baixos, a solar real é uma pequena parte da prevista): compare o total previsto com o real antes de usar uma fonte | Diária |
| `albufeiras_semanal.csv` | **Energia guardada nas albufeiras** e centrais de bombagem portuguesas (GWh), semana a semana, desde 2015: `semana_inicio` (segunda-feira, data de Lisboa), `ano_iso`, `semana_iso`, `energia_gwh`, `data_utc`. Fonte: ENTSO-E, art. 16.1.D | 3×/semana |
| `balanco_hidraulico_ren.csv` | **Balanço hidráulico de Portugal, dia a dia**, desde 2010: `data` (dia de Lisboa); a energia afluente (`afluente_albufeiras_gwh`, `afluente_fios_agua_gwh`, `afluente_mini_hidricas_gwh`, `afluente_total_gwh`) e a afluente útil (`afluente_util_*_gwh`, sem a que se descarregou sem se poder turbinar) às albufeiras, aos fios de água e às mini-hídricas; a produção de cada um (`producao_*_gwh`, inclui a da água antes bombeada); a bombagem (`bombagem_gwh`); a energia guardada nas albufeiras (`armazenamento_gwh` e `armazenamento_pct`, % da capacidade) e a variação do dia (`variacao_gwh`); os descarregamentos (`descarregamento_albufeiras_gwh`, `descarregamento_fios_agua_gwh`, `descarregamento_total_gwh`) e a parte que se podia ter turbinado (`descarregamento_turbinavel_gwh`); `data_utc`. GWh inteiros, como a REN os publica. A afluência das albufeiras sai do balanço (variação = afluente − produção − descarregamento + bombagem) e pode ser negativa; nos fios de água e nas mini-hídricas é igual à produção do dia. A capacidade que conta como 100% foi subindo com as albufeiras novas (~3 080 GWh em 2015, ~3 250 GWh em 2026). Fonte: REN (Data Hub, Balanço Hidráulico) | 3×/dia (revisão de 365 dias ao domingo) |
| `albufeiras_semanal_es.csv` | **Energia guardada nas albufeiras de Espanha** e centrais de bombagem (GWh), semana a semana, desde 2015: as colunas do `albufeiras_semanal.csv`, com a segunda-feira e o `data_utc` pela hora de Madrid. Fonte: ENTSO-E, art. 16.1.D | 3×/semana |
| `albufeiras_mensal_es.csv` | **Reservas hidroelétricas de Espanha peninsular** e enchimento, mês a mês, desde 1990: `mes` (AAAA-MM), `total_gwh` (energia que a água guardada pode produzir, GWh) e `total_pct` (enchimento, % da capacidade), e o mesmo só nas albufeiras anuais (`anuais_gwh`, `anuais_pct`: as que se enchem e esvaziam dentro do ano) e nas hiperanuais (`hiperanuais_gwh`, `hiperanuais_pct`: as que guardam água de um ano para o outro). O mês só sai semanas depois de acabar. Fonte: Red Eléctrica (REData) | 3×/semana (valor mensal) |
| `albufeiras_snirh_diario.csv` | **Água guardada em cada albufeira** (hm³), dia a dia, desde 2001: `data` e uma coluna por albufeira — 86: as 57 com uso para energia: as das centrais hidroelétricas (um valor por dia), incluindo o Alqueva, o Pedrógão e as que não entram no boletim mensal (Baixo Sabor e Feiticeiro, Foz Tua, Tâmega, a cadeia do Douro), e as de rega ou abastecimento que também têm central (um valor por semana, à segunda-feira); e, desde 21/11/2026 (com a série desde 2001), as 29 sem central com volume no SNIRH — rega, abastecimento e outros usos, diárias ou semanais (a coluna `energia` do `albufeiras_snirh.csv` distingue-as). Os volumes impossíveis do SNIRH (erros de leitura: zeros, algarismos a mais, os picos de junho de 2018 no Douro) são retirados. Fonte: SNIRH (Agência Portuguesa do Ambiente). Recolhido num PC em Portugal, porque o SNIRH só aceita ligações de Portugal | 1×/dia |
| `albufeiras_snirh.csv` | As 86 albufeiras: `coluna`, `codigo_snirh`, `nome`, `bacia`, `capacidade_hm3` (capacidade total do boletim semanal de albufeiras da APA; nas que lá não estão, da CNPGB; vazio no Alto Ceira), `maximo_registado_hm3` e `data_maximo`, `referencia_hm3` e `referencia` (o volume que conta como 100%: a capacidade ou, sem ela, o máximo registado), `inicio_serie`, `ultimo_dia`, `frequencia` (`diária` ou `semanal`), `latitude` e `longitude` (a barragem, WGS84: SNIRH; CNPGB nas que lá não estão; o Baixo Sabor, OpenStreetMap; nas sem central, a estação do SNIRH), `energia` (`sim` nas 57 com uso para energia, `não` nas outras) e `uso` (os usos, como no boletim semanal de albufeiras da APA: «Abastecimento, energia e rega», «Rega»…; «Energia» nas centrais que lá não estão) | 1×/dia |
| `albufeiras_agora.json` | **As últimas 48 horas de cada albufeira, de hora a hora** (para a secção «Agora» das páginas de cada albufeira): `ultima_data` e `ultima_hora_utc` (o valor mais recente), `colunas`, `estacoes` (por albufeira: `nome`, `bacia`, `rio`, `snirh` — o código numérico da estação —, `pais` e `lat`/`lon`: nas portuguesas, os da estação; nas de Espanha, que o InfoÁgua dá sem coordenadas, os do paredão no OpenStreetMap, © colaboradores do OpenStreetMap, ODbL) e, em `albufeiras`, uma lista `[data_utc, volume_pct, cota_m, caudal_afluente_m3s, caudal_efluente_m3s]` (`null` sem valor). A chave é a coluna do `albufeiras_snirh_diario.csv` ou, nas que lá não estão, o nome com a mesma regra (`monte_da_rocha`). O volume é a % que a APA publica; as horas são o início da hora em UTC. Pede-se a todas as estações de albufeira do InfoÁgua (62 em novembro de 2026, 9 delas em Espanha, junto à fronteira), mas só entram as que publicaram nas últimas 48 horas, e o número muda de dia para dia (41 a 06/12/2026, 2 delas em Espanha). Atualizado de hora a hora. | De hora a hora |
| `albufeiras-horario/albufeiras_horario_AAAA.csv` | **O histórico de hora a hora do InfoÁgua**, desde novembro de 2026 (o InfoÁgua só guarda 48 horas): `data` (hora de Lisboa), `albufeira`, `volume_pct`, `cota_m`, `caudal_afluente_m3s`, `caudal_efluente_m3s` e `data_utc`; uma linha por valor publicado (por hora, na maioria; de 15 em 15 minutos nalgumas) e albufeira, um ficheiro por ano. | De hora a hora |
| `albufeiras_provisorio_diario.csv` | **Valores provisórios dos dias que o SNIRH ainda não publicou** (a recolha do SNIRH corre num PC em Portugal e pode parar): `data`, `albufeira` (a coluna do `albufeiras_snirh_diario.csv`), `volume_hm3`, `volume_pct` (a % das 23:00, hora de Lisboa, do InfoÁgua; se faltar, a das 00:00 do dia seguinte ou a das 22:00) e `capacidade_hm3` (a que converte a % em hm³: a mediana de hm³ do SNIRH ÷ % do InfoÁgua nos últimos 30 dias em comum). Só as albufeiras com estação no InfoÁgua, todos os dias, também nas que o SNIRH só dá por semana (basta um dia em comum para a capacidade; com poucos, a conversão é menos segura); cada dia sai do ficheiro quando o SNIRH o publica, e com o SNIRH em dia fica só o cabeçalho (`scripts/gerar_albufeiras_provisorio.py`) | De hora a hora |
| `albufeiras_fichas.json` | **A ficha técnica de cada albufeira**, do inventário de albufeiras do SNIRH, por coluna do `albufeiras_snirh_diario.csv`: `codigo`; `albufeira` (`capacidade_total_dam3`, `capacidade_util_dam3`, `volume_morto_dam3`, `npa_m`, `nmc_m`, `nme_m` — as cotas dos níveis de pleno armazenamento, de máxima cheia e mínimo de exploração —, `area_npa_ha`, `bacia_em_espanha` — se a bacia própria, a parte da bacia entre esta barragem e as de montante, tem área em Espanha); `barragem` (`curso_agua`, `ano` — nas da CNPGB, `ano_conclusao`, o ano de conclusão da obra —, `tipo`, `altura_m`, `cota_coroamento_m`, `coroamento_m`, `escada_peixes`, `descarregador`, `descarregador_m3s`); `local` (`distrito`, `concelho`, `freguesia`, `dono_obra`, `entidade_exploradora`, `projetista`); `bacia` (`area_total_km2`, `area_propria_km2`, `precipitacao_mm`, `altitude_min_m`, `altitude_media_m`, `altitude_max_m`); `aproveitamentos` (e `aproveitamentos_notas`); `referencial_local` nas albufeiras cujas cotas estão num sistema local (−9,20 m para o nacional); `fonte` (`snirh` ou `cnpgb`). Um campo vazio na fonte não aparece. As centrais mais recentes (Baixo Sabor, Feiticeiro, Foz Tua, Tâmega, Ribeiradio, Alto Ceira, Lagoacho, Pedrógão) não estão no inventário e têm a ficha da CNPGB (Comissão Nacional Portuguesa das Grandes Barragens, APA), com menos campos. Gerado à mão num PC em Portugal (`scripts/gerar_fichas_albufeiras.py`) | à mão |
| `centrais_hidricas.csv` | **As centrais de cada albufeira**: `albufeira` (a coluna do `albufeiras_snirh_diario.csv`; vazio nas grandes centrais do anuário que não tiram água de nenhuma destas albufeiras: Desterro, Ponte de Jugais e Vila Cova, no rio Alva, e Calheta III e Socorridos, na Madeira), `central`, `inicio`, `turbinas`, `potencia_mw`, `bombagem_mw` (0 sem bombagem; vazio sem dado), `producao_2024_gwh`, `producao_2025_gwh` e `fonte`. Uma albufeira pode ter várias centrais (a Venda Nova alimenta a Vila Nova, Frades e Venda Nova III, e a do Guilhofrei a central do Guilhofrei e a do Ermal). A Sabugueiro II, que também recebe água do Lagoacho, fica no Vale do Rossim, como na CNPGB. Fonte: APREN, Anuário 2026 (fichas técnicas das grandes e pequenas centrais hídricas); Serra Serrada, Póvoa e Caia, CNPGB | Estático (anual) |
| `records_producao.json` | Recordes (dia mais renovável, maior consumo, pico, etc.) + agregados mensais pré-calculados | A cada 2 h (incremental) |
| `producao-entsoe/{cc}/AAAA-WSS.json` | **Produção europeia intra-diária** para 35 países: geração por tecnologia, consumo, previsões day-ahead e intradiárias, preços e fluxos transfronteiriços (em Portugal, também o saldo da REN: `cross_border_ren`). Um ficheiro por país e semana ISO. A previsão da véspera que a ENTSO-E ainda não tinha quando a semana foi pedida volta a ser pedida: em Portugal e Espanha, de 3 em 3 horas, nas últimas 8 semanas (`--lacunas`); uma resposta incompleta não apaga a que já estava | A cada 3 h (PT/ES) · 2×/dia (todos) |
| `producao-entsoe/metadata.json` | Última atualização e código EIC por país | idem |

Schema dos CSV de produção:

```
dia,hora,intervalo,Hídrica,Eólica,Solar,Biomassa,Ondas,Gás Natural - Ciclo Combinado,
Gás natural - Cogeração,Carvão,Outra Térmica,Importação,Exportação,Bombagem,
Injeção de Baterias,Consumo Baterias,Consumo,data_utc
```

Valores em **MW** (potência média no intervalo). Para energia: `MW × 0,25 = MWh`. O `data_utc` é o início do intervalo em UTC, como no OMIE.

Os ficheiros de `producao-entsoe/` têm um schema próprio e mais rico, com `timezone`, `interval_minutes` e `unix_seconds` explícitos:

```json
{
  "country": "pt", "iso_year": 2026, "iso_week": 35,
  "timezone": "Europe/Lisbon", "interval_minutes": 60,
  "production_types": [ { "name": "Wind onshore", "data": [ … ] } ],
  "forecast": { … }, "price": { … }, "exchanges_forecast": { … }
}
```

**Portugal: as trocas com Espanha.** Desde julho de 2026, os fluxos físicos Portugal–Espanha da ENTSO-E (12.1.G, A11), na série `Cross border electricity trading`, ficam abaixo do saldo da REN — em outubro de 2026, 1 682 GWh contra 1 778 GWh (−5,4 %), até 7,5 GWh num dia; até junho batiam certo. Tudo indica que não contam a linha de 400 kV Ponte de Lima–Fontefría, em serviço desde julho de 2026. Por isso, os ficheiros de `pt/` trazem também `cross_border_ren`: o saldo importador da REN (Importação − Exportação, MW médios; + = importação líquida), alinhado com `unix_seconds`, com `null` nos intervalos que a REN ainda não publicou. A série da ENTSO-E fica tal e qual.

```json
"cross_border_ren": { "source": "REN (Data Hub): Importação − Exportação, …", "data": [ 2662.17, …, null ] }
```

### `data/gas/` — Mercado de gás natural (MIBGAS)

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `mibgas_spot.csv` | Índices diários do mercado ibérico de gás, desde 17/12/2015 | 3×/dia |
| `mibgas_futuros.csv` | Curva forward do gás ibérico em preço absoluto, do intradiário ao ano Y+2, desde 16/12/2015 | 3×/dia |
| `mibgas_ttf_spread.csv` | Prémio do gás ibérico face ao benchmark europeu TTF, 15 produtos de D+1 a Y+2, desde 02/01/2024 | 3×/dia |
| `consumo_gas_mensal.csv` | Consumo de gás natural em Portugal continental por mês, em GWh, desde 01/2014: total, mercado convencional e mercado elétrico (REN) | 1×/dia |
| `reservas_gas.csv` | Reservas de gás natural de Portugal, de Espanha e da UE por dia de gás, desde 2011: TWh armazenados, capacidade, enchimento (%), injeção e extração (GWh/dia). **Fonte: GIE AGSI** (atribuição obrigatória); em Portugal, nos dias que a AGSI ainda não confirmou, o valor é o da REN (`estado` = R) | 1×/dia |
| `hoje.json` | Instantâneo do dia: último índice PT e ES, variação diária, médias e extremos de 30 dias (~2 KB) | A cada atualização |
| `metadata.json` | Última data, primeira data e cobertura | 3×/dia |

O `hoje.json` refere-se ao **último dia com índice português**, que é tipicamente ontem: o MIBGAS só publica o índice de um dia de gás depois de esse dia fechar. Os campos `data`, `e_hoje` e `dias_atraso` dizem sempre a que dia os valores pertencem.

Schema de `mibgas_spot.csv`:

```
dia,data_iso,mibgas_pt,mibgas_es,vtp_last,vtp_avg,pvb_last,pvb_avg,lng_es,avb_es
11/09/2026,2026-09-11,81.59,81.92,83.01,81.65,83.46,82.50,81.34,81.00
12/09/2026,2026-09-12,,,80.60,81.30,81.31,81.55,,
```

| Coluna | Índice | Disponível desde |
|---|---|---|
| `mibgas_pt` | Índice MIBGAS-PT — o dia de gás inteiro, no VTP | 17/03/2021 |
| `mibgas_es` | Índice MIBGAS-ES — o dia de gás inteiro, no PVB | 17/12/2015 |
| `vtp_last` / `vtp_avg` | Índice **day-ahead** do VTP — preço de fecho / média ponderada da sessão | 01/01/2023 |
| `pvb_last` / `pvb_avg` | Índice **day-ahead** do PVB — preço de fecho / média ponderada da sessão | 01/01/2023 |
| `lng_es` | GNL Espanha | 2018 (esparso) |
| `avb_es` | Armazenamento Espanha | 2021 |

- Preços em **€/MWh** (PCS). **Um campo vazio significa "não publicado nesse dia", nunca zero.**
- Só preços reais de mercado: sem futuros, sem preenchimento de lacunas. Os índices do dia de gás PT/ES saem **um a dois dias** depois da entrega e preenchem-se então — é o que mostra a segunda linha do exemplo, com os índices day-ahead já publicados e `mibgas_pt`/`mibgas_es` ainda vazios.

**Que coluna usar.** São todos índices do MIBGAS, e a diferença entre eles não é de metodologia mas de **âmbito** — quantas transações entram na conta. As definições abaixo são as da própria fonte, na aba `Definitions` do xlsx:

- **Índices day-ahead** — `vtp_last` / `vtp_avg` (Portugal) e `pvb_last` / `pvb_avg` (Espanha). Cobrem **um só produto** (D+1, D+3 ou fim de semana) numa **só sessão**. O `_last` é o *Last Price*, «um sinal do preço de fecho do mercado, filtrando os dados significativos e estimando o valor quando não há liquidez»; o `_avg` é o *Reference Price*, a média ponderada de todas as transações da sessão — «mais robusto e menos manipulável, mas pode divergir do preço de fecho».
- **Índices do dia de gás** — `mibgas_pt` e `mibgas_es`. Cobrem **todos os produtos** com entrega nesse dia, em **todas as sessões já concluídas**. É o valor definitivo do dia, e por isso só fecha um a dois dias depois da entrega. O `mibgas_es` é o único com série desde 2015.

**O que o site do MIBGAS mostra** nos cartões «Day Ahead PT» e «Day Ahead ES» é o `vtp_last` e o `pvb_last`. Se estiver a comparar números com mibgas.es, é com estas colunas que tem de comparar — não com `mibgas_pt`/`mibgas_es`.

Uma consequência prática: nos dias de entrega ainda futuros, o valor day-ahead publicado é **provisório**. O índice de um dia só fica fixado depois da sessão imediatamente anterior a esse dia; até lá vale a última cotação conhecida para essa entrega, que pode ser de vários dias antes.

Os dois índices day-ahead andam praticamente colados: entre 2023 e 2026, o `vtp_last` afastou-se do `pvb_last` mais de 1 €/MWh em apenas **5 % dos dias** (média de +0,05 €/MWh).

Já a distância entre o índice do dia de gás e o índice day-ahead da mesma zona é maior — e depende de qual das duas colunas day-ahead se usa. Como ambos são médias ponderadas, o índice do dia aproxima-se mais do `_avg` do que do `_last`, que é um sinal de fecho:

| Dias com diferença > 1 €/MWh | contra `_last` | contra `_avg` |
|---|---|---|
| `mibgas_pt` vs day-ahead VTP | 30 % | 19 % |
| `mibgas_es` vs day-ahead PVB | 16 % | 11 % |

Duas leituras: **misturar famílias engana mais do que comparar países**, e engana quase o dobro em Portugal do que em Espanha. Compare sempre `_avg` com o índice de referência, nunca `_last`, se o objetivo for medir a distância entre as duas famílias.

Se estiver a replicar a fórmula de um comercializador, confirme qual das quatro colunas ela refere.

#### `mibgas_futuros.csv`

```
dia,data_iso,produto,area,horizonte,rotulo,entrega_inicio,entrega_fim,dias_entrega,preco_ultimo,preco_referencia,volume_mwh
04/09/2026,2026-09-04,GYES_Y+1,ES,ano,2027,2027-01-01,2027-12-31,365,52.43,52.43,0.0
```

Os produtos a prazo negociados no MIBGAS, em **€/MWh**. Filtre por `horizonte`, que
vai do mais curto ao mais longo: `intradiario`, `dia`, `fim-de-semana`,
`resto-do-mes`, `mes`, `trimestre`, `estacao`, `ano`. O horizonte é lido do código do
produto, não deduzido das datas.

Atenção a `intradiario` *vs* `dia`: o intradiário (`GWD*`) entrega **no próprio dia da
sessão** e o day-ahead (`GDA*`) entrega de D+1 a D+3. Os dois têm `dias_entrega = 1`,
pelo que filtrar só por duração os confunde.

| Coluna | |
|---|---|
| `dia` | Dia de **negociação** (a cotação), não de entrega |
| `rotulo` | O período de entrega por extenso: `Maio 2025`, `3.º Trimestre 2025`, `Inverno 2025/26`, `2027` |
| `preco_ultimo` | *Last Price* — sinal de fecho da sessão; estima o valor quando não houve liquidez |
| `preco_referencia` | *Reference Price* — média ponderada das transações da sessão |

**O `rotulo` é a razão de ser deste ficheiro.** O MIBGAS identifica os produtos por
posição relativa — `GMES_M+2` é "o segundo mês a contar de agora", e o que isso
significa muda todos os meses. Sem o rótulo, uma série histórica de `GMES_M+2` mistura
entregas de meses diferentes. A coluna é derivada das datas de entrega, não de uma
tabela, por isso não precisa de manutenção anual.

Os produtos de médio e longo prazo (`GMES`, `GQES`, `GYES`, `GSES`, `GBoMES`) existem
só para **ES** — a liquidez forward está no hub espanhol. Portugal só tem o curto prazo:
`GWDPT` (intradiário), `GDAPT_D+1` a `D+3` (day-ahead) e `GWEPT` (fim de semana).
O horizonte mais distante cotado é o ano **Y+2** (em 2026, o ano de 2028).

A curva de 04/09/2026 em `preco_ultimo`, para dar uma ideia do que se lê aqui. Nos
produtos de entrega mais próxima, onde houve transações, o `preco_referencia` difere;
nos mais distantes não houve liquidez e as duas colunas coincidem — daí ser o
`preco_ultimo` o que dá uma curva completa:

```
Outubro 2026    71,13     4.º Trimestre 2026   71,18     Inverno 2026/27   69,08
Dezembro 2026   71,41     2.º Trimestre 2027   50,07     Inverno 2027/28   45,08
                          2027                 52,43     2028              34,58
```

#### `mibgas_ttf_spread.csv`

Schema:

```
dia,data_iso,produto,entrega_inicio,entrega_fim,spread,ttf_derivado
04/09/2026,2026-09-04,D+1,2026-09-05,2026-09-05,1.29,71.45
```

- `spread` em €/MWh: positivo = gás ibérico mais caro que o TTF europeu.
- `dia` é o dia de **negociação**; só há linhas em dias de sessão (~255/ano).
- **A chave é `(data_iso, produto, entrega_inicio)`, não `(data_iso, produto)`.** Os produtos
  de estação `W` e `S` são cotados para duas estações ao mesmo tempo — o inverno que vem e o
  seguinte — e aparecem **duas vezes na mesma sessão**, distinguidos só pela entrega. Em
  11/09/2026, `W` vale -0,625 para o inverno 2026/27 e -0,586 para o de 2027/28. Filtrar por
  `produto == "W"` devolve duas linhas: use também `entrega_inicio`.
- `ttf_derivado` (só para `D+1`) é uma **estimativa** com incerteza de cerca de 1 €/MWh, não o índice oficial da ICE. Validada contra as médias trimestrais da DG ENER.

### `data/mapas/` — Europa

| Pasta | Conteúdo | Atualização |
|---|---|---|
| `precos_qh/AAAA-MM.json` | Preços day-ahead por zona de mercado europeia (ENTSO-E, 48 zonas), um ficheiro por mês desde 2018-01. Por dia e zona: `avg`, `min`, `max` (+ horas) e `values` quarto-horários em €/MWh | 3×/dia |
| `precos_qh/metadata.json` | `{"ultima_data": "AAAA-MM-DD", "fusos": {"PT": "Europe/Lisbon", …}}`: o fuso de cada zona, que define o seu dia local | 3×/dia |
| `producao/AAAA-MM.json` | Mix de produção diário por país europeu (GWh/dia por tecnologia + consumo), desde 2026-01 | 3×/dia |
| `producao/metadata.json` | `{"ultima_data": "AAAA-MM-DD"}` | 3×/dia |
| `captura/AAAA-MM.json` | Preço capturado por zona e dia, desde 2026-01: `{dia: {zona: {"s": [€/MWh, GWh], "w": [€/MWh, GWh]}}}` — o preço day-ahead pesado pela produção solar (`s`) e eólica (`w`, onshore + offshore) do país, e essa produção. Nas zonas de um mesmo país usa-se a produção do país. Para um período: Σ(preço × GWh) / Σ GWh | cada 3h · 2×/dia |
| `captura/metadata.json` | `{"ultima_data": "AAAA-MM-DD"}` | cada 3h · 2×/dia |
| `reservas-gas/AAAA.json` | Reservas de gás natural por país europeu e da UE, por dia de gás, desde 2011 (**fonte: GIE AGSI**, atribuição obrigatória; Portugal com a REN nos dias que a AGSI ainda não confirmou): `{"paises": {"AT": [[cheio_pct, armazenado_twh, capacidade_twh, estado], …]}}`, posição i = `primeiro_dia` + i dias | 1×/dia |
| `reservas-gas/metadata.json` | `ultima_data` (o dia do mapa: o último da UE na AGSI; os dias da REN de Portugal podem ir um dia à frente nos ficheiros por ano) e, por país: o último dia até esse, o mesmo dia de há um ano e o mínimo, a média e o máximo desse dia nos cinco anos anteriores; `sem_dados` com os países sem armazenamento ou sem dados na AGSI. O Reino Unido só tem dados até 30/12/2020 | 1×/dia |
| `consumo_paises.json` | Consumo de eletricidade por país (GWh/dia), desde 2026-01: `dias` com o real, `previsao` com a previsão day-ahead onde ainda não há real (o dia seguinte e o dia a meio), e `quotas` com o peso fixo de cada país (consumo médio diário real nos últimos 365 dias, a dividir pela soma). Gerado a partir de `producao/` e usado para pesar pelo consumo a média europeia do europe-prices. AL, MK e XK não têm consumo na fonte | 3×/dia |

- O campo `resolution` diz sempre `PT15M`, mesmo no histórico horário: os valores horários são replicados pelos 4 quartos, para uniformidade.
- `values` pode conter `null` em dias parcialmente publicados.
- ⚠️ **`values` segue o relógio real do dia local de cada zona: 96 posições num dia normal, 92 no último domingo de março e 100 no último domingo de outubro.** A posição `i` é o quarto de hora que começa `i × 15` minutos depois da meia-noite local, no fuso indicado em `metadata.json` → `fusos`. A partir da mudança de hora, a posição deixa de coincidir com a hora do relógio: em outubro a hora que se repete aparece duas vezes seguidas, e em março a hora que não existe não ocupa posição nenhuma. Nesses dias, o `avg` é a média dos 92 ou 100 valores, e `min_hour`/`max_hour` levam « (2.ª)» (ex.: `02:00 (2.ª)`) quando o extremo cai na 2.ª passagem pela hora repetida.
- ⚠️ **Até 24/10/2026, os dias de mudança de hora tinham sempre 96 posições:** só a 1.ª passagem pela hora que se repete, e a hora que não existe preenchida com o valor anterior. Nesse dia, os 17 dias de mudança de hora desde 2018 foram refeitos a partir das fontes. Só os 6 dias da IT-Calabria de 2018 a 2020 ficaram com as 96 posições antigas, porque a ENTSO-E já não os tem.
- ⚠️ **A Roménia até 17/06/2021, a Polónia até 19/11/2019 e a Bulgária até 21/01/2022 vinham da ENTSO-E na moeda local (RON, PLN e BGN), e até outubro de 2026 estavam gravadas como se fossem euros.** Foram então convertidas: BGN à taxa fixa de 1,95583; RON à taxa do BNR publicada no último dia útil antes do dia do leilão, que é a que o OPCOM usou (com ela, o preço romeno fica igual ao da Hungria nas horas acopladas em 1217 dos 1220 dias que as têm); PLN à taxa de referência do BCE do dia de entrega. Esses zona-dias têm `moeda_original` e `taxa_cambio` (euros = valor original / `taxa_cambio`), e a taxa de cada dia está também em `scripts/taxas_cambio_precos_qh.csv`. Os preços novos já só entram em euros: uma série noutra moeda é posta de parte.

### `data/agregados/` — Séries pré-calculadas

Derivados de `data/omie/`, `data/producao/` e `data/erc/`, para quem quer médias e totais sem descarregar as séries quarto-horárias completas (~115 MB).

| Ficheiro | Conteúdo | Tamanho |
|---|---|---|
| `omie_anual.csv` | Preços OMIE por ano, 2010–presente (dia português) | 3 KB |
| `omie_mensal.csv` | Por mês | 36 KB |
| `omie_diario.csv` | Por dia | 1,1 MB |
| `omie_es_anual.csv` | Preços OMIE de Espanha por ano, 2010–presente (dia espanhol) | 2 KB |
| `omie_es_mensal.csv` | Por mês | 24 KB |
| `omie_es_diario.csv` | Por dia | 780 KB |
| `tar_omie_btn.csv` | **A TAR de energia em BTN e o OMIE PT de cada período da TAR**, desde 2010 (€/MWh, sem IVA): `de`, `ate`, `ate_omie` e `dias` (o período em curso vai até ao último dia leiloado; vazio e 0 num período que ainda não começou); a TAR da tarifa simples (`tar_simples`), bi-horária (`tar_bi_fv`, `tar_bi_v`) e tri-horária (`tar_tri_p`, `tar_tri_c`, `tar_tri_v`), de `data/regulado/tar_btn_historico.csv`; o OMIE médio do período (`omie`) e em cada período horário dos ciclos diário e semanal (`omie_bd_fv`, `omie_bd_v`, `omie_bs_fv`, `omie_bs_v`, `omie_td_p`, `omie_td_c`, `omie_td_v`, `omie_ts_p`, `omie_ts_c`, `omie_ts_v`), só com os dias já leiloados; e **o OMIP anual** de cada ano, de `data/omie/historico/omip_historico_AAAA.csv` (de 2010 a 2025, de `omip_anual_historico.csv`, só com o produto anual): a sessão usada (`omip_sessao`, a última antes de 1 de janeiro do ano, fixa o ano todo; num ano que ainda não começou, a mais recente), o produto anual PT (`omip`) e o mesmo em cada período horário (`omip_bd_fv` … `omip_ts_v`), com uma previsão própria: o OMIP é um só preço para todas as horas, e cada dia leva o produto mais curto da sessão que o cobre mais a diferença entre o OMIE desse período horário e o OMIE médio do mesmo mês nos 12 meses completos antes da sessão, acertado ao produto anual. Quando a ERSE publica a TAR do ano seguinte, esse ano entra só com o OMIP | 5 KB |
| `eolica_solar/eolica_solar_AAAA.csv` | **A eólica e a solar de Portugal Continental hora a hora**, desde 2010, um ficheiro por ano (pelo dia de Portugal): `data_utc` (o início da hora, em UTC; os dias da mudança da hora têm 23 e 25 horas), `eolica` e `solar` (MW, a média dos quatro quartos de hora da REN). A solar é a que entra na rede, sem o autoconsumo. Gerado por `scripts/gerar_eolica_solar.py` | 210 KB por ano |
| `producao_anual.csv` | Produção, consumo, quota renovável e dependência de Espanha por ano | 3 KB |
| `producao_mensal.csv` | Por mês | 28 KB |
| `producao_diario.csv` | Por dia | 768 KB |
| `erc_resumo.json` | Encargos de regulação (ERC) da REN: intervalo publicado, componentes, intervalos dos ficheiros abaixo, os grupos e os nomes dos tipos de encargo (`tipos`) e a **previsão própria** para os 14 dias seguintes ao último publicado (o cálculo dos simuladores), com o erro dessa previsão em cada antecedência, medido no último ano — o único bloco que não é real. Em `solar`, por mês e classe de quota solar no quarto de hora, os quartos de hora, os MWh, os € e os € de cada componente. Alimenta a página [/erc](https://www.tiagofelicia.pt/erc) | 47 KB |
| `erc_diario/AAAA.json` | Um ficheiro por ano. `mercado`: por dia de mercado, `[MWh, €, € de cada componente]` (os totais da REN; Σ€ ÷ ΣMWh de um mês bate com o resumo mensal dela). `dias`: por dia em hora de Portugal, o ERC (`e`, €/MWh) e o consumo (`m`, MWh) de cada hora, o OMIE PT médio de cada hora (`o`), os quartos de hora no dia (`n`), o mais caro e o mais barato (`max`, `min`), o fator de perdas médio (`p`) e, por ciclo e período horário pela ordem de `ordem_c`, o ERC pesado pelo perfil ERSE BTN C e a soma dos pesos × 1000 (`c`), e a quota solar de cada hora (`s`, %: produção solar ÷ consumo, dos dados de produção da REN). `p` e `c` só desde 2025 | 220–275 KB/ano |
| `erc_omie/AAAA-MM.json` | Um ficheiro por mês, desde 03/2024: por dia e quarto de hora (hora de Portugal), o OMIE PT (vazio na última hora do último dia, que ainda não foi leiloada), o ERC (o real ou, nos dias ainda sem valor publicado, a previsão própria, com `erc_previsto` = quantos quartos de hora o são) e o fator de perdas BT da ERSE (desde 2025). `slots` só aparece nos dias de mudança de hora (92 ou 100 quartos de hora) | ~50 KB/mês |
| `erc_tipo/AAAA.json` | Um ficheiro por ano, da vista Tipo da REN: por dia de mercado, uma lista plana `[quartos de hora, i, €, quantidade, i, €, quantidade, …]`, em que `i` é a posição do código em `codigos`. € positivo = custo, negativo = receita; a quantidade está em MWh ou MW (bandas), como na REN. A soma dos códigos de um dia dá a soma das componentes de `erc_diario`. Os nomes, a unidade e o grupo de cada código estão em `erc_resumo.json` → `tipos` | 150–230 KB/ano |
| `agentes/AAAA.json` | Um ficheiro por ano, para a página [/quotas-agentes](https://www.tiagofelicia.pt/quotas-agentes): por dia de mercado, `[MWh e € do mercado, i, MWh, €, …]` com o consumo e o ERC de cada agente (BRP; `i` = posição em `agentes`), e, por mês, o consumo de cada agente em cada hora (`perfis`, hora de Portugal; `"_"` = mercado). Consumo do agente = (ERC do agente ÷ ERC total) × consumo do mercado, período a período (a REN reparte o ERC ao mesmo €/MWh por todos); nos períodos com ERC ≈ 0, a quota do agente nesse dia. Nomes, nomes curtos, primeiro e último dia e cor em `agentes/metadata.json`. Um agente pode representar vários comercializadores | ~250 KB/ano |
| `mercados_trimestral.csv` | Médias por trimestre, desde 2010, para a página [/mercados-trimestre](https://www.tiagofelicia.pt/mercados-trimestre): uma linha por trimestre (`AAAA-Tn`) e indicador, com `valor`, `unidade`, `n` (dias, dias de cotação ou leilões que entraram) e `de`/`ate` (a primeira e a última data). Indicadores: `omie_pt` e `omie_es` (média simples dos quartos de hora, dias em hora de Portugal), `omie_pt_horas_negativas` (soma das horas com o OMIE PT abaixo de zero), `erc` (Σ€ ÷ ΣMWh, por dia de mercado), `omip_pt_trimestre` e `omip_pt_ano` (OMIP PT, média dos fechos diários durante o trimestre do contrato do trimestre e do ano seguintes; só desde 20/10/2025), `mibgas_pt` e `mibgas_es` (índices de referência, média dos dias), `mibgas_es_trimestre` e `mibgas_es_ano` (futuros MIBGAS ES, idem; só Espanha os tem) e `co2_eua` (EUA nos leilões da EEX, pesado pelo volume). Os contratos a prazo escolhem-se pela data de entrega | 22 KB |
| `servicos_sistema/AAAA-MM.json` | Um ficheiro por mês, para a página [/servicos-sistema](https://www.tiagofelicia.pt/servicos-sistema): por dia e hora (hora de Portugal), o OMIE PT médio (`o`) e, por indicador (redução de geração, desvios em excesso e em falta, energia de reserva aFRR/mFRR/RR a subir e a descer, restrições técnicas, bandas), a quantidade (`q`, MWh ou soma dos MW) e o valor (`e`, €; positivo = custo). `n` (quartos de hora de cada hora) só nos dias de mudança de hora. Os indicadores (códigos da vista Tipo e unidade) e o OMIE PT médio de cada dia estão em `servicos_sistema/metadata.json` | ~100 KB/mês |

Cada linha traz `dias` (e `quartos`, no OMIE) com quantos entraram no cálculo — é assim que se vê que o mês ou ano corrente ainda está incompleto.

Os agregados de produção acabam com a **dependência de Espanha**: `horas_consumo` (horas com consumo publicado), `horas_dep_es30` (dessas, as horas em que a importação líquida de Espanha — importação − exportação — chegou a 30% do consumo da hora), `preco_pt_dep_es30` e `preco_pt_outras_horas` (OMIE PT médio dessas horas e das restantes, média simples das horas). As horas contam-se pelo `data_utc`.

Os agregados OMIE incluem o **preço médio por período do ciclo horário BTN** (`bd_v`, `bd_f`, `bs_v`, `bs_f`, `td_v`, `td_c`, `td_p`, `ts_v`, `ts_c`, `ts_p`), o que permite comparar tarifários bi e tri-horários sem reprocessar as séries.

Cada linha traz também **quando aconteceram o mínimo e o máximo**: `pt_min_utc` e `pt_max_utc` são o primeiro quarto de hora com esse preço (em UTC, como o `data_utc`), e `pt_min_n` e `pt_max_n` dizem em quantos quartos de hora esse preço se repetiu. Até 30/09/2025 o mercado diário era horário, por isso aí cada hora conta 4 quartos de hora.

Os agregados OMIE acabam com a **diferença entre o meio-dia e o fim da tarde**: `rampa_meio_dia` (o preço mais baixo das horas que começam entre as 10h e as 16h), `rampa_fim_tarde` (o mais alto das que começam entre as 17h e as 21h), `rampa_dif` (fim da tarde − meio-dia) e `rampa_bateria` (a margem de uma bateria com 85% de rendimento de ida e volta: fim da tarde − meio-dia ÷ 0,85). O preço de cada hora é a média dos seus quartos de hora, e as horas são as do dia de cada ficheiro (Portugal nos `omie_*`, Espanha nos `omie_es_*`). No diário vêm também `rampa_meio_dia_hora` e `rampa_fim_tarde_hora` (a hora a que começa o mínimo e o máximo); no mensal e no anual, as médias dos dias, `rampa_dias` (os dias que entraram: só os que têm todas as horas das duas janelas) e `rampa_dias_bateria` (em quantos a margem da bateria foi positiva).

Os `omie_es_*.csv` são os mesmos preços agrupados pelo **dia espanhol** (CET/CEST, o dia de mercado do OMIE, que começa às 23:00 do dia anterior em Portugal), como o OMIE publica as médias de Espanha. Têm `es_medio`, `es_min`, `es_max`, `es_desvio`, `horas_negativas` (contadas nas horas de Espanha), `es_min_utc`, `es_min_n`, `es_max_utc` e `es_max_n`, mais o preço de Portugal nas mesmas horas (`pt_medio`) e a diferença média `spread_es_pt`. Não têm os períodos BTN, que são da tarifa portuguesa. O 1.º dia, 01/01/2010, tem 23 horas: a hora 00:00–01:00 CET é 31/12/2009 em Portugal, antes do início da série. Nos `omie_*.csv` (dia português), o `es_medio` é Espanha nas horas do dia português.

**Os dias futuros estimados a partir dos futuros OMIP estão excluídos** — estes ficheiros contêm apenas dias com preço real de mercado. No último desses dias fica também de fora a última hora de Portugal (23:00–24:00, que é 00:00–01:00 CET do dia seguinte, ainda por leiloar): esse dia aparece com menos 4 quartos de hora (92 num dia normal) até sair o leilão seguinte. Nos `omie_es_*.csv` esse dia fica completo, porque essa hora já é do dia seguinte em Espanha.

### `data/resumo/` — Resumo do dia

O resumo de cada dia dos mercados de energia, num só ficheiro leve, para a página [Resumo do dia](https://www.tiagofelicia.pt/resumo-do-dia) do site. Deriva dos outros ficheiros deste repositório: não há nada de novo, só as contas feitas.

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `resumo_dia.json` | O resumo de hoje (~25 KB): o OMIE PT de hoje, de amanhã e dos últimos 14 dias, com as médias da semana e do mês, em hora de Portugal (`omie.pt`) e em hora de mercado (`omie.cet`), e o OMIE ES do dia de mercado, com o contexto desde 2010 («o dia mais caro desde…»), os novos máximos e mínimos quarto-horários de hoje e de amanhã (o quarto de hora mais caro ou mais barato do dia, quando passaram 30 dias ou mais desde um preço tão alto ou tão baixo; `omie.pt.extremos` e `omie.cet.extremos`) e as horas negativas do ano; o preço final nos tarifários indexados (a mediana e o intervalo entre tarifários, sem nomes, na opção simples e no bi-horário de ciclo diário); Portugal entre as zonas de preço europeias (a posição e a média europeia pesada pelo consumo, como no mapa de preços); o índice MIBGAS PT e ES; os futuros OMIP PT e MIBGAS ES do mês, do trimestre e do ano seguintes, com a variação face à sessão anterior e a uma semana, sempre para a mesma entrega; o ERC (último dia, 7 dias, mês, componentes e a previsão própria dos dias seguintes); a produção por fonte do último dia completo da REN (com o perfil quarto-horário, os picos, os recordes desde 2010 e a comparação com uma semana e um ano antes), as emissões de CO2 de ciclo de vida e a de hoje até agora, o consumo e o abastecimento, de onde veio a eletricidade importada (`producao.origem_importacoes`), a meta de 2030 (`producao.meta_2030`) e quanto falhou a previsão da véspera do vento, do sol e do consumo nesse dia e no mês (`producao.previsao`, com as horas de preço zero ou negativo à parte); a água nas albufeiras (as contas da página das albufeiras, com os provisórios do InfoÁgua); as reservas de gás PT, ES e UE; e os leilões de CO2 | A cada atualização |
| `AAAA/resumo_AAAA-MM-DD.json` | O arquivo: o resumo de cada dia, como ficou na última atualização desse dia, desde 23/10/2026. Os dias de 23/10 a 29/11/2026, antes da página, foram reconstruídos com o estado deste repositório no fim de cada dia (o último commit antes da meia-noite de Lisboa); nesses faltam as albufeiras até 30/10 e as reservas de gás até 22/11, que ainda não estavam nos dados | 1 ficheiro por dia |

No OMIE, um quarto de hora só conta se o seu **dia de mercado** já foi leiloado. Em hora de Portugal (`omie.pt`), o último dia publicado acaba por isso às 23:00 (`reais` = 92 de 96 `quartos`); em hora de mercado (`omie.cet`), das 23:00 da véspera às 23:00 em Portugal, está completo e as médias são as que o OMIE publica. Os valores vêm com 4 casas decimais, para serem arredondados uma só vez. Cada bloco é independente: se a sua fonte faltar, vem a `null` e o motivo fica em `erros`.

### `data/emissoes/` — Intensidade carbónica e preço do CO₂

Emissões da produção elétrica nacional, calculadas a 15 minutos desde 2010 a partir de `data/producao/`.

| Ficheiro | Conteúdo |
|---|---|
| `intensidade_diaria.csv` | Por dia, 2010–presente |
| `intensidade_mensal.csv` | Por mês |
| `intensidade_anual.csv` | Por ano |
| `intensidade_perfil_horario.csv` | Média por hora do dia × ano |
| `fatores_emissao.csv` | Os fatores usados e a sua proveniência |
| `origem_importacoes_diaria.csv` | **De onde vem a eletricidade importada**, por dia, desde 2015: `importacao_gwh` (o saldo importador dos quartos de hora em que Portugal importou) repartida em `imp_renovavel_gwh`, `imp_nuclear_gwh`, `imp_fossil_gwh` e `imp_outros_gwh`, a parte que passou por França (`imp_via_franca_gwh`, `imp_nuclear_franca_gwh`), `imp_sem_origem_gwh` (horas sem dados de Espanha, com a mistura média do dia), `horas_importacao`, os pesos para somar dias (`energia_consumo_gwh`, a produção mais o saldo importador, e `abastecimento_gwh`, renovável + fóssil + saldo), a intensidade da importação, da produção e do **consumo** (`intensidade_importacao`, `intensidade_producao`, `intensidade_consumo`) e a mistura do consumo (`consumo_renovavel_perc`, `consumo_nuclear_perc`, `consumo_fossil_perc`, `consumo_outros_perc`) |
| `origem_importacoes_mensal.csv`, `origem_importacoes_anual.csv` | O mesmo, por mês e por ano |
| `origem_importacoes_horaria/AAAA-MM.csv` | A mistura do que sai de Espanha, hora a hora (UTC): `renovavel`, `nuclear`, `fossil`, `outros`, `via_franca`, `nuclear_franca` (%) e `intensidade_gco2_kwh` |
| `origem_importacoes_fatores.csv` | Os fatores usados para Espanha e França |

Unidade: **gCO₂eq/kWh**. Fatores: **IPCC AR5**, WG3 Annex III, Tabela A.III.2 (medianas de ciclo de vida).

⚠️ **Âmbito — ler antes de usar:**

- São emissões de **ciclo de vida** (construção, fabrico, operação, desmantelamento), não emissões diretas de combustão. **Não são comparáveis** com o Inventário Nacional da APA nem com o indicador da EEA, que contabilizam só emissões diretas. Os valores aqui são, por construção, mais altos.
- Os `intensidade_*.csv` são a intensidade da **produção nacional**, não do consumo. Portugal importa de Espanha — em 2024, 25,5 % do consumo. As colunas `saldo_importador_gwh` e `importacao_perc_consumo` dizem quando a diferença é material.
- A intensidade do **consumo** está nos `origem_importacoes_*.csv`, desde 2015. Em cada hora, o que sai de Espanha leva a mistura do que lá se produziu mais o que entrou de França (com a mistura francesa); o armazenamento fica de fora, como no Abastecimento da REN (até dezembro de 2022, a ENTSO-E soma a turbinação por bombagem de Espanha à hídrica, que conta como tal: perto de 1% do que Espanha produziu), e a fronteira com Marrocos não está na ENTSO-E. Nas horas sem a produção francesa na ENTSO-E, usa-se a mistura francesa da mesma hora do dia anterior ou do seguinte. O saldo importador é o da REN, quarto de hora a quarto de hora; quando Portugal exporta, o que sai leva a mistura portuguesa desse momento. O nuclear usa 12 gCO₂eq/kWh (IPCC AR5); petróleo, resíduos e «outros» usam os 700 da «Outra Térmica».
- No perfil horário, as horas de maior sol **não** são as mais limpas: em ciclo de vida o solar (48) é cerca do dobro da hídrica (24), pelo que ao meio-dia a intensidade sobe face às horas de predomínio hídrico. Em emissões diretas o resultado inverteria-se.

#### `eua_co2.csv` — Leilões de licenças de CO2 (EU ETS)

```
dia,data_iso,leilao,zona,contrato,tipo,estado,preco_eur_t,minimo_eur_t,maximo_eur_t,mediana_eur_t,volume_tco2,racio_cobertura,licitantes,receita_eur,receita_pt_eur
10/09/2026,2026-09-10,Auction 4. Period CAP3 EU,EU,T3PA,EUA,successful,85.16,42.0,120.0,85.16,2791500,1.28,25,237724140,4428320
```

Resultados dos leilões primários de licenças de emissão da União Europeia, desde 07/01/2020. Fonte: **[EEX](https://www.eex.com)**, a plataforma comum de leilões da UE. Cerca de 220 leilões por ano.

| Coluna | |
|---|---|
| `preco_eur_t` | Preço de fecho do leilão, **€/tCO₂**. Vazio se o leilão foi cancelado |
| `tipo` | `EUA` (licenças gerais) ou `EUAA` (aviação) — **filtre por esta coluna** |
| `racio_cobertura` | Procura a dividir pela oferta; abaixo de 1 o leilão fica deserto |
| `receita_pt_eur` | A parte da receita que cabe a **Portugal**. Só nos leilões da UE: os nacionais (DE, PL) não repartem |

- **A chave é `(data_iso, leilao, contrato)`**, não a data. Há dias com dois leilões e preços diferentes — por exemplo um da UE e um da Polónia.
- É o mercado **primário** (fecho do leilão), não o spot do secundário. Diferem tipicamente algumas dezenas de cêntimos.
- Os leilões cancelados ficam na série, com `estado` diferente de `successful` e preço vazio: são eventos reais do mercado.

**Para que serve: o custo de transformar gás em eletricidade.** Com este ficheiro, o `mibgas_spot.csv` e o `omie_diario.csv` fecha-se a conta do custo variável de um ciclo combinado:

```
custo (€/MWh elétrico) = gás / rendimento  +  preço_CO₂ × 0,2016 / rendimento
```

onde 0,2016 tCO₂/MWh térmico é o valor por omissão do regulamento de monitorização da UE para gás natural, e um CCGT moderno ronda os 55 % de rendimento. A diferença para o preço do OMIE é o *clean spark spread*. Em 12/09/2026, com gás a 81,53 e CO₂ a 85,01, um CCGT a 55 % precisava de **179,40 €/MWh** — e o OMIE fez média de 118,07.

⚠️ **Não reutilize os fatores de `fatores_emissao.csv` nesta conta.** Esses são de ciclo de vida (IPCC AR5); aqui é preciso o fator de **combustão apenas**, que é o único que o ETS cobra.

### `data/precos-consumidor/` — Preços ao consumidor na Europa (Eurostat)

O preço médio da eletricidade e do gás natural pago pelas famílias e pelas empresas em cada país europeu (os 27 da UE, a média da UE e da zona euro, e os países da EFTA e candidatos que publicam), como o Eurostat o recolhe ao abrigo do Regulamento (UE) 2016/1952. É a página [/europe-consumer-prices](https://www.tiagofelicia.pt/europe-consumer-prices) do site.

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `eletricidade_precos_familias.csv` | **Eletricidade, famílias**, por semestre desde 2007-S1, nas faixas de consumo anual DA (< 1 000 kWh), DB (1 000–2 499), DC (2 500–4 999), DD (5 000–14 999) e DE (≥ 15 000), e TOT (todas). Fonte: Eurostat, `nrg_pc_204` | Semestral (verificada 1×/semana) |
| `eletricidade_precos_empresas.csv` | **Eletricidade, empresas** (não domésticos), nas faixas IA (< 20 MWh), IB (20–499), IC (500–1 999), ID (2 000–19 999), IE (20 000–69 999), IF (70 000–149 999) e IG (≥ 150 000 MWh), e TOT. Fonte: `nrg_pc_205` | Semestral |
| `gas_precos_familias.csv` | **Gás natural, famílias**, nas faixas D1 (< 20 GJ, cerca de 5 600 kWh), D2 (20–199 GJ) e D3 (≥ 200 GJ), e TOT. Fonte: `nrg_pc_202` | Semestral |
| `gas_precos_empresas.csv` | **Gás natural, empresas**, nas faixas I1 (< 1 000 GJ) a I6 (≥ 4 000 000 GJ), e TOT. Fonte: `nrg_pc_203` | Semestral |
| `eletricidade_componentes_familias.csv`, `eletricidade_componentes_empresas.csv` | **De que é feito o preço da eletricidade**, por ano desde 2017, nas mesmas faixas (nas empresas também IA-IF, todas menos a IG). Fonte: `nrg_pc_204_c`, `nrg_pc_205_c` | Anual |
| `gas_componentes_familias.csv`, `gas_componentes_empresas.csv` | O mesmo para o gás (nas empresas também I1-I5). Fonte: `nrg_pc_202_c`, `nrg_pc_203_c` | Anual |
| `metadata.json` | Por ficheiro: o código e o título do Eurostat, a data da última atualização lá, o primeiro e o último período, as linhas e os países. Em `grupos`, o último período de cada grupo e o dia em que acaba | Quando os dados mudam |

Colunas dos preços: `periodo` (`AAAA-S1` = janeiro a junho, `AAAA-S2` = julho a dezembro), `pais` (código do Eurostat: `EL` = Grécia, `UK` = Reino Unido, `XK` = Kosovo, `EU27_2020` = média da UE a 27, `EA` = média da zona euro), `banda`, `sem_impostos`, `sem_iva` (sem o IVA e os outros impostos recuperáveis), `com_impostos` (em €/kWh; no gás, poder calorífico superior), `pps_sem_impostos`, `pps_sem_iva`, `pps_com_impostos` (o mesmo em paridade de poder de compra: PPS por kWh) e `estado` (as marcas do Eurostat nos valores da linha, juntas: `e` estimado, `p` provisório, `d` definição diferente, `b` quebra de série, `n` pouco significativo, `u` pouco fiável).

Colunas dos componentes (€/kWh, por `ano`, `pais` e `banda`): `energia_fornecimento`, `redes`, `impostos_taxas` (todos os impostos e taxas, **com** o IVA), `iva`, e as parcelas dos impostos `impostos_renovaveis`, `impostos_capacidade`, `impostos_ambientais`, `impostos_nuclear` e `impostos_outros` (somadas ao `iva` dão o `impostos_taxas`, a menos de arredondamentos), as reduções e isenções declaradas à parte, já descontadas nas parcelas (`reducoes_total`, `reducoes_renovaveis`, `reducoes_capacidade`, `reducoes_ambientais`, `reducoes_nuclear`, `reducoes_outras`; o sinal varia de país para país) e `estado`. `energia_fornecimento + redes + impostos_taxas` dá o preço com todos os impostos; sem o `iva`, o preço sem IVA.

- O Eurostat publica o 1.º semestre em outubro e o 2.º em abril ou maio do ano seguinte; os componentes de um ano, em outubro do ano seguinte.
- As médias da UE e da zona euro são do Eurostat, pesadas pelo consumo de cada país (não são a média simples dos países).
- Uma faixa que um país não publica (confidencial ou sem consumidores) não tem linha. Um preço pode ser negativo: nos Países Baixos, as famílias da faixa DA pagaram −0,92 €/kWh em 2022, porque a devolução fixa do imposto sobre a energia é maior do que a conta.
- Os valores são os do Eurostat, sem alterações; a moeda nacional (NAC) não entra.

### `data/renovaveis/` — Renováveis e metas 2030 (Eurostat, PNEC 2030)

A percentagem de renováveis e a potência renovável instalada em cada país europeu, como as conta o Eurostat (a mesma conta das metas europeias), e as metas de Portugal para 2030 do Plano Nacional de Energia e Clima (PNEC 2030). É a página [/meta-2030](https://www.tiagofelicia.pt/meta-2030) do site, e entra no Balanço Histórico e no Resumo do dia.

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `quota_renovaveis.csv` | **Quota de renováveis**, por ano desde 2004 e por país: `total` (no consumo final bruto de energia), `eletricidade` (RES-E), `transportes` (RES-T) e `aquecimento_arrefecimento` (RES-H&C), em %, e o `estado` (marcas do Eurostat). Fonte: Eurostat, `nrg_ind_ren` | Anual (verificada 1×/semana) |
| `potencia_renovavel.csv` | **Potência instalada** no fim de cada ano, desde 1995, por país, em MW: `hidrica` (= `hidrica_pura` + `hidrica_mista` + `hidrica_bombagem_pura`), `eolica` (= `eolica_terra` + `eolica_mar`), `solar_fv`, `solar_termica`, `geotermica`, `ondas`, `biomassa_solida`, `biogas`, `residuos_urbanos` e o `estado`. Fonte: Eurostat, `nrg_inf_epcrw` | Anual (verificada 1×/semana) |
| `producao_eletricidade.csv` | **Produção bruta de eletricidade**, por ano desde 1995 e por país, em GWh: `total`, `renovavel` (sem a bombagem), `hidrica` (sem a bombagem), `hidrica_bombagem`, `eolica`, `solar_fv` e o `estado`. Fonte: Eurostat, `nrg_bal_peh` | Anual (verificada 1×/semana) |
| `balanco_eletricidade.csv` | **O balanço da eletricidade**, por ano desde 1995 e por país, em GWh: `producao_bruta`, `importacao`, `exportacao` e o `estado`. O consumo bruto da meta é `producao_bruta + importacao − exportacao`. Fonte: Eurostat, `nrg_cb_e` | Anual (verificada 1×/semana) |
| `estimativa_eletricidade.csv` | **Estimativa própria da eletricidade renovável de Portugal na conta da meta**, por ano desde 2014: `ano`, `ate` e `dias` (o período, de 1 de janeiro), `ano_completo`, `fiavel` (1 se o período chega a 30 de setembro ou o ano está completo), `estimativa` (%), `estimativa_sem_correcao`, `correcao`, `ano_base` (o ano do Eurostat de onde vêm os fatores), `sem_normalizacao` (a conta da REN do mesmo período), `oficial` e `erro` (nos anos já publicados). Gerada por `scripts/gerar_estimativa_renovaveis.py` | Diária |
| `metas_pnec2030.json` | **As metas de Portugal para 2030**: por meta, o `id`, o `nome`, a `unidade`, a `meta_2030`, a meta `anterior` (do PNEC de 2020), o `previsto_2025` e a `trajetoria` (o que o plano previa para os anos intermédios), uma `nota`, a `serie` deste conjunto que a mede (`ficheiro:coluna`) e a `fonte` (a tabela e a página do plano); e o plano, o diploma que o aprovou e a ligação para o PDF | Quando o plano muda |
| `metadata.json` | Por ficheiro: o código e o título do Eurostat, a data da última atualização lá, o primeiro e o último ano, as linhas e os países. Em `grupos`, o último ano de Portugal (`quotas`: eletricidade; `potencia`: solar) e o dia em que acaba | Quando os dados mudam |

- **Não é a percentagem da produção.** A conta da Diretiva das Renováveis (a das metas) usa, na eletricidade, a hídrica e a eólica de um ano médio (normalizadas: a hídrica com a média de 15 anos por MW instalado, a eólica com a de 5), não conta a bombagem e divide pelo consumo bruto de eletricidade, com as importações. A conta da REN («as renováveis abasteceram X% do consumo») usa a produção real: num ano seco, como 2022, dá muito menos (49,3% contra 61,0%); num ano chuvoso, mais.
- O Eurostat publica as quotas de um ano no ano seguinte, primeiro só o `total` e a `eletricidade`, provisórios (`p`), e revê-os depois; a potência instalada sai perto de dois anos depois do fim do ano.
- **A estimativa própria** faz a conta da meta com os dados diários da REN (`data/agregados/producao_diario.csv`): a hídrica com a média dos últimos 15 anos por MW instalado e a eólica com a dos últimos 5, cada ano no mesmo período (de 1 de janeiro até ao mesmo dia); cada parcela passa à escala do Eurostat (produção bruta, autoconsumo, consumo bruto com as importações) com os números do `ano_base`, e corrige-se o desvio que a conta teve nesse ano face ao oficial. Nos anos já publicados, a linha é a estimativa que se teria feito com o ano anterior como base: de 2014 a 2025 falhou o oficial em 0,7 pontos em média (no máximo 1,5). Num ano a meio, o inverno pesa muito: até 31 de março falha 13 pontos em média, até 30 de setembro 0,5; por isso a coluna `fiavel`.
- As metas do PNEC 2030 revisto: aprovado pela Resolução da Assembleia da República n.º 127/2025, de 10 de abril (versão final entregue à Comissão Europeia em novembro de 2024). A meta da eletricidade (93%) é na conta do Eurostat (SHARES) e não conta a eletricidade usada para produzir hidrogénio; o plano prevê ainda que 96% da eletricidade produzida em 2030 seja renovável, contando com essa. As trajetórias vêm das Tabelas 9 e 10 do plano (p. 50–51; para 2025, 86% na eletricidade e 40% em toda a energia) e a potência da Tabela 11 (p. 61).
- Os valores são os do Eurostat, sem alterações. `EU27_2020` é a UE a 27; `EL` é a Grécia.

### `data/erc/` — Encargos de regulação imputados ao consumo (REN)

O custo dos serviços de sistema (restrições técnicas, reserva de aFRR e mFRR, desvios…) que a REN, como gestor do sistema, imputa ao consumo, a cada **15 minutos**, desde **14/03/2024** (antes disso a REN não publica). Fonte: **[REN — SIME](https://mercado.ren.pt/PT/Electr/InfoMercado/InfSistema/ERC/Paginas/default.aspx)**, as três páginas ERC-ISP, ERC-BRP e ERC-Tipo. Um ficheiro por mês, atualizado 2×/dia; a REN publica com cerca de 2 dias de atraso.

ℹ️ Ao contrário dos outros datasets, este não é atualizado por um workflow do GitHub Actions: o servidor da REN só aceita ligações de alguns países europeus e os runners do GitHub ficam nos EUA. A recolha corre numa máquina em Portugal (`scripts/atualizar_erc_ren.py`, por tarefa agendada) e os dados chegam por push.

| Ficheiro | Conteúdo | Tamanho |
|---|---|---|
| `isp/erc_isp_AAAA-MM.csv` | Por período: total, componentes e consumo de mercado | ~0,4 MB/mês |
| `brp/erc_brp_AAAA-MM.csv` | O total repartido por agente de mercado (BRP) | ~1,1 MB/mês até 09/2025, ~2,3 MB/mês depois |
| `tipo/erc_tipo_AAAA-MM.csv` | O total repartido por tipo de encargo, com quantidade | ~2 MB/mês |
| `erc_tipo_codigos.csv` | O que significa cada código do `tipo` (PT e EN) e a unidade da quantidade | 10 KB |
| `erc_agentes.csv` | O nome oficial de cada agente do `brp` (`codigo,nome,unidade_programacao,tipo_unidade`), da lista de unidades de programação da REN: o da unidade de comercialização ou, se não houver, o de uma unidade de venda | 4 KB |

#### `erc_isp_AAAA-MM.csv`

```
dia,data_iso,periodo,intervalo,data_utc,consumo_mwh,erc_total_eur,erc_total_eur_mwh,rt_pdbf_eur,rt_pdbf_eur_mwh,rt_pdvd_eur,rt_pdvd_eur_mwh,rt_phf_eur,rt_phf_eur_mwh,banda_afrr_eur,banda_afrr_eur_mwh,banda_mfrr_eur,banda_mfrr_eur_mwh,outros_eur,outros_eur_mwh
30/09/2026,2026-09-30,1,[23:00-23:15[,2026-09-29 22:00,1599.164,23678.393,14.807,7607.624,4.757,,,,,14055.25,8.789,3465.698,2.167,-1450.179,-0.907
```

| Coluna | |
|---|---|
| `dia`, `data_iso` | Dia de **mercado** (hora de Espanha), não dia civil: o período 1 de 30/09 é das 23:00 às 23:15 de **29/09** em hora de Portugal |
| `periodo` | 1 a 96 (92 e 100 nos dias de mudança de hora). A chave é `(data_iso, periodo)` |
| `intervalo` | Hora de Portugal. Repete-se ou salta nos dias de mudança de hora; o `data_utc` (início do período) não |
| `consumo_mwh` | Consumo de mercado no período, MWh |
| `erc_total_eur`, `erc_total_eur_mwh` | O total, em € e em €/MWh de consumo |
| `rt_pdbf_*`, `rt_pdvd_*`, `rt_phf_*` | Restrições técnicas no PDBF (programa diário base), após o PDVD (programa viável definitivo) e no PHF (programa horário final) |
| `banda_afrr_*`, `banda_mfrr_*` | Banda de reserva contratada: regulação secundária (aFRR) e terciária (mFRR) |
| `outros_*` | O resto (desvios, energias de regulação, incumprimentos…). Pode ser negativo |

Valores médios, em €/MWh de consumo:

| Ano | RT PDBF | RT PDVD | RT PHF | Banda aFRR | Banda mFRR | Outros | **Total** |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2024 (desde 14/03) | 1,97 | 1,53 | 1,29 | 2,65 | 2,04 | −0,88 | **8,59** |
| 2025 | 6,74 | 1,75 | 0,30 | 3,40 | 1,52 | −0,66 | **13,05** |
| 2026 (até 30/09) | 9,90 | 1,88 | 0,18 | 3,95 | 1,85 | −0,72 | **17,03** |

#### `erc_brp_AAAA-MM.csv` e `erc_tipo_AAAA-MM.csv`

```
data_iso,periodo,minutos,brp,unidade_liquidacao,erc_eur
2026-09-01,1,15,ALDRP,ALDRP,-11.262669

data_iso,periodo,codigo,quantidade,valor_eur
2026-09-01,1,DSVEVEXC,51.504174,7163.715563
```

Formato longo e magro: uma linha por período × agente (ou × código), **só as linhas com valor**. O intervalo e o `data_utc` de cada período estão no `isp` — junte por `(data_iso, periodo)`. No `tipo`, a unidade da `quantidade` depende do código (MWh para energia, MW para banda): ver `erc_tipo_codigos.csv`.

⚠️ **O `brp` foi horário até 30/09/2025.** Até essa data a REN reparte o ERC por agente à hora (`periodo` 1 a 24, `minutos` = 60); a partir de 01/10/2025, ao quarto de hora (`periodo` 1 a 96, `minutos` = 15). O período 1 de um dia de 2024 no `brp` corresponde aos períodos 1 a 4 do `isp`. **Filtre ou agregue pela coluna `minutos` antes de juntar com o `isp`.** O `isp` e o `tipo` são de 15 minutos desde o início.

**As três vistas são coerentes:** em cada período, a soma do `brp` dá o `erc_total_eur` do `isp`, e cada grupo de códigos do `tipo` dá a componente respetiva do `isp`: `RTPDBF*` → `rt_pdbf_eur`, `RTPDVD*` → `rt_pdvd_eur`, `RTPF*` → `rt_phf_eur`, `BAFRR*` → `banda_afrr_eur`, `BMFRR*` → `banda_mfrr_eur`, e todos os outros códigos → `outros_eur`. Os totais mensais batem com os agregados que a própria REN publica na vista "Anual".

⚠️ **Exceção da fonte:** em 137 períodos de 18 dias (fevereiro de 2026 e 09/05/2026), o `erc_total_eur` publicado pela REN fica abaixo da soma das componentes — 241 371 € no conjunto. O `brp` acompanha o total e o `tipo` acompanha as componentes. Os valores ficam como a REN os publica.

- Alguns códigos do `tipo` não aparecem na tabela da página da REN mas vêm na API, e estão aqui: os `APAGAO*` (acerto e reposição do apagão de 28/04/2025, com valores em 28 e 29/04/2025) e os `RTPDBFRST`/`RTPDBFINC` (as restrições no PDBF até 15/07/2025; a partir de 16/07/2025 vêm separadas em restrição, `RTPDBFF1*`, e reequilíbrio, `RTPDBFF2*`).
- No dicionário, o rótulo inglês dos códigos `CURTLM*` vem da API com um `¿` no lugar de um travessão; está corrigido.

### `data/referencia/` — Tabelas de referência

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `tecnologias.json` | Traduz entre os três vocabulários de tecnologias de geração usados neste repositório | Quando as fontes mudam |

As três fontes nomeiam as mesmas centrais de formas que não coincidem:

| REN (`data/producao/`) | Energy-Charts (`data/mapas/`) | ENTSO-E (`producao-entsoe/`) |
|---|---|---|
| `Hídrica` | `hydro_run_of_river` | `Hydro Run-of-River` |
| `Eólica` | `wind_onshore` | `Wind onshore` |
| `Gás Natural - Ciclo Combinado` | `gas` | `Fossil gas` |
| `Carvão` | `coal_hard` | `Fossil hard coal` |

O `tecnologias.json` tem uma entrada por tecnologia canónica, com os nomes exatos de cada fonte, a categoria (renovável, fóssil, nuclear, armazenamento, consumo, fluxo, agregado), o fator de emissão de ciclo de vida quando o IPCC AR5 o publica, e notas:

```json
"eolica_onshore": {
  "nome": "Eólica terrestre", "categoria": "renovavel",
  "gco2eq_kwh": 11, "fator_fonte": "IPCC AR5 … — Wind onshore",
  "ren": ["Eólica"], "energy_charts": ["wind_onshore"], "entsoe": ["Wind onshore"]
}
```

Duas armadilhas que o ficheiro sinaliza explicitamente:

- **`ren_agregada: true`** — a coluna `Hídrica` da REN soma fio de água, albufeira e turbinagem de bombagem, que as outras fontes separam em três. Não é possível desagregá-la a partir dos dados da REN, e um mapeamento um-para-um daria um resultado errado.
- **`Outra Térmica`** agrega fuelóleo, gasóleo, resíduos e biogás; não corresponde ao `other` das outras fontes, que é residual.

Onde o AR5 não publica valor (linhite, petróleo, resíduos, turfa), `gco2eq_kwh` é `null` — uma lacuna honesta em vez de um número que ninguém consegue citar.

### `data/regulado/` — Dados regulados (ERSE / E-Redes)

| Ficheiro | Conteúdo | Atualização |
|---|---|---|
| `perfis_erse_9.json` | Perfis de consumo BTN publicados pela ERSE | Anual |
| `Perdas_calculadas_AAAA_TF.csv` | Fatores de perdas (1+perdas) calculados para BT e MT, a partir dos perfis de perdas da E-Redes, um ficheiro por ano desde 2026 | Anual |
| `tos_municipios.json` | Taxa de Ocupação do Subsolo (TOS) por município + ORD/CUR de gás natural respetivo | Quando há alterações |
| `tar_btn_historico.csv` | **Tarifas de acesso às redes (TAR) em BTN, desde 2009**, um período por cada alteração: `de` e `ate` (o período em vigor), `tabela` (o título da tabela da ERSE), `secao` (Potência, Energia ativa, Energia reativa), `opcao` (tarifa simples, bi-horária, tri-horária…), `escalao_kva_ou_periodo` (o escalão de potência, em kVA, ou o período horário), `unidade` e `valor` | Quando a ERSE publica |
| `tar_bte_mt_at_mat_historico.csv` | **TAR em BTE, MT, AT e MAT, desde 2009**: as mesmas colunas (potência em EUR/(kW.dia)) | Quando a ERSE publica |
| `tarifa_regulada_btn_historico.csv` | **Tarifa regulada (transitória) de venda a clientes finais em BTN, desde 2009**: as mesmas colunas | Quando a ERSE publica |
| `tarifa_social_historico.csv` | **Tarifa social de eletricidade, desde 2011** (o ano em que começou): o desconto (desde 2016), a tarifa social de venda e a de acesso às redes, com as mesmas colunas | Quando a ERSE publica |

Os quatro `*_historico.csv` vêm dos «Quadros de Tarifas e Preços» que a ERSE publica em cada alteração: de 2009 a 2024, dos ficheiros Excel; 2025 e 2026, dos quadros publicados (os mesmos valores das páginas do site). Só o Continente. A potência vem por dia (EUR/dia ou EUR/(kW.dia)); até 2021 a ERSE publicava também o valor mensal, que fica de fora. Os títulos e os rótulos seguem os da ERSE de cada ano, com a grafia atual («ativa»); a estrutura muda ao longo dos anos (por exemplo, até 2014 a BTN até 2,3 kVA tinha uma tabela à parte, e até 2015 a tarifa social ia só até 4,6 kVA). Períodos seguidos com os mesmos valores juntam-se num só.

⚠️ `Perdas_calculadas_AAAA_TF.csv` está fora da convenção do resto do repositório: separador `;`, vírgula decimal, data no formato `1/jan/2026` e três linhas decorativas antes do cabeçalho real.

## Fontes originais

Os dados são recolhidos e processados a partir de fontes oficiais e públicas:

- **[OMIE](https://www.omie.es)** — preços do mercado diário (MIBEL) e as curvas de oferta e procura com as unidades
- **[OMIP](https://www.omip.pt)** — mercado a prazo / futuros
- **[MIBGAS](https://www.mibgas.es)** — mercado ibérico de gás natural
- **[REN](https://datahub.ren.pt)** — produção, consumo e bombagem em Portugal, o balanço hidráulico (afluências, energia guardada e descarregamentos) e o consumo de gás natural
- **[SNIRH](https://snirh.apambiente.pt)** (Agência Portuguesa do Ambiente) — água guardada em cada albufeira
- **[InfoÁgua](https://infoagua.apambiente.pt)** (Agência Portuguesa do Ambiente) — volume, cota e caudais das albufeiras de hora a hora (estações de tempo real)
- **[Red Eléctrica — REData](https://www.ree.es/es/datos)** — reservas hidroelétricas de Espanha
- **[REN — SIME](https://mercado.ren.pt/PT/Electr/InfoMercado/InfSistema/ERC/Paginas/default.aspx)** — encargos de regulação imputados ao consumo (ERC)
- **[ENTSO-E Transparency Platform](https://transparency.entsoe.eu)** — preços day-ahead, produção europeia e energia guardada nas albufeiras de Portugal e de Espanha
- **[Energy-Charts](https://www.energy-charts.info)** (Fraunhofer ISE) — mix de produção europeu
- **[ERSE](https://www.erse.pt)** e **[E-Redes](https://www.e-redes.pt)** — perfis, perdas e tarifas reguladas
- **[IPCC AR5](https://www.ipcc.ch/site/assets/uploads/2018/02/ipcc_wg3_ar5_annex-iii.pdf)** (WG3, Annex III) — fatores de emissão de ciclo de vida
- **[GIE AGSI](https://agsi.gie.eu)** (Gas Infrastructure Europe) — reservas de gás natural de Portugal, de Espanha e da UE (a indicação da fonte é obrigatória)
- **[Eurostat](https://ec.europa.eu/eurostat/web/energy/database)** — preços da eletricidade e do gás nas famílias e nas empresas, e quota de renováveis, potência instalada, produção e balanço da eletricidade, por país (reutilização livre com indicação da fonte)
- **[EEX](https://www.eex.com)** — leilões primários de licenças de emissão da UE (CO2)
- **[PNEC 2030](https://apambiente.pt/sites/default/files/_Clima/20241118_pnec2030_para_aprov_ar.pdf)** (Plano Nacional de Energia e Clima) — as metas de Portugal para 2030
- **[APREN](https://www.apren.pt)** — centrais hídricas (Anuário: turbinas, potência e produção)
- **[CNPGB](https://cnpgb.apambiente.pt)** (Comissão Nacional Portuguesa das Grandes Barragens, APA) — ficha técnica e localização das barragens que não estão no inventário do SNIRH
- **[OpenStreetMap](https://www.openstreetmap.org/copyright)** — localização de algumas barragens (© colaboradores do OpenStreetMap, ODbL)

Os dados originais pertencem às respetivas entidades e podem estar sujeitos aos seus próprios termos de utilização. Este repositório disponibiliza **compilações e séries derivadas** desses dados, organizadas para consumo direto.

## Licença e atribuição

As compilações e os datasets derivados deste repositório estão licenciados sob **[CC BY 4.0](LICENSE)** (Creative Commons Atribuição 4.0 Internacional), **com as exceções indicadas abaixo**.

Pode copiar, redistribuir e adaptar os dados sob esta licença, inclusive para fins comerciais, desde que dê o devido crédito. Forma de citação sugerida:

> Dados: Tiago Felícia — [www.tiagofelicia.pt](https://www.tiagofelicia.pt) (fontes originais: OMIE, REN, ENTSO-E, MIBGAS, GIE AGSI), via [dados.tiagofelicia.pt](https://dados.tiagofelicia.pt/)

### Exceções: `data/simuladores/` e `precos-horarios.csv`

Não estão abrangidos pela licença CC BY 4.0 e são reservados (© Tiago Felícia, todos os direitos reservados):

- os ficheiros em **`data/simuladores/`** (comparativos de tarifários de eletricidade e gás do mercado português), que resultam de pesquisa, verificação e agregação manual, oferta a oferta, a partir das condições publicadas por cada comercializador;
- o ficheiro **`data/omie/precos-horarios.csv`** (o preço final de cada tarifário indexado, por quarto de hora), calculado com as fórmulas e as constantes desses tarifários. As versões publicadas antes desta exceção (dezembro de 2026) continuam sob a CC BY 4.0.

Ao contrário do resto do repositório, não são recolha automática de uma fonte pública. Estão acessíveis porque alimentam os simuladores e as páginas de [tiagofelicia.pt](https://www.tiagofelicia.pt), não como dado aberto.

Os termos estão em [`data/simuladores/LICENSE.md`](data/simuladores/LICENSE.md), e o `data/manifest.json` e os `manifest.json` dos simuladores dizem o mesmo (campos `licenca_excecoes` e `licenca`). Para reutilizar estes ficheiros, [contacte o autor](https://www.tiagofelicia.pt/contacto). Para uso pessoal, em sua casa, pode usar o `precos-horarios.csv` sem pedir autorização, desde que não o redistribua nem o use em sites, aplicações ou serviços para outras pessoas.

## Avisos

- Os dados são disponibilizados "tal como estão", sem garantias. Podem existir falhas, atrasos ou correções retroativas nas fontes originais.
- Os ficheiros marcados com ⚙️ são intermédios do pipeline e o seu formato pode mudar sem aviso.
- Os nomes e caminhos dos restantes ficheiros são **estáveis**: alterações que partam URLs serão evitadas e, quando inevitáveis, anunciadas neste README.
- O estado de atualização de cada dataset está em [dados.tiagofelicia.pt/status.html](https://dados.tiagofelicia.pt/status.html).

## Contacto

Sugestões, erros ou dúvidas: [www.tiagofelicia.pt/contacto](https://www.tiagofelicia.pt/contacto)
