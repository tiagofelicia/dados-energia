#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gerar_estimativa_renovaveis.py
Estimativa própria da eletricidade renovável de Portugal na conta da meta (a da
Diretiva das Renováveis, que o Eurostat publica um ano depois), para o ano em
curso e para os anos que o Eurostat ainda não publicou.

  data/renovaveis/estimativa_eletricidade.csv   uma linha por ano, desde 2014

Deriva de ficheiros que já estão no repositório:
  data/agregados/producao_diario.csv            Portugal dia a dia (REN), desde 2010
  data/renovaveis/quota_renovaveis.csv          o valor oficial de cada ano (Eurostat)
  data/renovaveis/potencia_renovavel.csv        a potência hídrica e eólica (Eurostat)
  data/renovaveis/producao_eletricidade.csv     a produção bruta por fonte (Eurostat)
  data/renovaveis/balanco_eletricidade.csv      produção bruta, importação e exportação

MÉTODO
------
A conta da Diretiva: a eletricidade renovável, com a hídrica e a eólica
normalizadas, a dividir pelo consumo bruto de eletricidade (produção bruta +
importação − exportação). A bombagem não conta como renovável.

  hídrica normalizada  = potência do ano × média, nos últimos 15 anos, de
                         (produção ÷ potência)
  eólica normalizada   = potência média do ano × produção dos últimos 5 anos ÷
                         soma das potências médias desses anos (a potência média
                         de um ano é a média do fim desse ano e do anterior)

Para o ano em curso, a produção é a da REN, de 1 de janeiro até ao último dia
publicado, e cada ano dos 15 (ou 5) entra com o MESMO período: assim a
normalização tira o efeito da chuva e do vento, mas não o das estações. Por
isso a estimativa de um ano a meio só se aproxima da do ano inteiro com o ano
avançado: com o período até 30 de setembro, o erro médio face ao valor oficial
foi de 0,5 pontos (2014–2025); até março, de 13 pontos. A coluna «fiavel» diz
se o período chega a 30 de setembro (ou se o ano está completo).

A REN não conta o que o Eurostat conta (a produção bruta, com o consumo das
próprias centrais; o solar em autoconsumo; os resíduos renováveis), por isso
cada parcela passa à escala do Eurostat com o fator do último ano que o
Eurostat já tem (o «ano base»): hídrica, eólica, outras renováveis e consumo
bruto. E corrige-se o desvio que a própria conta teve nesse ano base face ao
valor oficial («correcao»: a diferença entre o oficial e a mesma conta feita só
com os números do Eurostat).

A potência dos anos que o Eurostat ainda não tem é a do último ano publicado.
Antes de 2010 (sem a REN), a hídrica de cada ano é a do Eurostat, na escala da
REN, com a parte do ano média de 2010 em diante.

Para os anos já publicados, a linha é a estimativa que se teria feito com o
ano anterior como base: mostra quanto a conta falha («erro»).

COLUNAS
-------
  ano, ate, dias      o período (de 1 de janeiro até «ate»)
  ano_completo        1 se o período é o ano inteiro
  fiavel              1 se o ano está completo ou o período chega a 30 de setembro
  estimativa          % de eletricidade renovável, na conta da meta (com a correção)
  estimativa_sem_correcao, correcao   a conta antes da correção e a correção (pontos)
  ano_base            o ano do Eurostat de onde vêm os fatores e a correção
  sem_normalizacao    a conta da REN do mesmo período: renovável ÷ (renovável +
                      não renovável + saldo importador), como o quadro «Renováveis
                      no consumo» do Balanço Energético
  oficial             o valor do Eurostat, quando já há
  erro                estimativa − oficial

USO
---
  python gerar_estimativa_renovaveis.py
