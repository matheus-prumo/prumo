"""Robô de estudo para concurso (Telegram).

Modos (python scripts/estudo.py MODO):
  inicio  boas-vindas e 3 questões de amostra
  ida     áudios da manhã (lei seca da Constituição + resumo + revisão dos erros)
  volta   áudios da tarde (revisão + resumo + lei seca do Código de Trânsito)
  noite   treino de 10 questões (domingo: placar da semana)
  escuta  lê respostas e comandos (hoje, mais 10, placar, pausa N, voltar, ajuda)

Precisa do segredo ESTUDO_TOKEN (bot próprio, criado no BotFather).
Guarda o progresso em estudo/estado.json. Nenhum dado pessoal além do número da conversa.
"""
import datetime, html, json, os, re, sys, time, urllib.parse, urllib.request, uuid

PASTA = os.environ.get("ESTUDO_PASTA", "estudo")
LOCAL = bool(os.environ.get("ESTUDO_LOCAL"))  # teste: sem internet
TOKEN = os.environ.get("ESTUDO_TOKEN", "").strip()
BRT = datetime.timezone(datetime.timedelta(hours=-3))
AGORA = datetime.datetime.now(BRT)
HOJE = AGORA.date()
INTERVALOS = [1, 3, 7, 15, 30, 60]  # dias até rever, conforme acerta seguidas vezes
PESOS = {"Português": 0.3, "Constitucional": 0.3, "Matemática": 0.25, "Trânsito": 0.15}  # a leitura do dia já traz 5 de Português
VOZ = "pt-BR-AntonioNeural"
FALHAS = []
CHAMADAS = []  # usado no teste

LEIS = {
    "cf": {"nome": "Constituição", "url": "https://www.planalto.gov.br/ccivil_03/constituicao/constituicao.htm",
           "arts": [5, 144, 37, 38, 39, 40, 41, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16]},
    "ctb": {"nome": "Código de Trânsito", "url": "https://www.planalto.gov.br/ccivil_03/leis/l9503compilado.htm", "arts": None},
}
PALAVRAS_POR_AUDIO = 2600  # ~18 a 20 minutos de fala


