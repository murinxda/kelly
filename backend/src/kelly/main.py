from fastapi import FastAPI

app = FastAPI(title="Kelly")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
