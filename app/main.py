
from pathlib import Path
from dotenv import load_dotenv

# Загружаем .env до импорта database и models
BASE = Path(__file__).resolve().parent
load_dotenv(BASE.parent / ".env", override=True)

import csv
import io
import os
import secrets
from datetime import date
from urllib.parse import urlencode

import httpx

from fastapi import (
    FastAPI,
    Request,
    Depends,
    Form,
    UploadFile,
    File,
    HTTPException,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from sqlalchemy.orm import Session
from sqlalchemy import select

from starlette.middleware.sessions import SessionMiddleware

from .database import Base, engine, get_db
from .models import Server, Metric


# Создание таблиц базы данных
Base.metadata.create_all(bind=engine)


# Инициализация приложения
app = FastAPI(
    title="DiscordAnalytics",
    version="1.0.0",
)

app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv(
        "SESSION_SECRET",
        "dev-only-change-this-secret",
    ),
)

app.mount(
    "/static",
    StaticFiles(directory=BASE / "static"),
    name="static",
)

templates = Jinja2Templates(
    directory=BASE / "templates",
)


# Ограничения CSV
MAX_CSV_SIZE = 5 * 1024 * 1024  # 5 МБ
MAX_CSV_ROWS = 10000


# Проверка работоспособности
@app.get("/health")
def health():
    return {
        "status": "ok",
        "app": "DiscordAnalytics",
    }


# Главная страница
@app.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    db: Session = Depends(get_db),
):
    servers = db.scalars(
        select(Server).order_by(Server.name)
    ).all()
    discord_user = request.session.get("user")
    print("DISCORD USER:", discord_user)

    selected_raw = request.query_params.get("server")

    try:
        selected_id = int(selected_raw) if selected_raw else None
    except (ValueError, TypeError):
        selected_id = None

    selected = (
        db.get(Server, selected_id)
        if selected_id
        else (servers[0] if servers else None)
    )

    if selected:
        metrics = db.scalars(
            select(Metric)
            .where(Metric.server_id == selected.id)
            .order_by(Metric.recorded_on)
        ).all()
    else:
        metrics = []

    totals = {
        "members": metrics[-1].members if metrics else 0,
        "messages": sum(m.messages for m in metrics),
        "active": metrics[-1].active_users if metrics else 0,
    }

    chart = {
        "labels": [
            m.recorded_on.isoformat()
            for m in metrics
        ],
        "messages": [
            m.messages
            for m in metrics
        ],
        "members": [
            m.members
            for m in metrics
        ],
        "active": [
            m.active_users
            for m in metrics
        ],
    }

    discord_ready = bool(
        os.getenv("DISCORD_CLIENT_ID")
        and os.getenv("DISCORD_CLIENT_SECRET")
    )

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "servers": servers,
            "selected": selected,
            "metrics": metrics,
            "totals": totals,
            "chart": chart,
            "discord_ready": discord_ready,
            "today": date.today().isoformat(),
        },
    )


# Начало авторизации Discord OAuth2
@app.get("/auth/discord")
def discord_login(request: Request):
    client_id = os.getenv("DISCORD_CLIENT_ID")

    redirect_uri = os.getenv(
        "DISCORD_REDIRECT_URI",
        "http://localhost:8000/auth/discord/callback",
    )

    if not client_id:
        return RedirectResponse(
            "/?notice=oauth_not_configured",
            status_code=303,
        )

    state = secrets.token_urlsafe(24)
    request.session["oauth_state"] = state

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
    }

    discord_url = (
        "https://discord.com/oauth2/authorize?"
        + urlencode(params)
    )

    return RedirectResponse(
        discord_url,
        status_code=303,
    )


