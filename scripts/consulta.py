"""Consultas pelo Telegram: mande um código e receba o estudo do investimento.

Exemplos: PETR4 · HGLG11 · IVVB11 · AAPL · VOO · BTC · SOL · IPCA 2035 · Selic 2029 · Prefixado 2031
O porteiro (Cloudflare) liga este fluxo na hora em que você manda o código; sem ele,
rode o fluxo na mão e ele lê a fila do Telegram. Só responde à SUA
conversa (a mesma dos alertas). Usa só dados públicos: nada da sua carteira vai junto.
Cenários são faixas de hipótese pelo quanto o preço costuma oscilar, nunca previsão.
"""
import base64, datetime, html, json, math, os, re, statistics, sys, time, urllib.parse, urllib.request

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
FALHAS = []  # motivo de cada fonte que falhou (sai no registro do GitHub)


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
        except Exception as e:
            FALHAS.append(f"yahoo {host} {sym}: {str(e)[:90]}")
            continue
    return None


def fundamentus_hist(t):
    """Cotações diárias do Fundamentus (reserva quando o Yahoo recusa os servidores do GitHub)."""
    try:
        url = f"https://www.fundamentus.com.br/amline/cot_hist.php?papel={urllib.parse.quote(t)}"
        if os.environ.get("ROBO_LOCAL"):
            bruto = baixar(url, timeout=25, tentativas=1)
        else:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36", "Referer": f"https://www.fundamentus.com.br/detalhes.php?papel={urllib.parse.quote(t)}", "Accept": "application/json, text/javascript, */*", "X-Requested-With": "XMLHttpRequest"})
            with urllib.request.urlopen(req, timeout=25) as r:
                bruto = r.read()
        texto = bruto.decode("latin-1").strip()
        if not texto.startswith("["):
            raise ValueError("resposta não é lista: " + texto[:60].replace("\n", " "))
        j = json.loads(texto)
        serie = []
        for x in j if isinstance(j, list) else []:
            try:
                ts, c = (x[0], x[1]) if isinstance(x, (list, tuple)) else (x.get("data") or x.get("date"), x.get("cotacao") or x.get("close"))
                ts = float(ts); ts = ts / 1000 if ts > 1e11 else ts; c = float(c)
                if c > 0:
                    serie.append((int(ts), c))
            except Exception:
                continue
        serie.sort(); lim = time.time() - 5 * 365 * DIA - 30 * DIA
        serie = [x for x in serie if x[0] >= lim]
        if len(serie) <= 20:
            FALHAS.append(f"fundamentus {t}: só {len(serie)} cotações")
            return None
        return serie
    except Exception as e:
        FALHAS.append(f"fundamentus {t}: {str(e)[:90]}")
        return None


def chart_b3(t):
    """Histórico de um código da B3: Yahoo (preço ajustado por desdobramentos e proventos) e, se falhar, Fundamentus."""
    Y = yahoo_chart(t + ".SA")
    if Y and len(Y.get("serie") or []) > 20:
        return Y
    s = fundamentus_hist(t)
    if s:
        return {"serie": s, "divs": (Y or {}).get("divs") or [], "preco": s[-1][1], "moeda": "BRL", "nome": (Y or {}).get("nome"), "tipo": (Y or {}).get("tipo"), "fonte": "Fundamentus"}
    return Y


def metricas_y(Y, p):
    """Métricas do histórico. O do Fundamentus já vem AJUSTADO pelos proventos (o preço antigo é
    rebaixado pelo que foi pago), então os retornos dele já são "com rendimentos" e a faixa de
    mínima e máxima não são preços que existiram de verdade."""
    M = metricas((Y or {}).get("serie"), p) if Y else {}
    if M and (Y or {}).get("fonte") == "Fundamentus":
        M["ajustado"] = True; M.pop("faixa", None)
    return M


def metricas_robo(M_robo, grupo, t):
    """Reserva final: o histórico que o próprio robô guarda (começa no dia em que ele foi ligado)."""
    m = ((M_robo or {}).get(grupo) or {}).get(t) or {}
    if not m or (m.get("n") or 0) < 15:
        return {}
    out = {k: m.get(k) for k in ("r1m", "r3m", "r12m") if m.get(k) is not None}
    if m.get("dd") is not None:
        out["dd12"] = m["dd"]
    if m.get("vol"):
        out["vol"] = m["vol"] / 100
    if m.get("tend"):
        out["tend"] = m["tend"]
    out["robo_dias"] = m.get("n")
    return out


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
        out["faixa"] = (min(lo, p), max(hi, p), max(0, min(100, (p - lo) / (hi - lo) * 100)) if hi > lo else 50)
    return out


def nota_hist(Y, M):
    if M.get("robo_dias"):
        return f"<i>Fontes de preço fora do ar: usei o histórico do próprio robô ({M['robo_dias']} pregões).</i>\n"
    if (Y or {}).get("fonte"):
        return "<i>Histórico do Fundamentus, ajustado pelos proventos: os retornos já incluem o que foi pago.</i>\n"
    return ""


def bloco_comportamento(M, moeda="R$"):
    if not M:
        return "<b>Como se comportou</b>\nNão consegui o histórico de preços agora (as fontes recusaram). Tente mais tarde.\n"
    l1 = " · ".join(f"{n} {pc(M.get(k))}" for n, k in (("1 mês", "r1m"), ("3 meses", "r3m"), ("12 meses", "r12m")) if M.get(k) is not None)
    l2 = " · ".join(f"{n} {pc(M.get(k), 0)}" for n, k in (("3 anos", "r3a"), ("5 anos", "r5a")) if M.get(k) is not None)
    t = "<b>Como se comportou</b>" + (" <i>(com rendimentos)</i>" if M.get("ajustado") else "") + "\n" + (l1 or "—") + ("\n" + l2 if l2 else "")
    x = []
    if M.get("dd12") is not None:
        x.append(f"pior queda {'no período' if M.get('robo_dias') else 'em 12 m'}: {pc(M['dd12'], 0)}")
    if M.get("vol"):
        x.append(f"oscila uns {br(M['vol'] * 100, 0)}% ao ano")
    if x:
        t += "\n" + " · ".join(x).capitalize()
    if M.get("tend"):
        t += f"\nTendência: <b>{M['tend']}</b>" + ("" if M.get("robo_dias") else " (acima da média de 200 dias)" if M["tend"] == "alta" else " (abaixo da média de 200 dias)" if M["tend"] == "baixa" else "")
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


# ---------- dados extras ----------
def fundamentus_detalhes(t):
    """Página de detalhes do Fundamentus: pares rótulo → valor, na ordem. Rótulos repetidos (12 meses e 3 meses) viram lista."""
    try:
        txt = baixar(f"https://www.fundamentus.com.br/detalhes.php?papel={t}", timeout=30, tentativas=2).decode("latin-1")
    except Exception:
        return {}
    out, setor = {}, None
    m = re.search(r"resultado\.php\?setor=(\d+)", txt)
    if m:
        setor = m.group(1)
    cel = re.findall(r'<td[^>]*class="(label|data)[^"]*"[^>]*>(.*?)</td>', txt, re.S)
    lab = None
    for tipo, inner in cel:
        v = html.unescape(re.sub(r"<[^>]+>", " ", inner)); v = re.sub(r"\s+", " ", v).strip().lstrip("?").strip()
        if tipo == "label":
            lab = v
        elif lab is not None:
            out.setdefault(lab, []).append(v); lab = None
    out["_setor_id"] = [setor] if setor else []
    return out


def dv(F, *rotulos, i=0, texto=False):
    """Valor de um rótulo dos detalhes (i=0: primeira ocorrência; i=1: segunda, ex. 3 meses)."""
    for r in rotulos:
        for k, L in F.items():
            if sem_acento(k.lower()).replace(" ", "") == sem_acento(r.lower()).replace(" ", "") and len(L) > i:
                if texto:
                    return L[i]
                x = L[i].replace("%", "").replace(".", "").replace(",", ".").strip()
                try:
                    return float(x)
                except ValueError:
                    return None
    return None


def pares_setor(setor_id):
    if not setor_id:
        return []
    try:
        txt = baixar(f"https://www.fundamentus.com.br/resultado.php?setor={setor_id}", timeout=30, tentativas=1).decode("latin-1")
        return sorted(set(re.findall(r"papel=([A-Z]{4}\d{1,2})", txt)))
    except Exception:
        return []


EVENTOS = {}


def eventos_b3(t):
    """Desdobramentos, grupamentos e bonificações da B3: [(última data-com antes do evento, multiplicador)].
    None se a B3 não respondeu (aí o histórico sai sem ajuste e avisa)."""
    k = t[:4].upper()
    if k in EVENTOS:
        return EVENTOS[k]
    out = None
    try:
        par = base64.b64encode(json.dumps({"issuingCompany": k, "language": "pt-br"}).encode()).decode()
        j = json.loads(baixar(f"https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall/GetListedSupplementCompany/{par}", timeout=25, tentativas=2))
        j = j[0] if isinstance(j, list) and j else j
        out, vistos = [], set()
        for e in (j or {}).get("stockDividends") or []:
            lab = sem_acento(str(e.get("label") or "")).upper()
            fr = e.get("factor")
            f = float(fr) if isinstance(fr, (int, float)) else num_valor(str(fr or "").replace(".", "").replace(",", ".")) if fr else None
            d = str(e.get("lastDatePrior") or e.get("approvedOn") or "")
            m_ = re.match(r"(\d{2})/(\d{2})/(\d{4})", d)
            if not f or not m_:
                continue
            iso = f"{m_.group(3)}-{m_.group(2)}-{m_.group(1)}"
            if "DESDOBR" in lab or "BONIFIC" in lab:
                mult = 1 + f / 100; tipo = "bonificação" if "BONIFIC" in lab else "desdobramento"
            elif "GRUPAM" in lab:
                mult = f if f < 1 else 1 / f; tipo = "grupamento"
            else:
                continue
            if 0.001 < mult < 100 and (iso, round(mult, 6)) not in vistos:
                vistos.add((iso, round(mult, 6))); out.append((iso, mult, tipo))
    except Exception as e:
        FALHAS.append(f"b3 eventos {k}: {str(e)[:90]}"); out = None
    EVENTOS[k] = out
    return out


def ajustar_eventos(L, t):
    """Põe os proventos antigos na mesma base da ação de hoje (ex.: BBAS3 desdobrou 1 para 2 em 2024)."""
    ev = eventos_b3(t)
    if ev is None:
        return L, "falhou", []
    usados = set()
    for x in L:
        mult = 1
        for d, m_, tp in ev:
            if x["com"] <= d:
                mult *= m_; usados.add((d, m_, tp))
        if mult != 1:
            x["v"] = x["v"] / mult
    return L, "ok", sorted(usados)


