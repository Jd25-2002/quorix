.PHONY: test run health flutter-check

test:
	cd backend && PYTHONPATH=. .venv/bin/pytest -v

run:
	cd backend && PYTHONPATH=. .venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

health:
	curl -s http://127.0.0.1:8000/api/v1/health && echo ""

flutter-check:
	command -v flutter && flutter --version || echo "Flutter no está instalado en este equipo."
