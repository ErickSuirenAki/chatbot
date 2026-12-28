"""Aplicação Streamlit independente, sem rotas no chatbot público."""
import base64
from io import BytesIO
import json
import os

import streamlit as st

import admin_dados as auth
from admin_documentos import texto_pagina
from admin_servico import executar

from datetime import datetime
from zoneinfo import ZoneInfo
import difflib
import painel_matrizes
from qualidade_textual import alertas


def local(data):
    return datetime.fromisoformat(data).astimezone(ZoneInfo("America/Porto_Velho")).strftime("%d/%m/%Y %H:%M:%S") if data else "—"


ROTULOS = {"nao_publicado":"Não publicado","legado":"Publicado (legado)", "publicado":"Publicado",
           "desativado":"Desativado","executando":"Em processamento","concluída":"Concluído",
           "cancelada":"Cancelado","interrompida":"Interrompido","falha":"Falha","fila":"Na fila",
           "extrair":"Extração", "refazer":"Reprocessamento", "corrigir":"Correção",
           "diagnosticar":"Diagnóstico", "indexar":"Indexação", "pesquisavel":"Pesquisável",
           "aprovada":"Aprovada", "rejeitada":"Rejeitada", "rascunho":"Rascunho",
           "auto":"Automático","sempre":"Sempre","nunca":"Nunca", "ocr":"OCR", "nativo":"Nativo"}


def rotulo(valor):
    return ROTULOS.get(valor, valor.replace("_", " ").capitalize()) if valor else "—"


def tabela(linhas):
    titulos = {"id":"Identificador","usuario":"Administrador", "operacao":"Operação", "revisao":"Revisão",
               "data":"Data local", "inicio":"Início", "fim":"Fim", "criada":"Criação", "decisao":"Decisão",
               "pagina":"Página", "nome":"Curso", "modo":"Modo de OCR", "acao":"Operação"}
    saida = []
    for linha in linhas:
        item = {}
        for k, v in linha.items():
            if k in ("selo","sha","cancelar","progresso","origem"):
                continue
            if k in ("inicio","fim","criada","data"):
                v = local(v)
            if k in ("estado","operacao","tipo","acao","decisao","modo"):
                v = rotulo(v)
            if k in ("revisao", "documento") and v:
                v = v[:12]
            item[titulos.get(k, k.capitalize())] = v
        saida.append(item)
    if saida:
        st.dataframe(saida, hide_index=True, width="stretch")
    else:
        st.caption("Nenhum registro disponível.")


def confianca(p):
    return f"{p['confianca_ocr']:.1%}".replace(".", ",") if "confianca_ocr" in p else "Não informada"


def editar_pagina(t, r, p):
    numero = p["pagina"]
    chave = f"{t['id']}_{numero}"
    atual = texto_pagina(r, p)
    bruto = p.get("bruto", {}).get("texto", atual)
    for aviso in alertas(atual):
        st.text(aviso)
    if p["tipo"] == "branca":
        st.caption("Página classificada como branca.")
        return
    texto = st.text_area("Texto para conferência", atual, height=350, key="texto_"+chave)
    with st.expander("Comparar com a extração original", expanded=texto != bruto):
        st.code(bruto, language=None, wrap_lines=True)
        if texto != bruto:
            diferencas = difflib.unified_diff(bruto.splitlines(), texto.splitlines(), "Original", "Editado", lineterm="")
            st.code("\n".join(diferencas), language="diff", wrap_lines=True)
    motivo = st.text_input("Justificativa da correção ou conferência", key="motivo_"+chave)
    salvar = st.button("Salvar página como rascunho e marcar como revisada")
    restaurar = False
    if atual != bruto:
        aceite = st.checkbox("Restaurar o texto bruto em uma nova versão", key="rest_"+chave)
        restaurar = st.button("Restaurar original", disabled=not aceite)
    if salvar or restaurar:
        nova = api("corrigir", tarefa=t["id"], pagina=numero, texto=texto, motivo=motivo, restaurar=restaurar)
        st.session_state.proxima = nova
        st.session_state[f"pagina_{nova}"] = numero
        sucesso(f"Versão {nova} salva. Confira as páginas e aprove o novo texto.")