# ------------------------------------------------------------------ utilidades
def ler(nome, padrao):
    try:
        with open(os.path.join(PASTA, nome), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return padrao


def salvar(nome, obj):
    caminho = os.path.join(PASTA, nome)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def E(s):
    return html.escape(str(s or ""), quote=False)


def tg(metodo, dados=None, arquivo=None):
    """Chama a API do Telegram. arquivo = (campo, caminho, nome)."""
    dados = dados or {}
    if LOCAL:
        CHAMADAS.append((metodo, dados, arquivo))
        if metodo == "getUpdates":
            return {"ok": True, "result": json.loads(os.environ.get("ESTUDO_UPDATES", "[]"))}
        if metodo == "sendPoll":
            return {"ok": True, "result": {"poll": {"id": "p" + str(len(CHAMADAS))}, "message_id": 1000 + len(CHAMADAS)}}
        if metodo == "stopPoll":
            votos = json.loads(os.environ.get("ESTUDO_VOTOS", "{}"))
            v = votos.get(str(dados.get("message_id")))
            ops = [{"voter_count": 1 if i == v else 0} for i in range(5)]
            return {"ok": True, "result": {"total_voter_count": 1 if v is not None else 0, "options": ops}}
        return {"ok": True, "result": {}}
    url = f"https://api.telegram.org/bot{TOKEN}/{metodo}"
    for tentativa in range(3):
        try:
            if arquivo:
                fronteira = uuid.uuid4().hex
                corpo = b""
                for k, v in dados.items():
                    corpo += f"--{fronteira}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
                campo, caminho, nome = arquivo
                corpo += (f"--{fronteira}\r\nContent-Disposition: form-data; name=\"{campo}\"; filename=\"{nome}\"\r\n"
                          "Content-Type: audio/mpeg\r\n\r\n").encode() + open(caminho, "rb").read() + f"\r\n--{fronteira}--\r\n".encode()
                req = urllib.request.Request(url, corpo, {"Content-Type": f"multipart/form-data; boundary={fronteira}"})
            else:
                req = urllib.request.Request(url, json.dumps(dados).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            corpo = e.read().decode("utf-8", "ignore")[:300]
            if e.code == 429 and tentativa < 2:
                time.sleep(5 + 5 * tentativa)
                continue
            FALHAS.append(f"Telegram {metodo}: {e.code} {corpo}")
            return {"ok": False}
        except Exception as e:
            if tentativa == 2:
                FALHAS.append(f"Telegram {metodo}: {e}")
                return {"ok": False}
            time.sleep(3)
    return {"ok": False}


def enviar(est, texto, **extra):
    if not est.get("chat"):
        return None
    return tg("sendMessage", {"chat_id": est["chat"], "text": texto[:4000], "parse_mode": "HTML",
                              "disable_web_page_preview": True, **extra})


# ------------------------------------------------------------------ estado e banco
def estado():
    e = ler("estado.json", {})
    e.setdefault("chat", None); e.setdefault("off", 0); e.setdefault("q", {}); e.setdefault("polls", {})
    e.setdefault("lei", {"cf": 0, "ctb": 0}); e.setdefault("resumo", 0); e.setdefault("pausa", None)
    e.setdefault("erros", []); e.setdefault("log", [])
    return e


def banco():
    b = ler("questoes.json", {"textos": {}, "q": []})
    return b, {x["id"]: x for x in b["q"]}


def em_pausa(est):
    return bool(est.get("pausa")) and HOJE.isoformat() <= est["pausa"]


# ------------------------------------------------------------------ respostas e comandos
def registrar(est, qid, ok):
    s = est["q"].setdefault(qid, {"cx": 0, "h": []})
    s["h"].append([HOJE.isoformat(), 1 if ok else 0])
    s["h"] = s["h"][-12:]
    if ok:
        s["cx"] = min(s["cx"] + 1, len(INTERVALOS) - 1)
    else:
        s["cx"] = 0
        est["erros"] = ([qid] + [x for x in est["erros"] if x != qid])[:15]
    s["prox"] = (HOJE + datetime.timedelta(days=INTERVALOS[s["cx"]] if ok else 1)).isoformat()
    est["log"].append([HOJE.isoformat(), qid, 1 if ok else 0])
    est["log"] = est["log"][-600:]


def ler_updates(est, idx):
    """Processa respostas das questões e mensagens. Devolve a lista de comandos recebidos."""
    r = tg("getUpdates", {"offset": est["off"], "timeout": 0, "allowed_updates": ["message", "poll_answer"]})
    cmds = []
    for u in r.get("result") or []:
        est["off"] = max(est["off"], u.get("update_id", 0) + 1)
        m = u.get("message")
        if m:
            chat = m.get("chat") or {}
            if chat.get("type") != "private":
                continue
            if not est["chat"]:
                est["chat"] = chat.get("id")  # o primeiro que falar com o bot é o dono
                if not (m.get("text") or "").strip():
                    cmds.append("/start")
            if chat.get("id") == est["chat"] and m.get("text"):
                cmds.append(m["text"].strip())
            continue
        pa = u.get("poll_answer")
        if pa and est["chat"] and (pa.get("user") or {}).get("id") == est["chat"]:
            info = est["polls"].pop(pa.get("poll_id"), None)
            if info and info[0] in idx and pa.get("option_ids"):
                registrar(est, info[0], pa["option_ids"][0] == idx[info[0]]["c"])
    # esquece enquetes velhas (o Telegram só guarda respostas por 24 h)
    lim = (HOJE - datetime.timedelta(days=3)).isoformat()
    est["polls"] = {k: v for k, v in est["polls"].items() if v[1] >= lim}
    return cmds


def colher_respostas(est, idx, horas):
    """Com o porteiro ligado o Telegram não entrega as respostas ao robô. Então ele fecha as enquetes
    com mais de N horas e lê qual opção recebeu o voto (numa conversa privada só há o seu voto)."""
    agora = time.time()
    lidas = 0
    for pid, info in list(est["polls"].items()):
        qid, dia = info[0], info[1]
        mid = info[2] if len(info) > 2 else None
        ts = info[3] if len(info) > 3 else 0
        if not mid:  # enviada por versão antiga: não dá para ler; libera a questão depois de 1 dia
            if dia < HOJE.isoformat():
                est["polls"].pop(pid, None)
            continue
        if agora - ts < horas * 3600:
            continue
        r = tg("stopPoll", {"chat_id": est["chat"], "message_id": mid})
        est["polls"].pop(pid, None)
        poll = r.get("result") or {}
        if not r.get("ok") or qid not in idx:
            continue
        votos = [o.get("voter_count", 0) for o in poll.get("options", [])]
        if poll.get("total_voter_count", 0) and any(votos):
            registrar(est, qid, votos.index(max(votos)) == idx[qid]["c"])
            lidas += 1
        elif poll.get("total_voter_count", 0):
            FALHAS.append("o Telegram não mostrou em qual opção você votou")
    return lidas


AJUDA = ("📚 <b>Robô de estudo</b>\n"
         "🚗 Dias úteis e sábado: áudios da ida (prontos às 5h30) e da volta (às 15h30), com lei seca, resumo "
         "e perguntas para responder em voz alta. Nada de tela dirigindo.\n"
         "📖 Toda noite, 20h30: leitura do dia (1 texto, 5 questões) e treino de 10 questões nos estilos Cebraspe, FGV e Idecan, "
         "com foco no que você mais erra e a aula do dia do Prof. Alexandre Soares.\n"
         "📊 Domingo: placar da semana.\n\n"
         "<b>Comandos</b>:\n"
         "<code>estudar</code> escolhe matéria e assunto · ex.: <code>estudar constitucional remédios</code>, <code>estudar crase</code>\n"
         "<code>resumo crase</code> resumo em texto e áudio · <code>resumo</code> lista todos\n"
         "<code>mais 10</code> questões misturadas · <code>mais 10 matemática</code> só de uma matéria\n<code>placar</code> acertos por matéria\n"
         "<code>mapa</code> acertos por assunto, do pior para o melhor\n"
         "<code>contestar PT004</code> avisa que uma questão parece errada (o código aparece no topo de cada questão)\n"
         "<code>pausa 3</code> pausa por 3 dias · <code>voltar</code> sai da pausa\n<code>ajuda</code> esta mensagem\n\n"
         "<i>As questões são criadas no estilo das bancas, não copiadas. As de lei trazem o artigo para você conferir.</i>")


def mapa(est, idx):
    d = desempenho(est, idx)
    if not d:
        return "🗺 <b>Mapa por assunto</b>\nAinda não há respostas suficientes. Faça alguns treinos primeiro."
    linhas = []
    for (m, a), (ac, t) in sorted(d.items(), key=lambda kv: kv[1][0] / kv[1][1]):
        pc = round(100 * ac / t)
        sinal = "🔴" if pc < 60 else ("🟡" if pc < 80 else "🟢")
        linhas.append(f"{sinal} {E(a)} · {E(m)}: <b>{pc}%</b> ({ac}/{t})")
    return ("🗺 <b>Mapa por assunto</b> (últimos 30 dias)\n" + "\n".join(linhas[:25])
            + "\n\n<i>🔴 abaixo de 60%: ganha mais questões até subir. Com menos de 3 respostas, o assunto ainda não conta.</i>")


def tratar_comandos(est, cmds, b, idx):
    for c in cmds:
        t = c.lower().strip().lstrip("/")
        if t in ("start", "ajuda", "help", "oi", "olá", "ola"):
            enviar(est, AJUDA)
        elif t == "placar":
            enviar(est, placar(est, idx, dias=30, titulo="📊 <b>Placar dos últimos 30 dias</b>"))
        elif t in ("mapa", "assuntos"):
            enviar(est, mapa(est, idx))
        elif re.match(r"^contest", t):
            m = re.search(r"\b([a-z]{2}\d{3}|l\d[a-e]|or\d\d)\b", t)
            qid = m.group(1).upper() if m else None
            if qid and qid in idx or (qid or "").startswith("OR"):
                est.setdefault("contest", {})[qid] = HOJE.isoformat()
                enviar(est, f"📝 Anotei: <b>{qid}</b> está em revisão e sai dos treinos até ser conferida.\n"
                            f"Mande ao Claude: <i>contestei {qid}</i> e diga o que achou errado.")
            else:
                enviar(est, "Mande assim: <code>contestar PT004</code>. O código fica no topo de cada questão.")
        elif re.match(r"^(estudar|estuda|estudo)\b", t):
            estudar(est, b, idx, re.sub(r"^(estudar|estuda|estudo)\s*", "", t))
        elif re.match(r"^resumos?\b", t):
            alvo = re.sub(r"^resumos?\s*", "", t)
            materia, assunto, resto = achar_alvo(b, alvo) if alvo else (None, None, "")
            r = achar_resumo(materia, assunto, resto or alvo) if alvo else None
            if r:
                mandar_resumo(est, r)
            else:
                res = ler("resumos.json", {"r": []})["r"]
                enviar(est, ("Não achei esse resumo. " if alvo else "") + "📘 <b>Resumos disponíveis</b>\n\n"
                       + "\n".join(f"• {E(x['titulo'])} ({E(x.get('materia', ''))})" for x in res)
                       + "\n\nMande, por exemplo: <code>resumo crase</code>")
        elif re.match(r"^(mais|hoje|treino)\b", t):
            n = re.search(r"\d+", t)
            materia, _, _ = achar_alvo(b, re.sub(r"^(mais|hoje|treino)\s*\d*", "", t))
            titulo = f"📝 <b>{materia}</b>" if materia else "📝 <b>Mais questões</b>"
            treino(est, b, idx, min(int(n.group()) if n else 10, 20), titulo=titulo, materia=materia)
        elif re.match(r"^pausa\b", t):
            n = re.search(r"\d+", t)
            d = min(int(n.group()) if n else 1, 30)
            est["pausa"] = (HOJE + datetime.timedelta(days=d - 1)).isoformat()
            enviar(est, f"⏸ Pausa até {datetime.date.fromisoformat(est['pausa']):%d/%m}. Para voltar antes: <code>voltar</code>.")
        elif t in ("voltar", "retomar", "continuar"):
            est["pausa"] = None
            enviar(est, "▶️ De volta. Próximo treino às 20h30; quer agora? Mande <code>mais 10</code>.")
        else:
            enviar(est, "Não entendi. Mande <code>ajuda</code> para ver os comandos.")


# ------------------------------------------------------------------ questões
def desempenho(est, idx, dias=30):
    """Acerto por (matéria, assunto) nos últimos dias: {(m, a): [acertos, total]}."""
    lim = (HOJE - datetime.timedelta(days=dias - 1)).isoformat()
    d = {}
    for dia, qid, ok in est["log"]:
        if dia >= lim and qid in idx:
            k = (idx[qid]["materia"], idx[qid]["assunto"])
            d.setdefault(k, [0, 0]); d[k][0] += ok; d[k][1] += 1
    return d


def pontos_fracos(est, idx, minimo=3, corte=0.6):
    d = desempenho(est, idx)
    fr = [(k, a / t) for k, (a, t) in d.items() if t >= minimo and a / t < corte]
    return [k for k, _ in sorted(fr, key=lambda kv: kv[1])]


def escolher(est, b, idx, n, materia=None):
    hj = HOJE.isoformat()
    vistos = set(est["q"])
    pendentes = {p[0] for p in est["polls"].values()}
    fora = pendentes | set(est.get("contest", {}))
    usaveis = lambda x: not x.get("leitura") and x["id"] not in fora and (not materia or x["materia"] == materia)
    pesos = {materia: 1.0} if materia else PESOS
    revisar = sorted((qid for qid, s in est["q"].items() if s.get("prox", "9") <= hj and qid in idx and usaveis(idx[qid])),
                     key=lambda k: est["q"][k].get("prox"))
    escolha = revisar[: max(2, n * 4 // 10)]
    # foco: até 3 questões dos assuntos em que você mais erra
    foco = []
    for (m, a) in [k for k in pontos_fracos(est, idx) if not materia or k[0] == materia][:2]:
        cand = [x["id"] for x in b["q"] if x["materia"] == m and x["assunto"] == a and usaveis(x) and not x.get("texto")
                and x["id"] not in escolha]
        cand.sort(key=lambda k: (k in vistos, est["q"].get(k, {}).get("prox", "")))  # novas primeiro
        for k in cand[: 2 if not foco else 1]:
            if len(escolha) < n:
                escolha.append(k); foco.append((m, a))
    novos = {m: [x["id"] for x in b["q"] if x["materia"] == m and x["id"] not in vistos and usaveis(x) and x["id"] not in escolha] for m in pesos}
    vagas = n - len(escolha)
    cota = {m: pesos[m] * vagas for m in pesos}
    feitos = {m: 0 for m in pesos}
    while len(escolha) < n and any(novos.values()):
        mats = [m for m in pesos if novos[m]]
        m = max(mats, key=lambda k: cota[k] - feitos[k])  # a matéria mais atrasada na sua cota
        qid = novos[m].pop(0)
        escolha.append(qid); feitos[m] += 1
        tx = idx[qid].get("texto")
        if tx:  # puxa as outras do mesmo texto (até 3 por texto), dentro da cota
            for outro in [k for k in novos[m] if idx[k].get("texto") == tx][:2]:
                if len(escolha) < n and feitos[m] < cota[m] + 1:
                    escolha.append(outro); novos[m].remove(outro); feitos[m] += 1
    if len(escolha) < n:  # banco novo acabou: completa com revisões antecipadas
        extra = sorted((k for k in est["q"] if k in idx and k not in escolha and usaveis(idx[k])), key=lambda k: est["q"][k].get("prox", ""))
        escolha += extra[: n - len(escolha)]
    est["_foco"] = list(dict.fromkeys(foco))
    return escolha[:n]


def link_aula(b, assunto):
    au = b.get("aulas") or {}
    termo = (au.get("assuntos") or {}).get(assunto)
    if not termo:
        return None
    return au["canal"] + urllib.parse.quote(termo), au.get("professor", ""), termo


def enviar_questao(est, x, num, total):
    estilo = {"Cebraspe": "Cebraspe · Certo ou Errado", "FGV": "estilo FGV", "Idecan": "estilo Idecan"}.get(x["banca"], x["banca"])
    cab = f"{num}/{total} · {x['id']} · {x['materia']} · {estilo}\n"
    pergunta = (cab + x["enunciado"])[:300]
    exp = x["exp"]
    if x.get("fonte") and len(exp) + len(x["fonte"]) + 3 <= 200:
        exp += f" ({x['fonte']})"
    r = tg("sendPoll", {"chat_id": est["chat"], "question": pergunta, "options": [{"text": o} for o in x["op"]],
                        "type": "quiz", "correct_option_id": x["c"], "explanation": exp[:200], "is_anonymous": False})
    res = r.get("result") or {}
    pid = (res.get("poll") or {}).get("id")
    if pid:
        est["polls"][pid] = [x["id"], HOJE.isoformat(), res.get("message_id"), int(time.time())]
    return bool(pid)


def enviar_lista(est, b, idx, ids):
    textos_ja = set()
    for i, k in enumerate(ids, 1):
        x = idx[k]
        tx = x.get("texto")
        if tx and tx not in textos_ja:
            t = b["textos"][tx]
            enviar(est, f"📄 <b>Texto: {E(t['titulo'])}</b>\n\n{E(t['texto'])}\n\n<i>Texto criado para o treino. Responda as próximas questões com base nele.</i>")
            textos_ja.add(tx)
        enviar_questao(est, x, i, len(ids))
        time.sleep(0 if LOCAL else 1.2)


def treino(est, b, idx, n=10, titulo="📝 <b>Treino da noite</b>", materia=None):
    ids = escolher(est, b, idx, n, materia)
    if not ids:
        enviar(est, "Você já respondeu todo o banco de questões" + (f" de {materia}" if materia else "")
               + " e não há revisão para hoje. 🎉 Peça mais questões ao Claude.")
        return 0
    from collections import Counter
    cont = Counter(idx[k]["materia"] for k in ids)
    nrev = sum(1 for k in ids if k in est["q"])
    cab = f"{titulo} · {len(ids)} questões · ~{max(5, len(ids) * 3 // 2)} min\n" + " · ".join(f"{v} {k}" for k, v in cont.items())
    if nrev:
        cab += f"\n🔁 {nrev} de revisão"
    foco = est.pop("_foco", [])
    if foco:
        d = desempenho(est, idx)
        cab += "\n\n🎯 <b>Foco no que você mais erra:</b>\n" + "\n".join(
            f"• {E(a)} ({E(m)}): {round(100 * d[(m, a)][0] / d[(m, a)][1])}% de acerto" for m, a in foco if (m, a) in d)
    # aula do dia: assunto de Português mais fraco, senão o primeiro de Português do treino
    fr_pt = [a for m, a in pontos_fracos(est, idx) if m == "Português"]
    ass = fr_pt[0] if fr_pt else next((idx[k]["assunto"] for k in ids if idx[k]["materia"] == "Português"), None)
    la = link_aula(b, ass) if ass else None
    if la:
        cab += f"\n\n🎬 <b>Aula do dia (grátis):</b> {E(la[1])} · {E(ass)}\n<a href=\"{la[0]}\">Abrir as aulas dele sobre {E(la[2])}</a>"
    enviar(est, cab + "\n\n<i>Toque na resposta: o gabarito e a explicação aparecem na hora.</i>")
    enviar_lista(est, b, idx, ids)
    pend = {v[0] for v in est["polls"].values()}
    novos_restantes = sum(1 for x in b["q"] if not x.get("leitura") and x["id"] not in est["q"] and x["id"] not in pend)
    if novos_restantes < 15 and not materia:
        enviar(est, f"ℹ️ Restam {novos_restantes} questões novas no banco. Peça ao Claude a próxima leva.")
    return len(ids)


# ------------------------------------------------------------------ estudar por matéria e assunto
import unicodedata

MATERIAS = {"Português": ["portugues", "port", "lingua portuguesa", "gramatica"],
            "Constitucional": ["constitucional", "direito constitucional", "const", "constituicao", "dc"],
            "Matemática": ["matematica", "mat", "rlm", "raciocinio logico", "raciocinio"],
            "Trânsito": ["transito", "legislacao de transito", "ctb", "codigo de transito"]}
EMOJI = {"Português": "📖", "Constitucional": "⚖️", "Matemática": "🧮", "Trânsito": "🚦"}


def sem_acento(t):
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")


SINONIMOS = {"habeas": "Remédios", "mandado": "Remédios", "injuncao": "Remédios", "inafiancavel": "Crimes inafiançáveis",
             "imprescritivel": "Crimes inafiançáveis", "hediondo": "Crimes inafiançáveis", "voto": "Direitos políticos",
             "eleicao": "Direitos políticos", "elegibilidade": "Direitos políticos", "inelegivel": "Direitos políticos",
             "limpe": "Administração pública", "servidor": "Administração pública", "concurso": "Administração pública",
             "acumulacao": "Administração pública", "policia": "Segurança pública (art. 144)", "guarda": "Segurança pública (art. 144)",
             "prf": "Segurança pública (art. 144)", "extradicao": "Nacionalidade", "naturalizado": "Nacionalidade", "nato": "Nacionalidade",
             "domicilio": "Casa e sigilo", "sigilo": "Casa e sigilo", "fundamentos": "Princípios fundamentais",
             "virgula": "Pontuação", "pronome": "Colocação pronominal", "proclise": "Colocação pronominal", "conjuncao": "Conectivos",
             "vocabulario": "Semântica", "significado": "Semântica", "texto": "Interpretação", "condicional": "Lógica",
             "negacao": "Lógica", "proposicao": "Lógica", "combinatoria": "Contagem", "anagrama": "Contagem", "percentual": "Porcentagem",
             "celular": "Infrações", "cinto": "Infrações", "capacete": "Infrações", "bafometro": "Álcool", "embriaguez": "Álcool",
             "cnh": "Habilitação", "permissao": "Habilitação", "carteira": "Habilitação", "rotatoria": "Preferência",
             "cruzamento": "Preferência", "pontos": "Pontos e suspensão", "suspensao": "Pontos e suspensão", "racha": "Crimes de trânsito"}


def achar_alvo(b, texto):
    """Lê 'constitucional remédios', 'regência', 'art 144'... Devolve (matéria, assunto, resto)."""
    t = " " + re.sub(r"[^a-z0-9 ]", " ", sem_acento(texto)) + " "
    t = re.sub(r"\s+", " ", t)
    materia = None
    for m, alias in MATERIAS.items():
        for a in sorted(alias, key=len, reverse=True):
            if f" {a} " in t:
                materia = m
                t = t.replace(f" {a} ", " ", 1)
                break
        if materia:
            break
    resto = [w for w in t.split() if len(w) >= 3 or w.isdigit()]
    if not resto:
        return materia, None, ""
    assuntos = {}
    for x in b["q"]:
        if not materia or x["materia"] == materia:
            assuntos.setdefault((x["materia"], x["assunto"]), 0)
            assuntos[(x["materia"], x["assunto"])] += 1
    def nota(k):
        alvo = sem_acento(k[1])
        n = sum(1 for w in resto if w in alvo or any(p.startswith(w[:5]) for p in alvo.split()))
        return n + sum(2 for w in resto if any(w.startswith(sn[:6]) for sn, a in SINONIMOS.items() if a == k[1]))
    melhor = max(assuntos, key=lambda k: (nota(k), assuntos[k]), default=None)
    if melhor and nota(melhor) > 0:
        return melhor[0], melhor[1], " ".join(resto)
    return materia, None, " ".join(resto)


def menu_materias(est, b, idx):
    d = desempenho(est, idx, dias=3650)
    linhas = []
    for m in MATERIAS:
        n = sum(1 for x in b["q"] if x["materia"] == m and not x.get("leitura"))
        ac = [d[k] for k in d if k[0] == m]
        a, t = sum(x[0] for x in ac), sum(x[1] for x in ac)
        pc = f" · {round(100 * a / t)}% de acerto" if t else " · ainda não estudado"
        linhas.append(f"{EMOJI[m]} <b>{m}</b> · {n} questões{pc}")
    return ("📚 <b>O que você quer estudar?</b>\n\n" + "\n".join(linhas)
            + "\n\nMande, por exemplo: <code>estudar constitucional</code>\nOu direto o assunto: <code>estudar regência</code>")


def menu_assuntos(est, b, idx, materia):
    d = desempenho(est, idx, dias=3650)
    cont = {}
    for x in b["q"]:
        if x["materia"] == materia and not x.get("leitura"):
            cont[x["assunto"]] = cont.get(x["assunto"], 0) + 1
    def chave(a):
        k = (materia, a)
        return (0, d[k][0] / d[k][1]) if k in d else (1, 0)
    linhas = []
    for a in sorted(cont, key=chave):
        k = (materia, a)
        if k in d:
            pc = round(100 * d[k][0] / d[k][1])
            sinal = "🔴" if pc < 60 else ("🟡" if pc < 80 else "🟢")
            linhas.append(f"{sinal} {E(a)} · {cont[a]} questões · {pc}%")
        else:
            linhas.append(f"⚪ {E(a)} · {cont[a]} questões · ainda não estudado")
    exemplo = sem_acento(sorted(cont, key=chave)[0]).split(" (")[0] if cont else ""
    return (f"{EMOJI.get(materia, '📚')} <b>{materia}: assuntos</b>\n\n" + "\n".join(linhas)
            + f"\n\nMande: <code>estudar {sem_acento(materia)} {E(exemplo)}</code>")


def achar_resumo(materia, assunto, resto=""):
    res = ler("resumos.json", {"r": []})["r"]
    if assunto:
        r = [x for x in res if x.get("materia") == materia and x.get("assunto") == assunto]
        if r:
            return r[0]
    if resto:
        ws = [w for w in resto.split() if len(w) >= 4]
        best = max(res, key=lambda x: sum(1 for w in ws if w in sem_acento(x["titulo"])), default=None)
        if best and any(w in sem_acento(best["titulo"]) for w in ws):
            return best
    return None


def mandar_resumo(est, r, audio=True):
    corpo = re.sub(r"^Resumo( falado)?:[^\n]*\n", "", r["texto"].strip())
    msg = f"📘 <b>Resumo: {E(r['titulo'])}</b>\n\n{E(corpo)}"
    for i in range(0, len(msg), 3900):
        enviar(est, msg[i:i + 3900])
    if audio:
        mandar_audio(est, r["titulo"], r["texto"], f"resumo-{r['id']}.mp3")


def estudar(est, b, idx, texto):
    if not re.sub(r"\W", "", texto):
        enviar(est, menu_materias(est, b, idx)); return
    materia, assunto, resto = achar_alvo(b, texto)
    if not materia and not assunto:
        enviar(est, f"Ainda não tenho <b>{E(texto.strip())}</b>. Por enquanto: Português, Constitucional, Matemática e Trânsito.\n"
                    "Mande <code>estudar</code> para ver a lista.")
        return
    if not assunto:
        if resto:
            enviar(est, f"Não achei o assunto <b>{E(resto)}</b> em {materia}. Veja a lista:")
        enviar(est, menu_assuntos(est, b, idx, materia)); return
    r = achar_resumo(materia, assunto)
    if r:
        mandar_resumo(est, r)
    pend = {p[0] for p in est["polls"].values()}
    fora = pend | set(est.get("contest", {}))
    cand = [x["id"] for x in b["q"] if x["materia"] == materia and x["assunto"] == assunto and not x.get("leitura") and x["id"] not in fora]
    cand.sort(key=lambda k: (k in est["q"], est["q"].get(k, {}).get("cx", 0), est["q"].get(k, {}).get("prox", "")))
    ids = cand[:10]
    if not ids:
        enviar(est, f"As questões de <b>{E(assunto)}</b> estão todas abertas aqui na conversa. Responda as que faltam e peça de novo.")
        return
    la = link_aula(b, assunto) if materia == "Português" else None
    extra = f"\n🎬 <a href=\"{la[0]}\">Aulas do {E(la[1])} sobre {E(la[2])}</a>" if la else ""
    enviar(est, f"📝 <b>{E(assunto)} · {len(ids)} questões</b>\nPrimeiro as que você nunca fez, depois as que errou ou está fixando." + extra)
    enviar_lista(est, b, idx, ids)


SOBRESCRITO = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def leitura(est, b, idx):
    """Leitura do dia: 1 texto com frases numeradas e 5 questões de interpretação."""
    L = b.get("leituras") or {}
    feitas = est.setdefault("leituras", [])
    prox = next((k for k in L if k not in feitas), None)
    if not prox:
        if L:
            enviar(est, "📖 As leituras do dia acabaram. Peça ao Claude a próxima leva de textos.")
        return 0
    t = L[prox]
    corpo = " ".join(f"{str(i).translate(SOBRESCRITO)}{E(f)}" for i, f in enumerate(t["frases"], 1))
    nq = [x for x in b["q"] if x.get("leitura") == prox]
    enviar(est, f"📖 <b>Leitura do dia</b> · 1 texto, {len(nq)} questões\n⏱ Meta: ler em até 4 minutos. Use o cronômetro do celular "
                "e leia o texto inteiro uma vez, sem parar, antes das questões.")
    enviar(est, f"📄 <b>{E(t['titulo'])}</b>\n\n{corpo}\n\n<i>Texto criado para o treino. Os números marcam as frases.</i>")
    for i, x in enumerate(nq, 1):
        enviar_questao(est, x, i, len(nq))
        time.sleep(0 if LOCAL else 1.2)
    feitas.append(prox)
    return len(nq)


def placar(est, idx, dias=7, titulo="📊 <b>Sua semana</b>"):
    lim = (HOJE - datetime.timedelta(days=dias - 1)).isoformat()
    L = [x for x in est["log"] if x[0] >= lim and x[1] in idx]
    if not L:
        return titulo + "\nNenhuma questão respondida no período. Hoje às 20h30 tem treino, ou mande <code>mais 10</code>."
    from collections import defaultdict
    por = defaultdict(lambda: [0, 0]); ass = defaultdict(lambda: [0, 0])
    for d, qid, ok in L:
        por[idx[qid]["materia"]][0] += ok; por[idx[qid]["materia"]][1] += 1
        k = (idx[qid]["materia"], idx[qid]["assunto"]); ass[k][0] += ok; ass[k][1] += 1
    linhas = []
    for m, (a, t) in sorted(por.items(), key=lambda kv: -kv[1][1]):
        pc = round(100 * a / t)
        linhas.append(f"{m}: <b>{pc}%</b> ({a}/{t}) {'▰' * (pc // 20)}{'▱' * (5 - pc // 20)}")
    dias_estudo = len({d for d, _, _ in L})
    fracos = [k for k, (a, t) in ass.items() if t >= 3]
    fraco = min(fracos, key=lambda k: ass[k][0] / ass[k][1]) if fracos else None
    txt = titulo + "\n" + "\n".join(linhas) + f"\nQuestões: {len(L)} · dias com treino: {dias_estudo}"
    if fraco and ass[fraco][0] / ass[fraco][1] < 0.7:
        txt += f"\n\n<b>Ponto fraco:</b> {fraco[0]} · {fraco[1]} ({round(100 * ass[fraco][0] / ass[fraco][1])}%). Ele volta mais nas revisões."
    if est.get("contest"):
        txt += "\n\n📝 <b>Questões contestadas</b> (mande ao Claude): " + ", ".join(sorted(est["contest"]))
    txt += "\n\nMande <code>mapa</code> para ver os acertos por assunto."
    return txt


# ------------------------------------------------------------------ lei seca
NOTAS = re.compile(r"\((?:[^()]*?(?:Reda[çc][ãa]o dada|Inclu[ií]d[oa]|Vide|Regulamento|Revogad[oa]|Vig[êe]ncia|Produ[çc][ãa]o de efeito|"
                   r"Acrescid|Renumerad|Express[ãa]o|Vetad|Promulga[çc]|Convers[ãa]o|ADIN|ADI )[^()]*?)\)", re.I)


def limpar_html(h):
    h = re.sub(r"(?is)<(strike|s|del)\b.*?</\1\s*>", " ", h)  # texto revogado (riscado)
    h = re.sub(r"(?is)<(script|style|head)\b.*?</\1\s*>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</p\s*>|</div\s*>|</tr\s*>", "\n", h)
    h = re.sub(r"<[^>]+>", " ", h)
    h = html.unescape(h).replace("\xa0", " ")
    h = NOTAS.sub("", h)
    h = re.sub(r"[ \t]+", " ", h)
    h = re.sub(r"\s*\n\s*", "\n", h)
    return h


def artigos(texto):
    """Separa o texto da lei em {numero: texto do artigo}."""
    partes = re.split(r"\n(?=Art\.\s*\d+(?:-[A-Z])?\s*[º°o\.]?)", "\n" + texto)
    arts = {}
    for p in partes:
        m = re.match(r"Art\.\s*(\d+(?:-[A-Z])?)", p)
        if not m:
            continue
        num = m.group(1)
        corpo = p.strip()
        if re.fullmatch(r"Art\.\s*\d+(?:-[A-Z])?\s*[º°o\.]*\s*\.?\s*", corpo) or "(VETADO)" in corpo.upper()[:40]:
            continue
        if num not in arts:  # a primeira ocorrência é a vigente (o resto já saiu com o riscado)
            arts[num] = corpo
    return arts


def baixar_lei(chave):
    if LOCAL:
        h = os.environ.get("ESTUDO_LEI_HTML", "")
    else:
        req = urllib.request.Request(LEIS[chave]["url"], headers={"User-Agent": "Mozilla/5.0 (estudo)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            bruto = r.read()
        m = re.search(rb"charset=[\"']?([\w-]+)", bruto[:3000])
        h = bruto.decode((m.group(1).decode() if m else "latin-1"), "ignore")
    arts = artigos(limpar_html(h))
    if len(arts) < 5:
        raise ValueError(f"lei {chave}: só achei {len(arts)} artigos")
    ordem = LEIS[chave]["arts"]
    if ordem:
        lista = [[str(n), arts[str(n)]] for n in ordem if str(n) in arts]
    else:
        lista = sorted(([k, v] for k, v in arts.items()), key=lambda kv: (int(re.match(r"\d+", kv[0]).group()), kv[0]))
    lista = [kv for kv in lista if not re.search(r"^\S+\s*\.?\s*\(?revogad", kv[1][len("Art. "):][:40], re.I)]
    salvar(f"leis/{chave}.json", {"fonte": LEIS[chave]["url"], "baixado": HOJE.isoformat(), "arts": lista})
    return lista


def lei(chave):
    d = ler(f"leis/{chave}.json", None)
    if d and d.get("arts"):
        return d["arts"]
    return baixar_lei(chave)


def blocos_lei(lista):
    """Junta artigos em blocos de ~PALAVRAS_POR_AUDIO; artigo longo (como o 5º) é dividido nos incisos."""
    pedacos = []
    for num, txt in lista:
        linhas = txt.split("\n")
        atual = []
        for ln in linhas:
            atual.append(ln)
            if sum(len(x.split()) for x in atual) >= PALAVRAS_POR_AUDIO * 0.9:
                pedacos.append([num, "\n".join(atual)]); atual = []
        if atual:
            pedacos.append([num, "\n".join(atual)])
    blocos, atual, n = [], [], 0
    for num, txt in pedacos:
        w = len(txt.split())
        if atual and n + w > PALAVRAS_POR_AUDIO:
            blocos.append(atual); atual, n = [], 0
        atual.append([num, txt]); n += w
    if atual:
        blocos.append(atual)
    return blocos


ROMANO = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def romano(s):
    t = 0
    for i, c in enumerate(s):
        v = ROMANO[c]
        t += -v if i + 1 < len(s) and ROMANO[s[i + 1]] > v else v
    return t


def para_fala(txt):
    txt = re.sub(r"(?m)^([IVXLC]+)\s*[-–—]\s*", lambda m: f"Inciso {romano(m.group(1))}: ", txt)
    txt = re.sub(r"(?m)^([a-z])\)\s*", r"Alínea \1: ", txt)
    txt = re.sub(r"§\s*(\d+)\s*[º°o]?", r"Parágrafo \1º", txt)
    txt = re.sub(r"\bArt\.\s*(\d+)", r"Artigo \1", txt)
    txt = re.sub(r"\bart\.\s*(\d+)", r"artigo \1", txt)
    txt = txt.replace("Parágrafo único", "Parágrafo único:")
    txt = re.sub(r"\binc\.\s*", "inciso ", txt)
    return txt


# ------------------------------------------------------------------ áudio
def falar(texto, caminho):
    """Gera o mp3. Tenta a voz neural (edge-tts) e, se falhar, a voz do Google (gTTS)."""
    if LOCAL:
        with open(caminho, "wb") as f:
            f.write(b"ID3teste")
        return "teste"
    try:
        import asyncio, edge_tts
        asyncio.run(edge_tts.Communicate(texto, VOZ, rate="+0%").save(caminho))
        if os.path.getsize(caminho) > 1000:
            return "edge"
    except Exception as e:
        FALHAS.append(f"voz neural: {str(e)[:120]}")
    try:
        from gtts import gTTS
        gTTS(texto, lang="pt", tld="com.br").save(caminho)
        return "gtts"
    except Exception as e:
        FALHAS.append(f"voz do Google: {str(e)[:120]}")
    return None


PAUSA_S = 6  # segundos para responder em voz alta


def juntar(partes, saida, pausa=PAUSA_S):
    """Junta os trechos de fala com silêncio entre eles (ffmpeg)."""
    import shutil, subprocess
    if LOCAL:
        with open(saida, "wb") as f:
            for i, ptr in enumerate(partes):
                f.write(open(ptr, "rb").read() + (b"|silencio|" if i < len(partes) - 1 else b""))
        return True
    if not shutil.which("ffmpeg"):
        return False
    pasta = os.path.dirname(saida)
    sil = os.path.join(pasta, "silencio.mp3")
    lista = os.path.join(pasta, "lista.txt")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", str(pausa),
                        "-c:a", "libmp3lame", "-b:a", "48k", sil], check=True, timeout=60)
        with open(lista, "w") as f:
            for i, ptr in enumerate(partes):
                f.write(f"file '{ptr}'\n")
                if i < len(partes) - 1:
                    f.write(f"file '{sil}'\n")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lista,
                        "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "48k", saida], check=True, timeout=300)
        return os.path.getsize(saida) > 1000
    except Exception as e:
        FALHAS.append(f"juntar áudio: {str(e)[:120]}")
        return False


def falada(x):
    """Converte uma questão Certo/Errado do banco em pergunta e resposta faladas."""
    limpa = lambda t: t.replace("×", " vezes ").replace("§", "parágrafo").replace("'", "")
    return limpa("Certo ou errado? " + x["enunciado"]), limpa(x["exp"])


def itens_orais(est, b, idx, n=12):
    contest = set(est.get("contest", {}))
    ce = lambda x: x["op"] == ["Certo", "Errado"] and not x.get("texto") and not x.get("leitura") and x["id"] not in contest
    itens = [(k,) + falada(idx[k]) for k in est["erros"] if k in idx and ce(idx[k])][:4]
    pool = [(o[0], o[3], o[4]) for o in b.get("orais", []) if o[0] not in contest]
    so_lendo = ("Pontuação", "Reescrita", "Crase", "Ortografia")  # dependem de ver o texto escrito
    banco_ce = [(x["id"],) + falada(x) for x in b["q"] if ce(x) and x["assunto"] not in so_lendo]
    misto = []  # intercala: 2 orais curtas para cada questão do banco
    for i in range(max(len(pool), len(banco_ce))):
        misto += pool[2 * i: 2 * i + 2] + banco_ce[i: i + 1]
    misto = [m for m in misto if m]
    if not misto:
        return itens
    j0 = j = est.get("oral_i", 0)
    usados = {k for k, _, _ in itens}
    while len(itens) < n and j - j0 < len(misto):
        m = misto[j % len(misto)]; j += 1
        if m[0] not in usados:
            itens.append(m); usados.add(m[0])
    est["oral_i"] = j % len(misto)
    return itens


def mandar_oral(est, titulo, itens, nome):
    tmp = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "oral")
    os.makedirs(tmp, exist_ok=True)
    falas = [f"Responda em voz alta. Depois de cada pergunta, você tem {PAUSA_S} segundos para pensar e falar a resposta. "
             f"Questão 1. {itens[0][1]}"]
    for i, (_, p, r) in enumerate(itens):
        prox = f" Questão {i + 2}. {itens[i + 1][1]}" if i + 1 < len(itens) else " Fim das perguntas. As que você errar, anote e mande ao robô."
        falas.append(f"Resposta: {r}{prox}")
    partes = []
    for i, f in enumerate(falas):
        c = os.path.join(tmp, f"o{i:02d}.mp3")
        if not falar(f, c):
            return 0
        partes.append(c)
    saida = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), nome)
    if not juntar(partes, saida):  # sem ffmpeg: um áudio só, com pausa curta falada
        texto = " ... ... Pense. ... ... ".join(falas)
        if not falar(texto, saida):
            return 0
    r = tg("sendAudio", {"chat_id": est["chat"], "title": titulo, "performer": "Estudo Concurso"}, ("audio", saida, nome))
    return 1 if r.get("ok") else 0


def mandar_audio(est, titulo, texto, nome):
    if isinstance(texto, tuple) and texto[0] == "oral":
        return mandar_oral(est, titulo, texto[1], nome)
    caminho = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), nome)
    if not falar(texto, caminho):
        return 0
    minutos = max(1, round(len(texto.split()) / 150))
    r = tg("sendAudio", {"chat_id": est["chat"], "title": titulo, "performer": "Estudo Concurso"}, ("audio", caminho, nome))
    return minutos if r.get("ok") else 0


