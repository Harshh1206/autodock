from fastapi import FastAPI

app = FastAPI(title="AutoDOCK sample")


@app.get("/")
def root() -> dict:
    return {"status": "ok"}


@app.get("/health")
def health() -> dict:
    return {"status": "healthy"}
