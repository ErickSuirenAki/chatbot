"""Teste da interface com dependências pesadas simuladas; exige Streamlit."""
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

try:
    from streamlit.testing.v1 import AppTest
    import requests
except ImportError:
    AppTest = None


class BancoSimulado:
    def __init__(self, **kwargs):
        pass

    def get(self, **kwargs):
        return {'ids': ['teste']}

    def as_retriever(self, **kwargs):
        return self

    def invoke(self, pergunta):
        return [types.SimpleNamespace(page_content='O curso forma professores.', metadata={'source': 'ppc.pdf'})]


@unittest.skipIf(AppTest is None, 'Streamlit não instalado neste interpretador')
class InterfaceTest(unittest.TestCase):
    def setUp(self):
        # Estes testes simulam o banco legado, mesmo com publicações locais ativas.
        from publicacoes_ppc import LEGADOS
        self.enterContext(patch("publicacoes_ppc.catalogo", return_value=LEGADOS))

    def test_consulta_e_falha_ollama(self):
        chroma = types.ModuleType('langchain_chroma')
        chroma.Chroma = BancoSimulado
        embeddings = types.ModuleType('langchain_huggingface')
        embeddings.HuggingFaceEmbeddings = lambda **kwargs: object()
        with tempfile.TemporaryDirectory() as pasta:
            (Path(pasta) / 'chroma.sqlite3').touch()
            with patch.dict(sys.modules, {'langchain_chroma': chroma, 'langchain_huggingface': embeddings}), patch('banco_utils.caminho_banco', return_value=Path(pasta)):
                app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'appOllamaLocal.py'), default_timeout=15).run()
                self.assertFalse(app.exception)
                with patch('requests.post') as ollama:
                    app.chat_input[0].set_value('Qual pré-requisito de programação pra dispositivos móveis?').run()
                    self.assertFalse(app.exception)
                    app.chat_input[0].set_value('e pra cursar essa dai?').run()
                    self.assertFalse(app.exception)
                    historico = app.session_state['todas_conversas']['ciencia_computacao']
                    resposta = next(iter(historico.values()))['mensagens'][-1]['content']
                    self.assertIn('Para cursar **Programação Orientada a Objetos**', resposta)
                    self.assertIn('**Programação I**', resposta)
                    self.assertNotIn('Tecnologias de Ensino', resposta)
                    for pergunta in [
                        'e qual a carga horária dessa?',
                        'ela é importante pra fazer quais disciplinas?',
                        'ela tranca quais disciplinas?',
                        'quais disciplinas nao posso fazer se reprovei nela',
                    ]:
                        app.chat_input[0].set_value(pergunta).run()
                        self.assertFalse(app.exception)
                    resposta = next(iter(app.session_state['todas_conversas']['ciencia_computacao'].values()))['mensagens'][-1]['content']
                    for disciplina in ['Programação II', 'Estrutura de Dados I', 'Programação Orientada a Objetos', 'Cálculo Numérico']:
                        self.assertIn(f'**{disciplina}**', resposta)
                    self.assertNotIn('100h', resposta)
                    app.chat_input[0].set_value('Qual é a carga horária total do curso?').run()
                    self.assertTrue(any('4.360 horas' in item.value for item in app.markdown))
                    ollama.assert_not_called()
                app.sidebar.selectbox(key='curso').select('Pedagogia — Licenciatura — Ji-Paraná — PPC 2018').run()
                app.chat_input[0].set_value('Quantas horas teóricas tem Metodologia da Pesquisa Científica?').run()
                self.assertFalse(app.exception)
                self.assertTrue(any('60h' in item.value for item in app.markdown))
                with patch('requests.post', side_effect=requests.ConnectionError('offline')):
                    app.chat_input[0].set_value('Qual o objetivo do curso?').run()
                self.assertFalse(app.exception)
                self.assertTrue(app.error)
                self.assertIn('tente novamente', app.error[0].value)
                self.assertFalse(app.expander)
                conversa = next(iter(app.session_state['todas_conversas']['pedagogia'].values()))
                resposta = conversa['mensagens'][-1]
                self.assertEqual(resposta['role'], 'assistant')
                self.assertTrue(resposta['trechos_ppc'])
                self.assertTrue(resposta['erro_geracao'])
                (Path(pasta) / 'chroma.sqlite3').unlink()
                app.chat_input[0].set_value('Quantas horas teóricas tem Metodologia da Pesquisa Científica?').run()
                self.assertFalse(app.exception)
                self.assertIn('60h', conversa['mensagens'][-1]['content'])
                app.sidebar.selectbox(key='campus').select('Ariquemes').run()
                self.assertFalse(app.exception)
                self.assertTrue(all('Ariquemes' in nome for nome in app.sidebar.selectbox(key='curso').options))
                # Outra sessão não recebe as conversas da primeira.
                outra = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'appOllamaLocal.py'), default_timeout=15).run()
                self.assertFalse(outra.exception)
                for conversas in outra.session_state['todas_conversas'].values():
                    self.assertTrue(all(not c['mensagens'] for c in conversas.values()))

    def preparar_app(self, textos):
        for alvo, resultado in [
            ('busca_ppc.ler_ppc', []),
            ('busca_ppc.preparar_trechos', []),
            ('banco_utils.caminho_banco', Path('/banco-inexistente')),
        ]:
            self.enterContext(patch(alvo, return_value=resultado))
        self.busca = self.enterContext(patch('busca_ppc.buscar_trechos', return_value=textos))
        self.post = self.enterContext(patch('requests.post'))
        self.linhas = self.post.return_value.__enter__.return_value.iter_lines
        self.app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'appOllamaLocal.py'),
                                     default_timeout=15).run()
        self.assertFalse(self.app.exception)

    def perguntar(self, pergunta='Qual o objetivo do curso?'):
        self.app.chat_input[0].set_value(pergunta).run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.app.status)
        estado = self.app.session_state
        return estado['todas_conversas'][estado['curso_atual']][estado['conversa_ativa_id']]['mensagens']

    def test_sobrecarga_e_outra_sessao(self):
        self.preparar_app(["Objetivo geral do curso " + "formar profissionais " * 12])
        self.post.return_value.__enter__.return_value.status_code = 503
        resposta = self.perguntar()[-1]
        self.assertIn("ocupado", resposta["content"])
        self.assertNotIn("Não encontrei", resposta["content"])
        outra = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'appOllamaLocal.py'),
                                  default_timeout=15).run()
        outra.chat_input[0].set_value("Qual a carga horária de Programação II?").run()
        self.assertNotIn("ocupado", str(outra.session_state["todas_conversas"]))
        self.assertNotIn("Programação II", str(self.app.session_state["todas_conversas"]))

    def test_fluxo_stream_contexto_e_exportacao(self):
        import streamlit as st
        from streamlit.runtime.scriptrunner_utils.script_run_context import ScriptRunContext

        fonte = "Objetivo geral do curso " + "formar profissionais " * 32 + "para a região."
        self.preparar_app([fonte, fonte, "Outra seção"])
        eventos = []
        enviar = ScriptRunContext.enqueue

        # AppTest guarda só a tela final. Observe também os estados intermediários.
        def observar(ctx, msg):
            bloco = msg.delta.add_block.expandable
            texto = msg.delta.new_element.markdown.body
            if bloco.label or texto:
                eventos.append((tuple(msg.metadata.delta_path), bloco.label or texto))
            return enviar(ctx, msg)

        self.linhas.return_value = [
            b'{"thinking":"privado"}', json.dumps({"response": '{"fonte":'}).encode(),
            b'{"response":"1}"}', b'{"done":true}'
        ]
        with patch.object(ScriptRunContext, 'enqueue', observar), patch.object(
            st.sidebar, 'download_button', wraps=st.sidebar.download_button
        ) as exportar:
            mensagens = self.perguntar()
        textos = [texto for _, texto in eventos]
        inicio = textos.index('Consultando o PPC do curso...')
        self.assertEqual(textos[inicio:], [
            'Consultando o PPC do curso...', 'Elaborando resposta...',
            *(fonte[:i].strip() for i in range(120, len(fonte), 120)), fonte
        ])
        self.assertEqual(len({p for p, _ in eventos[inicio:inicio+4]}), 1)
        trechos = [fonte]
        self.assertEqual(mensagens[-1], {'role': 'assistant', 'content': fonte, 'trechos_ppc': trechos})
        self.assertEqual(len(mensagens), 2)
        prompt = self.post.call_args.kwargs['json']['prompt']
        self.assertIn('Trechos do PPC:\n[1] ' + fonte, prompt)
        self.assertFalse(self.app.expander)
        self.assertFalse(self.app.text)
        self.assertEqual(json.loads(exportar.call_args.kwargs['data']), self.app.session_state['todas_conversas'])
        self.busca.return_value = ['Outro trecho']
        self.perguntar('Qual o endereço do curso?')
        self.assertNotIn(fonte, self.post.call_args.kwargs['json']['prompt'])

    def test_sem_contexto_e_direta(self):
        self.preparar_app([])
        self.perguntar('Qual é a carga horária total do curso?')
        self.busca.assert_not_called()
        mensagens = self.perguntar()
        self.assertIn('informações suficientes', mensagens[-1]['content'])
        self.assertFalse(self.app.expander)
        self.post.assert_not_called()

    def test_falha_consulta(self):
        self.preparar_app([])
        self.busca.side_effect = RuntimeError('índice indisponível')
        with self.assertLogs(level='ERROR'):
            resposta = self.perguntar()[-1]
        self.assertIn('Não foi possível consultar', resposta['content'])
        self.assertFalse(self.app.expander)
        self.post.assert_not_called()

    def test_falhas_stream(self):
        self.preparar_app(['Documento'])
        for linhas in [[b'{"response":" ","done":true}'], [b'{"response":"inacabada"}'],
                       [b'{"error":"erro"}'], [b'{"response":42}'], requests.Timeout()]:
            with self.subTest(linhas=linhas):
                self.linhas.side_effect = linhas if isinstance(linhas, Exception) else None
                self.linhas.return_value = linhas
                with self.assertLogs(level='ERROR'):
                    resposta = self.perguntar()[-1]
                self.assertTrue(resposta['erro_geracao'])
                self.assertEqual(resposta['content'], self.app.error[-1].value)
                self.assertNotIn('inacabada', str(resposta))
                self.assertFalse(any('inacabada' in m.value for m in self.app.markdown))
                self.assertFalse(self.app.expander)
                self.assertNotIn('Documento', self.app.error[-1].value)

    def test_historico_antigo_e_alternancia(self):
        self.preparar_app(['Objetivo do curso — formar docentes.'])
        self.linhas.return_value = [json.dumps({"response": '{"fonte":1}', "done": True}).encode()]
        mensagens = self.perguntar()
        mensagens.append({'role': 'assistant', 'content': 'Mensagem antiga'})
        app = self.app.run()
        self.assertTrue(any(m.value == 'Mensagem antiga' for m in app.markdown))
        self.assertFalse(app.expander)
        primeira = app.session_state['conversa_ativa_id']
        curso = app.sidebar.selectbox(key='curso').value
        app.sidebar.button[0].click().run()
        self.assertFalse(app.expander)
        app.sidebar.radio[0].set_value(primeira).run()
        self.assertFalse(app.expander)
        self.assertTrue(any(m.value == 'Objetivo do curso — formar docentes.' for m in app.markdown))
        app.sidebar.selectbox(key='curso').select('Pedagogia — Licenciatura — Ji-Paraná — PPC 2018').run()
        self.assertFalse(app.expander)
        app.sidebar.selectbox(key='curso').select(curso).run()
        self.assertFalse(app.expander)
        self.assertTrue(any(m.value == 'Objetivo do curso — formar docentes.' for m in app.markdown))
        self.post.assert_called_once()

    def test_programacao_apos_esclarecimento(self):
        self.preparar_app([])
        self.perguntar("Qual é o pré-requisito de Programação II?")
        aviso = self.perguntar("E qual é a carga horária dessa disciplina?")[-1]["content"]
        self.assertIn("**Programação I**", aviso)
        self.assertIn("**Programação II**", aviso)
        resposta = self.perguntar("Programação II.")[-1]["content"]
        self.assertEqual(resposta, "A carga horária total de **Programação II** é de **100h**.")
        self.post.assert_not_called()
        self.busca.assert_not_called()