def prov_hist(t, fii, anos=5):
    try:
        import proventos as PV
        L = PV.proventos(t, fii, dias=anos * 366 + 30, n=400)
    except Exception:
        return None
    ajuste, eventos = None, []
    if not fii:
        L, ajuste, eventos = ajustar_eventos(L, t)
    hj = HOJE.isoformat(); lim = (HOJE - datetime.timedelta(days=365)).isoformat()
    por_ano = {}
    for x in L:
        if x["com"] <= hj:
            por_ano[x["com"][:4]] = por_ano.get(x["com"][:4], 0) + x["v"]
    anos_l = [str(HOJE.year - k) for k in range(anos - 1, -1, -1)]
    meses = {}
    for x in L:
        if x["com"] <= hj:
            meses[x["com"][:7]] = meses.get(x["com"][:7], 0) + x["v"]
    return {"ajuste": ajuste, "eventos": eventos, "L": L, "s12": sum(x["v"] for x in L if lim <= x["com"] <= hj), "fut": [x for x in L if x["com"] >= hj or (x.get("pag") or "") >= hj],
            "ano": [(a, por_ano.get(a, 0)) for a in anos_l], "meses": sorted(meses.items())[-24:]}


def filtros_radar(cfg, tipo, d, M):
    """Quantos critérios do Radar o ativo cumpre: (passou, total, faltou[])."""
    if tipo == "fii":
        C = {"dy": 8, "pvp": 1, "vac": 10, "liq": 1, **((cfg or {}).get("fii") or {})}
        ck = [("DY", d.get("dy") is not None and d["dy"] >= C["dy"]), ("P/VP", d.get("pvp") is not None and 0 < d["pvp"] <= C["pvp"]), ("vacância", d.get("vac") is None or d["vac"] <= C["vac"]), ("liquidez", (d.get("liq") or 0) >= C["liq"])]
        if C.get("seg"):
            ck.append(("segmento", (d.get("seg") or "").lower() == C["seg"].lower()))
    else:
        C = {"roe": 12, "pl": 15, "dy": 0, "div": 1.5, "liq": 2, "tend": "qualquer", **((cfg or {}).get("acao") or {})}
        ck = [("ROE", d.get("roe") is not None and d["roe"] >= C["roe"]), ("P/L", d.get("pl") is not None and 0 < d["pl"] <= C["pl"]), ("dívida", d.get("div") is None or d["div"] <= C["div"]), ("liquidez", (d.get("liq") or 0) >= C["liq"])]
        if C.get("dy"):
            ck.append(("DY", (d.get("dy") or 0) >= C["dy"]))
        if C.get("tend") == "alta":
            ck.append(("tendência", (M or {}).get("tend") == "alta"))
    ok = [n for n, v in ck if v]
    return len(ok), len(ck), [n for n, v in ck if not v]


def anos_txt(pares, f=lambda v: pc(v, 0)):
    return " · ".join(f"{a} {f(v)}" for a, v in pares if v is not None)


def ret_ano_yahoo(serie):
    if not serie:
        return []
    fim = {}
    for t, c in serie:
        fim[datetime.datetime.utcfromtimestamp(t).year] = c
    anos = sorted(fim)
    return [(str(a), (fim[a] / fim[a - 1] - 1) * 100) for a in anos[-5:] if a - 1 in fim]


def dq(x):  # bloco recolhido do Telegram
    return f"<blockquote expandable>{x.strip()}</blockquote>"


# ---------- relatórios ----------
def rel_acao(t, d, D, M_robo, cfg):
    Y = chart_b3(t); p = d.get("cot") or (Y or {}).get("preco")
    M = metricas_y(Y, p) or metricas_robo(M_robo, "a", t)
    F = fundamentus_detalhes(t); H = prov_hist(t, False) or {}
    nome = dv(F, "Empresa", texto=True) or (Y or {}).get("nome") or ""; setor = dv(F, "Setor", texto=True); sub = dv(F, "Subsetor", texto=True)
    vm = dv(F, "Valor de mercado"); lpa = dv(F, "LPA"); vpa = dv(F, "VPA")
    banco = bool(re.search(r"banc|segur", sem_acento(sub or "").lower())) or dv(F, "Result Int Financ") is not None
    A = D.get("acoes") or {}
    pares = [x for x in pares_setor((F.get("_setor_id") or [None])[0]) if x != t and x in A and (A[x].get("liq") or 0) >= 0.5]
    base_pares = [A[x] for x in pares] if len(pares) >= 3 else [x for x in A.values() if (x.get("liq") or 0) >= 1]
    nome_pares = f"setor ({sub or setor})" if len(pares) >= 3 else "bolsa"
    mpl = mediana([x.get("pl") for x in base_pares if x.get("pl") and 0 < x["pl"] < 60]); mpvp = mediana([x.get("pvp") for x in base_pares if x.get("pvp") and x["pvp"] > 0])
    mdy = mediana([x.get("dy") for x in base_pares if x.get("dy") is not None]); mroe = mediana([x.get("roe") for x in base_pares if x.get("roe") is not None])
    s12 = H.get("s12"); pagou = sum(1 for a, v in H.get("ano", []) if v > 0)
    anos_ret = [(k, dv(F, k)) for k in [str(HOJE.year - j) for j in range(4, -1, -1)] if dv(F, k) is not None] or ret_ano_yahoo((Y or {}).get("serie"))
    rec12, luc12 = dv(F, "Receita Líquida"), dv(F, "Lucro Líquido"); luc3 = dv(F, "Lucro Líquido", i=1); rec3 = dv(F, "Receita Líquida", i=1)
    dl = dv(F, "Dív. Líquida", "Div. Líquida"); ev = dv(F, "Valor da firma"); evebitda = dv(F, "EV / EBITDA")
    ebitda = ev / evebitda if ev and evebitda and evebitda > 0 else None; dle = dl / ebitda if dl is not None and ebitda else None
    liqc = dv(F, "Liquidez Corr"); cresc = d.get("cresc") if d.get("cresc") is not None else dv(F, "Cres. Rec (5a)")
    graham = math.sqrt(22.5 * lpa * vpa) if lpa and vpa and lpa > 0 and vpa > 0 else None
    bazin = s12 / 0.06 if s12 else None
    ok, tot, falt = filtros_radar(cfg, "acao", d, M)
    ALR = armadilha(H.get("L"), s12, False, lpa)
    FT = fatos_de(t)
    # resumo
    P, N = [], list(ALR)
    fr = next((x for x in FT if x["c"] == "Fato Relevante" and x["d"] >= (HOJE - datetime.timedelta(days=15)).isoformat()), None)
    if fr:
        N.insert(0, f"Publicou Fato Relevante em {fr['d'][8:10]}/{fr['d'][5:7]}: {fr['a'] or 'leia antes de decidir'}")
    if d.get("pl") is not None and d["pl"] <= 0:
        N.append("Teve prejuízo nos últimos 12 meses")
    if (d.get("roe") or 0) >= 15:
        P.append(f"Lucra bem: ROE {pp(d['roe'], 0)}" + (f" (mediana {'do setor' if nome_pares != 'bolsa' else 'da bolsa'}: {pp(mroe, 0)})" if mroe else ""))
    elif d.get("roe") is not None and d["roe"] < 8:
        N.append(f"Lucra pouco: ROE {pp(d['roe'], 0)}")
    if H.get("ano"):
        (P if pagou >= 5 else N if pagou <= 2 else P).append(f"{'Boa pagadora: ' if pagou >= 4 else 'Pagou proventos '}em {pagou} dos últimos 5 anos")
    if d.get("pl") and mpl and d["pl"] > 0:
        c = compara(d["pl"], mpl, "Barata", "Cara")
        if c != "em linha com":
            (P if c == "Barata" else N).append(f"{c}: P/L {br(d['pl'], 1)} vs {br(mpl, 1)} {'do setor' if nome_pares != 'bolsa' else 'da bolsa'}")
    if dle is not None and not banco:
        if dle > 3:
            N.append(f"Dívida pesada: {br(dle, 1)}× o EBITDA")
        elif dle < 1:
            P.append("Dívida baixa" if dle >= 0 else "Tem mais caixa do que dívida")
    if cresc is not None:
        if cresc >= 8:
            P.append(f"Receita cresceu {pp(cresc, 0)} ao ano em 5 anos")
        elif cresc < 0:
            N.append(f"Receita encolheu {pp(abs(cresc), 0)} ao ano em 5 anos")
    if M.get("tend") == "baixa":
        N.append("Tendência de baixa (abaixo da média de 200 dias)")
    if (M.get("r12m") or 0) < -25:
        N.append(f"Caiu {pc(M['r12m'], 0)} em 12 meses: entenda o motivo")
    if (d.get("dy") or 0) > 15:
        N.append("DY acima de 15%: pode não se repetir")
    resumo_l = (["✅ " + x for x in P[:3]] + ["⚠️ " + x for x in N[:3]])[:6]
    r = f"🔎 <b>{E(t)}</b>{(' · ' + E(nome)) if nome else ''} · {rs(p)}\n<i>{E(sub or setor or 'ação brasileira')}{(' · valor de mercado ' + rs(vm / 1e9, 1) + ' bi') if vm else ''} · dados de {HOJE:%d/%m}</i>\n\n"
    if resumo_l:
        r += "<b>📌 Em resumo</b>\n" + "\n".join(resumo_l) + "\n\n"
    r += f"<b>🎯 Nos seus filtros do Radar:</b> {'✔' if ok == tot else '◐'} {ok} de {tot}" + (f" (faltou {', '.join(falt)})" if falt else "") + "\n\n"
    r += f"<b>Números</b>\nDY 12m {pp(d.get('dy'))} · P/L {br(d.get('pl'), 1)} · P/VP {br(d.get('pvp'))} · ROE {pp(d.get('roe'), 0)}\n\n"
    if graham or bazin:
        r += "<b>💰 Preço justo (fórmulas clássicas)</b>\n"
        if graham:
            r += f"Graham: {rs(graham)} → {'margem de ' + pp((graham / p - 1) * 100, 0) if graham > p else 'acima do preço justo em ' + pp((p / graham - 1) * 100, 0)}\n"
        if bazin:
            r += f"Bazin (6% de DY): {rs(bazin)} → {'margem de ' + pp((bazin / p - 1) * 100, 0) if bazin > p else 'acima do teto em ' + pp((p / bazin - 1) * 100, 0)}\n"
        r += "<i>Contas simples, não verdade: servem para comparar." + (" Em bancos, Graham costuma exagerar." if banco else "") + "</i>\n\n"
    r += bloco_comportamento(M) + nota_hist(Y, M)
    if anos_ret:
        r += "Por ano: " + anos_txt(anos_ret) + "\n"
    r += "\n" + bloco_cenarios(p, M, renda12=s12, unidade="ação")
    r += bloco_renda(p, s12, "ação", mensal=False, alerta=ALR)
    RENDA.update({"tipo": "acao", "nome": t, "p": p, "s12": s12, "un": "ação", "mensal": False, "alerta": ALR, "ok": f"{ok} de {tot}",
                  "par": max(pares, key=lambda k: A[k].get("liq") or 0) if pares else None,
                  "cmp": {"DY 12m": pp(d.get("dy")), "P/L": br(d.get("pl"), 1), "P/VP": br(d.get("pvp")), "ROE": pp(d.get("roe"), 0), "Dívida/EBITDA": br(dle, 1) if dle is not None and not banco else "—"}, "M": M,
                  "hist": ("<i>Proventos por ação, ano a ano" + nota_eventos(H) + ": " + " · ".join(f"{a} {br(v)}" for a, v in H.get("ano", []) if v) + "</i>") if any(v for _, v in H.get("ano", [])) else ""})
    # estudo completo
    x = bloco_bola(p, s12)
    if rec12 or luc12:
        x += "<b>📊 Resultados (12 meses)</b>\n"
        if rec12:
            x += f"Receita {rs(rec12 / 1e9, 1)} bi · "
        if luc12 is not None:
            x += f"lucro {rs(luc12 / 1e9, 2)} bi\n"
        if luc3 is not None:
            x += f"Último trimestre: lucro {rs(luc3 / 1e9, 2)} bi" + (f" ({pc(luc3 * 4 / luc12 * 100 - 100, 0)} vs a média dos 4 trimestres)" if luc12 and luc12 > 0 and luc3 else "") + "\n"
        mb, me, ml = dv(F, "Marg. Bruta"), dv(F, "Marg. EBIT"), dv(F, "Marg. Líquida")
        if any(v is not None for v in (mb, me, ml)):
            x += "Margens: " + " · ".join(f"{n} {pp(v, 0)}" for n, v in (("bruta", mb), ("EBIT", me), ("líquida", ml)) if v is not None) + "\n"
        if cresc is not None:
            x += f"Receita: {pc(cresc, 0)} ao ano em 5 anos\n"
        x += "\n"
    x += "<b>🧮 Preço vs lucro</b>\n" + " · ".join(f"{n} {v}" for n, v in (("P/L", br(d.get("pl"), 1)), ("P/VP", br(d.get("pvp"))), ("LPA", rs(lpa) if lpa is not None else None), ("VPA", rs(vpa) if vpa is not None else None), ("EV/EBITDA", br(evebitda, 1) if evebitda is not None else None)) if v and v != "—") + "\n"
    if mpl or mpvp:
        x += f"Mediana do {E(nome_pares)}{f', {len(pares)} empresas' if len(pares) >= 3 else ''}: P/L {br(mpl, 1)} · P/VP {br(mpvp)} · DY {pp(mdy)}\n"
    if M.get("faixa"):
        lo, hi, pos = M["faixa"]; x += f"Preço na faixa de 3 anos: {br(pos, 0)}% (0% = mínima {rs(lo)}, 100% = máxima {rs(hi)})\n"
    x += "\n"
    if H.get("ano"):
        x += "<b>💵 Proventos por ação</b>" + E(nota_eventos(H)) + "\n" + anos_txt(H["ano"], lambda v: rs(v)) + "\n"
        if s12 and lpa and lpa > 0:
            x += f"Payout: {pp(s12 / lpa * 100, 0)} do lucro vira provento\n"
        for f_ in H.get("fut", [])[:2]:
            x += f"Anunciado: {E(f_['tipo'])} {rs(f_['v'], 4)} · data-com {f_['com'][8:]}/{f_['com'][5:7]}" + (f" · paga {f_['pag'][8:]}/{f_['pag'][5:7]}" if f_.get("pag") else "") + "\n"
        x += "\n"
    if not banco and (dle is not None or liqc is not None or d.get("div") is not None):
        x += "<b>🏦 Saúde financeira</b>\n" + " · ".join(v for v in [f"dívida líquida/EBITDA {br(dle, 1)}" if dle is not None else "", f"dívida bruta/patrimônio {br(d.get('div'))}" if d.get("div") is not None else "", f"liquidez corrente {br(liqc)}" if liqc is not None else ""] if v) + "\n<i>Dívida/EBITDA abaixo de 2 é confortável; acima de 3 pede atenção.</i>\n\n"
    elif banco:
        pl_ = dv(F, "Patrim. Líq")
        x += "<b>🏦 Banco</b>\n" + (f"Patrimônio {rs(pl_ / 1e9, 1)} bi · " if pl_ else "") + f"ROE {pp(d.get('roe'), 0)}\n<i>Bancos não usam dívida/EBITDA; o Fundamentus não traz o índice de Basileia.</i>\n\n"
    x += "<b>📉 Risco de preço</b>\n" + " · ".join(v for v in [f"pior queda em 12 m {pc(M['dd12'], 0)}" if M.get("dd12") is not None else "", f"oscila ~{br(M['vol'] * 100, 0)}% ao ano" if M.get("vol") else "", f"liquidez ~{rs(d.get('liq'), 0)} mi/dia" if d.get("liq") else ""] if v) + "\n\n"
    bf = []
    if d.get("roe") is not None:
        bf.append(("✅" if d["roe"] >= 15 else "⚠️" if d["roe"] < 10 else "◐") + f" Rentabilidade (ROE {pp(d['roe'], 0)})")
    if H.get("ano"):
        bf.append(("✅" if pagou >= 5 else "⚠️" if pagou <= 3 else "◐") + f" Paga proventos todo ano ({pagou} de 5)")
    if dle is not None and not banco:
        bf.append(("✅" if dle < 2 else "⚠️") + " Dívida sob controle")
    if dv(F, "Marg. Líquida") is not None:
        bf.append(("✅" if dv(F, "Marg. Líquida") >= 10 else "◐") + f" Margem líquida {pp(dv(F, 'Marg. Líquida'), 0)} (acima de 10% sugere vantagem sobre os concorrentes)")
    if graham:
        bf.append(("✅" if graham > p * 1.2 else "◐" if graham > p else "⚠️") + " Margem de segurança no preço")
    bf.append("❓ Você consegue explicar em 2 frases como ela ganha dinheiro?")
    x += "<b>🎩 Checagem estilo Buffett</b>\n" + "\n".join(bf) + "\n"
    if N:
        x += "\n<b>⚠️ Riscos nos números</b>\n" + "\n".join("• " + n for n in N) + "\n"
    if FT:
        x += "\n<b>📰 Comunicados à CVM (60 dias)</b>\n" + "\n".join(f"• {f_['d'][8:10]}/{f_['d'][5:7]} {E(f_['c'])}: " + (f"<a href=\"{E(f_['u'])}\">{E(f_['a'] or 'abrir')}</a>" if f_.get("u") else E(f_["a"])) for f_ in FT[:4]) + "\n"
    x += "\n<i>Fonte: Fundamentus, CVM, Yahoo Finance." + (" Notícias de jornal (governo, processos, setor) não entram: pesquise antes." if not FT else " Notícias de jornal não entram: pesquise antes.") + "</i>"
    return [r, f"📚 <b>Estudo completo de {E(t)}</b> (toque para abrir)\n" + dq(x)]