def texto_revisao(est, idx):
    ids = [k for k in est["erros"] if k in idx][:8]
    if not ids:
        return None
    partes = ["Revisão das questões que você errou."]
    for k in ids:
        x = idx[k]
        certa = x["op"][x["c"]]
        if x["op"] == ["Certo", "Errado"]:
            partes.append(f"{x['materia']}. A afirmação era: {x['enunciado']} Gabarito: {certa}. {x['exp']}")
        else:
            partes.append(f"{x['materia']}. A pergunta era: {x['enunciado']} Resposta certa: {certa}. {x['exp']}")
    partes.append("Fim da revisão. Essas questões voltam no treino para você confirmar.")
    return "\n\n".join(partes)


def bloco_do_dia(est, chave):
    try:
        bl = blocos_lei(lei(chave))
    except Exception as e:
        FALHAS.append(f"lei seca ({LEIS[chave]['nome']}): {str(e)[:150]}")
        return None, None
    if not bl:
        return None, None
    i = est["lei"].get(chave, 0) % len(bl)
    est["lei"][chave] = i + 1
    arts = list(dict.fromkeys(a for a, _ in bl[i]))
    if len(arts) == 1:
        rot = f"art. {arts[0]}"
    elif all(re.fullmatch(r"\d+", a) for a in arts) and [int(a) for a in arts] == list(range(int(arts[0]), int(arts[0]) + len(arts))):
        rot = f"arts. {arts[0]} a {arts[-1]}"
    else:
        rot = "arts. " + ", ".join(arts[:-1]) + " e " + arts[-1]
    fala = f"Lei seca. {LEIS[chave]['nome']}, {rot}. Leitura do texto oficial.\n\n" + "\n".join(para_fala(t) for _, t in bl[i])
    return f"{LEIS[chave]['nome']}: {rot} ({i + 1}/{len(bl)})", fala