"""

import csv
import io
import os
import sys
from datetime import date

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
DATA = os.path.join(ROOT_DIR, "data")
SAIDA = os.path.join(DATA, "renovaveis", "estimativa_eletricidade.csv")
PRIMEIRO_ANO = 2014          # o primeiro com 5 anos de eólica da REN (desde 2010)
FIAVEL_DESDE = (9, 30)       # o período tem de chegar a 30 de setembro

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass


def ler(rel):
    with open(os.path.join(DATA, rel), encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def serie_pt(rel, col):
    """{ano: valor} de Portugal numa coluna de um ficheiro do Eurostat."""
    out = {}
    for r in ler(rel):
        if r["pais"] == "PT" and num(r.get(col)) is not None:
            out[int(r["ano"])] = num(r[col])
    return out


# ---------- Portugal, dia a dia (REN) ----------

def ler_diario():
    """{data: (hídrica sem bombagem, eólica, outras renováveis, renovável, não renovável, saldo, base do consumo)}."""
    out = {}
    for r in ler("agregados/producao_diario.csv"):
        try:
            d = date.fromisoformat(r["data_iso"])
        except (KeyError, ValueError):
            continue
        g = lambda c: num(r.get(c)) or 0.0
        renov = g("renovavel_gwh")
        nao = g("gas_natural_gwh") + g("carvao_gwh") + g("outra_termica_gwh")
        saldo = g("saldo_importador_gwh")
        out[d] = (g("hidrica_renov_gwh"), g("eolica_gwh"), g("solar_gwh") + g("biomassa_gwh"),
                  renov, nao, saldo, g("producao_nac_gwh") + saldo)
    return out


def ate_no_ano(ano, ref):
    """O mesmo dia e mês de ref no ano dado (29/02 passa a 28/02 nos anos comuns)."""
    try:
        return date(ano, ref.month, ref.day)
    except ValueError:
        return date(ano, ref.month, 28)


def somar(diario, ano, ref):
    fim = ate_no_ano(ano, ref)
    t, n = [0.0] * 7, 0
    for d, v in diario.items():
        if d.year == ano and d <= fim:
            n += 1
            t = [a + b for a, b in zip(t, v)]
    return t, n


# ---------- A conta ----------

class Conta:
    def __init__(self):
        self.diario = ler_diario()
        self.oficial = serie_pt("renovaveis/quota_renovaveis.csv", "eletricidade")
        self.cap_h = serie_pt("renovaveis/potencia_renovavel.csv", "hidrica")
        self.cap_hb = serie_pt("renovaveis/potencia_renovavel.csv", "hidrica_bombagem_pura")
        self.cap_w = serie_pt("renovaveis/potencia_renovavel.csv", "eolica")
        self.e_h = serie_pt("renovaveis/producao_eletricidade.csv", "hidrica")
        self.e_w = serie_pt("renovaveis/producao_eletricidade.csv", "eolica")
        self.e_r = serie_pt("renovaveis/producao_eletricidade.csv", "renovavel")
        self.e_gep = serie_pt("renovaveis/balanco_eletricidade.csv", "producao_bruta")
        self.e_imp = serie_pt("renovaveis/balanco_eletricidade.csv", "importacao")
        self.e_exp = serie_pt("renovaveis/balanco_eletricidade.csv", "exportacao")
        self.ult_cap = max(self.cap_h)
        anos_ren = sorted({d.year for d in self.diario})
        self.primeiro_ren = anos_ren[0]
        self.fim_dados = max(self.diario)
        # Os anos completos da REN (para a parte do ano antes de 2010)
        self.anual = {a: somar(self.diario, a, date(a, 12, 31))[0] for a in anos_ren if a < self.fim_dados.year}
        # O último ano com tudo do Eurostat (oficial, produção, balanço e potência)
        self.ult_base = max(a for a in self.oficial if a in self.e_h and a in self.e_gep and a in self.cap_h
                            and a in self.anual)

    def cap(self, serie, ano):
        return serie[min(ano, self.ult_cap)]

    def cap_hidrica(self, ano):
        # sem a bombagem pura (a mista entra: tem afluência natural)
        return self.cap(self.cap_h, ano) - (self.cap(self.cap_hb, ano) if self.cap_hb else 0.0)

    def cap_media_w(self, ano):
        return (self.cap(self.cap_w, ano) + self.cap(self.cap_w, ano - 1)) / 2

    def consumo_bruto(self, ano):
        return self.e_gep[ano] + self.e_imp[ano] - self.e_exp[ano]

    def metodo_eurostat(self, ano):
        """A conta da Diretiva só com os números do Eurostat (para medir o desvio da conta nesse ano)."""
        hn = self.cap_hidrica(ano) * sum(self.e_h[i] / self.cap_hidrica(i) for i in range(ano - 14, ano + 1)) / 15
        wn = self.cap_media_w(ano) * sum(self.e_w[i] for i in range(ano - 4, ano + 1)) \
            / sum(self.cap_media_w(i) for i in range(ano - 4, ano + 1))
        outras = self.e_r[ano] - self.e_h[ano] - self.e_w[ano]
        return (hn + wn + outras) / self.consumo_bruto(ano) * 100

    def fatores(self, b):
        h, w, o, *_, base = self.anual[b]
        return dict(h=self.e_h[b] / h, w=self.e_w[b] / w,
                    o=(self.e_r[b] - self.e_h[b] - self.e_w[b]) / o, d=self.consumo_bruto(b) / base)

    def estimar(self, ano, ref, b):
        F = self.fatores(b)
        per = {i: somar(self.diario, i, ref)[0] for i in range(max(self.primeiro_ren, ano - 14), ano + 1)}
        # A parte do ano no mesmo período, média dos anos completos da REN (para a hídrica antes de 2010)
        completos = [a for a in self.anual if a < ano]
        frac_h = sum(somar(self.diario, a, ref)[0][0] / self.anual[a][0] for a in completos) / len(completos)
        q_h = lambda i: per[i][0] if i in per else self.e_h[i] / F["h"] * frac_h
        hn = self.cap_hidrica(ano) * sum(q_h(i) / self.cap_hidrica(i) for i in range(ano - 14, ano + 1)) / 15 * F["h"]
        wn = self.cap_media_w(ano) * sum(per[i][1] for i in range(ano - 4, ano + 1)) \
            / sum(self.cap_media_w(i) for i in range(ano - 4, ano + 1)) * F["w"]
        sem_corr = (hn + wn + per[ano][2] * F["o"]) / (per[ano][6] * F["d"]) * 100
        correcao = self.oficial[b] - self.metodo_eurostat(b)
        renov, nao, saldo = per[ano][3], per[ano][4], per[ano][5]
        base_ren = renov + nao + saldo
        return dict(sem_correcao=sem_corr, correcao=correcao, estimativa=sem_corr + correcao,
                    sem_normalizacao=renov / base_ren * 100 if base_ren > 0 else None)


def main():
    print("🎯 Estimativa da eletricidade renovável, na conta da meta")
    c = Conta()
    linhas = []
    for ano in range(PRIMEIRO_ANO, c.fim_dados.year + 1):
        completo = ano < c.fim_dados.year or c.fim_dados == date(ano, 12, 31)
        ref = date(ano, 12, 31) if completo else c.fim_dados
        n = somar(c.diario, ano, ref)[1]
        b = min(ano - 1, c.ult_base)
        e = c.estimar(ano, ref, b)
        fiavel = completo or (ref.month, ref.day) >= FIAVEL_DESDE
        of = c.oficial.get(ano)
        linhas.append({
            "ano": ano, "ate": ref.isoformat(), "dias": n, "ano_completo": int(completo), "fiavel": int(fiavel),
            "estimativa": round(e["estimativa"], 2), "estimativa_sem_correcao": round(e["sem_correcao"], 2),
            "correcao": round(e["correcao"], 2), "ano_base": b,
            "sem_normalizacao": round(e["sem_normalizacao"], 2) if e["sem_normalizacao"] is not None else "",
            "oficial": round(of, 3) if of is not None else "",
            "erro": round(e["estimativa"] - of, 2) if of is not None else "",
        })
    erros = [abs(l["erro"]) for l in linhas if l["erro"] != ""]
    if erros:
        print(f"  {len(erros)} anos com o valor oficial: erro médio {sum(erros) / len(erros):.2f} pontos, "
              f"máximo {max(erros):.2f}")
    u = linhas[-1]
    print(f"  {u['ano']} até {u['ate']}: {u['estimativa']:.1f}% (sem normalização {u['sem_normalizacao']:.1f}%; "
          f"base {u['ano_base']}; {'fiável' if u['fiavel'] else 'ainda não fiável: antes de 30/09'})")

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(linhas[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(linhas)
    novo = buf.getvalue()
    antigo = None
    if os.path.exists(SAIDA):
        with open(SAIDA, encoding="utf-8-sig", newline="") as f:
            antigo = f.read()
    if novo == antigo:
        print("  = estimativa_eletricidade.csv: sem alterações")
        return
    with open(SAIDA, "w", encoding="utf-8-sig", newline="") as f:
        f.write(novo)
    print(f"  ✓ estimativa_eletricidade.csv: {len(linhas)} anos")


if __name__ == "__main__":
    main()
