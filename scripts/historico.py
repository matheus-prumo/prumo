"""Histórico do Prumo: guarda uma "foto" por dia útil das ações, FIIs, ETFs e criptos
(a partir do dados.json que o robo.py acabou de gerar) e calcula as métricas que precisam
de passado: retornos, volatilidade, maior queda, médias de 50 e 200 dias, tendência e
"caro ou barato" contra o próprio histórico e contra os pares.

Arquivos:
  hist/AAAA/MM-DD.json.gz   uma foto por pregão (nunca é reescrita depois do dia)
  hist/brapi-3m.json.gz     3 meses de preços de uma vez (opcional, com BRAPI_TOKEN)
  metricas.json             o que o app lê
Só dados de mercado. Nada da carteira ou de valores da família vai para cá.
"""
import datetime, gzip, json, math, os, sys, time, urllib.request
from statistics import median

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Sao_Paulo")
except Exception:  # pragma: no cover
    TZ = None

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"


def agora():
    return datetime.datetime.now(TZ) if TZ else datetime.datetime.utcnow() - datetime.timedelta(hours=3)


def pregao_ref():
    """Data do pregão que os números representam. Antes das 18h, ainda é o fechamento anterior."""
    if os.environ.get("ROBO_HOJE"):
        return datetime.date.fromisoformat(os.environ["ROBO_HOJE"])
    n = agora(); d = n.date()
    if n.hour < 18:
        d -= datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d -= datetime.timedelta(days=1)
    return d


def ler_gz(p):
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def gravar_gz(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def r(v, n=2):
    return None if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))) else round(v, n)


def foto(dados, data):
    hoje_ms = int(time.time() * 1000)
    F = dados.get("fontes") or {}
    fresco = lambda k: (F.get(k) or {}).get("ok") and abs(hoje_ms - ((F.get(k) or {}).get("em") or 0)) < 20 * 3600e3
    out = {"d": data.isoformat()}
    if fresco("acoes"):
        out["a"] = {t: [x.get("cot"), x.get("pl"), x.get("pvp"), x.get("dy"), x.get("roe"), x.get("liq")] for t, x in (dados.get("acoes") or {}).items() if x.get("cot")}
    if fresco("fiis"):
        out["f"] = {t: [x.get("cot"), x.get("pvp"), x.get("dy"), x.get("vac"), x.get("liq")] for t, x in (dados.get("fiis") or {}).items() if x.get("cot")}
    if fresco("etfus"):
        out["e"] = {t: [x.get("p"), x.get("dy")] for t, x in (dados.get("etfus") or {}).items() if x.get("p")}
    if fresco("indices"):
        out["i"] = dados.get("indices") or {}
    if fresco("tesouro"):
        out["t"] = {f"{x.get('tipo')}|{x.get('venc')}": [x.get("taxa"), x.get("pu")] for x in ((dados.get("tesouro") or {}).get("titulos") or []) if x.get("taxa") is not None}
    if fresco("cripto"):
        out["c"] = {m["s"]: [m.get("preco"), m.get("vol"), m.get("mc")] for m in ((dados.get("cripto") or {}).get("moedas") or []) if m.get("preco")}
    return out if len(out) > 1 else None


