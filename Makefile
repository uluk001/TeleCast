SHELL := /bin/sh

.PHONY: up down logs ps build restart collector llm auth logfile logs-bot logs-collector logs-llm logs-scheduler logs-auth
logfile:
	tail -n 200 ./data/logs/app.log

logs-bot:
	tail -n 200 ./data/logs/app.log

logs-collector:
	tail -n 200 ./data/logs/collector.log

logs-llm:
	tail -n 200 ./data/logs/llm.log

logs-scheduler:
	tail -n 200 ./data/logs/scheduler.log

logs-auth:
	tail -n 200 ./data/logs/auth.log

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f --tail=200

ps:
	docker compose ps

build:
	docker compose build

restart:
	docker compose restart

collector:
	docker compose run --rm bot python -m telecast.collector.app

llm:
	docker compose run --rm bot python -m telecast.llm.processor

auth:
	docker compose build auth
	docker compose run --rm auth