GENERICO = re.compile(r"multicat|hibrid|outros|indefinid|^\s*$")


def pares_fii(t, fiis, cvmF, seg_cvm, seg_fund):
    """Pares para comparar: primeiro pelo segmento da CVM (mais confiável), depois pelo do Fundamentus.
    Grupos genéricos (Multicategoria, Híbrido, Outros) não servem: misturam fundos de tipos diferentes.
    Tira da conta fundos em crise (P/VP < 0,4 ou DY > 25%), que puxam a mediana para cima."""
    def bom(tk, x):
        return tk != t and (x.get("liq") or 0) >= 0.5 and not ((x.get("pvp") or 1) < 0.4 or (x.get("dy") or 0) > 25)
    if seg_cvm and not GENERICO.search(sem_acento(seg_cvm).lower()):
        Pp = [x for tk, x in fiis.items() if bom(tk, x) and ((cvmF.get(tk[:4]) or {}).get("seg") or "").strip() == seg_cvm]
        if len(Pp) >= 4:
            return Pp, f"{seg_cvm} (CVM)", ""
    if seg_fund and not GENERICO.search(sem_acento(seg_fund).lower()):
        Pp = [x for tk, x in fiis.items() if bom(tk, x) and (x.get("seg") or "") == seg_fund]
        if len(Pp) >= 4:
            return Pp, seg_fund, ""
    rot = seg_cvm or seg_fund or "sem segmento"
    return [], rot, f"Sem comparação com pares: o segmento ({rot}) mistura fundos de tipos diferentes ou tem poucos fundos."


def retorno_total(serie, L, p):
    """Preço + rendimentos pagos na janela (sem reinvestir), para 12 meses, 3 e 5 anos."""
    if not serie or not p or not L:
        return []
    t1 = serie[-1][0]; out = []
    for nome, dias in (("12 meses", 365), ("3 anos", 3 * 365), ("5 anos", 5 * 365 - 10)):
        alvo = t1 - dias * DIA
        if serie[0][0] > alvo + 10 * DIA:
            continue
        c = [x for x in serie if x[0] <= alvo]
        if not c or not c[-1][1]:
            continue
        ini = datetime.date.fromtimestamp(alvo).isoformat(); fim = HOJE.isoformat()
        if min(x["com"] for x in L) > (datetime.date.fromtimestamp(alvo) + datetime.timedelta(days=45)).isoformat():
            continue  # a lista de rendimentos não cobre a janela toda: o número sairia baixo demais
        rend = sum(x["v"] for x in L if ini < x["com"] <= fim)
        out.append((nome, ((p + rend) / c[-1][1] - 1) * 100))
    return out


