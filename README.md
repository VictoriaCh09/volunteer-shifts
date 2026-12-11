# Волонтёрские смены

Веб-приложение для небольшого мероприятия. Организатор создаёт смены и видит,
сколько волонтёров записалось. Волонтёр описывает пожелания на русском языке,
получает варианты и подтверждает запись. Стек — Python 3.12, Flask, SQLite,
HTML/CSS, Waitress, Docker Compose и GitHub Actions.

[Отчёт по практической работе (PDF)](report/Volunteer_Shifts_report.pdf).

## Быстрый запуск на Windows в PowerShell

Выполняй команды из папки с этим README.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:LLM_MODE = "demo"
.\.venv\Scripts\waitress-serve.exe --listen=127.0.0.1:8000 --call app:create_app
```

Открой http://localhost:8000. Логины: `volunteer`, `volunteer2`, `organizer`.
Пароль для всех в учебной базе: `volunteer-demo`. Данные сохраняются в
`data/volunteers.db`. В деморежиме под полем указан один запрос, для которого
приложение использует заранее подготовленный ответ. Расписание, запись и отмена
работают с реальной SQLite. Остановить сервер можно сочетанием Ctrl+C.

## Запуск с настоящей моделью через Ollama

Установи [Ollama](https://ollama.com/download) из официального источника и
запусти его. В PowerShell выполни команды:

```powershell
ollama pull qwen2.5:1.5b
$env:LLM_MODE = "api"
$env:LLM_BASE_URL = "http://127.0.0.1:11434/v1"
$env:LLM_MODEL = "qwen2.5:1.5b"
.\.venv\Scripts\waitress-serve.exe --listen=127.0.0.1:8000 --call app:create_app
```

Тестовый запрос: «Я свободна после 14:00, хочу помогать гостям, желательно в
помещении». Для отдельного процесса Flask Ollama должен продолжать работать.
Облачный OpenAI-совместимый API тоже можно передать как `LLM_BASE_URL` и
`LLM_MODEL`. Если провайдер требует ключ, передай `LLM_API_KEY` через окружение.
Используется `/chat/completions` с JSON-режимом. Рассчитано на провайдера, который
поддерживает этот режим.

В отчёте зафиксирован запуск реальной Qwen2.5 1.5B Instruct GGUF через
llama.cpp. Инструкция с Ollama показывает альтернативный локальный запуск.

## Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up --build -d
docker compose ps
docker compose logs app
Invoke-RestMethod http://localhost:8000/health
```

Браузер: http://localhost:8000. Именованный том хранит базу между перезапусками.
`docker compose down` останавливает сервис и сохраняет том.

Для реальной модели внутри Docker измени `.env`: `LLM_MODE=api`. При Ollama на
хосте под Docker Desktop используй `LLM_BASE_URL=http://host.docker.internal:11434/v1`
и `LLM_MODEL=qwen2.5:1.5b`. Внешний сервер модели должен быть доступен контейнеру.
После правок заново выполни `docker compose up -d`.

Учебный режим предназначен для локального запуска. Для внешнего размещения
нужны HTTPS, `APP_DEMO=0`, случайный `SECRET_KEY`, `COOKIE_SECURE=1` и отдельные
`ORGANIZER_PASSWORD`, `VOLUNTEER_PASSWORD`, `VOLUNTEER2_PASSWORD` перед начальной
инициализацией новой базы. Смена переменных после инициализации пароли в базе
не меняет. Конфигурация Compose привязывает порт к локальному компьютеру.

## Тесты, GitHub Actions и релиз

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Помести содержимое этой папки в **свой** репозиторий GitHub. Проверь, что скрытая
папка `.github` загрузилась. Workflow `.github/workflows/ci.yml` на push или PR
устанавливает зависимости, выполняет тесты, собирает образ и проверяет контейнер
через `/health`. Тег формата `v1.0.0` дополнительно сохраняет образ в архив
Actions. Архив можно скачать, загрузить командой `docker load -i имя.tar.gz`
и запустить. Автоматического размещения на внешнем сервере нет.

Для публикации через Git в новом пустом репозитории:

```powershell
git init -b main
git add .
git commit -m "Initial volunteer shifts application"
git remote add origin https://github.com/ТВОЙ-ЛОГИН/volunteer-shifts.git
git push -u origin main
```

Проверь вкладку **Actions**. Для релиза выпусти тег после успешного CI:

```powershell
git tag v1.0.0
git push origin v1.0.0
```

## Структура

| Файл | Назначение |
|---|---|
| `app.py` | Вход, расписание, панель организатора, запись и отмена |
| `llm.py` | Системный промпт, вызов модели, проверка и сортировка |
| `schema.sql` | Пользователи, смены, записи |
| `templates/`, `static/` | Экраны и стили |
| `tests/test_app.py` | 13 автоматических проверок |
| `Dockerfile`, `compose.yaml` | Сборка, запуск и хранение данных |
| `.github/workflows/ci.yml` | Сборка, проверки и упаковка образа при выпуске |

Поддерживаемые задачи — работа с гостями, подготовка площадки, логистика. Смена
должна начаться и закончиться в один день. Модель обрабатывает пожелания о
времени, задаче и месте, а подтверждение и проверка доступности идут через сервер.