# Обработка ответа Discord OAuth2
@app.get("/auth/discord/callback")
async def discord_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    db: Session = Depends(get_db),
):
    saved_state = request.session.pop("oauth_state", None)

    if (
        not code
        or not state
        or state != saved_state
    ):
        raise HTTPException(
            status_code=400,
            detail="Некорректный OAuth2 state. Повторите вход.",
        )

    client_id = os.getenv("DISCORD_CLIENT_ID")
    client_secret = os.getenv("DISCORD_CLIENT_SECRET")

    redirect_uri = os.getenv(
        "DISCORD_REDIRECT_URI",
        "http://localhost:8000/auth/discord/callback",
    )

    if not client_id or not client_secret:
        raise HTTPException(
            status_code=503,
            detail="Discord OAuth2 не настроен",
        )

    try:
        async with httpx.AsyncClient(timeout=15) as client:

            # Получаем токен
            token_response = await client.post(
                "https://discord.com/api/oauth2/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )

            token_response.raise_for_status()

            token_data = token_response.json()
            access_token = token_data["access_token"]

            headers = {
                "Authorization": f"Bearer {access_token}",
            }

            # Получаем профиль пользователя
            profile_response = await client.get(
                "https://discord.com/api/users/@me",
                headers=headers,
            )

            profile_response.raise_for_status()
            profile = profile_response.json()

            # Получаем список серверов пользователя
            guilds_response = await client.get(
                "https://discord.com/api/users/@me/guilds?with_counts=true",
                headers=headers,
            )

            guilds_response.raise_for_status()
            guilds = guilds_response.json()

            if not isinstance(guilds, list):
                raise ValueError("Некорректный ответ Discord API")

    except (
        httpx.HTTPError,
        KeyError,
        ValueError,
    ):
        raise HTTPException(
            status_code=502,
            detail="Не удалось получить данные от Discord. Попробуйте позже.",
        )

    username = (
        profile.get("global_name")
        or profile.get("username")
        or "Discord User"
    )

    request.session["user"] = {
        "id": profile["id"],
        "username": username,
    }

    # Сохраняем доступные пользователю серверы
    for guild in guilds:
        row = db.scalar(
            select(Server).where(
                Server.discord_id == guild["id"]
            )
        )

        if row is None:
            row = Server(
                discord_id=guild["id"],
                name=guild["name"],
                owner_name=username,
            )
            db.add(row)
        else:
            row.name = guild["name"]

    db.commit()

    return RedirectResponse(
        "/",
        status_code=303,
    )


# Добавление сервера вручную
@app.post("/servers")
def add_server(
    name: str = Form(...),
    db: Session = Depends(get_db),
):
    name = name.strip()

    if not name or len(name) > 120:
        raise HTTPException(
            status_code=400,
            detail="Название должно содержать от 1 до 120 символов",
        )

    server = Server(
        discord_id="local-" + secrets.token_hex(8),
        name=name,
    )

    db.add(server)
    db.commit()

    return RedirectResponse(
        "/",
        status_code=303,
    )


# Добавление показателей вручную
@app.post("/metrics")
def add_metric(
    server_id: int = Form(...),
    recorded_on: date = Form(...),
    members: int = Form(...),
    messages: int = Form(...),
    active_users: int = Form(...),
    db: Session = Depends(get_db),
):
    server = db.get(Server, server_id)

    if not server:
        raise HTTPException(
            status_code=404,
            detail="Сервер не найден",
        )

    if (
        min(members, messages, active_users) < 0
        or active_users > members
    ):
        raise HTTPException(
            status_code=400,
            detail="Проверьте значения показателей",
        )

    metric = Metric(
        server_id=server_id,
        recorded_on=recorded_on,
        members=members,
        messages=messages,
        active_users=active_users,
        source="manual",
    )

    db.add(metric)
    db.commit()

    return RedirectResponse(
        f"/?server={server_id}",
        status_code=303,
    )


# Импорт показателей из CSV
@app.post("/import-csv")
async def import_csv(
    server_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    server = db.get(Server, server_id)

    if not server:
        raise HTTPException(
            status_code=404,
            detail="Сервер не найден",
        )

    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Загрузите файл CSV",
        )

    raw = await file.read(MAX_CSV_SIZE + 1)

    if len(raw) > MAX_CSV_SIZE:
        raise HTTPException(
            status_code=413,
            detail="Размер CSV-файла не должен превышать 5 МБ",
        )

    try:
        text = raw.decode("utf-8-sig")

        reader = csv.DictReader(
            io.StringIO(text)
        )

        required = {
            "date",
            "members",
            "messages",
            "active_users",
        }

        if (
            not reader.fieldnames
            or not required.issubset(set(reader.fieldnames))
        ):
            raise ValueError(
                "Нужны столбцы: date,members,messages,active_users"
            )

        rows = list(reader)

        if not rows:
            raise ValueError(
                "Файл не содержит строк"
            )

        if len(rows) > MAX_CSV_ROWS:
            raise ValueError(
                "В CSV допускается не более 10000 строк"
            )

        for row in rows:
            recorded_on = date.fromisoformat(
                row["date"]
            )

            members = int(row["members"])
            messages = int(row["messages"])
            active = int(row["active_users"])

            if (
                min(members, messages, active) < 0
                or active > members
            ):
                raise ValueError(
                    "Некорректные значения показателей"
                )

            metric = Metric(
                server_id=server_id,
                recorded_on=recorded_on,
                members=members,
                messages=messages,
                active_users=active,
                source="csv",
            )

            db.add(metric)

        db.commit()

    except Exception as exc:
        db.rollback()

        if isinstance(exc, HTTPException):
            raise

        raise HTTPException(
            status_code=400,
            detail=f"Не удалось импортировать CSV: {exc}",
        )

    return RedirectResponse(
        f"/?server={server_id}",
        status_code=303,
    )


# Удаление сервера
@app.post("/servers/{server_id}/delete")
def delete_server(
    server_id: int,
    db: Session = Depends(get_db),
):
    server = db.get(Server, server_id)

    if server:
        db.delete(server)
        db.commit()

    return RedirectResponse(
        "/",
        status_code=303,
    )