def minutos_de(f):
    if isinstance(f, tuple):
        return max(1, round(sum(len((p + " " + r).split()) / 150 + PAUSA_S / 60 for _, p, r in f[1])))
    return max(1, round(len(f.split()) / 150))


def audios(est, b, idx, sentido):
    res = ler("resumos.json", {"r": []})["r"]
    if sentido == "ida":
        r = res[est["resumo"] % len(res)] if res else None
        est["resumo_dia"] = [HOJE.isoformat(), r["id"] if r else None]
        est["resumo"] += 1
    else:
        rid = (est.get("resumo_dia") or [None, None])
        r = next((x for x in res if x["id"] == rid[1]), None) if rid[0] == HOJE.isoformat() else (res[est["resumo"] % len(res)] if res else None)
    plano = []
    tit, fala = bloco_do_dia(est, "cf" if sentido == "ida" else "ctb")
    tit2, fala2 = bloco_do_dia(est, "cf" if sentido == "ida" else "ctb")
    rev = texto_revisao(est, idx)
    orais = itens_orais(est, b, idx)
    oral = ("oral", orais) if orais else None
    if sentido == "ida":
        if tit: plano.append(("⚖️ " + tit, fala))
        if r: plano.append(("📘 " + r["titulo"], r["texto"]))
        if oral: plano.append((f"🎙 Responda em voz alta · {len(orais)} perguntas", oral))
        if rev: plano.append(("🔁 Revisão dos erros", rev))
        if tit2 and tit2 != tit: plano.append(("⚖️ " + tit2, fala2))
    else:
        if rev: plano.append(("🔁 Revisão dos erros", rev))
        if r: plano.append(("📘 " + r["titulo"] + " (de novo)", r["texto"]))
        if oral: plano.append((f"🎙 Responda em voz alta · {len(orais)} perguntas", oral))
        if tit: plano.append(("🚦 " + tit, fala))
        if tit2 and tit2 != tit: plano.append(("🚦 " + tit2, fala2))
    if not plano:
        enviar(est, "⚠️ Não consegui montar os áudios de hoje. " + E("; ".join(FALHAS)[:300]))
        return
    cab = "🚗 <b>Áudios da ida</b>" if sentido == "ida" else "🏠 <b>Áudios da volta</b>"
    total_min = sum(minutos_de(f) for _, f in plano)
    enviar(est, f"{cab} · ~{total_min} min\nSó ouvir. Nada de tela dirigindo.\n\n" + "\n".join(f"{i}. {E(t)}" for i, (t, _) in enumerate(plano, 1))
           + "\n\n<i>Dica: no Telegram dá para ouvir em 1,5x tocando na velocidade.</i>")
    for i, (t, f) in enumerate(plano, 1):
        mandar_audio(est, re.sub(r"^\W+\s*", "", t), f, f"estudo-{sentido}-{i}.mp3")


