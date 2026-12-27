"""Aplicação Streamlit independente, sem rotas no chatbot público."""
import base64
from io import BytesIO
import json
import os

import streamlit as st

import admin_dados as auth
from admin_documentos import texto_pagina
from admin_servico import executar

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
        nome = st.text_input("Usuário")
        senha = st.text_input("Senha", type="password")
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
    st.dataframe(resumo["tarefas"][:6], hide_index=True, width="stretch")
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
                       format_func=lambda k: f"{k[:16]} · {arquivos[k]['total']} páginas · {arquivos[k]['criado']}")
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
    st.dataframe(list(itens.values()), hide_index=True, width="stretch")
    if not itens:
        return
    curso = selecionar_curso(itens)
    fichas = {f["id"]: f for f in resumo["fichas"] if f["curso"] == curso}
    if not fichas:
        st.info("Sem ficha administrativa. Para atualizar, use Cadastro de PPCs. Publicações existentes estão em Revisões e publicações.")
        return
    ident = st.selectbox("Ficha documental", list(fichas),
                         format_func=lambda k: f"#{k} · {json.loads(fichas[k]['dados'])['nome']} · {fichas[k]['criado']}")
    f = fichas[ident]
    st.json(json.loads(f["dados"]))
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
    st.write("Classificação do escopo", diag["classificacao"])
    st.write(diag["contagem"])
    paginas = {p["pagina"]: p for p in diag["paginas"]}
    forcar = [n for n,p in paginas.items() if p["tipo"] in ("digitalizado", "insuficiente")]
    st.caption(f"OCR recomendado em {len(forcar)} páginas. O documento misto combina páginas nativas e digitalizadas.")
    st.dataframe(list(paginas.values()), hide_index=True, width="stretch")
    if "resumo" not in r:
        return
    st.subheader("Conferência da extração")
    s = r["resumo"]
    st.write(f"{s['caracteres']} caracteres · {s['fragmentos']} fragmentos · {s['tabelas']} tabelas · {s['segundos']} segundos")
    st.warning("Confiança do OCR não comprova precisão. Confira códigos, cargas horárias, pré-requisitos e células. Nenhuma tabela torna-se matriz validada automaticamente.")
    for aviso in r["avisos"]:
        st.text(aviso)
    n = st.selectbox("Página original", list(paginas), key=f"pagina_{t['id']}")
    p = paginas[n]
    a, b = st.columns(2)
    with a:
        visualizar(t["sha"], n)
    with b:
        st.write("Tabelas reconhecidas", p.get("tabelas", 0))
        st.write("Confiança OCR", p.get("confianca_ocr", "Não informada"))
        st.code(texto_pagina(r, p) or "Sem texto", language=None, wrap_lines=True)
    with st.expander("Reprocessar páginas específicas"):
        st.caption("Repete o mesmo modo de OCR nestas páginas. Gera um relatório completo para nova aprovação.")
        selecao = st.text_input("Páginas a repetir", str(n), key=f"repetir_{t['id']}_{n}")
        if st.button("Solicitar reprocessamento"):
            job = api("enfileirar", ficha=t["ficha"], tipo="refazer", origem=t["id"], selecao=selecao)
            sucesso(f"Tarefa {job} na fila.")
    if not t["decisao"]:
        aceite = st.checkbox("Conferi o texto, as tabelas e todas as páginas selecionadas.", key=f"aceite_{t['id']}")
        aprovar, rejeitar = st.columns(2)
        if aprovar.button("Aprovar extração", disabled=not aceite, type="primary"):
            api("aprovar", tarefa=t["id"])
            sucesso("Extração aprovada. A indexação pode ser iniciada.")
        if rejeitar.button("Rejeitar extração"):
            api("rejeitar", tarefa=t["id"])
            sucesso("Extração rejeitada. Revise o cadastro ou refaça a extração.")
    elif t["decisao"] == "aprovada":
        st.success("Extração aprovada")
        if st.button("Indexar este curso", type="primary"):
            job = api("enfileirar", ficha=t["ficha"], tipo="indexar", origem=t["id"])
            sucesso(f"Indexação {job} na fila. A publicação continuará manual.")
    else:
        st.warning("Extração rejeitada.")


def processamentos(resumo):
    tarefas = {t["id"]: t for t in resumo["tarefas"]}
    if not tarefas:
        st.info("Inicie o diagnóstico ou a extração em Gerenciamento de cursos.")
        return
    st.dataframe(list(tarefas.values()), hide_index=True, width="stretch")
    ident = st.selectbox("Acompanhar tarefa", list(tarefas),
                         format_func=lambda k: f"#{k} · {tarefas[k]['curso']} · {tarefas[k]['tipo']} · {tarefas[k]['estado']}")
    t = tarefas[ident]
    r, logs = api("acompanhar", tarefa=ident)
    st.caption(f"Ficha {t['ficha']} · PDF {t['sha']} · OCR {t['modo']}")
    st.write(t["progresso"] or t["estado"])
    if t["erro"]:
        st.error(t["erro"])
    with st.expander("Últimos registros"):
        st.dataframe(logs, hide_index=True, width="stretch")
    if t["estado"] in ("executando", "fila"):
        if st.button("Cancelar tarefa", disabled=bool(t["cancelar"])):
            api("cancelar", tarefa=ident)
            sucesso("Cancelamento solicitado. Uma etapa em execução pode precisar terminar.")
    elif t["estado"] != "concluída":
        if st.button("Tentar novamente"):
            job = api("repetir", tarefa=ident)
            sucesso(f"Nova tarefa {job} na fila.")
    elif r and t["tipo"] == "indexar":
        st.success(f"Revisão validada com {r['quantidade']} fragmentos. Publicação manual.")
        st.code(t["revisao"])
        st.json(r["qualidade"])
    elif r:
        revisar(t, r)


def publicacoes(resumo):
    curso = selecionar_curso(resumo["cursos"])
    atual = resumo["cursos"][curso]
    st.write("Estado atual", atual["estado"])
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
                    st.caption(f"Ficha {t['ficha']} · Indexação {t['id']} · {t['fim']}")
                    break
        with st.form(f"confirmar_{curso}_{acao}_{rev}_{atual['revisao']}"):
            confirmar = st.checkbox(f"Confirmo a operação “{opcoes[acao]}” para {curso} no chatbot público.")
            if st.form_submit_button("Aplicar alteração", type="primary"):
                api(acao, curso=curso, revisao=rev, confirmar=confirmar)
                sucesso("Catálogo atualizado.")
    else:
        st.info("Nenhuma revisão disponível.")
    st.subheader("Histórico de publicações")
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
            "Processamentos": processamentos, "Revisões e publicações": publicacoes,
            "Histórico de operações": lambda _: st.dataframe(api("historico"), hide_index=True, width="stretch")}
    st.sidebar.title("UNIR • PPCs")
    st.sidebar.caption("Administração documental")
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
    st.error(str(erro))
