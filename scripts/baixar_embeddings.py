from sentence_transformers import SentenceTransformer

print("Preparando modelo de embeddings...")

modelo = SentenceTransformer(
    "BAAI/bge-m3",
    device="cpu"
)

print("Modelo de embeddings disponivel!")
