import json
import unittest
from unittest.mock import patch

from busca_ppc import candidatos, preparar_trechos
from rag_ppc import consultar, ordenar, RECUSA, suficiente
from resposta_estruturada import BaseDisciplinas, resolver_continuacao, responder_estruturado


class EvidenciaTest(unittest.TestCase):
    def setUp(self):
        self.base = BaseDisciplinas()
        for nome, pre in [("Oficina I", ""), ("Oficina II", "Oficina I"), ("Projeto", "Oficina II")]:
            self.base._adicionar(dict(curso="x", disciplina=nome, prereq=pre, tipo="disciplina",
                                      periodo=3, ch=30, total=50, apcc=20, cr=2))
        self.hist = [dict(role="user", content="Qual o pré-requisito de Oficina II?"),
                     dict(role="assistant", content="Oficina I.")]

    def perguntar(self, q, textos=(), memoria=()):
        return consultar(q, memoria, self.base, "x", "r1", False,
                         lambda _: (list(textos), []), "http://localhost", "teste")

    def test_ambiguo_inclui_pedido_e_resposta(self):
        texto, d = self.perguntar("E qual a carga horária dessa disciplina?", memoria=self.hist)
        self.assertIn("Oficina I**", texto)
        self.assertIn("Oficina II**", texto)
        self.assertEqual(d["caminho"], "esclarecimento")

    def test_mudanca_ausente_e_explicita(self):
        texto, d = self.perguntar("Qual a carga horária de Zoologia?", memoria=self.hist)
        self.assertIn("matriz", texto)
        self.assertNotIn("Oficina", texto)
        self.assertFalse(d["contexto"])
        texto, d = self.perguntar("Qual a carga horária de Projeto?", memoria=self.hist)
        self.assertIn("50h", texto)
        self.assertEqual(d["entidade"], "Projeto")
        self.assertEqual(d["revisao"], "r1")

    def test_cadeia_sem_confundir_numerais(self):
        texto, _ = self.perguntar("Qual a cadeia de pré-requisitos de Projeto?")
        self.assertIn("**Oficina II** — Oficina I", texto)
        self.assertIn("**Oficina I** — sem requisitos informados", texto)

    def test_sem_total_nao_inventar(self):
        self.base._adicionar(dict(curso="x", disciplina="Astrofísica", ch=20))
        self.assertIsNone(responder_estruturado("Qual a carga horária de Astrofísica?", self.base, "x"))

    def test_numeros_fora_da_relacao(self):
        self.assertFalse(suficiente("quantas horas de estagio?", "Curso com 180 horas.\nEstágio sem carga indicada."))
        self.assertFalse(suficiente("percentual dos egressos", "5 0% dos egressos"))
        self.assertFalse(suficiente("salario dos egressos em 2025", "Salário dos egressos em 1998."))
        self.assertFalse(ordenar("Qual a carga horária de estágio?", ["180 horas de atividades.\nEstágio"], []))

    def test_tcc_e_curso_distintos(self):
        a = "Objetivo do TCC\nO TCC tem como objetivo geral elaborar um trabalho científico original."
        b = "Objetivos do curso\nO curso tem como objetivo geral formar educadores para a educação básica."
        itens = ordenar("Objetivo geral do curso?", [a,b], [a])
        self.assertIn("educadores", itens[0]["texto"])
        self.assertNotIn("TCC", str(itens))

    def test_adjacencia_lista_sem_repetir(self):
        t = "Perfil do egresso\nFormação artística.\fPerfil do egresso\nPrática profissional.\f3. Estágio\nOutras regras."
        textos = candidatos("Qual o perfil do egresso?", preparar_trechos(t))
        self.assertEqual(len(textos), 1)
        self.assertIn("Prática profissional", textos[0])
        self.assertNotIn("Estágio", textos[0])

    @patch("rag_ppc.selecionar", return_value=1)
    def test_lista_apos_limite_antigo_e_sem_historico(self, mock):
        t = "Introdução. " * 70 + "Possui campus nos municípios de Alfa, Beta e Gama."
        texto, d = self.perguntar("Em quais municípios há campi?", [t], self.hist)
        self.assertIn("Alfa, Beta e Gama", texto)
        self.assertNotIn("Oficina", d["prompt"])
        self.assertIn("pontos", d["fragmentos"][0])
        self.assertIn("recuperacao", d)
        self.assertIn("geracao", d)

    @patch("rag_ppc.selecionar", return_value=99)
    def test_indice_inventado(self, mock):
        texto, d = self.perguntar("Qual o perfil do egresso?", ["Perfil do egresso\nFormação crítica."])
        self.assertEqual(texto, RECUSA)
        self.assertTrue(d["motivo"])

    @patch("rag_ppc.requests.post")
    def test_instrucao_livre_nao_vaza(self, post):
        post.return_value.__enter__.return_value.iter_lines.return_value = [
            json.dumps(dict(response='{"fonte":1,"texto":"85%"}', done=True)).encode()]
        with self.assertRaises(ValueError):
            self.perguntar("Qual o perfil do egresso?", ["Perfil do egresso\nFormação crítica."])

    def test_prazo_nao_e_carga(self):
        self.assertFalse(ordenar("Quantas horas de TCC?", ["Avisar a banca de TCC com 24 horas de antecedência."], []))

    def test_lista_explicita(self):
        t = "Habilidades gerais\nCompetências e habilidades comuns\n1. Ler\n2. Escrever\n3. Pesquisar"
        texto, d = self.perguntar("Liste duas habilidades comuns", [t])
        self.assertEqual(d["caminho"], "lista")
        self.assertIn("Escrever", texto)
        self.assertNotIn("Pesquisar", texto)

    def test_escolha_reaplica_intencao_somente_no_turno_seguinte(self):
        pergunta = "E qual é a carga horária dessa disciplina?"
        aviso, _ = self.perguntar(pergunta, memoria=self.hist)
        memoria = self.hist + [dict(role="user", content=pergunta), dict(role="assistant", content=aviso)]
        resposta, d = self.perguntar("Oficina II.", memoria=memoria)
        self.assertEqual(resposta, "A carga horária total de **Oficina II** é de **50h**.")
        self.assertEqual(d["caminho"], "direto")
        self.assertIn("2 créditos", self.perguntar("Quantos créditos tem Oficina I?", memoria=memoria)[0])
        self.assertEqual(self.perguntar("Projeto", memoria=memoria)[0], RECUSA)
        self.assertEqual(self.perguntar("Oficina II", memoria=())[0], RECUSA)
        memoria.extend([dict(role="user", content="Oficina II."), dict(role="assistant", content=resposta)])
        self.assertEqual(self.perguntar("Oficina I", memoria=memoria)[0], RECUSA)

    def test_escolha_preserva_teoria_e_creditos(self):
        for pergunta, valor in [("Qual a carga horária teórica dessa disciplina?", "30h"),
                                ("Quantos créditos tem Oficina?", "2 créditos")]:
            with self.subTest(pergunta=pergunta):
                aviso, _ = self.perguntar(pergunta, memoria=self.hist)
                memoria = [dict(role="user", content=pergunta), dict(role="assistant", content=aviso)]
                self.assertIn(valor, self.perguntar("Oficina I", memoria=memoria)[0])

    def test_cabecalho_incompativel_nas_duas_buscas(self):
        ficha = "CURSO: LICENCIATURA EM COMPUTAÇÃO\n" + "Oficina de algoritmos.\n" * 12
        textos = candidatos("Oficina", preparar_trechos(ficha))
        self.assertTrue(textos)
        self.assertFalse(ordenar("Oficina", textos, [ficha], "Computação — Bacharelado"))
        self.assertTrue(ordenar("Oficina", textos, [ficha], "Computação — Licenciatura"))
        self.assertTrue(ordenar("Oficina", ["Oficina compartilhada com a Licenciatura."], [], "Bacharelado"))

    def test_perfil_revisao_conferida(self):
        from pathlib import Path
        from rag_ppc import apresentar_perfil
        import re
        arquivo = Path(__file__).resolve().parents[1] / "avaliacao/final.json"
        caso = next(d for d in json.loads(arquivo.read_text()) if d["id"] == 6)
        bruto = caso["contexto"][caso["fonte"] - 1]
        texto = apresentar_perfil(bruto, "ciencia_computacao", caso["revisao"])
        self.assertNotIn("Perfil do egresso", texto)
        self.assertIn("espírito científico", texto)
        self.assertIn("tornando-se sujeitos", texto)
        self.assertIn("para problemas complexos", texto)
        self.assertEqual(re.findall(r"^(\d+)\. ", texto, re.M), list("1234567"))
        self.assertIn("cien tífico", apresentar_perfil(bruto, "ciencia_computacao", "outra"))
        self.assertIn("cien tífico", apresentar_perfil(bruto, "outro", caso["revisao"]))
        self.assertEqual(apresentar_perfil("5 0% e 3.140 horas", "x", "r"), "5 0% e 3.140 horas")
