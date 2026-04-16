from fastapi import FastAPI, Request, Form, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
import httpx
import os
from dotenv import load_dotenv

load_dotenv()

app = FastAPI(
    title="MTG Card Translator API",
    description="Pobiera kartę z Scryfall i tłumaczy tekst karty na polski",
    version="1.0.0"
)

templates = Jinja2Templates(directory="templates")

SCRYFALL_NAMED_URL = "https://api.scryfall.com/cards/named"
SCRYFALL_AUTOCOMPLETE_URL = "https://api.scryfall.com/cards/autocomplete"

LIBRETRANSLATE_URL = os.getenv(
    "LIBRETRANSLATE_URL",
    "https://translate.cutie.dating/translate"
)
LIBRETRANSLATE_API_KEY = os.getenv("LIBRETRANSLATE_API_KEY", "")

MTG_KEYWORDS = [
    "Flying", "Trample", "Haste", "Deathtouch", "Lifelink",
    "First strike", "Double strike", "Vigilance", "Reach",
    "Menace", "Ward", "Hexproof", "Indestructible"
]

CARD_NAME_TOKEN = "ZXQCARDNAMETOKEN987654321"


def validate_card_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nazwa karty nie może być pusta.")
    if len(name) > 100:
        raise HTTPException(status_code=400, detail="Nazwa karty jest za długa.")
    return name


def preserve_keywords(text: str) -> str:
    if not text:
        return text

    protected = text
    for kw in MTG_KEYWORDS:
        protected = protected.replace(kw, f"[[[{kw}]]]")
    return protected


def restore_keywords(text: str) -> str:
    if not text:
        return text

    restored = text
    for kw in MTG_KEYWORDS:
        restored = restored.replace(f"[[[{kw}]]]", kw)
    return restored


def preserve_card_name(text: str, card_name: str) -> str:
    if not text or not card_name:
        return text
    return text.replace(card_name, CARD_NAME_TOKEN)


def restore_card_name(text: str, card_name: str) -> str:
    if not text or not card_name:
        return text
    return text.replace(CARD_NAME_TOKEN, card_name)


async def fetch_card_from_scryfall(card_name: str) -> dict:
    params = {"fuzzy": card_name}

    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(SCRYFALL_NAMED_URL, params=params)

    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="Nie znaleziono takiej karty w Scryfall.")

    if response.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=f"Błąd podczas komunikacji z Scryfall: {response.status_code}"
        )

    return response.json()


async def translate_text(text: str, source: str = "en", target: str = "pl") -> str:
    if not text:
        return ""

    text = preserve_keywords(text)

    payload = {
        "q": text,
        "source": source,
        "target": target,
        "format": "text",
    }

    if LIBRETRANSLATE_API_KEY:
        payload["api_key"] = LIBRETRANSLATE_API_KEY

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            LIBRETRANSLATE_URL,
            json=payload,
            headers={"Content-Type": "application/json"}
        )

    if response.status_code != 200:
        try:
            error_data = response.json()
            msg = error_data.get("error", response.text)
        except Exception:
            msg = response.text

        raise HTTPException(
            status_code=502,
            detail=f"Błąd podczas komunikacji z API tłumaczeń: {response.status_code}, {msg}"
        )

    data = response.json()
    translated = data.get("translatedText", "")
    translated = restore_keywords(translated)
    return translated


def compute_card_analysis(card: dict) -> dict:
    colors = card.get("colors", [])
    mana_cost = card.get("mana_cost", "")
    mana_value = card.get("cmc", 0)
    type_line = card.get("type_line", "")
    rarity = card.get("rarity", "")
    set_name = card.get("set_name", "")

    color_map = {
        "W": "biała",
        "U": "niebieska",
        "B": "czarna",
        "R": "czerwona",
        "G": "zielona"
    }

    if not colors:
        color_desc = "bezkolorowa"
    elif len(colors) == 1:
        color_desc = color_map.get(colors[0], "nieznana")
    else:
        color_desc = "wielokolorowa"

    return {
        "mana_cost": mana_cost,
        "mana_value": mana_value,
        "type_line": type_line,
        "rarity": rarity,
        "set_name": set_name,
        "color_desc": color_desc
    }


async def build_card_result(card_name: str) -> dict:
    card = await fetch_card_from_scryfall(card_name)

    english_name = card.get("name", "")
    translated_name = await translate_text(english_name)

    oracle_text = card.get("oracle_text", "")
    flavor_text = card.get("flavor_text", "")

    oracle_text_protected = preserve_card_name(oracle_text, english_name)

    translated_oracle = ""
    translated_flavor = ""

    if oracle_text:
        translated_oracle = await translate_text(oracle_text_protected)
        translated_oracle = restore_card_name(translated_oracle, english_name)

    if flavor_text:
        translated_flavor = await translate_text(flavor_text)

    analysis = compute_card_analysis(card)

    image_url = None
    image_uris = card.get("image_uris")
    if image_uris:
        image_url = image_uris.get("normal")

    return {
        "name": english_name,
        "name_pl": translated_name,
        "mana_cost": analysis["mana_cost"],
        "mana_value": analysis["mana_value"],
        "type_line": analysis["type_line"],
        "rarity": analysis["rarity"],
        "set_name": analysis["set_name"],
        "color_desc": analysis["color_desc"],
        "oracle_text_en": oracle_text,
        "oracle_text_pl": translated_oracle,
        "flavor_text_en": flavor_text,
        "flavor_text_pl": translated_flavor,
        "image_url": image_url,
        "scryfall_uri": card.get("scryfall_uri", ""),
    }


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"error": None}
    )


@app.post("/card", response_class=HTMLResponse)
async def card_form(request: Request, name: str = Form(...)):
    try:
        name = validate_card_name(name)
        result = await build_card_result(name)
        return templates.TemplateResponse(
            request=request,
            name="result.html",
            context={"card": result, "error": None}
        )
    except HTTPException as e:
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"error": e.detail}
        )
    except Exception:
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"error": "Wystąpił nieoczekiwany błąd serwera."}
        )


@app.get("/api/card")
async def get_card_api(name: str = Query(..., min_length=1, max_length=100)):
    name = validate_card_name(name)
    return await build_card_result(name)


@app.get("/api/autocomplete")
async def autocomplete(q: str = Query(..., min_length=1, max_length=100)):
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(SCRYFALL_AUTOCOMPLETE_URL, params={"q": q})

    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="Błąd pobierania podpowiedzi ze Scryfall.")

    return response.json()


@app.get("/api/health")
async def health():
    return {"status": "ok"}