st.set_page_config(page_title="UNIR • Administração de PPCs", page_icon=":material/school:", layout="wide")
st.markdown("""<style>
[data-testid="stSidebar"] {background:#edf4ff;color:#153963}
[data-testid="stMetric"] {border:1px solid #cddcef;border-top:4px solid #1764ae;
padding:.9rem;border-radius:.65rem;background:#f5f9ff;color:#143a69}
h1,h2,h3 {color:#14477d}
.stMainBlockContainer {padding-top:3rem;max-width:1400px}
</style>""", unsafe_allow_html=True)
auth.iniciar()


def login():
    st.title("Administração de PPCs")
    st.caption("Universidade Federal de Rondônia • Acesso restrito")
    with st.form("login", clear_on_submit=True):
        nome = st.text_input("Usuário", max_chars=120)
        senha = st.text_input("Senha", type="password", max_chars=256)
        if st.form_submit_button("Entrar", type="primary"):
            try:
                st.session_state.token = auth.autenticar(nome, senha)
            except PermissionError as erro:
                st.error(str(erro))
            else:
                st.rerun()
    st.stop()


def api(acao, **args):
    return executar(st.session_state.token, acao, **args)


def sucesso(mensagem):
    st.session_state.aviso = mensagem
    st.rerun()


def visualizar(sha, numero):
    # Imagem inline na sessão autorizada, sem rota pública de download.
    dados = BytesIO()
    api("previa", sha=sha, numero=numero).save(dados, format="PNG")
    imagem = base64.b64encode(dados.getvalue()).decode()
    st.markdown(f'<img alt="Página {numero}" width="100%" src="data:image/png;base64,{imagem}">',
                unsafe_allow_html=True)


def selecionar_curso(cursos):
    return st.selectbox("Curso e versão", list(cursos),
                        format_func=lambda k: f"{cursos[k]['nome']} · {k}")


def visao(resumo):
    st.caption("Situação atual do catálogo e da fila de processamento")
    for i, (nome, valor) in enumerate(resumo["contagens"].items()):
        if i % 3 == 0:
            colunas = st.columns(3)
        colunas[i % 3].metric(nome, valor)
    st.subheader("Atividade recente")
    tabela(resumo["tarefas"][:6])
    st.caption("Cada ficha associa um curso a um escopo de um PDF. Revisões inéditas nunca foram publicadas.")


def cadastro(resumo):
    st.subheader("1 · Documento original")
    with st.form("envio", clear_on_submit=True):
        pdf = st.file_uploader("Arquivo PDF", type=["pdf"], max_upload_size=int(os.getenv("PPC_MAX_MB", "100")))
        if st.form_submit_button("Validar e guardar PDF"):
            if not pdf:
                st.warning("Escolha o arquivo.")
                return
            r = api("upload", nome=pdf.name, conteudo=pdf.getvalue())
            st.session_state.arquivo = r["sha"]
            sucesso("PDF já armazenado. Você pode reutilizá-lo." if r["duplicado"] else "PDF validado e armazenado.")
    arquivos = {d["sha"]: d for d in resumo["documentos"]}
    if not arquivos:
        return
    sha = st.selectbox("Documento para este cadastro", list(arquivos), key="arquivo",
                       format_func=lambda k: f"{k[:16]} · {arquivos[k]['total']} páginas · {local(arquivos[k]['criado'])}")
    total = arquivos[sha]["total"]
    st.caption(f"SHA-256 · {sha}")
    esq, direita = st.columns([1, 1.2])
    with direita:
        numero = st.number_input("Prévia da página original", 1, total, key=f"previa_{sha}")
        visualizar(sha, numero)
    with esq:
        st.subheader("2 · Curso e páginas")
        atualizar = st.radio("Operação", ["Novo curso ou versão independente", "Atualizar curso existente"]) == "Atualizar curso existente"
        if atualizar:
            curso = selecionar_curso(resumo["cursos"])
            st.info("A publicação futura substituirá a versão ativa deste identificador. Para manter duas versões visíveis, use outro identificador.")
        else:
            curso = st.text_input("Identificador interno", placeholder="exemplo_licenciatura_2025")
        inteiro = st.checkbox("O PDF inteiro pertence a este curso", value=False)
        selecao = "todas" if inteiro else st.text_input("Páginas em ordem crescente", placeholder="1-12, 18, 21-45")
        with st.form(f"cadastro_{sha}_{curso}_{selecao}"):
            campos = dict(nome=st.text_input("Nome do curso"), campus=st.text_input("Campus"),
                          modalidade=st.selectbox("Modalidade", ["Presencial", "A distância", "Semipresencial", "Híbrida"]),
                          grau=st.text_input("Grau acadêmico (opcional)"), versao=st.text_input("Ano ou versão do PPC"),
                          observacoes=st.text_area("Observações internas"))
            aceite = st.checkbox("Conferi o curso e confirmo que a seleção constitui o PPC completo.")
            if st.form_submit_button("Salvar cadastro", type="primary"):
                if not aceite:
                    st.warning("Confirme a seleção documental.")
                    return
                ident = api("cadastrar", curso=curso, sha=sha, selecao=selecao, campos=campos, atualizar=atualizar)
                sucesso(f"Ficha {ident} salva. Inicie o diagnóstico em Gerenciamento de cursos.")