def backfill_brapi(pasta, dados):
    """3 meses de fechamentos de uma vez, para não começar do zero. Usa a cota grátis da brapi uma única vez."""
    tok = os.environ.get("BRAPI_TOKEN", "").strip(); p = os.path.join(pasta, "hist", "brapi-3m.json.gz")
    if not tok or os.path.exists(p):
        return
    tick = [t for t, x in (dados.get("acoes") or {}).items() if (x.get("liq") or 0) >= 0.2] + [t for t, x in (dados.get("fiis") or {}).items() if (x.get("liq") or 0) >= 0.05]
    out, ini, falhas = {}, time.time(), 0
    for t in tick:
        if time.time() - ini > 14 * 60 or falhas > 40:
            break
        try:
            req = urllib.request.Request(f"https://brapi.dev/api/quote/{t}?range=3mo&interval=1d&token={tok}", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as resp:
                j = json.loads(resp.read())
            h = ((j.get("results") or [{}])[0].get("historicalDataPrice")) or []
            s = [[datetime.datetime.fromtimestamp(x["date"], TZ).date().isoformat(), x["close"]] for x in h if x.get("close")]
            if s:
                out[t] = s
        except Exception as e:
            falhas += 1
            print(f"  brapi {t}: {e}", file=sys.stderr)
        time.sleep(0.25)
    if len(out) >= 30:
        gravar_gz(p, {"em": int(time.time() * 1000), "S": out})
        print(f"ok: histórico de 3 meses da brapi ({len(out)} ativos)")


def series(pasta):
    """Junta as fotos (e o backfill) em séries por ativo: {tipo: {ticker: [(data, [valores])]}}."""
    S = {"a": {}, "f": {}, "e": {}, "c": {}, "t": {}}; datas = []
    bf = os.path.join(pasta, "hist", "brapi-3m.json.gz")
    if os.path.exists(bf):
        try:
            for t, s in ler_gz(bf)["S"].items():
                tipo = "f" if t.endswith("11") and len(t) == 6 else "a"
                S[tipo][t] = {d: [p] for d, p in s}
        except Exception as e:
            print(f"  backfill ilegível: {e}", file=sys.stderr)
    raiz = os.path.join(pasta, "hist")
    for ano in sorted(os.listdir(raiz)) if os.path.isdir(raiz) else []:
        if not ano.isdigit():
            continue
        for nome in sorted(os.listdir(os.path.join(raiz, ano))):
            try:
                F = ler_gz(os.path.join(raiz, ano, nome))
            except Exception:
                continue
            d = F["d"]; datas.append(d)
            for tipo in S:
                for t, v in (F.get(tipo) or {}).items():
                    S[tipo].setdefault(t, {})[d] = v
    return {tipo: {t: sorted(m.items()) for t, m in D.items()} for tipo, D in S.items()}, sorted(set(datas))


def pct_rank(hist, atual):
    v = [x for x in hist if x is not None]
    if len(v) < 20 or atual is None:
        return None
    return round(100 * sum(1 for x in v if x < atual) / len(v))


def precos_metr(serie):
    P = [v[0] for _, v in serie if v and v[0]]
    n = len(P)
    if n < 2:
        return {"n": n}
    ret = lambda k: r((P[-1] / P[-1 - k] - 1) * 100, 1) if n > k and P[-1 - k] else None
    R = [P[i] / P[i - 1] - 1 for i in range(max(1, n - 252), n) if P[i - 1]]
    m = sum(R) / len(R) if R else 0
    vol = (sum((x - m) ** 2 for x in R) / len(R)) ** 0.5 * math.sqrt(252) * 100 if len(R) >= 15 else None
    pico, dd = 0, 0
    for p in P[-252:]:
        pico = max(pico, p); dd = min(dd, p / pico - 1)
    mm = lambda k: sum(P[-k:]) / k if n >= k else None
    m50, m200 = mm(50), mm(200); m20 = mm(20)
    base = m50 or m20
    if base:
        if m200 and P[-1] > m50 > m200: tend = "alta"
        elif m200 and P[-1] < m50 < m200: tend = "baixa"
        elif not m200 and P[-1] > base * 1.02: tend = "alta"
        elif not m200 and P[-1] < base * 0.98: tend = "baixa"
        else: tend = "lateral"
    else:
        tend = None
    cruz = None  # o preço cruzou a média de 50 (ou de 20) nos últimos 5 pregões?
    if base and n > 55:
        k = 50 if m50 else 20
        antes = [sum(P[i - k:i]) / k for i in range(n - 5, n)]
        lados = [P[i] > a for i, a in zip(range(n - 5, n), antes)]
        if lados[0] != lados[-1]:
            cruz = "acima" if lados[-1] else "abaixo"
    return {"n": n, "r1m": ret(21), "r3m": ret(63), "r6m": ret(126), "r12m": ret(252), "vol": r(vol, 1), "dd": r(dd * 100, 1),
            "mm20": r(m20), "mm50": r(m50), "mm200": r(m200), "tend": tend, "cruz": cruz, "p": P[-1]}


def calcular(pasta, dados):
    S, datas = series(pasta)
    out = {"em": int(time.time() * 1000), "dias": len(datas), "desde": datas[0] if datas else None, "a": {}, "f": {}, "e": {}, "c": {}}
    # ações: preços + indicadores contra o próprio histórico
    for t, s in S["a"].items():
        M = precos_metr(s)
        if M["n"] < 2:
            continue
        ult = s[-1][1]
        for i, k in ((1, "pl"), (2, "pvp"), (3, "dy")):
            v = pct_rank([x[1][i] if len(x[1]) > i else None for x in s[:-1]], ult[i] if len(ult) > i else None)
            if v is not None:
                M[k + "_pct"] = v
        out["a"][t] = {k: v for k, v in M.items() if v is not None}
    # FIIs: preços + P/VP e DY contra o próprio histórico e contra o segmento
    fiis = dados.get("fiis") or {}
    for t, s in S["f"].items():
        M = precos_metr(s)
        if M["n"] < 2:
            continue
        ult = s[-1][1]
        for i, k in ((1, "pvp"), (2, "dy")):
            v = pct_rank([x[1][i] if len(x[1]) > i else None for x in s[:-1]], ult[i] if len(ult) > i else None)
            if v is not None:
                M[k + "_pct"] = v
        out["f"][t] = {k: v for k, v in M.items() if v is not None}
    seg = {}
    for t, x in fiis.items():
        if x.get("seg") and (x.get("liq") or 0) >= 0.05:
            seg.setdefault(x["seg"], []).append(t)
    for sg, ts in seg.items():
        if len(ts) < 4:
            continue
        for k in ("pvp", "dy"):
            vals = [fiis[t].get(k) for t in ts if fiis[t].get(k)]
            if len(vals) < 4:
                continue
            for t in ts:
                v = fiis[t].get(k)
                if v:
                    o = out["f"].setdefault(t, {})
                    o[k + "_par"] = round(100 * sum(1 for x in vals if x < v) / len(vals)); o["par_n"] = len(vals); o["par_med_" + k] = r(median(vals))
    # força contra o mercado: retorno de 3 meses menos a mediana das ações líquidas
    acoes = dados.get("acoes") or {}
    base3 = [m["r3m"] for t, m in out["a"].items() if m.get("r3m") is not None and (acoes.get(t, {}).get("liq") or 0) >= 1]
    if len(base3) >= 20:
        med = median(base3); out["mercado_r3m"] = med
        for m in out["a"].values():
            if m.get("r3m") is not None:
                m["forca"] = r(m["r3m"] - med, 1)
    for tipo in ("e", "c"):
        for t, s in S[tipo].items():
            M = precos_metr(s)
            if M["n"] >= 2:
                out[tipo][t] = {k: v for k, v in M.items() if v is not None}
    return out


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    try:
        dados = json.load(open(os.path.join(pasta, "dados.json"), encoding="utf-8"))
    except Exception as e:
        print(f"FALHOU histórico: sem dados.json ({e})", file=sys.stderr); return
    d = pregao_ref(); F = foto(dados, d)
    if F:
        gravar_gz(os.path.join(pasta, "hist", d.strftime("%Y"), d.strftime("%m-%d") + ".json.gz"), F)
        print(f"ok: foto do pregão {d.isoformat()} ({', '.join(k for k in F if k != 'd')})")
    else:
        print("sem dados novos para a foto de hoje")
    try:
        backfill_brapi(pasta, dados)
    except Exception as e:
        print(f"FALHOU backfill: {e}", file=sys.stderr)
    M = calcular(pasta, dados)
    with open(os.path.join(pasta, "metricas.json"), "w", encoding="utf-8") as f:
        json.dump(M, f, ensure_ascii=False, separators=(",", ":"))
    print(f"ok: métricas ({len(M['a'])} ações, {len(M['f'])} FIIs, {M['dias']} dias guardados)")


if __name__ == "__main__":
    main()
