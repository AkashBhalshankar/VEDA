# {{name}}

FastAPI service generated with the AIDLC kit (blueprint: python-fastapi-api).

```bash
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --reload      # http://localhost:8000/health
pytest -q
```
Configuration: environment variables, see `.env.example`. Container: `docker build -t {{name}} . && docker run -p 8000:8000 {{name}}`.
