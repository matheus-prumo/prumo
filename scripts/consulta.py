"""Consultas pelo Telegram: mande um código e receba o estudo do investimento.

Exemplos: PETR4 · HGLG11 · IVVB11 · AAPL · VOO · BTC · SOL · IPCA 2035 · Selic 2029 · Prefixado 2031
Roda a cada 10 minutos (das 7h às 23h) num fluxo separado do robô de dados. Só responde à SUA
conversa (a mesma dos alertas). Usa só dados públicos: nada da sua carteira vai junto.
Cenários são faixas de hipótese pelo quanto o preço costuma oscilar, nunca previsão.
"""
import datetime, html, json, math, os, re, statistics, sys, time, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from robo import baixar, sem_acento  # noqa: E402

TG = os.environ.get("TELEGRAM_TOKEN", "").strip()
ESTADO = os.environ.get("CONSULTA_ESTADO", "consulta-estado.json")
HOJE = datetime.date.today()
DIA = 86400


def ler(p, padrao):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return padrao


def tg(metodo, dados=None):
    req = urllib.request.Request(f"https://api.telegram.org/bot{TG}/{metodo}", data=urllib.parse.urlencode(dados).encode() if dados else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


# ---------- formatação ----------
def br(v, n=2):
    if v is None:
        return "—"
    return f"{v:,.{n}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def rs(v, n=2):
    return "—" if v is None else "R$ " + br(v, n)


def us(v, n=2):
    return "—" if v is None else "US$ " + br(v, n if v < 1000 else 0)


def pc(v, n=1):
    if v is None:
        return "—"
    return ("+" if v > 0 else "−" if v < 0 else "") + br(abs(v), n) + "%"


def pp(v, n=1):
    return "—" if v is None else br(v, n) + "%"


def compara(v, ref, menor="abaixo", maior="acima"):
    if not v or not ref:
        return ""
    return "em linha com" if abs(v / ref - 1) < 0.03 else menor if v < ref else maior


E = html.escape


# ---------- histórico e métricas ----------
def yahoo_chart(sym, rng="5y", intervalo="1wk"):
    for host in ("query1", "query2"):
        try:
            j = json.loads(baixar(f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range={rng}&interval={intervalo}&events=div", timeout=20, tentativas=1))
            r = (j.get("chart") or {}).get("result") or []
            if not r:
                return None
            r = r[0]; ts = r.get("timestamp") or []; cl = ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            serie = [(t, c) for t, c in zip(ts, cl) if c]
            divs = sorted(((d.get("date"), d.get("amount")) for d in ((r.get("events") or {}).get("dividends") or {}).values()), key=lambda x: x[0] or 0)
            m = r.get("meta") or {}
            return {"serie": serie, "divs": divs, "preco": m.get("regularMarketPrice") or (serie[-1][1] if serie else None), "moeda": m.get("currency"), "nome": m.get("longName") or m.get("shortName"), "tipo": m.get("instrumentType")}
        except Exception:
            continue
    return None


def binance_hist(sym):
    for host in ("https://data-api.binance.vision", "https://api.binance.com"):
        try:
            j = json.loads(baixar(f"{host}/api/v3/klines?symbol={sym}USDT&interval=1d&limit=1000", timeout=25, tentativas=1))
            if isinstance(j, list) and len(j) > 30:
                return [(int(k[0]) // 1000, float(k[4])) for k in j]
        except Exception:
            continue
    return None


def gecko_hist(cid):
    try:
        j = json.loads(baixar(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart?vs_currency=usd&days=365&interval=daily", timeout=25, tentativas=1))
        return [(int(t) // 1000, float(p)) for t, p in j.get("prices", []) if p]
    except Exception:
        return None


def metricas(serie, preco=None):
    """serie: [(timestamp, preço)] em ordem. Retornos por período, pior queda em 12 m, oscilação anual e tendência."""
    if not serie or len(serie) < 5:
        return {}
    p = preco or serie[-1][1]; t1 = serie[-1][0]
    def antes(dias):
        alvo = t1 - dias * DIA
        if serie[0][0] > alvo + 10 * DIA:
            return None
        c = [x for x in serie if x[0] <= alvo]
        return c[-1][1] if c else None
    out = {}
    for k, d in (("r1m", 30), ("r3m", 91), ("r12m", 365), ("r3a", 3 * 365), ("r5a", 5 * 365 - 10)):
        a = antes(d)
        out[k] = (p / a - 1) * 100 if a else None
    sem = {}
    for t, c in serie:  # uma cotação por semana
        sem[datetime.datetime.utcfromtimestamp(t).isocalendar()[:2]] = c
    s = list(sem.values())
    ult = s[-157:]
    rets = [math.log(ult[i] / ult[i - 1]) for i in range(1, len(ult)) if ult[i - 1] > 0 and ult[i] > 0]
    out["vol"] = statistics.pstdev(rets) * math.sqrt(52) if len(rets) >= 20 else None
    ano = [c for t, c in serie if t >= t1 - 365 * DIA]
    topo, dd = 0, 0
    for c in ano:
        topo = max(topo, c); dd = min(dd, c / topo - 1)
    out["dd12"] = dd * 100 if ano else None
    if len(s) >= 40:
        mm40 = sum(s[-40:]) / 40; mm10 = sum(s[-10:]) / 10
        out["tend"] = "alta" if p > mm40 and mm10 > mm40 else "baixa" if p < mm40 and mm10 < mm40 else "lateral"
    tri = [c for t, c in serie if t >= t1 - 3 * 365 * DIA]
    if len(tri) > 20:
        lo, hi = min(tri), max(tri)
        out["faixa"] = (lo, hi, (p - lo) / (hi - lo) * 100 if hi > lo else 50)
    return out


def bloco_comportamento(M, moeda="R$"):
    if not M:
        return "<b>Como se comportou</b>\nSem histórico suficiente ainda.\n"
    l1 = " · ".join(f"{n} {pc(M.get(k))}" for n, k in (("1 mês", "r1m"), ("3 meses", "r3m"), ("12 meses", "r12m")) if M.get(k) is not None)
    l2 = " · ".join(f"{n} {pc(M.get(k), 0)}" for n, k in (("3 anos", "r3a"), ("5 anos", "r5a")) if M.get(k) is not None)
    t = "<b>Como se comportou</b>\n" + (l1 or "—") + ("\n" + l2 if l2 else "")
    x = []
    if M.get("dd12") is not None:
        x.append(f"pior queda em 12 m: {pc(M['dd12'], 0)}")
    if M.get("vol"):
        x.append(f"oscila uns {br(M['vol'] * 100, 0)}% ao ano")
    if x:
        t += "\n" + " · ".join(x).capitalize()
    if M.get("tend"):
        t += f"\nTendência: <b>{M['tend']}</b>" + (" (acima da média de 200 dias)" if M["tend"] == "alta" else " (abaixo da média de 200 dias)" if M["tend"] == "baixa" else "")
    if M.get("faixa"):
        lo, hi, pos = M["faixa"]; f = (lambda v: rs(v)) if moeda == "R$" else (lambda v: us(v))
        onde = "perto do <b>fundo</b>" if pos < 25 else "perto do <b>topo</b>" if pos > 75 else "no <b>meio</b>"
        t += f"\nPreço {onde} da faixa de 3 anos ({f(lo)} a {f(hi)})"
    return t + "\n"


def bloco_cenarios(p, M, moeda="R$", renda12=None, unidade="cota"):
    vol = (M or {}).get("vol")
    if not p or not vol:
        return ""
    v = min(vol, 1.5); f = rs if moeda == "R$" else us
    pess, otim = p * math.exp(-v), p * math.exp(v)
    t = (f"<b>Cenários para 12 meses</b> <i>(hipótese, não previsão)</i>\n"
         f"pessimista {f(pess)} · base {f(p)} · otimista {f(otim)}\n"
         f"<i>Faixa onde o preço ficaria em ~2 de cada 3 anos, se oscilar como nos últimos 3 anos. A base não supõe nem alta nem queda.")
    if renda12:
        t += f" Somando proventos de ~{f(renda12)} por {unidade}, se repetirem os últimos 12 meses."
    return t + "</i>\n"


def mediana(L):
    L = [x for x in L if x is not None]
    return statistics.median(L) if L else None


# ---------- relatórios ----------
def prov_br(t, fii):
    try:
        import proventos as PV
        L = PV.proventos(t, fii)
    except Exception:
        return None, []
    lim = (HOJE - datetime.timedelta(days=365)).isoformat(); hj = HOJE.isoformat()
    s12 = sum(x["v"] for x in L if lim <= x["com"] <= hj)
    fut = [x for x in L if x["com"] >= hj or (x.get("pag") or "") >= hj]
    return s12, fut


def rel_acao(t, d, D, M_robo):
    Y = yahoo_chart(t + ".SA"); p = d.get("cot") or (Y or {}).get("preco")
    M = metricas((Y or {}).get("serie"), p) if Y else {}
    nome = (Y or {}).get("nome") or ""
    A = [x for x in (D.get("acoes") or {}).values() if (x.get("liq") or 0) >= 1]
    mpl = mediana([x.get("pl") for x in A if x.get("pl") and 0 < x["pl"] < 60]); mpvp = mediana([x.get("pvp") for x in A if x.get("pvp") and x["pvp"] > 0])
    s12, fut = prov_br(t, False)
    t_ = f"🔎 <b>{E(t)}</b>{(' · ' + E(nome)) if nome else ''} · {rs(p)}\n<i>ação brasileira · dados de {HOJE:%d/%m}</i>\n\n"
    t_ += f"<b>Números</b>\nDY 12m {pp(d.get('dy'))} · P/L {br(d.get('pl'), 1)} · P/VP {br(d.get('pvp'))} · ROE {pp(d.get('roe'), 0)}\n"
    t_ += f"Dívida bruta/patrimônio {br(d.get('div'))} · margem líquida {pp(d.get('mliq'), 0)} · negocia ~{rs(d.get('liq'), 0)} mi/dia\n\n"
    t_ += bloco_comportamento(M) + "\n"
    cb = []
    if d.get("pl") and mpl:
        c = compara(d['pl'], mpl); cb.append(f"P/L {br(d['pl'], 1)} <b>{c}</b> {'a' if c.startswith('em linha') else 'da'} mediana da bolsa ({br(mpl, 1)})")
    if d.get("pvp") and mpvp:
        c = compara(d['pvp'], mpvp); cb.append(f"P/VP {br(d['pvp'])} {c} {'a' if c.startswith('em linha') else 'da'} mediana ({br(mpvp)})")
    m = (M_robo.get("a") or {}).get(t) or {}
    if m.get("pl_pct") is not None:
        cb.append(f"P/L mais {'baixo' if m['pl_pct'] < 50 else 'alto'} que em {br(m['pl_pct'] if m['pl_pct'] >= 50 else 100 - m['pl_pct'], 0)}% dos dias guardados")
    if cb:
        t_ += "<b>Caro ou barato?</b>\n" + "\n".join(cb) + "\n<i>Barato pode ser oportunidade ou problema: confira o porquê.</i>\n\n"
    if s12 or fut:
        t_ += "<b>Proventos</b>\n" + (f"Últimos 12 meses: {rs(s12, 2)} por ação\n" if s12 else "") + "".join(f"Anunciado: {E(x['tipo'])} de {rs(x['v'], 4)} · data-com {x['com'][8:]}/{x['com'][5:7]}" + (f" · paga {x['pag'][8:]}/{x['pag'][5:7]}" if x.get("pag") else "") + "\n" for x in fut[:3]) + "\n"
    R = []
    if d.get("pl") is not None and d["pl"] <= 0:
        R.append("teve prejuízo nos últimos 12 meses (P/L negativo)")
    if (d.get("div") or 0) > 3:
        R.append(f"dívida alta: {br(d['div'])}× o patrimônio")
    if (d.get("dy") or 0) > 15:
        R.append("DY acima de 15%: pode ser pagamento que não se repete")
    if (d.get("liq") or 99) < 1:
        R.append("pouco negociada: pode ser difícil vender")
    if (M.get("r12m") or 0) < -30:
        R.append(f"caiu {pc(M['r12m'], 0)} em 12 meses: entenda o motivo antes")
    if (M.get("vol") or 0) > 0.45:
        R.append("oscila muito: prepare-se para sustos")
    if R:
        t_ += "<b>Riscos nos números</b>\n" + "\n".join("⚠️ " + x for x in R) + "\n\n"
    t_ += bloco_cenarios(p, M, renda12=s12, unidade="ação")
    return t_


def rel_fii(t, d, D, M_robo):
    Y = yahoo_chart(t + ".SA"); p = d.get("cot") or (Y or {}).get("preco")
    M = metricas((Y or {}).get("serie"), p) if Y else {}
    seg = d.get("seg") or ""; P = [x for x in (D.get("fiis") or {}).values() if (x.get("seg") or "") == seg and (x.get("liq") or 0) >= 0.5]
    mpvp = mediana([x.get("pvp") for x in P if x.get("pvp")]); mdy = mediana([x.get("dy") for x in P if x.get("dy")])
    s12, fut = prov_br(t, True)
    t_ = f"🔎 <b>{E(t)}</b> · {rs(p)}\n<i>fundo imobiliário · {E(seg) or 'segmento não informado'} · dados de {HOJE:%d/%m}</i>\n\n"
    t_ += f"<b>Números</b>\nDY 12m {pp(d.get('dy'))} · P/VP {br(d.get('pvp'))}" + (f" · vacância {pp(d.get('vac'))}" if d.get("vac") is not None else "") + "\n"
    x = [f"{br(d['imov'], 0)} imóveis" if d.get("imov") else "", f"cap rate {pp(d['cap'])}" if d.get("cap") else "", f"negocia ~{rs(d.get('liq'), 1)} mi/dia" if d.get("liq") else ""]
    if any(x):
        t_ += " · ".join(y for y in x if y) + "\n"
    if s12:
        t_ += f"Rendimentos em 12 meses: {rs(s12)} por cota (≈ {rs(s12 / 12)} por mês)\n"
    t_ += "\n" + bloco_comportamento(M) + "\n"
    cb = []
    if d.get("pvp") and mpvp:
        cb.append(f"P/VP {br(d['pvp'])} vs {br(mpvp)} dos fundos de {E(seg)}: <b>{compara(d['pvp'], mpvp, 'mais barato que', 'mais caro que')}</b> os pares")
    if d.get("dy") and mdy:
        cb.append(f"DY {pp(d['dy'])} vs {pp(mdy)} dos pares: {compara(d['dy'], mdy, 'paga menos', 'paga mais')}".replace("em linha com", "em linha"))
    if d.get("pvp"):
        cb.append("Abaixo de 1: compra imóveis por menos do que valem no papel" if d["pvp"] < 1 else "Acima de 1: paga mais do que o valor patrimonial")
    t_ += "<b>Caro ou barato?</b>\n" + "\n".join(cb) + "\n\n"
    if fut:
        t_ += "<b>Proventos anunciados</b>\n" + "".join(f"{rs(x['v'], 2)} por cota · data-com {x['com'][8:]}/{x['com'][5:7]}" + (f" · paga {x['pag'][8:]}/{x['pag'][5:7]}" if x.get("pag") else "") + "\n" for x in fut[:2]) + "\n"
    R = []
    if (d.get("vac") or 0) > 15:
        R.append(f"vacância alta ({pp(d['vac'], 0)})")
    if (d.get("dy") or 0) > 16:
        R.append("DY muito alto: pode ter pagamento extraordinário ou risco embutido")
    if (d.get("liq") or 99) < 0.5:
        R.append("pouco negociado: pode ser difícil vender")
    if d.get("imov") == 1:
        R.append("um imóvel só: se o inquilino sair, a renda cai muito")
    if re.search(r"papel|receb|cri", sem_acento(seg)):
        R.append("fundo de papel (dívidas imobiliárias): renda segue juros e inflação, risco de calote dos devedores")
    if (M.get("r12m") or 0) < -20:
        R.append(f"caiu {pc(M['r12m'], 0)} em 12 meses")
    if R:
        t_ += "<b>Riscos nos números</b>\n" + "\n".join("⚠️ " + x for x in R) + "\n\n"
    t_ += bloco_cenarios(p, M, renda12=s12, unidade="cota")
    return t_


def rel_yahoo(t, sym, Y, rotulo):
    p = Y.get("preco"); moeda = "R$" if (Y.get("moeda") or "") == "BRL" else "US$"; f = rs if moeda == "R$" else us
    M = metricas(Y.get("serie"), p)
    lim = time.time() - 365 * DIA; s12 = sum(a for d, a in Y.get("divs") or [] if d and d >= lim and a)
    t_ = f"🔎 <b>{E(t)}</b>{(' · ' + E(Y['nome'])) if Y.get('nome') else ''} · {f(p)}\n<i>{rotulo} · dados de {HOJE:%d/%m}</i>\n\n"
    if s12 and p:
        t_ += f"<b>Proventos</b>\nÚltimos 12 meses: {f(s12)} por cota (DY ≈ {pp(s12 / p * 100)})\n\n"
    t_ += bloco_comportamento(M, moeda) + "\n"
    R = []
    if (M.get("vol") or 0) > 0.45:
        R.append("oscila muito")
    if (M.get("r12m") or 0) < -30:
        R.append(f"caiu {pc(M['r12m'], 0)} em 12 meses")
    if moeda == "US$":
        R.append("em dólar: o resultado em reais também depende do câmbio; dividendos dos EUA têm 30% retidos lá")
    if R:
        t_ += "<b>Riscos</b>\n" + "\n".join("⚠️ " + x for x in R) + "\n\n"
    t_ += bloco_cenarios(p, M, moeda, renda12=s12 or None)
    t_ += "<i>Para ações e ETFs fora do Fundamentus, o robô não tem P/L, ROE e dívida: só preço, histórico e proventos.</i>\n"
    return t_


def rel_cripto(s, m, S):
    hist = binance_hist(s) or (gecko_hist(m["id"]) if m.get("id") else None)
    p = m.get("preco"); M = metricas(hist, p) if hist else {}
    if M.get("r12m") is None and m.get("ch1y") is not None:
        M["r12m"] = m["ch1y"]
    if M.get("r1m") is None and m.get("ch30") is not None:
        M["r1m"] = m["ch30"]
    if not M.get("vol") and m.get("volat"):
        M["vol"] = m["volat"] / 100
    t_ = f"🔎 <b>{E(s)}</b> · {E(m.get('nome') or '')} · {us(p)}\n<i>cripto · posição {m.get('rank') or '—'} em valor de mercado · dados de {HOJE:%d/%m}</i>\n\n"
    circ = (m.get("circ") / m["max"] * 100) if m.get("circ") and m.get("max") else (m.get("circ") / m["total"] * 100 if m.get("circ") and m.get("total") else None)
    t_ += "<b>Números</b>\n" + " · ".join(x for x in [f"valor de mercado {us(m['mc'] / 1e9, 1)} bi" if m.get("mc") else "", f"volume 24 h {us(m['vol'] / 1e6, 0)} mi" if m.get("vol") else "", f"{br(circ, 0)}% das moedas já em circulação" if circ else "", f"{pc(m['ath_chg'], 0)} do recorde" if m.get("ath_chg") is not None else "", f"{br(m['idade'], 1)} anos de histórico" if m.get("idade") else ""] if x) + "\n\n"
    t_ += bloco_comportamento(M, "US$") + "\n"
    P = (S.get("peneira") or {}).get("quem") or {}
    nomes = {"estaveis": "moeda estável ou embrulhada", "liquidez": "pouco volume ou fora da Binance", "desbloqueio": "risco de desbloqueio de tokens", "pump": "cara de pump and dump", "nova": "menos de 1 ano de histórico"}
    caiu = [n for k, n in nomes.items() if s in (P.get(k) or [])]
    sx = next((x for x in S.get("moedas") or [] if x.get("s") == s), None)
    t_ += "<b>Peneira do Prumo</b>\n" + ("⛔ saiu: " + ", ".join(caiu) if caiu else "✅ passou" if sx else "fora das 250 maiores: não passou pela peneira") + "\n"
    if sx:
        if sx.get("forca30") is not None and s != "BTC":
            t_ += f"Contra o Bitcoin em 30 dias: {pc(sx['forca30'])}\n"
        if sx.get("entrada"):
            t_ += "Está na condição de \"possível entrada\"" + (" (o teste honesto passou)" if (S.get("teste") or {}).get("passou") else " (só informação: o teste honesto não passou)") + "\n"
    t_ += "\n" + bloco_cenarios(p, M, "US$")
    t_ += "<i>Lembre: cripto no máximo 1% do patrimônio e 6 meses de simulação antes de dinheiro real.</i>\n"
    return t_


TD_TIPOS = [("renda", "Tesouro Renda+"), ("educa", "Tesouro Educa+"), ("prefixado", "Tesouro Prefixado"), ("selic", "Tesouro Selic"), ("ipca", "Tesouro IPCA+"), ("juros", "Tesouro IPCA+")]


def rel_tesouro(txt, D, pasta):
    T = (D.get("tesouro") or {}).get("titulos") or []; q = sem_acento(txt.lower())
    ano = (re.search(r"(20\d\d)", q) or [None, None])[1]
    tipo = None
    for k, n in TD_TIPOS:
        if k in q:
            tipo = n; break
    def bate(x):
        n = sem_acento(x["tipo"].lower())
        if not tipo:
            return True
        if not n.startswith(sem_acento(tipo.lower())):
            return False
        return "juros" in n if "juros" in q else "juros" not in n
    L = [x for x in T if bate(x) and (not ano or x["venc"].startswith(ano))]
    if len(L) != 1:
        if not T:
            return "Não tenho os títulos do Tesouro agora (o robô ainda não buscou hoje)."
        M = L or T
        return ("<b>Qual título?</b> Mande o tipo e o ano. Disponíveis hoje:\n" + "\n".join(f"• {E(x['tipo'])} {x['venc'][:4]}: " + ("IPCA + " if re.search(r"IPCA|Renda|Educa", x["tipo"]) else "Selic + " if "Selic" in x["tipo"] else "") + f"{br(x['taxa'])}%" for x in M[:20]) + "\n\nEx.: <code>IPCA 2035</code> · <code>Selic 2029</code> · <code>Prefixado 2031</code>")
    x = L[0]; venc = datetime.date.fromisoformat(x["venc"]); anos = (venc - HOJE).days / 365.25
    idx = "IPCA + " if re.search(r"IPCA|Renda|Educa", x["tipo"]) else "Selic + " if "Selic" in x["tipo"] else ""
    t_ = f"🔎 <b>{E(x['tipo'])} {venc.year}</b>\n<i>Tesouro Direto · vence em {venc:%d/%m/%Y} ({br(anos, 1)} anos) · dados de {HOJE:%d/%m}</i>\n\n"
    t_ += f"<b>Hoje</b>\nPara comprar: <b>{idx}{br(x['taxa'])}%</b> ao ano · preço {rs(x.get('pu'))}\n"
    if x.get("taxa_resgate") is not None:
        t_ += f"Para vender hoje: {idx}{br(x['taxa_resgate'])}% · {rs(x.get('pu_resgate'))}\n"
    try:
        import historico as H
        S, _ = H.series(pasta); ser = (S.get("t") or {}).get(f"{x['tipo']}|{x['venc']}") or []
        ant = [v for d, v in ser if d <= (HOJE - datetime.timedelta(days=30)).isoformat()]
        if ant:
            t_ += f"Há 30 dias: {idx}{br(ant[-1][0])}%\n"
    except Exception:
        pass
    t_ += "\n<b>Se segurar até o vencimento</b>\n"
    if "Selic" in x["tipo"]:
        t_ += "Rende a Selic do período (mais a taxa acima). Quase não oscila: bom para reserva de emergência.\n"
    else:
        t_ += f"Rende exatamente {idx}{br(x['taxa'])}% ao ano, aconteça o que acontecer no meio do caminho.\n"
        if "Juros" not in x["tipo"] and "Renda" not in x["tipo"] and "Educa" not in x["tipo"]:
            dur = anos / (1 + x["taxa"] / 100)
            t_ += f"\n<b>No meio do caminho</b>\nSe a taxa subir 1 ponto, o preço de hoje cai uns <b>{br(dur, 0)}%</b> (e sobe o mesmo se cair). Só perde quem precisa vender antes.\n"
        else:
            t_ += "\n<b>No meio do caminho</b>\nO preço oscila com os juros; quanto mais longo, mais oscila. Só perde quem precisa vender antes.\n"
    if idx == "IPCA + ":
        t_ += f"\n<i>{'Acima de 6% + IPCA é historicamente alto: bom para quem vai segurar.' if x['taxa'] >= 6 else 'Abaixo de 6% + IPCA: abaixo da média dos últimos anos.'}</i>\n"
    t_ += "<i>Custos: taxa de custódia da B3 de 0,20% ao ano (no Tesouro Selic, isenta até R$ 10 mil) e IR de 22,5% a 15% sobre o rendimento, conforme o prazo.</i>\n"
    return t_


AJUDA = ("📚 <b>Estudo de qualquer investimento</b>\nMande só o código:\n"
         "• Ações: <code>PETR4</code> · FIIs: <code>HGLG11</code> · ETFs: <code>IVVB11</code>\n"
         "• EUA: <code>AAPL</code> · <code>VOO</code>\n• Cripto: <code>BTC</code> · <code>SOL</code>\n"
         "• Tesouro: <code>IPCA 2035</code> · <code>Selic 2029</code> · <code>Prefixado 2031</code>\n\n"
         "Se o código existir em dois lugares: <code>cripto SOL</code> ou <code>eua SOL</code>.\n"
         "Respondo em até uns 15 minutos (das 7h às 23h). Condições e hipóteses, não ordens.")


def responder(txt, D, S, M, pasta):
    raw = txt.strip(); q = sem_acento(raw.lower())
    if q in ("/start", "/ajuda", "ajuda", "?", "/help", "oi", "ola"):
        return AJUDA
    if re.search(r"tesouro|ipca|selic|prefixad|renda\+|educa\+|\brenda\b|\beduca\b", q):
        return rel_tesouro(raw, D, pasta)
    forca = "cripto" if q.startswith("cripto ") else "eua" if q.startswith(("eua ", "us ")) else None
    t = re.sub(r"^(/ficha|ficha|cripto|eua|us)\s+", "", raw.strip(), flags=re.I).strip().upper().replace(".SA", "")
    if not re.fullmatch(r"[A-Z0-9.\-]{1,12}", t):
        return None  # conversa comum: não responde
    A, F = D.get("acoes") or {}, D.get("fiis") or {}
    if not forca:
        if t in F:
            return rel_fii(t, F[t], D, M)
        if t in A:
            return rel_acao(t, A[t], D, M)
        if re.fullmatch(r"[A-Z]{4}\d{1,2}", t):
            Y = yahoo_chart(t + ".SA")
            if Y and Y.get("serie"):
                return rel_yahoo(t, t + ".SA", Y, "ETF" if (Y.get("tipo") or "").upper() == "ETF" else "BDR" if t.endswith(("34", "35", "39")) else "bolsa brasileira")
            return f"Não achei <b>{E(t)}</b> na bolsa brasileira. Confira o código."
    moedas = {m["s"]: m for m in ((D.get("cripto") or {}).get("moedas") or [])}
    if forca != "eua" and t in moedas:
        r = rel_cripto(t, moedas[t], S)
        return r + (f"\n<i>Era a ação americana? Mande <code>eua {E(t)}</code>.</i>" if forca is None and len(t) <= 5 and (moedas[t].get("rank") or 999) > 20 else "")
    if forca != "cripto":
        Y = yahoo_chart(t)
        if Y and Y.get("serie") and (Y.get("moeda") or "USD") == "USD":
            return rel_yahoo(t, t, Y, "ETF dos EUA" if (Y.get("tipo") or "").upper() == "ETF" else "ação dos EUA")
    if forca != "eua":
        try:
            j = json.loads(baixar(f"https://api.coingecko.com/api/v3/search?query={urllib.parse.quote(t)}", timeout=20, tentativas=1))
            c = next((x for x in j.get("coins") or [] if (x.get("symbol") or "").upper() == t), None)
            if c:
                mk = json.loads(baixar(f"https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids={c['id']}&price_change_percentage=30d,1y", timeout=20, tentativas=1))
                if mk:
                    k = mk[0]
                    m = {"id": k["id"], "s": t, "nome": k.get("name"), "rank": k.get("market_cap_rank"), "mc": k.get("market_cap"), "vol": k.get("total_volume"), "preco": k.get("current_price"), "circ": k.get("circulating_supply"), "total": k.get("total_supply"), "max": k.get("max_supply"), "ath_chg": k.get("ath_change_percentage"), "ch30": k.get("price_change_percentage_30d_in_currency"), "ch1y": k.get("price_change_percentage_1y_in_currency")}
                    return rel_cripto(t, m, S)
        except Exception:
            pass
    return f"Não achei <b>{E(t)}</b>. Confira o código.\n\n" + AJUDA


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    if not TG:
        print("consulta: sem TELEGRAM_TOKEN"); return
    est = ler(ESTADO, {}); chat = est.get("chat") or ler(os.path.join(pasta, "alertas-estado.json"), {}).get("chat")
    if not chat:
        print("consulta: o Telegram ainda não está ligado (alertas)"); return
    est["chat"] = chat
    up = tg("getUpdates", {"offset": est.get("offset", 0), "timeout": 0, "allowed_updates": '["message"]'}).get("result") or []
    pedidos = []
    for u in up:
        est["offset"] = u["update_id"] + 1
        m = u.get("message") or {}
        if (m.get("chat") or {}).get("id") != chat or not m.get("text"):
            continue
        if time.time() - (m.get("date") or 0) > 2 * DIA:
            continue  # mensagem velha: ignora
        pedidos.append(m["text"])
    if pedidos:
        D = ler(os.path.join(pasta, "dados.json"), {}); S = ler(os.path.join(pasta, "sinais.json"), {}); M = ler(os.path.join(pasta, "metricas.json"), {})
        for txt in pedidos[:6]:
            try:
                r = responder(txt, D, S, M, pasta)
            except Exception as e:
                r = f"⚠️ Não consegui estudar <b>{E(txt[:20])}</b> agora ({E(str(e)[:80])}). Tente de novo mais tarde."
            if not r:
                continue
            r += "\n<i>Condições e hipóteses, não ordens. Quer comprar? Abra no Prumo › 🧭 Decidir.</i>" if "🔎" in r else ""
            try:
                tg("sendMessage", {"chat_id": chat, "text": r[:4000], "parse_mode": "HTML", "disable_web_page_preview": "true"})
            except Exception as e:
                print(f"telegram: {e}", file=sys.stderr)
        if len(pedidos) > 6:
            tg("sendMessage", {"chat_id": chat, "text": f"Recebi {len(pedidos)} pedidos de uma vez: respondi os 6 primeiros. Mande os outros de novo."})
    json.dump(est, open(ESTADO, "w"), ensure_ascii=False)
    print(f"consulta: {len(pedidos)} pedidos")


if __name__ == "__main__":
    main()