def rel_fii(t, d, D, M_robo, cfg, cvm):
    Y = chart_b3(t); p = d.get("cot") or (Y or {}).get("preco")
    M = metricas_y(Y, p) or metricas_robo(M_robo, "f", t)
    F = fundamentus_detalhes(t); H = prov_hist(t, True, anos=5) or {}
    seg = d.get("seg") or dv(F, "Segmento", texto=True) or ""
    cvmF = cvm.get("F") or {}; C = cvmF.get(t[:4]) or {}
    seg_cvm = (C.get("seg") or "").strip()
    Pp, nome_par, aviso_par = pares_fii(t, D.get("fiis") or {}, cvmF, seg_cvm, seg)
    mpvp = mediana([x.get("pvp") for x in Pp if x.get("pvp")]); mdy = mediana([x.get("dy") for x in Pp if x.get("dy")])
    nome = C.get("nome") or dv(F, "Nome", texto=True) or (Y or {}).get("nome") or ""
    s12 = H.get("s12"); meses = H.get("meses") or []
    vals = [v for _, v in meses]; ult6 = sum(vals[-6:]) / 6 if len(vals) >= 6 else None; ant6 = sum(vals[-12:-6]) / 6 if len(vals) >= 12 else None
    tendr = None if not (ult6 and ant6) else "subindo" if ult6 > ant6 * 1.03 else "caindo" if ult6 < ant6 * 0.97 else "estável"
    ok, tot, falt = filtros_radar(cfg, "fii", d, M)
    ALR = armadilha(H.get("L"), s12, True)
    dy_alvo = ((cfg or {}).get("fii") or {}).get("dy") or 8
    teto = s12 / (dy_alvo / 100) if s12 else None
    P, N = [], list(ALR)
    if d.get("pvp") and mpvp:
        c = compara(d["pvp"], mpvp, "Mais barato", "Mais caro")
        if c != "em linha com":
            (P if c == "Mais barato" else N).append(f"{c} que os pares: P/VP {br(d['pvp'])} vs {br(mpvp)} de {E(nome_par)}")
    if d.get("dy") and mdy:
        if d["dy"] >= mdy * 1.05:
            P.append(f"Paga mais que os pares: DY {pp(d['dy'])} vs {pp(mdy)} de {E(nome_par)}")
        elif d["dy"] <= mdy * 0.9:
            N.append(f"Paga menos que os pares: DY {pp(d['dy'])} vs {pp(mdy)} de {E(nome_par)}")
    if tendr == "subindo":
        P.append("Rendimento mensal subindo nos últimos 6 meses")
    elif tendr == "caindo":
        N.append("Rendimento mensal caindo nos últimos 6 meses")
    if d.get("vac") is not None:
        (P if d["vac"] <= 5 else N if d["vac"] > 15 else []).append(f"Vacância {'baixa' if d['vac'] <= 5 else 'alta'}: {pp(d['vac'])}") if (d["vac"] <= 5 or d["vac"] > 15) else None
    if d.get("imov") == 1:
        N.append("Um imóvel só: se o inquilino sair, a renda cai muito")
    if (d.get("liq") or 99) < 0.5:
        N.append("Pouco negociado: pode ser difícil vender")
    if M.get("tend") == "baixa":
        N.append("Tendência de baixa no preço")
    resumo_l = (["✅ " + x for x in P[:3]] + ["⚠️ " + x for x in N[:3]])[:6]
    r = f"🔎 <b>{E(t)}</b> · {rs(p)}\n<i>{E(nome.title() if nome.isupper() else nome)}\nfundo imobiliário · {E(seg_cvm or seg) or 'segmento não informado'} · dados de {HOJE:%d/%m}</i>\n\n"
    if resumo_l:
        r += "<b>📌 Em resumo</b>\n" + "\n".join(resumo_l) + "\n\n"
    r += f"<b>🎯 Nos seus filtros do Radar:</b> {'✔' if ok == tot else '◐'} {ok} de {tot}" + (f" (faltou {', '.join(falt)})" if falt else "") + "\n\n"
    r += f"<b>Números</b>\nDY 12m {pp(d.get('dy'))} · P/VP {br(d.get('pvp'))}" + (f" · vacância {pp(d.get('vac'))}" if d.get("vac") is not None else "") + "\n"
    if s12:
        r += f"Rendeu {rs(s12)} por cota em 12 meses (≈ {rs(s12 / 12)} por mês)\n"
    if teto:
        r += f"\n<b>💰 Preço teto</b> (para render {pp(dy_alvo, 0)} ao ano, o seu critério): {rs(teto)} → " + (f"margem de {pp((teto / p - 1) * 100, 0)}" if teto > p else f"acima do teto em {pp((p / teto - 1) * 100, 0)}") + "\n"
    r += "\n" + bloco_comportamento(M) + nota_hist(Y, M)
    rt = [] if M.get("ajustado") else retorno_total((Y or {}).get("serie"), H.get("L") or [], p)
    if rt:
        r += "<b>Com os rendimentos</b> (sem reinvestir): " + " · ".join(f"{n} {pc(v, 0 if n != '12 meses' else 1)}" for n, v in rt) + "\n"
    ar = ret_ano_yahoo((Y or {}).get("serie"))
    if ar:
        r += ("Por ano (com rendimentos): " if M.get("ajustado") else "Por ano (só preço): ") + anos_txt(ar) + "\n"
    r += "\n" + bloco_cenarios(p, M, renda12=s12, unidade="cota")
    r += bloco_renda(p, s12, "cota", alerta=ALR)
    cand = [k for k, v in (D.get("fiis") or {}).items() if k != t and (v.get("seg") or "") == (d.get("seg") or "") and (v.get("liq") or 0) >= 1]
    RENDA.update({"tipo": "fii", "nome": t, "p": p, "s12": s12, "un": "cota", "mensal": True, "alerta": ALR, "ok": f"{ok} de {tot}",
                  "par": max(cand, key=lambda k: D["fiis"][k].get("liq") or 0) if cand else None,
                  "cmp": {"DY 12m": pp(d.get("dy")), "P/VP": br(d.get("pvp")), "Vacância": pp(d.get("vac")) if d.get("vac") is not None else "—", "Segmento": (seg_cvm or seg or "—")[:18], "Imóveis": br(d.get("imov"), 0) if d.get("imov") else "—"}, "M": M})
    x = bloco_bola(p, s12)
    if meses:
        x += "<b>💵 Rendimento por cota, mês a mês</b>\n" + " · ".join(f"{m[5:]}/{m[2:4]} {br(v)}" for m, v in meses[-12:]) + "\n"
        if tendr:
            x += f"Últimos 6 meses vs 6 anteriores: {rs(ult6)} vs {rs(ant6)} por mês ({tendr})\n"
        for f_ in H.get("fut", [])[:1]:
            x += f"Anunciado: {rs(f_['v'])} · data-com {f_['com'][8:]}/{f_['com'][5:7]}" + (f" · paga {f_['pag'][8:]}/{f_['pag'][5:7]}" if f_.get("pag") else "") + "\n"
        x += "\n"
    x += "<b>🏢 O fundo</b>\n" + " · ".join(v for v in [f"{br(d['imov'], 0)} imóveis" if d.get("imov") else "", f"cap rate {pp(d['cap'])}" if d.get("cap") else "", f"valor de mercado {rs(d['vm'], 1)} bi" if d.get("vm") else "", f"patrimônio {rs(C['pl'] / 1e9, 2)} bi" if C.get("pl") else "", f"{br(C['cot'], 0)} cotistas" if C.get("cot") else "", f"valor patrimonial {rs(C['vpa'])} por cota" if C.get("vpa") else ""] if v) + "\n"
    for k in ("Mandato", "Gestão", "Tipo Gestão"):
        v = dv(F, k, texto=True)
        if v:
            x += f"{k}: {E(v)}\n"
    x += "\n<b>🧮 Comparação</b>\n"
    exp_pvp = ("abaixo de 1, a cota custa menos do que os imóveis valem no papel" if d["pvp"] < 1 else "acima de 1, a cota custa mais do que o valor patrimonial") if d.get("pvp") else ""
    if mpvp:
        x += f"P/VP {br(d.get('pvp'))} vs {br(mpvp)} dos {len(Pp)} fundos de {E(nome_par)}" + (f" ({exp_pvp})" if exp_pvp else "") + "\n"
    if mdy:
        x += f"DY {pp(d.get('dy'))} vs {pp(mdy)} dos pares\n"
    if aviso_par:
        x += f"<i>{E(aviso_par)}</i>\n"
    if exp_pvp and not mpvp:
        x += f"P/VP {br(d['pvp'])}: {exp_pvp}\n"
    x += "\n"
    x += "<b>📉 Risco de preço</b>\n" + " · ".join(v for v in [f"pior queda em 12 m {pc(M['dd12'], 0)}" if M.get("dd12") is not None else "", f"oscila ~{br(M['vol'] * 100, 0)}% ao ano" if M.get("vol") else "", f"liquidez ~{rs(d.get('liq'), 1)} mi/dia" if d.get("liq") else ""] if v) + "\n"
    if re.search(r"papel|receb|titul|cri", sem_acento(seg).lower()):
        x += "\n<i>Fundo de papel (dívidas imobiliárias): a renda acompanha juros e inflação; o risco é o calote dos devedores.</i>\n"
    if N:
        x += "\n<b>⚠️ Riscos nos números</b>\n" + "\n".join("• " + n for n in N) + "\n"
    x += "\n<i>Fonte: Fundamentus, CVM, Yahoo Finance.</i>"
    return [r, f"📚 <b>Estudo completo de {E(t)}</b> (toque para abrir)\n" + dq(x)]


def rel_yahoo(t, sym, Y, rotulo):
    p = Y.get("preco"); moeda = "R$" if (Y.get("moeda") or "") == "BRL" else "US$"; f = rs if moeda == "R$" else us
    M = metricas_y(Y, p)
    lim = time.time() - 365 * DIA; s12 = sum(a for d, a in Y.get("divs") or [] if d and d >= lim and a)
    r = f"🔎 <b>{E(t)}</b>{(' · ' + E(Y['nome'])) if Y.get('nome') else ''} · {f(p)}\n<i>{rotulo} · dados de {HOJE:%d/%m}</i>\n\n"
    P, N = [], []
    if M.get("r5a") is not None:
        (P if M["r5a"] > 30 else N if M["r5a"] < 0 else []).append(f"Em 5 anos: {pc(M['r5a'], 0)}") if (M["r5a"] > 30 or M["r5a"] < 0) else None
    if M.get("tend"):
        (P if M["tend"] == "alta" else N if M["tend"] == "baixa" else []).append(f"Tendência de {M['tend']}") if M["tend"] != "lateral" else None
    if s12 and p:
        P.append(f"Paga proventos: ~{pp(s12 / p * 100)} ao ano")
    if (M.get("vol") or 0) > 0.45:
        N.append("Oscila muito")
    if moeda == "US$":
        N.append("Em dólar: em reais, depende também do câmbio")
    if P or N:
        r += "<b>📌 Em resumo</b>\n" + "\n".join(["✅ " + x for x in P[:3]] + ["⚠️ " + x for x in N[:3]]) + "\n\n"
    r += bloco_comportamento(M, moeda)
    ar = ret_ano_yahoo(Y.get("serie"))
    if ar:
        r += "Por ano: " + anos_txt(ar) + "\n"
    r += "\n" + bloco_cenarios(p, M, moeda, renda12=s12 or None)
    eua = moeda == "US$"; etf = "ETF" in rotulo
    r += bloco_renda(p, s12, "cota" if etf else "ação", f, mensal=False, eua=eua) if s12 else (f"\n<b>💸 Quanto rende</b>\nNão pagou proventos nos últimos 12 meses" + (" (ETF que não distribui: os dividendos ficam dentro do fundo e aparecem no preço)." if etf else ".") + "\n")
    RENDA.update({"tipo": "eua" if eua else "etf" if etf else "acao", "nome": t, "p": p, "s12": s12, "un": "cota" if etf else "ação", "f": f, "mensal": False, "eua": eua,
                  "cmp": {"DY 12m": pp(s12 / p * 100) if s12 and p else "—", "Tipo": rotulo[:18]}, "M": M})
    x = bloco_bola(p, s12, f, eua) if s12 else ""
    if s12 and p:
        x += f"<b>💵 Proventos</b>\nÚltimos 12 meses: {f(s12)} por cota (DY ≈ {pp(s12 / p * 100)})\n" + ("Dividendos dos EUA têm 30% retidos lá; no Brasil, declare na ficha de aplicações no exterior.\n" if moeda == "US$" else "") + "\n"
    x += "<b>📉 Risco de preço</b>\n" + " · ".join(v for v in [f"pior queda em 12 m {pc(M['dd12'], 0)}" if M.get("dd12") is not None else "", f"oscila ~{br(M['vol'] * 100, 0)}% ao ano" if M.get("vol") else ""] if v) + "\n"
    if M.get("faixa"):
        lo, hi, pos = M["faixa"]; x += f"Preço na faixa de 3 anos: {br(pos, 0)}% (mínima {f(lo)}, máxima {f(hi)})\n"
    x += "\n<i>Fora do Fundamentus, o robô não tem P/L, ROE e dívida: só preço, histórico e proventos. Fonte: Yahoo Finance.</i>"
    return [r, f"📚 <b>Mais sobre {E(t)}</b> (toque para abrir)\n" + dq(x)]