def cursos(resumo):
    busca = st.text_input("Filtrar por campus, nome ou identificador").casefold()
    itens = {k: v for k, v in resumo["cursos"].items() if busca in str(v).casefold()}
    tabela(itens.values())
    if not itens:
        return
    curso = selecionar_curso(itens)
    fichas = {f["id"]: f for f in resumo["fichas"] if f["curso"] == curso}
    if not fichas:
        st.info("Sem ficha administrativa. Para atualizar, use Cadastro de PPCs. Publicações existentes estão em Revisões e publicações.")
        return
    ident = st.selectbox("Ficha documental", list(fichas),
                         format_func=lambda k: f"#{k} · {json.loads(fichas[k]['dados'])['nome']} · {local(fichas[k]['criado'])}")
    f = fichas[ident]
    dados = json.loads(f["dados"])
    st.subheader(dados["nome"])
    st.text(dados["observacoes"] or "Sem observações administrativas.")
    st.caption(f"{len(json.loads(f['paginas']))} páginas selecionadas")
    with st.expander("Identificação técnica"):
        st.text(f"PDF {f['sha']}\nPáginas originais {f['paginas']}")
    modo = st.selectbox("Reconhecimento de texto", ["auto", "sempre", "nunca"],
                        format_func={"auto":"Automático", "sempre":"Sempre executar OCR", "nunca":"Não executar OCR"}.get)
    st.caption("Refazer processa todo o escopo sem usar o cache. A nova extração exige outra aprovação.")
    for coluna, (tipo, titulo) in zip(st.columns(3), [("diagnosticar","Diagnosticar"), ("extrair","Extrair conteúdo"), ("refazer","Refazer extração")]):
        if coluna.button(titulo, width="stretch"):
            job = api("enfileirar", ficha=ident, tipo=tipo, modo=modo)
            sucesso(f"Tarefa {job} enviada. Acompanhe em Processamentos.")


