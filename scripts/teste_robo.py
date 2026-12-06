"""Teste do robô: roda a cada atualização (fluxo "Teste do robô").
Usa dados de teste e nenhuma internet: confere que tudo compila e que o bot responde sem quebrar.
Se falhar, o fluxo desfaz a atualização e avisa no Telegram."""
import glob, json, os, py_compile, sys, tempfile, traceback

AQUI = os.path.dirname(os.path.abspath(__file__))
FIX = json.loads(r'''{"dados":{"em":1795803672606,"fontes":{"acoes":{"fonte":"Fundamentus","ok":true,"em":1795803672606},"fiis":{"fonte":"Fundamentus","ok":true,"em":1795803672606},"tesouro":{"fonte":"Tesouro Transparente","ok":true,"em":1795803672606},"etfus":{"fonte":"Yahoo Finanças","ok":true,"em":1795803672606},"indices":{"fonte":"Yahoo Finanças","ok":true,"em":1795803672606},"cripto":{"fonte":"CoinGecko + Binance","ok":true,"em":1795803672606}},"acoes":{"ITSA4":{"cot":13.99,"pl":7.85,"pvp":1.52,"dy":8.95,"mliq":25.1,"roe":19.85,"liq":185.43,"div":0.3,"cresc":10.5},"BBAS3":{"cot":22.1,"pl":7.85,"pvp":1.52,"dy":8.95,"mliq":25.1,"roe":19.85,"liq":185.43,"div":0.3,"cresc":10.5}},"fiis":{"HGLG11":{"seg":"Logística","cot":147.0,"ffo":8.1,"dy":8.95,"pvp":0.91,"vm":5.1,"liq":12.3,"imov":21.0,"cap":9.5,"vac":4.2},"BTLG11":{"seg":"Logística","cot":147.0,"ffo":8.1,"dy":8.95,"pvp":0.91,"vm":5.1,"liq":12.3,"imov":21.0,"cap":9.5,"vac":4.2},"MXRF11":{"seg":"Logística","cot":147.0,"ffo":8.1,"dy":8.95,"pvp":0.91,"vm":5.1,"liq":12.3,"imov":21.0,"cap":9.5,"vac":4.2}},"tesouro":{"data":"2026-11-26","titulos":[{"tipo":"Tesouro Educa+","venc":"2040-12-15","taxa":7.15,"pu":2500.0,"taxa_resgate":7.27,"pu_resgate":2490.0},{"tipo":"Tesouro IPCA+","venc":"2035-05-15","taxa":7.32,"pu":2101.0,"taxa_resgate":7.44,"pu_resgate":2090.0},{"tipo":"Tesouro IPCA+","venc":"2045-05-15","taxa":7.05,"pu":1101.0,"taxa_resgate":7.17,"pu_resgate":1090.0},{"tipo":"Tesouro IPCA+ com Juros Semestrais","venc":"2050-08-15","taxa":6.95,"pu":4200.0,"taxa_resgate":7.07,"pu_resgate":4180.0},{"tipo":"Tesouro Prefixado","venc":"2029-01-01","taxa":13.21,"pu":742.1,"taxa_resgate":13.33,"pu_resgate":739.0},{"tipo":"Tesouro Prefixado com Juros Semestrais","venc":"2035-01-01","taxa":13.4,"pu":900.0,"taxa_resgate":13.52,"pu_resgate":895.0},{"tipo":"Tesouro Renda+ Aposentadoria Extra","venc":"2065-12-15","taxa":7.01,"pu":1500.0,"taxa_resgate":7.13,"pu_resgate":1490.0},{"tipo":"Tesouro Selic","venc":"2029-03-01","taxa":0.0712,"pu":17012.34,"taxa_resgate":0.0812,"pu_resgate":16995.12}]},"cripto":{"moedas":[{"id":"bitcoin","s":"BTC","nome":"Bitcoin","rank":1,"mc":1900000000000.0,"vol":45000000000.0,"preco":95000,"circ":19800000.0,"total":21000000.0,"max":21000000.0,"ath_chg":-12,"ch30":8,"ch1y":60,"idade":3.0,"beta":1.0,"corr":1.0,"volat":58.6,"up":1.0,"down":1.0,"dd":-49.2},{"id":"solana","s":"SOL","nome":"Solana","rank":5,"mc":90000000000.0,"vol":4000000000.0,"preco":190,"circ":480000000.0,"total":590000000.0,"max":null,"ath_chg":-35,"ch30":10,"ch1y":80,"idade":3.0,"beta":1.46,"corr":0.91,"volat":94.3,"up":1.48,"down":1.53,"dd":-66.9}]}},"metricas":{"a":{"ITSA4":{"n":87,"r1m":3.2,"r3m":7.9,"vol":17.6,"dd":-6.1,"mm20":13.8,"mm50":13.4,"tend":"alta","cruz":"acima","p":14.05,"pl_pct":35,"pvp_pct":40,"dy_pct":72,"forca":5.8}},"f":{"HGLG11":{"n":87,"r1m":1.1,"r3m":4.0,"vol":11.2,"dd":-4.4,"mm20":157,"mm50":155,"tend":"alta","p":160,"pvp_pct":30,"pvp_par":28,"par_n":11,"par_med_pvp":0.97,"dy_par":62,"par_med_dy":9.0}}},"sinais":{"moedas":[{"s":"BTC","nome":"Bitcoin","rank":1,"mc":1000000000.0,"volb":90000000,"circ_pct":80,"ch7":2,"tend":"alta","r30":6.6,"forca30":0,"volx":1.0,"vol_hoje":9704816,"d1":-2.7,"entrada":false,"preco":431.8030229885806},{"s":"SOL","nome":"Solana","rank":5,"mc":200000000.0,"volb":90000000,"circ_pct":80,"ch7":2,"tend":"lateral","r30":2.7,"forca30":-3.9,"volx":1.0,"vol_hoje":8999623,"d1":3.0,"entrada":false,"rompeu":"passou a média de 50","preco":110.10488635023391,"quebra":"perdeu a média de 50"}]},"cvm":{"F":{"MXRF":{"ref":"2026-10","nome":"MAXI RENDA FUNDO DE INVESTIMENTO IMOBILIÁRIO","seg":"Títulos e Val. Mob.","vpa":9.52,"pl":4000000000.0,"cot":1250000.0,"tx":0.001,"rend12":1.2,"meses":12},"HGLG":{"nome":"CSHG LOGISTICA FII (TESTE)","pl":6100000000.0,"cot":420000,"vpa":161.2,"cnpj":"11728688000147"}}}}''')
erros = []