def rel_cripto(s, m, S, moedas):
    RENDA.update({"tipo": "cripto", "nome": s})
    hist = binance_hist(s) or (gecko_hist(m["id"]) if m.get("id") else None)
    p = m.get("preco"); M = metricas(hist, p) if hist else {}
    if M.get("r12m") is None and m.get("ch1y") is not None:
        M["r12m"] = m["ch1y"]
    if M.get("r1m") is None and m.get("ch30") is not None:
        M["r1m"] = m["ch30"]
    if not M.get("vol") and m.get("volat"):
        M["vol"] = m["volat"] / 100
    circ = (m["circ"] / m["max"] * 100) if m.get("circ") and m.get("max") else None
    Pn = (S.get("peneira") or {}).get("quem") or {}
    nomes = {"estaveis": "moeda estável ou embrulhada", "liquidez": "pouco volume ou fora da Binance", "desbloqueio": "risco de desbloqueio de tokens", "pump": "cara de pump and dump", "nova": "menos de 1 ano de histórico"}
    caiu = [n for k, n in nomes.items() if s in (Pn.get(k) or [])]
    sx = next((x for x in S.get("moedas") or [] if x.get("s") == s), None)
    btc = moedas.get("BTC") or {}
    P, N = [], []
    if caiu:
        N.append("Saiu na peneira: " + ", ".join(caiu))
    elif sx:
        P.append("Passou na peneira de lixo do Prumo")
    if (m.get("rank") or 999) <= 10:
        P.append(f"Entre as 10 maiores (posição {m['rank']})")
    elif (m.get("rank") or 0) > 100:
        N.append(f"Pequena: posição {m.get('rank') or '—'} em valor de mercado")
    if m.get("ath_chg") is not None and m["ath_chg"] < -70:
        N.append(f"{pc(m['ath_chg'], 0)} do recorde: muitas não voltam")
    if not m.get("max") and s not in ("ETH",):
        N.append("Sem limite de emissão de moedas")
    if M.get("tend") == "baixa":
        N.append("Tendência de baixa")
    if s != "BTC" and m.get("ch1y") is not None and btc.get("ch1y") is not None:
        dif = m["ch1y"] - btc["ch1y"]
        (P if dif > 0 else N).append(f"{'Mais forte' if dif > 0 else 'Mais fraca'} que o Bitcoin em 12 meses ({pc(m['ch1y'], 0)} vs {pc(btc['ch1y'], 0)})")
    r = f"🔎 <b>{E(s)}</b> · {E(m.get('nome') or '')} · {us(p)}\n<i>cripto · posição {m.get('rank') or '—'} em valor de mercado · dados de {HOJE:%d/%m}</i>\n\n"
    if P or N:
        r += "<b>📌 Em resumo</b>\n" + "\n".join(["✅ " + x for x in P[:3]] + ["⚠️ " + x for x in N[:3]]) + "\n\n"
    r += bloco_comportamento(M, "US$") + "\n" + bloco_cenarios(p, M, "US$")
    r += "<i>Lembre: cripto no máximo 1% do patrimônio e 6 meses de simulação antes de dinheiro real.</i>\n"
    x = "<b>🪙 A moeda</b>\n" + "\n".join(v for v in [f"Valor de mercado {us(m['mc'] / 1e9, 1)} bi" if m.get("mc") else "", f"Volume em 24 h {us(m['vol'] / 1e6, 0)} mi" if m.get("vol") else "", (f"{br(circ, 0)}% das moedas já emitidas (limite de {br(m['max'] / 1e6, 1)} mi)" if circ else "Sem limite de emissão: novas moedas podem diluir quem tem") , f"{pc(m['ath_chg'], 0)} do preço recorde" if m.get("ath_chg") is not None else "", f"{br(m['idade'], 1)} anos de histórico de preço" if m.get("idade") else ""] if v) + "\n\n"
    sin = [v for v in [f"Contra o Bitcoin em 30 dias: {pc(sx['forca30'])}" if sx.get("forca30") is not None and s != "BTC" else "", f"Volume {br(sx['volx'], 1)}× o normal" if (sx.get("volx") or 0) >= 2 else "", ("Na condição de \"possível entrada\"" + (" (o teste honesto passou)" if (S.get("teste") or {}).get("passou") else " (só informação: o teste honesto não passou)")) if sx.get("entrada") else ""] if v] if sx else []
    if sin:
        x += "<b>📡 Sinais do Prumo</b>\n" + "\n".join(sin) + "\n\n"
    x += "<b>📉 Risco de preço</b>\n" + " · ".join(v for v in [f"pior queda em 12 m {pc(M['dd12'], 0)}" if M.get("dd12") is not None else (f"pior queda {pc(m['dd'], 0)}" if m.get("dd") is not None else ""), f"oscila ~{br(M['vol'] * 100, 0)}% ao ano" if M.get("vol") else ""] if v) + "\n"
    x += "\n<i>Fonte: CoinGecko e Binance. Concentração em poucas carteiras e calendário de desbloqueio não são verificados (dados pagos).</i>"
    return [r, f"📚 <b>Mais sobre {E(s)}</b> (toque para abrir)\n" + dq(x)]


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
    RENDA.update({"tipo": "tesouro", "nome": f"{x['tipo']} {venc.year}", "juros": "Juros" in x["tipo"]})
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
        if "Juros" not in x["tipo"] and "Renda" not in x["tipo"] and "Educa" not in x["tipo"] and anos > 0.5:
            ipca = 0.04; tx = x["taxa"] / 100
            bruto = 1000 * ((1 + ipca) * (1 + tx)) ** anos if idx else 1000 * (1 + tx) ** anos
            ir = 0.15 if anos > 2 else 0.175 if anos > 1 else 0.20
            liq = 1000 + (bruto - 1000) * (1 - ir)
            RENDA.update({"bruto1000": bruto, "liq1000": liq, "premissa": "Supondo IPCA de 4% ao ano." if idx else ""})
            t_ += f"\n<b>Simulação: R$ 1.000 hoje</b>\nNo vencimento: {rs(bruto, 0)} bruto · <b>{rs(liq, 0)}</b> depois do IR ({pp(ir * 100, 0)})\n"
            if idx:
                t_ += f"Em dinheiro de hoje (descontada a inflação): ~{rs(1000 + (1000 * (1 + tx) ** anos - 1000) * (1 - ir) / 1, 0)}\n<i>Supondo IPCA de 4% ao ano. Sem a taxa de custódia.</i>\n"
            else:
                t_ += "<i>Sem a taxa de custódia.</i>\n"
            dur = anos / (1 + x["taxa"] / 100)
            t_ += f"\n<b>No meio do caminho</b>\nSe a taxa subir 1 ponto, o preço de hoje cai uns <b>{br(dur, 0)}%</b> (e sobe o mesmo se cair). Só perde quem precisa vender antes.\n"
        else:
            t_ += "\n<b>No meio do caminho</b>\nO preço oscila com os juros; quanto mais longo, mais oscila. Só perde quem precisa vender antes.\n"
    if idx == "IPCA + ":
        t_ += f"\n<i>{'Acima de 6% + IPCA é historicamente alto: bom para quem vai segurar.' if x['taxa'] >= 6 else 'Abaixo de 6% + IPCA: abaixo da média dos últimos anos.'}</i>\n"
    if "Juros" in x["tipo"]:
        cup = 0.10 if "Prefixado" in x["tipo"] else 0.06
        t_ += f"\n<b>💸 Quanto rende</b>\nPaga cupom a cada 6 meses: {br(((1 + cup) ** 0.5 - 1) * 100, 2)}% sobre o valor do título ({pp(cup * 100, 0)} ao ano" + (", corrigido pelo IPCA" if cup == 0.06 else "") + ").\n"
    elif "Selic" not in x["tipo"] and "Renda" not in x["tipo"] and "Educa" not in x["tipo"]:
        t_ += "\n<b>💸 Quanto rende</b>\nNão paga nada no caminho: tudo vem no vencimento. Mande <code>" + E(f"{x['tipo'].split(' ')[1] if ' ' in x['tipo'] else x['tipo']} {venc.year} investir 10000") + "</code> para simular outro valor.\n"
    t_ += "<i>Custos: taxa de custódia da B3 de 0,20% ao ano (no Tesouro Selic, isenta até R$ 10 mil) e IR de 22,5% a 15% sobre o rendimento, conforme o prazo.</i>\n"
    return t_


# ---------- projeção de rendimentos (quanto rende / quanto investir) ----------
RENDA = {}  # o último relatório guarda aqui o que a projeção precisa (preço, proventos de 12 meses, tipo)

IR_TXT = {
    "fii": "IR: rendimento de FII é isento para pessoa física (fundo com 100 ou mais cotistas, negociado em bolsa, e você com menos de 10% das cotas).",
    "acao": "IR: dividendos são isentos até R$ 50 mil por mês da mesma empresa; acima disso, 10% retidos na fonte (Lei 15.270/2025). JCP já vem com IR descontado.",
    "eua": "IR: os EUA retêm 30% dos dividendos; os valores abaixo são antes dessa retenção.",
    "etf": "IR: rendimento distribuído por ETF pode ter IR retido; confira o regulamento do fundo.",
}


