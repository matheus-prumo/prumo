"""Cripto do Prumo: primeiro o risco, depois os sinais, e um teste honesto de cada sinal.

1) Peneira de lixo (top 250 do CoinGecko): moedas estáveis e "embrulhadas"; fora da Binance
   ou com pouco volume; pouca moeda em circulação (risco de desbloqueio); sinais de pump;
   menos de 1 ano de histórico.
2) Sinais nas que sobram (histórico diário da Binance): tendência (médias de 50 e 200 dias),
   força contra o Bitcoin em 30 dias, volume fora do normal, quebra de tendência e a condição
   de "possível entrada" (recuo até a média de 50 dentro de uma tendência de alta).
3) Teste honesto da "possível entrada": taxa de 0,1% + slippage de 0,1% em cada ponta,
   escolha do prazo só com os dados antigos (treino) e resultado medido só nos recentes
   (prova), comparado com entrar em qualquer dia e com comprar todo mês.
Saída: sinais.json. Só dados de mercado, nada da carteira.
"""
import json, math, os, statistics, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from robo import baixar, ESTAVEIS, EMBRULHADAS  # noqa: E402

CUSTO = 0.002          # 0,1% de taxa + 0,1% de slippage, em cada ponta
PRAZOS = (14, 30, 60)  # dias segurando depois do sinal
VOL_MIN = 20e6         # volume mínimo na Binance (US$ por dia)
BINANCE = ("https://data-api.binance.vision", "https://api.binance.com")


def bjson(caminho, timeout=60):
    for h in BINANCE:
        try:
            return json.loads(baixar(h + caminho, timeout=timeout, tentativas=2))
        except Exception as e:
            ultimo = e
    raise ultimo