def revisar(t, r):
    diag = r.get("diagnostico", r)
    st.subheader("Diagnóstico por página")
    st.write("Classificação do escopo", rotulo(diag["classificacao"]))
    st.caption(" · ".join(f"{rotulo(k)} ({v})" for k,v in diag["contagem"].items()))
    paginas = {p["pagina"]: p for p in diag["paginas"]}
    forcar = [n for n,p in paginas.items() if p["tipo"] in ("digitalizado", "insuficiente")]
    st.caption(f"OCR recomendado em {len(forcar)} páginas. O documento misto combina páginas nativas e digitalizadas.")
    st.dataframe([{"Página original": n, "Tipo":rotulo(p["tipo"]), "Método":rotulo(p.get("metodo")),
                   "Confiança OCR":confianca(p), "Tabelas":p.get("tabelas"), "Falha":"Sim" if p.get("falha") else "Não",
                   "Conferência":"Revisada" if p.get("revisada") or t["decisao"] == "aprovada" else "Pendente",
                   "Alertas textuais":len(alertas(texto_pagina(r,p))) if "resumo" in r else None}
                  for n,p in paginas.items()], hide_index=True, width="stretch")
    with st.expander("Diagnóstico técnico"):
        st.json(diag, expanded=False)
    if "resumo" not in r:
        return
    st.subheader("Conferência da extração")
    s = r["resumo"]
    st.write(f"{s['caracteres']} caracteres · {s['fragmentos']} fragmentos · {s['tabelas']} tabelas · {s['segundos']} segundos")
    st.warning("Confiança do OCR não comprova precisão. Confira códigos, cargas horárias, pré-requisitos e células. Nenhuma tabela torna-se matriz validada automaticamente.")
    with st.expander("Avisos da extração bruta"):
        for aviso in r["avisos"]:
            st.text(aviso)
    with st.expander("Histórico de correções desta ficha"):
        tabela(api("edicoes", ficha=t["ficha"]))
    n = st.selectbox("Página original", list(paginas), key=f"pagina_{t['id']}")
    p = paginas[n]
    a, b = st.columns(2)
    with a:
        visualizar(t["sha"], n)
    with b:
        st.write("Tabelas reconhecidas", p.get("tabelas", 0))
        st.write("Confiança do OCR original", confianca(p))
        editar_pagina(t, r, p)
    with st.expander("Reprocessar páginas específicas"):
        st.caption("Repete o mesmo modo de OCR nestas páginas. Gera um relatório completo para nova aprovação.")
        selecao = st.text_input("Páginas a repetir", str(n), key=f"repetir_{t['id']}_{n}")
        repetir = st.checkbox("Autorizo repetir as páginas revisadas selecionadas e preservar as correções na versão anterior.")
        if st.button("Solicitar reprocessamento"):
            job = api("enfileirar", ficha=t["ficha"], tipo="refazer", origem=t["id"], selecao=selecao, confirmar=repetir)
            st.session_state.proxima = job
            sucesso(f"Tarefa {job} na fila.")
    if not t["decisao"]:
        aceite = st.checkbox("Conferi o texto, as tabelas e todas as páginas selecionadas.", key=f"aceite_{t['id']}")
        aprovar, rejeitar = st.columns(2)
        if aprovar.button("Aprovar extração", disabled=not aceite, type="primary"):
            api("aprovar", tarefa=t["id"])
            sucesso("Extração aprovada. A indexação pode ser iniciada.")
        rejeitar_confirmado = st.checkbox("Confirmo a rejeição desta versão", key=f"rejeitar_{t['id']}")
        if rejeitar.button("Rejeitar extração", disabled=not rejeitar_confirmado):
            api("rejeitar", tarefa=t["id"])
            sucesso("Extração rejeitada. Revise o cadastro ou refaça a extração.")
    elif t["decisao"] == "aprovada":
        st.success("Extração aprovada")
        m = api("matriz", ficha=t["ficha"])
        st.info(f"Matriz {m['id']} · {rotulo(m['estado'])}" if m["id"] else "Indexação somente com o texto aprovado.")
        if st.button("Indexar este curso", disabled=m["estado"] == "rascunho", type="primary"):
            job = api("enfileirar", ficha=t["ficha"], tipo="indexar", origem=t["id"], versao=m["id"])
            st.session_state.proxima = job
            sucesso(f"Indexação {job} na fila. A publicação continuará manual.")
    else:
        st.warning("Extração rejeitada. Crie uma nova versão corrigindo uma página ou refazendo a extração.")


def processamentos(resumo):
    tarefas = {t["id"]: t for t in resumo["tarefas"]}
    if not tarefas:
        st.info("Inicie o diagnóstico ou a extração em Gerenciamento de cursos.")
        return
    tabela(tarefas.values())
    if "proxima" in st.session_state:
        st.session_state.acompanhar = st.session_state.pop("proxima")
    ident = st.selectbox("Acompanhar tarefa", list(tarefas), key="acompanhar",
                         format_func=lambda k: f"#{k} · {tarefas[k]['curso']} · {rotulo(tarefas[k]['tipo'])} · {rotulo(tarefas[k]['estado'])}")
    t = tarefas[ident]
    r, logs = api("acompanhar", tarefa=ident)
    st.caption(f"Ficha {t['ficha']} · OCR {rotulo(t['modo'])} · {local(t['criada'])}")
    with st.expander("Detalhes técnicos da tarefa"):
        st.json(t)
    st.text(t["progresso"] or rotulo(t["estado"]))
    if t["erro"]:
        st.error({"RuntimeError": "Não foi possível concluir esta etapa. Confira o PDF, os modelos e o registro da tarefa.",
                  "ValueError": "Documento, escopo ou dados inconsistentes. Confira o cadastro.",
                  "MemoryError": "Memória insuficiente durante o processamento."}.get(t["erro"], "Processamento interrompido. Confira o diagnóstico."))
    with st.expander("Últimos registros"):
        tabela(logs)
    if t["estado"] in ("executando", "fila"):
        if st.button("Cancelar tarefa", disabled=bool(t["cancelar"])):
            api("cancelar", tarefa=ident)
            sucesso("Cancelamento solicitado. Uma etapa em execução pode precisar terminar.")
    elif t["estado"] != "concluída":
        confirmar = not (t["tipo"] == "refazer" and t["origem"]) or st.checkbox("Confirmo repetir a seleção de páginas anterior.")
        if st.button("Tentar novamente", disabled=not confirmar):
            job = api("repetir", tarefa=ident, confirmar=True)
            sucesso(f"Nova tarefa {job} na fila.")
    elif r and t["tipo"] == "indexar":
        st.success(f"Revisão validada com {r['quantidade']} fragmentos. Publicação manual.")
        st.code(t["revisao"])
        st.write(f"{r['qualidade']['fragmentos']} fragmentos do PDF · Matriz {r['entradas'].get('matriz_id', 'ausente')}")
        with st.expander("Relatório técnico"):
            st.json(r["qualidade"])
    elif r:
        revisar(t, r)