def num_valor(t):
    t = sem_acento(str(t).lower()).replace("r$", "").replace(" ", "")
    mult = 1000 if re.search(r"(mil|k)$", t) else 1
    t = re.sub(r"(mil|k)$", "", t)
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", t):
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", ".")
    try:
        v = float(t) * mult
        return v if v > 0 else None
    except ValueError:
        return None


def tempo_txt(m):
    if m is None:
        return "—"
    m = int(round(m))
    if m < 12:
        return f"~{max(1, m)} {'mês' if m <= 1 else 'meses'}"
    a, r = divmod(m, 12)
    return f"~{a} {'ano' if a == 1 else 'anos'}" + (f" e {r} {'mês' if r == 1 else 'meses'}" if r else "")


def meses_ate(alvo, aporte, r):
    """Meses aportando todo mês e reinvestindo até a renda mensal chegar ao alvo (preço e rendimento constantes)."""
    if not r or r <= 0 or not aporte:
        return None
    return math.log(1 + (alvo / r) * r / aporte) / math.log(1 + r)


def renda_em(aporte, meses, r):
    return aporte * ((1 + r) ** meses - 1) / r * r if r > 0 else 0


def pl_un(n, un):
    return f"{br(n, 0)} {un if n == 1 else {'ação': 'ações', 'cota': 'cotas'}.get(un, un + 's')}"


def nota_eventos(H):
    """Explica se o histórico de proventos foi ajustado por desdobramento/grupamento."""
    if not H or H.get("ajuste") is None:
        return ""
    if H["ajuste"] == "falhou":
        return " (valores da época: não consegui conferir desdobramentos na B3)"
    if H.get("eventos"):
        return " (ajustado: " + ", ".join(f"{tp} de {d[:4]}" for d, m_, tp in H["eventos"]) + ")"
    return ""


def armadilha(L, s12, fii=False, lpa=None):
    """Sinais de que a renda de 12 meses pode enganar: queda forte, pagamento extra ou pagar mais do que lucra."""
    out = []
    if not s12:
        return out
    anos = [str(HOJE.year - k) for k in (3, 2, 1)]; tot = {a: 0.0 for a in anos}
    for x in L or []:
        if x["com"][:4] in tot:
            tot[x["com"][:4]] += x["v"]
    if all(v > 0 for v in tot.values()):
        med = sum(tot.values()) / 3; lo, hi = (0.75, 1.4) if fii else (0.6, 1.6)
        if s12 < med * lo:
            out.append(f"Proventos caindo: {rs(s12)} nos últimos 12 meses vs média de {rs(med)} por ano em {anos[0]} a {anos[2]}")
        elif s12 > med * hi:
            out.append(f"12 meses bem acima da média ({rs(s12)} vs {rs(med)} por ano): pode ter pagamento extra que não se repete")
    if not fii and lpa is not None:
        if lpa <= 0:
            out.append("Pagou proventos sem ter lucro nos últimos 12 meses")
        elif s12 > lpa * 1.0:
            out.append(f"Paga mais do que lucra: {rs(s12)} de proventos vs {rs(lpa)} de lucro por ação")
    return out


def inflacao(v, anos, ipca=0.04):
    return v / (1 + ipca) ** anos


def patrimonio(aporte, meses, r, inicial=0):
    g = (1 + r) ** meses
    return inicial * g + (aporte * (g - 1) / r if r > 0 else aporte * meses)