# ------------------------------------------------------------------ principal
def main():
    modo = (sys.argv[1] if len(sys.argv) > 1 else "escuta").strip().lower()
    print("Modo:", modo)
    est = estado()
    b, idx = banco()
    if not LOCAL:
        if not TOKEN:
            print("ERRO: o segredo ESTUDO_TOKEN não existe ou está vazio no GitHub (Settings › Secrets › Actions).")
            return 1
        me = tg("getMe")
        if not me.get("ok"):
            print("ERRO: o Telegram recusou o ESTUDO_TOKEN. Confira se copiou o token inteiro do bot certo.", *FALHAS)
            return 1
        print(f"Bot conectado: @{me['result'].get('username')}")
        if est.get("bot") != me["result"].get("id"):  # token de outro bot: começa do zero a leitura
            est["bot"], est["off"], est["chat"], est["polls"] = me["result"].get("id"), 0, None, {}
    wh_url = "" if LOCAL else ((tg("getWebhookInfo").get("result") or {}).get("url") or "")
    if os.environ.get("ESTUDO_WEBHOOK"):  # teste
        wh_url = os.environ["ESTUDO_WEBHOOK"]
    porteiro = wh_url.rstrip("/").endswith("/estudo")
    if wh_url and not porteiro:
        tg("deleteWebhook", {})
        print("Havia um webhook estranho neste bot: removi.")
    if porteiro:  # mensagens chegam pelo porteiro; respostas das questões, fechando enquetes antigas
        print("Resposta rápida (porteiro) ligada.")
        cmds = []
        pedido = os.environ.get("PEDIDO", "").strip()
        if modo == "pedido" and pedido:
            if not est["chat"] and re.match(r"^/?start", pedido, re.I) and os.environ.get("PEDIDO_CHAT", "").lstrip("-").isdigit():
                est["chat"] = int(os.environ["PEDIDO_CHAT"])
            cmds = [pedido]
        if est["chat"]:
            n = colher_respostas(est, idx, 3 if modo == "pedido" else 8)
            print("Respostas lidas:", n)
    else:
        cmds = ler_updates(est, idx)
    if not est["chat"]:
        print("Ainda sem conversa: abra o bot certo no Telegram, mande /start e rode de novo.", *FALHAS)
        salvar("estado.json", est)
        return 1 if modo == "inicio" else 0
    if modo == "inicio":
        cmds = [c for c in cmds if c.lower().lstrip("/") != "start"]
        enviar(est, "✅ <b>Robô de estudo conectado.</b>\n\n" + AJUDA)
        tratar_comandos(est, cmds, b, idx)
        treino(est, b, idx, 3, titulo="🎯 <b>Amostra</b>")
    else:
        tratar_comandos(est, cmds, b, idx)
        if modo in ("ida", "volta") and not em_pausa(est):
            audios(est, b, idx, modo)
        elif modo == "noite" and not em_pausa(est):
            if HOJE.weekday() == 6:
                enviar(est, placar(est, idx))
            leitura(est, b, idx)
            treino(est, b, idx, 10)
    if FALHAS:
        print("FALHAS:", *FALHAS, sep="\n- ")
        if modo != "escuta":
            enviar(est, "🛠 <i>Aviso técnico:</i> " + E("; ".join(FALHAS)[:400]))
    salvar("estado.json", est)
    return 0


if __name__ == "__main__":
    sys.exit(main())