def klines(sym):
    j = bjson(f"/api/v3/klines?symbol={sym}USDT&interval=1d&limit=1000", 30)
    agora = time.time() * 1000
    return [(int(k[0]) // 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7])) for k in j if int(k[6]) < agora]  # só dias fechados


def mm(C, i, n):
    return sum(C[i - n + 1:i + 1]) / n if i >= n - 1 else None


def entrada(C, L, i, M50, M200):
    """Recuo até a média de 50 dentro de tendência de alta."""
    m50, m200 = M50[i], M200[i]
    return bool(m50 and m200 and C[i] > m200 and m50 > m200 and L[i] <= m50 * 1.01 and C[i] >= m50 * 0.99)


def ret(C, i, h):
    return C[i + h] * (1 - CUSTO) / (C[i] * (1 + CUSTO)) - 1


def analisar(sym, K, btc_map):
    T = [k[0] for k in K]; L = [k[3] for k in K]; C = [k[4] for k in K]; V = [k[5] for k in K]; n = len(C)
    M50 = [mm(C, i, 50) for i in range(n)]; M200 = [mm(C, i, 200) for i in range(n)]
    i = n - 1; out = {"n": n}
    if M200[i]:
        out["tend"] = "alta" if C[i] > M50[i] > M200[i] else "baixa" if C[i] < M50[i] < M200[i] else "lateral"
    elif M50[i]:
        out["tend"] = "alta" if C[i] > M50[i] * 1.02 else "baixa" if C[i] < M50[i] * 0.98 else "lateral"
    if n > 31:
        r30 = C[i] / C[i - 30] - 1; b = btc_map.get(T[i]); b0 = btc_map.get(T[i - 30])
        out["r30"] = round(r30 * 100, 1)
        if b and b0:
            out["forca30"] = round((r30 - (b / b0 - 1)) * 100, 1)
        base = statistics.median(V[i - 30:i]) if all(V[i - 30:i]) else None
        if base:
            out["volx"] = round(V[i] / base, 1); out["vol_hoje"] = round(V[i])
        out["d1"] = round((C[i] / C[i - 1] - 1) * 100, 1)
    out["entrada"] = entrada(C, L, i, M50, M200)
    for k, M in (("m50", M50), ("m200", M200)):
        if M[i] and M[i - 2] and n > 3:
            if C[i - 2] >= M[i - 2] and C[i] < M[i]:
                out["quebra"] = "perdeu a média de " + k[1:]
            elif C[i - 2] <= M[i - 2] and C[i] > M[i]:
                out.setdefault("rompeu", "passou a média de " + k[1:])
    out["preco"] = C[i]
    # dias de sinal no passado (para o teste)
    sinais, ult = [], -99
    for j in range(200, n):
        if entrada(C, L, j, M50, M200) and j - ult >= 10:
            sinais.append(j); ult = j
    return out, {"T": T, "C": C, "sinais": sinais}


def teste(series):
    """Treino (70% mais antigo) escolhe o prazo; prova (30% recente) mede. Tudo já com custos."""
    datas = sorted(t for s in series.values() for t in s["T"][200:])
    if len(datas) < 500:
        return None
    corte = datas[int(len(datas) * 0.7)]
    def coletar(h, lado):
        sig, base = [], []
        for s in series.values():
            T, C = s["T"], s["C"]
            # treino: entrada E saída antes do corte (nada do período de prova vaza para a escolha)
            ok = (lambda j: T[j + h] < corte) if lado == "treino" else (lambda j: T[j] >= corte)
            for j in range(200, len(C) - h):
                if ok(j):
                    base.append(ret(C, j, h))
            for j in s["sinais"]:
                if j + h < len(C) and ok(j):
                    sig.append(ret(C, j, h))
        return sig, base
    melhor, prazo = None, PRAZOS[1]
    for h in PRAZOS:
        sig, base = coletar(h, "treino")
        if len(sig) >= 15 and base:
            d = statistics.mean(sig) - statistics.mean(base)
            if melhor is None or d > melhor:
                melhor, prazo = d, h
    def resumo(v):
        return {"n": len(v), "media": round(statistics.mean(v) * 100, 2) if v else None, "mediana": round(statistics.median(v) * 100, 2) if v else None,
                "acerto": round(100 * sum(1 for x in v if x > 0) / len(v)) if v else None}
    st, bt = coletar(prazo, "treino"); sp, bp = coletar(prazo, "prova")
    # comprar todo mês (a cada 30 dias) no período de prova, por moeda
    dca = []
    for s in series.values():
        T, C = s["T"], s["C"]; idx = [j for j in range(len(C)) if T[j] >= corte]
        if len(idx) < 60:
            continue
        compras = idx[::30]; qtd = sum((1 - CUSTO) / C[j] for j in compras); inv = len(compras)
        dca.append(qtd * C[idx[-1]] * (1 - CUSTO) / inv - 1)
    R = {"regra": "Recuo até a média de 50 dias com a média de 50 acima da de 200 (tendência de alta)", "custos": "0,1% de taxa + 0,1% de slippage na compra e na venda",
         "prazo": prazo, "corte": time.strftime("%Y-%m-%d", time.gmtime(corte)), "moedas": len(series),
         "treino": {"sinal": resumo(st), "qualquer_dia": resumo(bt)}, "prova": {"sinal": resumo(sp), "qualquer_dia": resumo(bp)},
         "dca_prova_mediana": round(statistics.median(dca) * 100, 1) if dca else None}
    ps, pb = R["prova"]["sinal"], R["prova"]["qualquer_dia"]
    R["passou"] = bool(ps["n"] >= 30 and ps["media"] is not None and pb["media"] is not None and ps["media"] > pb["media"] and ps["acerto"] >= pb["acerto"])
    return R


def top250(pasta):
    """CoinGecko às vezes recusa (limite por minuto) logo depois do robô principal. Espera e tenta de novo;
    se não der, usa as 150 maiores que o robô principal já baixou (dados.json)."""
    url = "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page=1&price_change_percentage=24h,7d,30d"
    for espera in (0, 40, 90):
        time.sleep(espera)
        try:
            top = json.loads(baixar(url, timeout=60, tentativas=2))
            if isinstance(top, list) and top:
                return top
        except Exception as e:
            print(f"  coingecko: {e}", file=sys.stderr)
    try:
        M = (json.load(open(os.path.join(pasta, "dados.json"), encoding="utf-8")).get("cripto") or {}).get("moedas") or []
    except Exception:
        M = []
    if not M:
        raise RuntimeError("CoinGecko recusou e não há dados.json com criptos")
    print(f"  coingecko recusou: usando as {len(M)} moedas do dados.json", file=sys.stderr)
    return [{"id": m.get("id"), "symbol": m.get("s"), "name": m.get("nome"), "market_cap_rank": m.get("rank"), "market_cap": m.get("mc"), "total_volume": m.get("vol"),
             "circulating_supply": m.get("circ"), "total_supply": m.get("total"), "max_supply": m.get("max"), "price_change_percentage_7d_in_currency": None, "price_change_percentage_24h_in_currency": None} for m in M]


def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else "."
    top = top250(pasta)
    tick = {t["symbol"]: t for t in bjson("/api/v3/ticker/24hr", 90) if t.get("symbol", "").endswith("USDT")}
    fora = {"estaveis": [], "liquidez": [], "desbloqueio": [], "pump": [], "nova": []}; sobram = []
    for c in top:
        s = (c.get("symbol") or "").upper(); nome = c.get("name") or s
        if s in ESTAVEIS or EMBRULHADAS.search(nome + " " + (c.get("id") or "")):
            fora["estaveis"].append(s); continue
        t = tick.get(s + "USDT"); qv = float(t["quoteVolume"]) if t else 0
        if qv < VOL_MIN:
            fora["liquidez"].append(s); continue
        circ, tot = c.get("circulating_supply") or 0, c.get("total_supply") or c.get("max_supply") or 0
        if tot and circ / tot < 0.5:
            fora["desbloqueio"].append(s); continue
        ch7 = c.get("price_change_percentage_7d_in_currency") or 0; ch24 = c.get("price_change_percentage_24h_in_currency") or 0; giro = (c.get("total_volume") or 0) / (c.get("market_cap") or 1)
        if (ch7 > 60 and giro > 0.3) or ch24 > 30:
            fora["pump"].append(s); continue
        sobram.append({"s": s, "nome": nome, "rank": c.get("market_cap_rank"), "mc": c.get("market_cap"), "volb": round(qv), "circ_pct": round(100 * circ / tot) if tot else None, "ch7": round(ch7, 1)})
    btcK = klines("BTC"); btc_map = {k[0]: k[4] for k in btcK}
    moedas, series = [], {}
    for m in sobram:
        try:
            K = btcK if m["s"] == "BTC" else klines(m["s"])
        except Exception as e:
            print(f"  klines {m['s']}: {e}", file=sys.stderr); continue
        if len(K) < 365:
            fora["nova"].append(m["s"]); continue
        a, sr = analisar(m["s"], K, btc_map); m.update(a); moedas.append(m)
        if len(K) >= 400 and len(series) < 40:
            series[m["s"]] = sr
        time.sleep(0.15)
    for m in moedas:
        m.pop("n", None)
    R = teste(series)
    out = {"em": int(time.time() * 1000), "peneira": {"comecam": len(top), "fora": {k: len(v) for k, v in fora.items()}, "quem": {k: v[:40] for k, v in fora.items()}, "sobram": len(moedas)},
           "moedas": moedas, "teste": R}
    with open(os.path.join(pasta, "sinais.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"ok: cripto: {len(top)} → {len(moedas)} depois da peneira; teste {'passou' if R and R['passou'] else 'não passou'}")


if __name__ == "__main__":
    main()
