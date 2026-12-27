# Extração de PPCs com Docling e RapidOCR

## Preparação

Use o ambiente virtual do projeto e as versões em `requirements.txt`.
O backend escolhido é ONNX Runtime em CPU. A configuração usa duas threads
de inferência, lotes unitários, TableFormer em modo preciso, correspondência
de células e classificação de orientação de linhas. O Docling renderiza as
regiões para RapidOCR em escala 3 (216 dpi). O modelo PP-OCRv6 small é
multilíngue. A lista de idiomas é pt/en e o seletor interno de reconhecimento
é pt. O alias latin do Docling falha com RapidOCR 3.9.2 e PP-OCRv6.

No Linux, mantenha libgl1, libglib2.0-0 e libgomp1, já presentes no Dockerfile.
Os pesos de layout e de tabelas usam o cache do Hugging Face. O RapidOCR
verifica os pesos ONNX e reutiliza arquivos válidos. Por padrão usa o
diretório de modelos do pacote local. Para escolher um caminho persistente
e gravável, configure `PPC_OCR_MODELOS` antes da primeira execução.
O Dockerfile usa `/app/cache_ppcs/modelos-rapidocr`, no volume de cache
existente. Um diretório vazio exige acesso inicial aos modelos. Em ambiente
offline, provisione os três arquivos ONNX da versão fixada e o cache Docling
antes da extração. Confira a [licença do RapidOCR](https://github.com/RapidAI/RapidOCR/blob/main/LICENSE)
e [as obrigações de redistribuição dos modelos](https://github.com/RapidAI/RapidOCR/blob/main/python/MODEL_LICENSES.md).

## Diagnóstico e comparação de uma página

Execute a partir da raiz do projeto. A pasta de resultados é nova a cada teste.
O diagnóstico usa PDFium, sem carregar modelos. O intervalo é inclusivo e
começa em 1. A extração mantém o original intacto.

```bash
source venv/bin/activate
pdf='pendencia/Porto Velho/Ciencias_sociais_licenciatura/ppc.pdf'
resultados=$(mktemp -d)
echo "$resultados"
python processar_pdf.py --diagnosticar --pdf "$pdf" --saida "$resultados/diagnostico.json"
for modo in nunca auto sempre; do
  python processar_pdf.py --extrair --pdf "$pdf" --paginas 133 \
    --ocr "$modo" --sem-cache --saida "$resultados/$modo.json"
done
python -m json.tool --no-ensure-ascii "$resultados/auto.json"
```

O modo auto preserva páginas nativas adequadas. Sempre força OCR em cada
página com conteúdo. Nunca avisa e marca falha nas páginas que exigem OCR.
Os intervalos servem para inspeção. Uma amostra pode retornar um relatório
com falhas. Confira `resumo.falhas` e `avisos`. Para o documento completo,
omita `--paginas`. Falhas de qualidade nesse caso resultam em código de saída
de erro. Os modos diagnóstico e extração também aceitam `--curso ID` em
lugar de `--pdf`. A saída é criada exclusivamente em arquivo novo.

A classificação usa caracteres alfanuméricos, caracteres de substituição
e controle, fragmentação de palavras, repetições, imagens e uma miniatura
em cinza nas páginas sem texto ou com imagem e pouco texto. A área de imagens
é uma estimativa por soma dos retângulos. Uma capa curta pode ser válida.
Uma página sem texto com menos de 0,04% dos pixels abaixo do nível 225 na
miniatura é candidata a branca. Uma página com imagem dominante, pouco
texto e tinta relevante é candidata a extração insuficiente. São heurísticas
que precisam de calibração local. Não aplicamos binarização, remoção de ruído
ou correção de inclinação indiscriminada. Rotação declarada no PDF e orientação
de linhas não cobrem todas as fotos de lado ou inclinadas.

A revisão exige todas as páginas contabilizadas, pelo menos 60 caracteres
alfanuméricos no conjunto e nenhuma falha. A verificação rejeita, entre
outros casos, marcadores sem texto, perda acentuada de texto nativo, saída
OCR com menos de 8 caracteres alfanuméricos e confiança disponível abaixo
de 0,5. Confiança abaixo de 0,8 gera aviso. A média fornecida pelo Docling
não mede acurácia. Um erro de execução interrompe a extração e identifica a
página. A revisão ativa permanece acessível.

## Avaliação humana

Use execuções separadas com `--sem-cache`. Registre a máquina, concorrência,
versões e condições de aquecimento. O tempo em segundos inclui diagnóstico
e inicialização dos modelos. O pico em KiB é o máximo do processo no Linux
até o fim da extração. Em um cache reutilizado esses valores descrevem a
execução original. O relatório informa o Markdown, intervalos de caracteres
por página [início, fim), tabelas detectadas, fragmentos e avisos.

Prepare uma transcrição manual independente da mesma página em UTF-8.
Compare as mesmas regiões na mesma ordem, com uma convenção consistente
para títulos, quebras de linha e tabelas. O script aceita relatórios JSON
ou texto simples. Para medir só o texto, retire a marcação das hipóteses
com a mesma regra antes da comparação.

```bash
python avaliar_ocr.py referencia_manual.txt "$resultados/nunca.json" "$resultados/auto.json"
```

CER e WER são distâncias de edição por caractere ou por palavra divididas
pelo comprimento da referência. O script normaliza Unicode em NFC, descarta
espaço externo e separa palavras por espaços em branco. Mantém caixa, acentos
e pontuação. Não use uma hipótese OCR para gerar a referência.

Compare também a quantidade de tabelas com o original e confira manualmente
cada cabeçalho, coluna, linha, código, total, crédito e pré-requisito. Registre
omissões, colunas deslocadas e números divergentes. Não publique se houver
dúvidas. O Markdown reconhecido nunca gera automaticamente `tabela.py`.
A busca RAG pode, ainda assim, citar texto incorreto presente no OCR.

## Cadastro posterior e indexação individual

Após confirmar a identidade do curso e a versão no original, defina um ID
estável e uma versão conferida. O exemplo referencia o PDF local sem movê-lo.
O diretório pendencia é ignorado pelo Docker e pelo Git. Em outra instalação,
disponibilize o PDF no caminho cadastrado ou coloque uma cópia em
`cursos/<id>/ppc.pdf` e ajuste o cadastro antes do uso.

```bash
id=ciencias_sociais_licenciatura_porto_velho_digitalizado
read -r -p 'Versão curricular conferida no documento: ' versao
python - "$id" "$pdf" "$versao" <<'PY'
from pathlib import Path
import json, sys
from extracao_ppc import sha_pdf
from indexacao_ppc import validar_curso
curso, arquivo, versao = sys.argv[1:]
validar_curso(curso)
if not versao.strip():
    raise SystemExit("Informe a versão conferida.")
dados = dict(nome="Ciências Sociais — Licenciatura", campus="Porto Velho",
             versao=versao, arquivo_pdf=arquivo, pdf_sha256=sha_pdf(arquivo))
pasta = Path("cursos") / curso
pasta.mkdir()
with (pasta / "curso.json").open("x", encoding="utf8") as f:
    json.dump(dados, f, ensure_ascii=False, indent=2)
PY
python processar_pdf.py --validar --curso "$id"
python processar_pdf.py --extrair --curso "$id" --ocr auto --saida "$resultados/completo.json"
```

Depois de conferir o relatório completo e a correspondência com o PDF, execute
separadamente a indexação e a listagem. Só essa indexação usa o BGE-M3.

```bash
python processar_pdf.py --curso "$id" --ocr auto
python administrar_ppcs.py listar --curso "$id"
```

As revisões v1 continuam consultáveis. Uma indexação nova usa v2 e outra
identidade, inclusive para cursos legados. O cache em `cache_ppcs/extracao/`
separa intervalos, PDF, modos, versões e parâmetros. A consulta publicada
continua lendo os fragmentos selados. Os caches Markdown antigos continuam
disponíveis para consultas legadas. A publicação continua manual.