def bloco_renda(p, s12, un, f=rs, mensal=True, eua=False, alerta=None):
    """Seção do resumo: quanto rende um valor e quanto investir para receber tanto por mês."""
    if not p or not s12 or s12 <= 0:
        return ""
    m = s12 / 12; t = "\n<b>💸 Quanto rende</b>\n"
    t += f"<i>Se pagar como nos últimos 12 meses ({f(s12)} por {un}" + (f" ≈ {f(m)} por mês" if mensal else ", em datas espaçadas") + "):</i>\n"
    for v in ((100, 1000, 5000) if eua else (1000, 10000, 50000)):
        n = int(v // p)
        if n < 1:
            t += f"{f(v, 0)} → não compra 1 {un} ({f(p)})\n"; continue
        t += f"{f(v, 0)} → {pl_un(n, un)} ≈ " + (f"<b>{f(n * m)}/mês</b>\n" if mensal else f"<b>{f(n * s12)} no ano</b> (≈ {f(n * m)}/mês na média)\n")
    t += "<b>🎯 Para receber por mês" + (" (na média)" if not mensal else "") + "</b>\n"
    for alvo in ((10, 50, 100) if eua else (100, 500, 1000)):
        n = math.ceil(alvo / m)
        t += f"{f(alvo, 0)} → {pl_un(n, un)} ≈ {f(n * p, 0)}\n"
    for a in alerta or []:
        t += f"⚠️ <b>Atenção:</b> {a}. A conta acima pode estar otimista.\n"
    t += "<i>Provento passado não é garantia: pode cair ou subir.</i>\n"
    return t


def bloco_bola(p, s12, f=rs, eua=False):
    """Estudo completo: aportando e reinvestindo, em quanto tempo chega à renda alvo."""
    if not p or not s12 or s12 <= 0:
        return ""
    r = s12 / p / 12; alvo = 100 if eua else 1000; aps = (100, 300, 1000) if eua else (500, 1000, 2000)
    x = f"<b>🧮 Bola de neve</b>\nAportando todo mês e reinvestindo, até {f(alvo, 0)}/mês de renda:\n"
    x += "\n".join(f"• {f(a, 0)}/mês → {tempo_txt(meses_ate(alvo, a, r))}" for a in aps) + f"\n<i>Nessa hora o patrimônio é ≈ {f(alvo / r, 0)}.</i>\n"
    pt = patrimonio(aps[0], 120, r)
    x += f"Com {f(aps[0], 0)}/mês por 10 anos: patrimônio ≈ <b>{f(pt, 0)}</b> (do seu bolso {f(aps[0] * 120, 0)}) e renda de ≈ {f(pt * r, 0)}/mês, que valem ≈ {f(inflacao(pt * r, 10), 0)} {'em dinheiro de hoje'}.\n"
    x += "<i>Conta simplificada: preço e rendimento por cota iguais aos de hoje; sem IR nem corretagem. \"Em dinheiro de hoje\" desconta inflação de 4% ao ano.</i>\n\n"
    return x


def resp_comando(cmd, v, base):
    """Resposta a CÓDIGO renda N / CÓDIGO investir N / CÓDIGO aporte N."""
    i = RENDA
    if not i:
        return None
    nome = E(i.get("nome") or base.upper())
    if i.get("tipo") == "cripto":
        return f"💸 <b>{nome}</b> não paga rendimento. Ganho só vem se o preço subir.\n<i>Lembrete da sua regra: cripto no máximo 1% do patrimônio.</i>"
    if i.get("tipo") == "tesouro":
        if cmd == "investir" and i.get("bruto1000"):
            k = v / 1000
            return (f"💸 <b>{nome} · investindo {rs(v, 0)}</b>\n" + ("Este título <b>não paga nada até o vencimento</b>: tudo vem no fim.\n" if not i.get("juros") else "")
                    + f"No vencimento: ≈ {rs(i['bruto1000'] * k, 0)} bruto · <b>{rs(i['liq1000'] * k, 0)}</b> depois do IR.\n<i>{(i.get('premissa', '') + ' Sem a taxa de custódia.').strip()}</i>")
        if i.get("juros"):
            cup = 0.10 if "Prefixado" in (i.get("nome") or "") else 0.06
            return (f"💸 <b>{nome}</b> paga cupom a cada 6 meses: {br(((1 + cup) ** 0.5 - 1) * 100, 2)}% sobre o valor do título "
                    + ("corrigido pelo IPCA" if cup == 0.06 else "(R$ 1.000 no vencimento)") + f" ({pp(cup * 100, 0)} ao ano).\n"
                    + "<i>A conta exata de quanto investir depende do preço do dia; o cupom tem IR de 22,5% a 15%, conforme o tempo desde a compra.</i>")
        return (f"💸 <b>{nome}</b> não paga renda no caminho: tudo vem no vencimento.\nPara renda todo semestre, olhe o <code>IPCA com juros</code> (mande <code>IPCA juros 2035</code>).")
    p, s12, un, f, eua = i["p"], i.get("s12"), i["un"], i.get("f", rs), i.get("eua")
    if not s12 or s12 <= 0:
        return f"💸 <b>{nome}</b> não pagou proventos nos últimos 12 meses" + (" (ETF que não distribui: os dividendos ficam dentro do fundo e aparecem no preço)." if i.get("tipo") == "etf" else ".")
    m = s12 / 12; r = s12 / p / 12; mensal = i.get("mensal", True)
    plural = lambda n: pl_un(n, un)
    base_txt = f"<i>Base: {f(s12)} por {un} nos últimos 12 meses (≈ {f(m)} por mês{'' if mensal else ' na média'}) · preço {f(p)}.</i>"
    if cmd == "renda":
        n = math.ceil(v / m)
        t = f"🎯 <b>{nome} · para receber {f(v, 0)} por mês</b>" + ("" if mensal else " (na média)") + f"\nPrecisa de <b>{plural(n)}</b> ≈ <b>{f(n * p, 0)}</b> hoje.\n\n<b>Chegando lá com aportes</b> (reinvestindo):\n"
        for a in ((100, 300, 1000) if eua else (500, 1000, 2000)):
            mm = meses_ate(v, a, r)
            t += f"• {f(a, 0)}/mês → {tempo_txt(mm)}" + (f" · do seu bolso ≈ {f(a * round(mm), 0)}" if mm else "") + "\n"
        t += f"<i>No fim, o patrimônio é ≈ {f(n * p, 0)}; o resto vem dos rendimentos reinvestidos.</i>\n\n"
    elif cmd == "investir":
        n = int(v // p)
        if n < 1:
            return f"💸 Com {f(v, 0)} não dá para comprar 1 {un} de <b>{nome}</b> ({f(p)})."
        t = f"💸 <b>{nome} · investindo {f(v, 0)}</b>\n{plural(n)} ≈ {f(n * p)}\n"
        t += (f"Renda: <b>≈ {f(n * m)}/mês</b> ({f(n * s12)} no ano)\n" if mensal else f"Proventos de 12 meses: <b>≈ {f(n * s12)} no ano</b> (≈ {f(n * m)}/mês na média)\n<i>Não paga todo mês: paga em datas espaçadas, e o valor muda com o lucro.</i>\n")
        t += "<b>Sem aportar mais, reinvestindo:</b>\n" + "\n".join(f"• em {a} anos: patrimônio ≈ {f(patrimonio(0, a * 12, r, n * p), 0)} · renda ≈ {f(patrimonio(0, a * 12, r, n * p) * r, 0)}/mês (≈ {f(inflacao(patrimonio(0, a * 12, r, n * p) * r, a), 0)} em dinheiro de hoje)" for a in (5, 10, 20)) + "\n\n"
    else:  # aporte
        t = f"🧮 <b>{nome} · aportando {f(v, 0)} por mês</b> (reinvestindo)\n"
        t += "\n".join(f"• em {a} anos: patrimônio ≈ <b>{f(patrimonio(v, a * 12, r), 0)}</b> (do seu bolso {f(v * a * 12, 0)}) · renda ≈ <b>{f(renda_em(v, a * 12, r), 0)}/mês</b>, ≈ {f(inflacao(renda_em(v, a * 12, r), a), 0)} em dinheiro de hoje" for a in (5, 10, 20)) + "\n"
        t += f"• até {f(1000 if not eua else 100, 0)}/mês: {tempo_txt(meses_ate(1000 if not eua else 100, v, r))}\n\n"
    for a in i.get("alerta") or []:
        t += f"⚠️ <b>Atenção:</b> {a}. A conta pode estar otimista.\n"
    if cmd in ("investir", "aporte"):
        t += "<i>\"Em dinheiro de hoje\" desconta inflação de 4% ao ano, supondo que o provento por cota não seja reajustado.</i>\n"
    if i.get("hist"):
        t += i["hist"] + "\n"
    t += base_txt + "\n" + (IR_TXT.get(i.get("tipo")) or "") + "\n<i>Provento passado não é garantia. Para o estudo completo, mande só o código.</i>"
    return t



def comparar(a, b, D, S, M, pasta, cfg, cvm):
    """A x B: os dois lado a lado, com quanto cada um rende com o mesmo valor."""
    info = []
    for c in (a, b):
        RENDA.clear(); r = responder(c, D, S, M, pasta, cfg, cvm)
        i = dict(RENDA)
        if not i or i.get("tipo") in ("tesouro", "cripto") or not i.get("p"):
            return f"Para comparar, mande dois códigos de ações, FIIs ou ETFs. Ex.: <code>HGLG11 x BTLG11</code> · <code>ITSA4 x BBAS3</code>" + (f"\n<i>Não consegui comparar {E(c.upper())}.</i>" if not i else "")
        info.append(i)
    A, B = info; f = A.get("f", rs); eua = A.get("eua")
    if A.get("f", rs) is not B.get("f", rs):
        return "Não comparo ativo em real com ativo em dólar: os preços e proventos não estão na mesma moeda."
    v = 1000 if eua else 10000
    def rende(i):
        if not i.get("s12"):
            return "não pagou"
        n = int(v // i["p"])
        return f"{f(n * i['s12'] / 12)}/mês" if n else "—"
    def m_(i, k, fmt):
        x = (i.get("M") or {}).get(k)
        return fmt(x) if x is not None else "—"
    linhas = [("Preço", f(A["p"]), f(B["p"]))]
    for k in [k for k in A.get("cmp", {}) if k in B.get("cmp", {})]:
        linhas.append((k, A["cmp"][k], B["cmp"][k]))
    linhas += [("12 meses", m_(A, "r12m", lambda x: pc(x, 1)), m_(B, "r12m", lambda x: pc(x, 1))),
               ("5 anos", m_(A, "r5a", lambda x: pc(x, 0)), m_(B, "r5a", lambda x: pc(x, 0))),
               ("Oscila ao ano", m_(A, "vol", lambda x: pp(x * 100, 0)), m_(B, "vol", lambda x: pp(x * 100, 0))),
               ("Pior queda 12m", m_(A, "dd12", lambda x: pc(x, 0)), m_(B, "dd12", lambda x: pc(x, 0))),
               (f"Rende com {f(v, 0)}", rende(A), rende(B))]
    if A.get("ok") and B.get("ok"):
        linhas.append(("Filtros do Radar", A["ok"], B["ok"]))
    na, nb = E(A["nome"]), E(B["nome"])
    t = f"⚖️ <b>{na} x {nb}</b>\n<i>valores na ordem: {na} · {nb}</i>\n\n" + "\n".join(f"{x[0]}: <b>{E(x[1])}</b> · <b>{E(x[2])}</b>" for x in linhas) + "\n\n"
    if any((i.get("M") or {}).get("ajustado") for i in info):
        t += "<i>12 meses e 5 anos já incluem os proventos (histórico ajustado).</i>\n"
    for i in info:
        for al in i.get("alerta") or []:
            t += f"⚠️ <b>{E(i['nome'])}:</b> {al}\n"
    t += "\n<i>Comparar números não escolhe por você: veja o estudo de cada um (mande só o código) e passe pela Mesa de decisão no Prumo.</i>"
    return t


# ---------- avisos de preço, agenda e fatos relevantes ----------
PASTA = "."


def preco_atual(t, D):
    t = t.upper()
    for k in ("acoes", "fiis"):
        x = (D.get(k) or {}).get(t)
        if x and x.get("cot"):
            return x["cot"], "R$"
    x = (D.get("etfus") or {}).get(t)
    if x and x.get("p"):
        return x["p"], "US$"
    m = next((m for m in ((D.get("cripto") or {}).get("moedas") or []) if m.get("s") == t), None)
    if m and m.get("preco"):
        return m["preco"], "US$"
    return None, "R$"


def avisos_ler():
    return ler(os.path.join(PASTA, "avisos-telegram.json"), {}).get("L") or []


def avisos_salvar(L):
    json.dump({"em": int(time.time() * 1000), "L": L}, open(os.path.join(PASTA, "avisos-telegram.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


def cmd_avise(t, alvo, direcao, D):
    t = t.upper(); p, moeda = preco_atual(t, D); f = rs if moeda == "R$" else us
    if p is None and not direcao:
        return f"Não achei o preço de <b>{E(t)}</b> nos dados do robô. Diga a direção: <code>avise {E(t)} abaixo {br(alvo)}</code> ou <code>acima</code>."
    direcao = direcao or ("abaixo" if p > alvo else "acima")
    antes = avisos_ler(); L = [x for x in antes if not (x["t"] == t and x["dir"] == direcao)]
    troca = len(L) < len(antes)
    if len(L) >= 30:
        return "Você já tem 30 avisos. Cancele alguns antes (mande <code>avisos</code> para ver a lista)."
    L.append({"t": t, "alvo": alvo, "dir": direcao, "moeda": moeda, "criado": HOJE.isoformat(), "p0": p})
    avisos_salvar(L)
    dist = f" (hoje {f(p)}, {'falta cair' if direcao == 'abaixo' else 'falta subir'} {pp(abs(alvo / p - 1) * 100, 1)})" if p else ""
    return (f"🔔 Combinado: aviso quando <b>{E(t)}</b> ficar {direcao} de <b>{f(alvo)}</b>{dist}.\n"
            "<i>Confiro com os preços de fechamento, nos resumos do robô (dias úteis, 19h40 e 9h20). Quando chegar, passe pela Mesa de decisão antes de comprar.</i>\n"
            + ("<i>Substituí o aviso anterior de " + E(t) + " nessa direção.</i>\n" if troca else "")
            + "Ver todos: <code>avisos</code> · cancelar: <code>cancelar " + E(t) + "</code>")


def cmd_avisos(D):
    L = avisos_ler()
    if not L:
        return "Nenhum aviso de preço ativo. Crie um assim: <code>avise HGLG11 135</code>"
    lin = []
    for x in sorted(L, key=lambda x: x["t"]):
        p, moeda = preco_atual(x["t"], D); f = rs if x.get("moeda", moeda) == "R$" else us
        lin.append(f"• <b>{E(x['t'])}</b> {x['dir']} de {f(x['alvo'])}" + (f" · hoje {f(p)}" if p else "") + f" · desde {x['criado'][8:10]}/{x['criado'][5:7]}")
    return "🔔 <b>Seus avisos de preço</b>\n" + "\n".join(lin) + "\n\nCancelar: <code>cancelar CÓDIGO</code>"


def cmd_cancelar(t):
    t = t.upper(); L = avisos_ler(); N = [x for x in L if x["t"] != t]
    if len(N) == len(L):
        return f"Não havia aviso para <b>{E(t)}</b>."
    avisos_salvar(N)
    return f"🔕 Aviso de <b>{E(t)}</b> cancelado."


def cmd_agenda(cfg):
    P = ler(os.path.join(PASTA, "proventos.json"), {}).get("t") or {}
    hj = HOJE.isoformat(); lim = (HOJE + datetime.timedelta(days=45)).isoformat(); ev = []
    for t, x in P.items():
        un = "cota" if x.get("fii") else "ação"
        for pv in x.get("L") or []:
            if hj <= (pv.get("com") or "") <= lim:
                ev.append((pv["com"], f"📅 {pv['com'][8:10]}/{pv['com'][5:7]} · data-com <b>{E(t)}</b>: {pv.get('tipo', 'provento').lower()} de {rs(pv['v'])} por {un}" + (f" (paga {pv['pag'][8:10]}/{pv['pag'][5:7]})" if pv.get("pag") else "")))
            elif hj <= (pv.get("pag") or "") <= lim:
                ev.append((pv["pag"], f"💵 {pv['pag'][8:10]}/{pv['pag'][5:7]} · pagamento <b>{E(t)}</b>: {rs(pv['v'])} por {un}"))
    if not P:
        return "A agenda vem dos códigos que você acompanha (Prumo › Investimentos › Alertas). Ainda não há nenhum, ou o robô não rodou hoje."
    rod = (f"\n\n<i>A agenda olha só a sua lista <b>acompanhar</b> ({', '.join(sorted(P))}). Para incluir outro, toque na ☆ do código em Prumo › Investimentos › Explorar e reenvie suas escolhas em Alertas. "
           "Para ver um código fora da lista, mande só o código: o estudo mostra o provento anunciado.</i>")
    if not ev:
        return "Nenhuma data-com nem pagamento anunciado nos próximos 45 dias." + rod
    return "🗓 <b>Agenda dos próximos 45 dias</b>\n" + "\n".join(t for _, t in sorted(ev)[:20]) + "\n\n<i>Só o que já foi anunciado. Para ter direito, é preciso ter o ativo no fim do pregão da data-com.</i>" + rod


def fatos_de(t):
    return (ler(os.path.join(PASTA, "fatos.json"), {}).get("t") or {}).get(t.upper()) or []


def teclado(i):
    """Botões de atalho embaixo do estudo: tocar manda o pedido pronto (sem digitar)."""
    t = i.get("nome"); p = i.get("p")
    if not t or not p or i.get("tipo") not in ("fii", "acao", "etf", "eua"):
        return None
    eua = i.get("eua"); v = "1000" if eua else "10000"; ap = "100" if eua else "500"
    alvo = br(p * 0.9, 2).replace(".", "")
    L = [[f"{t} investir {v}", f"{t} aporte {ap}"], [f"avise {t} {alvo}"] + ([f"{t} x {i['par']}"] if i.get("par") else [])]
    return {"keyboard": [[{"text": b} for b in linha] for linha in L], "resize_keyboard": True, "one_time_keyboard": True, "input_field_placeholder": "Ou mande outro código"}


AJUDA = ("📚 <b>Estudo de qualquer investimento</b>\nMande só o código:\n"
         "• Ações: <code>PETR4</code> · FIIs: <code>HGLG11</code> · ETFs: <code>IVVB11</code>\n"
         "• EUA: <code>AAPL</code> · <code>VOO</code>\n• Cripto: <code>BTC</code> · <code>SOL</code>\n"
         "• Tesouro: <code>IPCA 2035</code> · <code>Selic 2029</code> · <code>Prefixado 2031</code>\n\n"
         "Se o código existir em dois lugares: <code>cripto SOL</code> ou <code>eua SOL</code>.\n\n"
         "💸 <b>Quanto rende</b>\n• <code>HGLG11 renda 500</code>: quanto investir para R$ 500 por mês\n"
         "• <code>BBAS3 investir 10000</code>: quanto R$ 10 mil renderiam\n• <code>HGLG11 aporte 300</code>: aportando R$ 300 por mês\n"
         "• <code>IPCA 2035 investir 5000</code>: quanto vira no vencimento\n\n"
         "⚖️ <b>Comparar</b>: <code>HGLG11 x BTLG11</code> · <code>ITSA4 x BBAS3</code>\n\n"
         "🔔 <b>Avisos de preço</b>: <code>avise HGLG11 135</code> · <code>avisos</code> · <code>cancelar HGLG11</code>\n"
         "🗓 <b>Agenda</b> de datas-com e pagamentos: <code>agenda</code>\n\n"
         "Respondo em 1 a 2 minutos, a qualquer hora. Condições e hipóteses, não ordens.")


def responder(txt, D, S, M, pasta, cfg=None, cvm=None):
    global PASTA
    cfg = cfg or {}; cvm = cvm or {}; PASTA = pasta
    raw = txt.strip(); q = sem_acento(raw.lower())
    ma = re.match(r"^(?:avise|avisar|alerta|alertar)\s+(?:me\s+)?(?:quando\s+)?([A-Za-z0-9.\-]{2,12})\s+(?:(?:ficar|chegar|for)\s+)?(?:(abaixo|acima|menor|maior|ate|até)\s+(?:de\s+|que\s+)?)?(?:a\s+)?(?:r\$|us\$)?\s*([\d.,]+)\s*$", raw, re.I)
    if ma:
        alvo = num_valor(ma.group(3)); d_ = sem_acento((ma.group(2) or "").lower())
        if not alvo:
            return "Não entendi o preço. Exemplo: <code>avise HGLG11 135</code>"
        return cmd_avise(ma.group(1), alvo, "acima" if d_ in ("acima", "maior") else "abaixo" if d_ else None, D)
    if q in ("avisos", "meus avisos", "/avisos"):
        return cmd_avisos(D)
    mcan = re.match(r"^/?(?:cancelar|cancela|apagar)\s+(?:o\s+)?(?:aviso\s+(?:de\s+)?)?([A-Za-z0-9.\-]{2,12})\s*$", raw, re.I)
    if mcan:
        return cmd_cancelar(mcan.group(1))
    if q in ("agenda", "/agenda", "proventos", "datas"):
        return cmd_agenda(cfg)
    if q in ("/start", "/ajuda", "ajuda", "?", "/help", "oi", "ola"):
        return AJUDA
    mc = re.match(r"^(.*\S)\s+(renda|investir|investindo|aporte|aportar|aportando)\s+(?:de\s+)?([\d.,]+\s*(?:mil|k)?)\s*(?:(?:por|/)\s*m[eê]s|ao m[eê]s|mensais)?\s*$", raw, re.I)
    if not mc and re.search(r"\s(renda|investir|investindo|aporte|aportar)(\s|$)", q) and not re.search(r"tesouro|ipca|selic|prefixad|renda\+|educa", q.split(" renda")[0] if " renda " in q or q.endswith(" renda") else q):
        return "Não entendi o valor. Exemplos: <code>HGLG11 renda 500</code> · <code>BBAS3 investir 10000</code> · <code>HGLG11 aporte 300</code>"
    mx = re.match(r"^\s*([A-Za-z0-9.\-]{3,12})\s+(?:x|vs\.?|versus|contra|ou)\s+([A-Za-z0-9.\-]{3,12})\s*\??$", raw, re.I)
    if mx:
        return comparar(mx.group(1), mx.group(2), D, S, M, pasta, cfg, cvm)
    if mc:
        base, cmd, v = mc.group(1), sem_acento(mc.group(2).lower()), num_valor(mc.group(3))
        cmd = "investir" if cmd.startswith("invest") else "aporte" if cmd.startswith("aport") else "renda"
        if not v:
            return "Não entendi o valor. Exemplos: <code>HGLG11 renda 500</code> · <code>BBAS3 investir 10000</code> · <code>HGLG11 aporte 300</code>"
        RENDA.clear(); r = responder(base, D, S, M, pasta, cfg, cvm)
        return resp_comando(cmd, v, base) or r
    if re.search(r"tesouro|ipca|selic|prefixad|renda\+|educa\+|\brenda\b|\beduca\b", q):
        return rel_tesouro(raw, D, pasta)
    forca = "cripto" if q.startswith("cripto ") else "eua" if q.startswith(("eua ", "us ")) else None
    t = re.sub(r"^(/ficha|ficha|cripto|eua|us)\s+", "", raw.strip(), flags=re.I).strip().upper().replace(".SA", "")
    if not re.fullmatch(r"[A-Z0-9.\-]{1,12}", t):
        return None  # conversa comum: não responde
    A, F = D.get("acoes") or {}, D.get("fiis") or {}
    if not forca:
        if t in F:
            return rel_fii(t, F[t], D, M, cfg, cvm)
        if t in A:
            return rel_acao(t, A[t], D, M, cfg)
        if re.fullmatch(r"[A-Z]{4}\d{1,2}", t):
            Y = chart_b3(t)
            if Y and Y.get("serie"):
                return rel_yahoo(t, t + ".SA", Y, "ETF" if (Y.get("tipo") or "").upper() == "ETF" else "BDR" if t.endswith(("34", "35", "39")) else "bolsa brasileira")
            return f"Não achei <b>{E(t)}</b> na bolsa brasileira. Confira o código."
    moedas = {m["s"]: m for m in ((D.get("cripto") or {}).get("moedas") or [])}
    if forca != "eua" and t in moedas:
        r = rel_cripto(t, moedas[t], S, moedas)
        if forca is None and len(t) <= 5 and (moedas[t].get("rank") or 999) > 20:
            r[0] += f"\n<i>Era a ação americana? Mande <code>eua {E(t)}</code>.</i>"
        return r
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
                    return rel_cripto(t, m, S, moedas)
        except Exception:
            pass
    if t.isalpha() and len(t) >= 7:
        return None  # palavra comum (ex.: OBRIGADO), não é código
    return f"Não achei <b>{E(t)}</b>. Confira o código.\n\n" + AJUDA


def cortar(msg, lim=4000):
    if len(msg) <= lim:
        return msg
    corte = msg[:lim - 40]; corte = corte[:corte.rfind("\n")]
    if corte.count("<blockquote") > corte.count("</blockquote>"):
        corte += "\n…</blockquote>"
    return corte


def enviar(chat, msg, teclado_=None):
    for tentativa in (cortar(msg), cortar(msg.replace("<blockquote expandable>", "").replace("</blockquote>", ""))):
        try:
            d = {"chat_id": chat, "text": tentativa, "parse_mode": "HTML", "disable_web_page_preview": "true"}
            if teclado_:
                d["reply_markup"] = json.dumps(teclado_, ensure_ascii=False)
            r = tg("sendMessage", d)
            if r.get("ok", True):
                return
        except Exception as e:
            print(f"telegram: {e}", file=sys.stderr)


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    if not TG:
        print("consulta: sem TELEGRAM_TOKEN"); return
    est = ler(ESTADO, {}); chat = est.get("chat") or ler(os.path.join(pasta, "alertas-estado.json"), {}).get("chat")
    if not chat:
        print("consulta: o Telegram ainda não está ligado (alertas)"); return
    est["chat"] = chat
    pedidos = []
    pedido = os.environ.get("PEDIDO", "").strip()
    if pedido:  # o porteiro (Cloudflare) mandou o código direto: responde na hora, sem ler a fila do Telegram
        pedidos.append(pedido[:200]); up = []
    else:
        try:
            up = tg("getUpdates", {"offset": est.get("offset", 0), "timeout": 0, "allowed_updates": '["message"]'}).get("result") or []
        except Exception as e:  # com o porteiro ligado o Telegram recusa a leitura da fila (é normal)
            print(f"consulta: fila do Telegram indisponível ({e})"); up = []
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
        cfg = ler(os.path.join(pasta, "alertas-config.json"), {}); cvm = ler(os.path.join(pasta, "cvm-fii.json"), {})
        for txt in pedidos[:6]:
            RENDA.clear()
            try:
                r = responder(txt, D, S, M, pasta, cfg, cvm)
            except Exception as e:
                r = f"⚠️ Não consegui estudar <b>{E(txt[:20])}</b> agora ({E(str(e)[:80])}). Tente de novo mais tarde."
            if not r:
                continue
            L = r if isinstance(r, list) else [r]
            if "🔎" in L[0]:
                L[0] += "\n<i>Condições e hipóteses, não ordens. Quer comprar? Abra no Prumo › 🧭 Decidir.</i>"
                try:
                    idade = (time.time() * 1000 - (D.get("em") or 0)) / 3600000
                    if idade > 36:
                        L[0] += f"\n⚠️ <i>Dados da bolsa de {datetime.datetime.fromtimestamp((D.get('em') or 0) / 1000):%d/%m}: o robô diário pode estar parado. Confira em Actions › Robô.</i>"
                except Exception:
                    pass
            tec = teclado(RENDA) if "🔎" in L[0] else None
            for k, msg in enumerate(L):
                enviar(chat, msg, tec if k == len(L) - 1 else None)
        if len(pedidos) > 6:
            tg("sendMessage", {"chat_id": chat, "text": f"Recebi {len(pedidos)} pedidos de uma vez: respondi os 6 primeiros. Mande os outros de novo."})
    json.dump(est, open(ESTADO, "w"), ensure_ascii=False)
    for f in FALHAS:
        print(f"fonte falhou: {f}")
    print(f"consulta: {len(pedidos)} pedidos")


if __name__ == "__main__":
    main()