def checa(nome, cond, detalhe=""):
    if not cond:
        erros.append(f"{nome}: {detalhe}")


for f in sorted(glob.glob(os.path.join(AQUI, "*.py"))):
    try:
        py_compile.compile(f, doraise=True)
    except Exception as e:
        erros.append(f"não compila: {os.path.basename(f)}: {e}")

tmp = tempfile.mkdtemp(); loc = os.path.join(tmp, "loc"); os.makedirs(loc)
os.environ["ROBO_LOCAL"] = loc  # sem internet: toda busca falha, e o bot tem que responder mesmo assim
for nome, chave in (("dados.json", "dados"), ("metricas.json", "metricas"), ("sinais.json", "sinais"), ("cvm-fii.json", "cvm")):
    json.dump(FIX[chave], open(os.path.join(tmp, nome), "w"), ensure_ascii=False)
json.dump({"fii": {"dy": 8}}, open(os.path.join(tmp, "alertas-config.json"), "w"))
sys.path.insert(0, AQUI)
if not erros:
    try:
        import consulta as C
        D, S, M = FIX["dados"], FIX["sinais"], FIX["metricas"]
        for txt, espera in [("HGLG11", "🔎"), ("ITSA4", "🔎"), ("/ajuda", "Estudo"), ("HGLG11 renda 500", ""), ("ITSA4 investir 10000", ""),
                            ("HGLG11 aporte 300", ""), ("HGLG11 x BTLG11", ""), ("BTC", ""), ("IPCA 2035", ""), ("HGLG11 renda abc", "Não entendi"), ("obrigado", None),
                            ("avise HGLG11 100", "Combinado"), ("avisos", "avisos"), ("cancelar HGLG11", "cancelado"), ("agenda", "")]:
            try:
                r = C.responder(txt, D, S, M, tmp, {"fii": {"dy": 8}}, FIX["cvm"])
                if espera is None:
                    checa(txt, r is None, "devia ignorar"); continue
                L = r if isinstance(r, list) else [r]
                checa(txt, bool(L and L[0]), "resposta vazia")
                checa(txt, all(len(x) < 4096 for x in L if x), "mensagem grande demais")
                checa(txt, not espera or espera in L[0], f"faltou {espera!r}")
            except Exception:
                erros.append(f"{txt}: quebrou: {traceback.format_exc(limit=2)[-300:]}")
    except Exception:
        erros.append("consulta: " + traceback.format_exc(limit=2)[-300:])
    try:
        import alertas as A
        A.montar(tmp, {**A.PADRAO, "tipos": A.PADRAO["tipos"], "fii": A.PADRAO["fii"], "acao": A.PADRAO["acao"]}, {})
    except Exception:
        erros.append("alertas: " + traceback.format_exc(limit=2)[-300:])

if erros:
    print("TESTE FALHOU:\n" + "\n".join(erros))
    open(os.environ.get("TESTE_SAIDA", os.devnull), "w").write("\n".join(erros)[:900])
    sys.exit(1)
print("teste ok")