def publicacoes(resumo):
    curso = selecionar_curso(resumo["cursos"])
    atual = resumo["cursos"][curso]
    st.write("Estado atual", rotulo(atual["estado"]))
    if atual["revisao"]:
        st.code(atual["revisao"])
    revisoes, eventos = api("revisoes", curso=curso)
    anteriores = {e["publicacao"]["revisao"] for e in eventos if e["publicacao"]}
    opcoes = {}
    if revisoes:
        opcoes["publicar"] = "Reativar com revisão" if atual["estado"] == "desativado" else "Publicar"
    if anteriores:
        opcoes["reverter"] = "Reverter"
    if atual["estado"] in ("publicado", "legado"):
        opcoes["desativar"] = "Desativar"
    elif atual["estado"] == "desativado" and not anteriores:
        opcoes["reativar_legado"] = "Reativar curso legado"
    if opcoes:
        acao = st.radio("Operação pública", list(opcoes), format_func=opcoes.get, horizontal=True)
        rev = None
        if acao in ("publicar", "reverter"):
            candidatas = [r for r in revisoes if acao == "publicar" or r in anteriores]
            rev = st.selectbox("Revisão", candidatas)
            for t in resumo["tarefas"]:
                if t["revisao"] == rev:
                    st.caption(f"Ficha {t['ficha']} · Texto {t['origem']} · Matriz {t['matriz'] or 'ausente'} · Indexação {t['id']} · {local(t['fim'])}")
                    break
        with st.form(f"confirmar_{curso}_{acao}_{rev}_{atual['revisao']}"):
            confirmar = st.checkbox(f"Confirmo a operação “{opcoes[acao]}” para {curso} no chatbot público.")
            if st.form_submit_button("Aplicar alteração", type="primary"):
                api(acao, curso=curso, revisao=rev, confirmar=confirmar)
                sucesso("Catálogo atualizado.")
    else:
        st.info("Nenhuma revisão disponível.")
    st.subheader("Histórico de publicações")
    tabela([dict(data=e["data"], acao=e["acao"], revisao=(e["publicacao"] or {}).get("revisao")) for e in eventos])
    with st.expander("Manifesto técnico"):
        st.json(eventos, expanded=False)


def logout():
    try:
        auth.sair(st.session_state.token)
    except PermissionError:
        pass
    st.session_state.clear()


@st.fragment(run_every=60)
def verificar_sessao():
    # A verificação automática não renova a inatividade.
    try:
        with auth.conexao() as db:
            auth.autorizar(db, st.session_state.get("token"), renovar=False)
    except PermissionError:
        st.session_state.clear()
        st.rerun()


def painel():
    if not st.session_state.get("token"):
        login()
    verificar_sessao()
    resumo = api("resumo")
    abas = {"Visão geral": visao, "Gerenciamento de cursos": cursos, "Cadastro de PPCs": cadastro,
            "Matrizes curriculares": lambda r: painel_matrizes.exibir(r, api, sucesso, tabela),
            "Processamentos": processamentos, "Revisões e publicações": publicacoes,
            "Histórico de operações": lambda _: tabela(api("historico"))}
    st.sidebar.title("UNIR • PPCs")
    st.sidebar.caption("Administração documental · Horário de Porto Velho")
    aba = st.sidebar.radio("Navegação", list(abas))
    st.sidebar.button("Atualizar dados", width="stretch")
    st.sidebar.button("Encerrar sessão", width="stretch", on_click=logout)
    st.title(aba)
    if aviso := st.session_state.pop("aviso", None):
        st.success(aviso)
    abas[aba](resumo)


try:
    painel()
except PermissionError:
    st.session_state.clear()
    st.rerun()
except ValueError as erro:
    st.text(str(erro))
